"""Regression tests for review findings N03-N07 (publishing outcomes, Story frames, horoscope carousel, rescheduling).
Meta is replaced by an in-memory fake Graph API: nothing is sent anywhere."""
import itertools
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import db
from app.adapters import meta, wordpress
from app.adapters.base import DefiniteFailure, UnknownOutcome
from app.services import publishing
from test_gate import PAST, make_article


# ------------------------------------------------------------------ fake Instagram Graph API
class FakeGraph:
    def __init__(self):
        self.ids = itertools.count(1)        # media ids (prefixed: real Instagram ids are unique across tests too)
        self.prefix = uuid.uuid4().hex[:6]
        self.cids = itertools.count(1)       # container ids: c1, c2, ... in creation order
        self.containers: dict[str, dict] = {}
        self.media: list[dict] = []          # newest first, like the Graph API
        self.published_images: list[str] = []
        self.fail: dict[str, Exception] = {}  # step name -> exception raised once
        self.ready_status = "FINISHED"

    def _maybe_fail(self, step):
        if step in self.fail:
            raise self.fail.pop(step)

    def call(self, method, path, **p):
        ig = "ig1"
        if method == "GET" and path.endswith("content_publishing_limit"):
            return {"data": [{"quota_usage": 0, "config": {"quota_total": 50}}]}
        if method == "POST" and path == f"{ig}/media":
            self._maybe_fail(f"container{len(self.containers) + 1}")
            cid = f"c{next(self.cids)}"
            self.containers[cid] = {"status": self.ready_status, "image": p.get("image_url"), "type": p.get("media_type", "IMAGE"),
                                    "caption": p.get("caption", "")}
            return {"id": cid}
        if method == "POST" and path == f"{ig}/media_publish":
            cid = p["creation_id"]
            self._maybe_fail(f"publish_before:{cid}")
            mid = self._publish(cid)
            self._maybe_fail(f"publish_after:{cid}")   # published, but the answer is lost
            return {"id": mid}
        if method == "GET" and p.get("fields") == "status_code":
            return {"status_code": self.containers[path]["status"]}
        if method == "GET" and path == f"{ig}/media":
            return {"data": [m for m in self.media if m["media_type"] != "STORY"]}
        if method == "GET" and path == f"{ig}/stories":
            return {"data": [m for m in self.media if m["media_type"] == "STORY"]}
        if method == "GET" and p.get("fields") == "permalink":
            return {"permalink": f"https://instagram.com/p/{path}"}
        raise AssertionError(f"unexpected call {method} {path} {p}")

    def _publish(self, cid, at=None):
        c = self.containers[cid]
        if c["status"] == "PUBLISHED":
            raise AssertionError(f"container {cid} published twice")
        c["status"] = "PUBLISHED"
        mid = f"m{self.prefix}{next(self.ids)}"
        kind = {"STORIES": "STORY", "CAROUSEL": "CAROUSEL_ALBUM"}.get(c["type"], "IMAGE")
        self.media.insert(0, {"id": mid, "caption": c["caption"], "media_type": kind,
                              "timestamp": (at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%S+0000")})
        self.published_images.append(c["image"])
        return mid

    def other_post(self, caption="Druga, novija objava", kind="IMAGE"):
        self.media.insert(0, {"id": f"m{self.prefix}{next(self.ids)}", "caption": caption, "media_type": kind,
                              "timestamp": (datetime.now(timezone.utc) + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S+0000")})


@pytest.fixture
def graph(monkeypatch):
    g = FakeGraph()
    monkeypatch.setattr(meta, "_call", g.call)
    monkeypatch.setattr(meta.time, "sleep", lambda s: None)
    old = db.one("select mode::text, live_authorized_at, config from integrations where key = 'meta'")
    db.exec("""update integrations set mode = 'live', live_authorized_at = now(),
               config = config || '{"ig_user_id": "ig1", "page_id": "p1"}'::jsonb where key = 'meta'""")
    yield g
    db.exec("update integrations set mode = %s::integration_mode, live_authorized_at = %s, config = %s where key = 'meta'",
            [old["mode"], old["live_authorized_at"], old["config"]])


def social_post(owner, channel, n_assets=1, caption="Novi tekst na Cliché"):
    aid = make_article(f"Meta {channel}")
    # a standalone post (no article link), so the "article first" rule does not hold these channel tests
    sp = db.one("insert into social_posts(article_id, channel, caption, state) values (null,%s,%s,'draft') returning id",
                [channel, caption])
    ids = [str(db.one("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                         values (%s,%s,'ig_story',%s,'template_render',%s) returning id""",
                      [aid, sp["id"], f"assets/{aid}/frame{i + 1}.png", f"h{i}"])["id"]) for i in range(n_assets)]
    db.exec("update social_posts set asset_ids = %s::uuid[], state = 'awaiting_approval' where id = %s", [ids, sp["id"]])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    job = db.one("select * from publication_jobs where social_post_id = %s", [sp["id"]])
    assert job["mode"] == "live"
    return str(sp["id"]), str(job["id"])


def state(job_id):
    j = db.one("select j.state::text js, s.state::text ss, j.last_error from publication_jobs j join social_posts s on s.id = j.social_post_id where j.id = %s", [job_id])
    return j["js"], j["ss"]


def pubs(job_id):
    return db.all("select * from publications where job_id = %s", [job_id])


# ------------------------------------------------------------------ N03
def test_in_progress_outcome_stays_unknown_and_blocks_retry(owner, graph):
    _, jid = social_post(owner, "instagram_feed")
    graph.fail["publish_before:c1"] = UnknownOutcome("timeout")
    assert publishing.process_job(jid)["reason"] == "unknown_outcome"
    assert state(jid) == ("unknown", "publishing")          # not 'failed' (N07)
    for undecided in ("IN_PROGRESS", "FINISHED"):
        graph.containers["c1"]["status"] = undecided
        r = publishing.reconcile_job(jid, owner)
        assert r == {"found": False, "pending": True}
        assert state(jid) == ("unknown", "publishing")
        with pytest.raises(psycopg.errors.RaiseException):
            publishing.retry_job(jid, owner)
    assert pubs(jid) == []


def test_published_container_binds_its_own_media_not_the_newest(owner, graph):
    _, jid = social_post(owner, "instagram_feed", caption="Moja objava")
    graph.fail["publish_after:c1"] = UnknownOutcome("odgovor izgubljen")
    publishing.process_job(jid)
    real = graph.media[0]["id"]
    graph.other_post("Druga, novija objava")
    graph.other_post("Moja objava", kind="CAROUSEL_ALBUM")  # same caption, other kind, newer
    r = publishing.reconcile_job(jid, owner)
    assert r["found"] and state(jid) == ("succeeded", "published")
    assert [p["external_id"] for p in pubs(jid)] == [real]
    with pytest.raises(publishing.ApprovalError):        # a second check makes no new record
        publishing.reconcile_job(jid, owner)
    assert len(pubs(jid)) == 1


def test_published_but_media_not_visible_yet_stays_unknown(owner, graph):
    _, jid = social_post(owner, "instagram_feed")
    graph.fail["publish_after:c1"] = UnknownOutcome("odgovor izgubljen")
    publishing.process_job(jid)
    graph.media.clear()
    assert publishing.reconcile_job(jid, owner)["pending"]
    assert state(jid)[0] == "unknown"


@pytest.mark.parametrize("status", ["ERROR", "EXPIRED"])
def test_confirmed_failure_allows_controlled_retry(owner, graph, status):
    _, jid = social_post(owner, "instagram_feed")
    graph.fail["publish_before:c1"] = UnknownOutcome("timeout")
    publishing.process_job(jid)
    graph.containers["c1"]["status"] = status
    r = publishing.reconcile_job(jid, owner)
    assert r["found"] is False and r["pending"] is False
    assert state(jid) == ("failed", "failed")
    publishing.retry_job(jid, owner)
    assert publishing.process_job(jid)["ok"]
    assert state(jid) == ("succeeded", "published") and len(pubs(jid)) == 1


# ------------------------------------------------------------------ N04
def test_story_publishes_all_frames_in_order(owner, graph):
    _, jid = social_post(owner, "instagram_story", n_assets=3)
    r = publishing.process_job(jid)
    assert r["ok"]
    assert [u.split("/frame")[1][:1] for u in graph.published_images] == ["1", "2", "3"]
    p = pubs(jid)
    assert len(p) == 1 and len(p[0]["response"]["frames"]) == 3
    assert state(jid) == ("succeeded", "published")


@pytest.mark.parametrize("interruption", [DefiniteFailure("meta 400: bad image"), UnknownOutcome("meta connection reset")])
def test_story_resumes_after_first_frame_without_repeating_it(owner, graph, interruption):
    _, jid = social_post(owner, "instagram_story", n_assets=3)
    graph.fail["container2"] = interruption
    publishing.process_job(jid)
    assert len(graph.published_images) == 1
    js, ss = state(jid)
    if js == "unknown":                                   # reconcile confirms frame 1 only
        r = publishing.reconcile_job(jid, owner)
        assert r["found"] is False and "1/3" in r["error"]
        js, ss = state(jid)
    assert (js, ss) == ("failed", "failed")               # partial is never shown as a finished Story
    assert "1/3" in db.val("select last_error from publication_jobs where id = %s", [jid])
    assert pubs(jid) == []
    publishing.retry_job(jid, owner)
    assert publishing.process_job(jid)["ok"]
    assert [u.split("/frame")[1][:1] for u in graph.published_images] == ["1", "2", "3"]   # frame 1 not repeated
    assert state(jid) == ("succeeded", "published") and len(pubs(jid)) == 1


def test_story_frame_published_but_answer_lost_is_recorded_once(owner, graph):
    _, jid = social_post(owner, "instagram_story", n_assets=2)
    graph.fail["publish_after:c2"] = UnknownOutcome("odgovor izgubljen")   # c2 = second frame's container
    publishing.process_job(jid)
    assert state(jid)[0] == "unknown"
    r = publishing.reconcile_job(jid, owner)
    assert r["found"] and state(jid) == ("succeeded", "published")
    assert len(graph.published_images) == 2 and len(pubs(jid)) == 1


# ------------------------------------------------------------------ N07
def test_unknown_then_confirmed_success_ends_published(owner, monkeypatch):
    aid = make_article("N07 tok")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    job = db.one("select id from publication_jobs where article_id = %s", [aid])
    monkeypatch.setattr(wordpress, "publish", lambda j, p: (_ for _ in ()).throw(UnknownOutcome("timeout")))
    assert publishing.process_job(str(job["id"]))["reason"] == "unknown_outcome"
    assert db.val("select state::text from articles where id = %s", [aid]) == "publishing"
    monkeypatch.setattr(wordpress, "reconcile", lambda j: wordpress.PublishResult("77", "https://cliche.rs/n07", {}))
    assert publishing.reconcile_job(str(job["id"]), owner)["found"]
    assert db.val("select state::text from publication_jobs where id = %s", [job["id"]]) == "succeeded"
    assert db.val("select state::text from articles where id = %s", [aid]) == "published"
    assert db.val("select count(*) from publications where content_key = %s", [aid]) == 1
    with pytest.raises(publishing.ApprovalError):
        publishing.reconcile_job(str(job["id"]), owner)
    assert db.val("select count(*) from publications where content_key = %s", [aid]) == 1


def test_content_left_failed_by_old_rule_is_published_on_confirmation(owner, monkeypatch):
    """Rows from before migration 010: job unknown, article already 'failed'."""
    aid = make_article("N07 staro")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    job = db.one("select id from publication_jobs where article_id = %s", [aid])
    monkeypatch.setattr(wordpress, "publish", lambda j, p: (_ for _ in ()).throw(UnknownOutcome("timeout")))
    publishing.process_job(str(job["id"]))
    db.exec("update articles set state = 'failed' where id = %s", [aid])
    monkeypatch.setattr(wordpress, "reconcile", lambda j: wordpress.PublishResult("78", "https://cliche.rs/n07b", {}))
    publishing.reconcile_job(str(job["id"]), owner)
    assert db.val("select state::text from articles where id = %s", [aid]) == "published"
    assert db.val("select count(*) from publications where content_key = %s", [aid]) == 1


def test_failed_content_cannot_become_published_without_a_publication():
    a = db.one("insert into articles(kind, title, state) values ('article', 'x', 'writing') returning id")
    db.exec("update articles set state = 'failed' where id = %s", [a["id"]])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update articles set state = 'published' where id = %s", [a["id"]])


# ------------------------------------------------------------------ N06
def test_reschedule_social_moves_the_single_job(owner):
    aid = make_article("N06")
    sp = db.one("insert into social_posts(article_id, channel, caption, state) values (%s,'facebook','Tekst','awaiting_approval') returning id", [aid])
    sid = str(sp["id"])
    t1 = datetime.now(timezone.utc) - timedelta(seconds=5)        # already due
    t2 = datetime.now(timezone.utc) + timedelta(hours=3)
    publishing.approve_social(sid, owner, scheduled_for=t1)
    r = publishing.schedule_social(sid, owner, t2)
    jobs = db.all("select * from publication_jobs where social_post_id = %s", [sid])
    assert len(jobs) == 1 and jobs[0]["scheduled_for"] == t2 and r["job_id"] == str(jobs[0]["id"])
    assert db.one("select scheduled_for from social_posts where id = %s", [sid])["scheduled_for"] == t2
    done = publishing.process_due()                               # the worker must not publish at T1
    assert str(jobs[0]["id"]) not in [d["job_id"] for d in done]
    assert db.val("select state::text from publication_jobs where id = %s", [jobs[0]["id"]]) == "pending"
    publishing.schedule_social(sid, owner, t2)                    # same request again: no duplicate
    assert db.val("select count(*) from publication_jobs where social_post_id = %s", [sid]) == 1
    # a time without a zone is Belgrade time (CET in December = UTC+1)
    publishing.schedule_social(sid, owner, datetime(2030, 12, 20, 10, 0))
    assert db.val("select scheduled_for from publication_jobs where social_post_id = %s", [sid]) == \
        datetime(2030, 12, 20, 9, 0, tzinfo=timezone.utc)


def test_reschedule_refused_once_job_started(owner):
    aid = make_article("N06b")
    sp = db.one("insert into social_posts(article_id, channel, caption, state) values (%s,'facebook','Tekst 2','awaiting_approval') returning id", [aid])
    sid = str(sp["id"])
    publishing.approve_article(aid, owner, scheduled_for=PAST())     # the article goes first (review 2, finding 7)
    assert publishing.process_job(str(db.val("select id from publication_jobs where article_id = %s and content_type = 'article'", [aid])))["ok"]
    publishing.approve_social(sid, owner, scheduled_for=PAST())
    job = db.one("select id from publication_jobs where social_post_id = %s", [sid])
    assert publishing.process_job(str(job["id"]))["ok"]
    with pytest.raises(publishing.ApprovalError, match="već objavljena"):
        publishing.schedule_social(sid, owner, datetime.now(timezone.utc) + timedelta(hours=1))
    assert db.val("select count(*) from publication_jobs where social_post_id = %s", [sid]) == 1


# ------------------------------------------------------------------ N05
def test_horoscope_carousel_keeps_all_twelve_signs(owner):
    from app.agents import handlers
    from app.services import renderer
    signs = [r["key"] for r in db.all("select key from zodiac_signs order by 1")]
    names = {r["key"]: r["name_sr"] for r in db.all("select key, name_sr from zodiac_signs")}
    assert len(signs) == 12
    text = ("Danas ćete osetiti jasnu potrebu da završite započete obaveze i da sredite odnose sa bliskim ljudima. "
            "Večernji sati donose prijatno iznenađenje i razgovor koji vam vraća samopouzdanje i mir.")
    a = db.one("insert into articles(kind, title, state) values ('horoscope', 'Horoskop N05', 'writing') returning id")
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, extra)
               values (%s, 0, 'agent', 'Dnevni horoskop', 'telo', %s, %s)""",
            [a["id"], "horoskop-n05-" + str(a["id"])[:6], {"signs": {k: {"general": f"{names[k]} — {text}"} for k in signs}}])
    from tests.test_gate import give_cover
    give_cover(str(a["id"]))   # since PR 41 a text needs a cover photo to be approved
    for s in ("qc_review", "visuals", "social_prep"):
        db.exec("update articles set state = %s where id = %s", [s, a["id"]])
    handlers.prepare_social(str(a["id"]))
    sp = db.one("select * from social_posts where article_id = %s and channel = 'instagram_carousel' and state = 'awaiting_approval'", [a["id"]])
    assets = db.all("select a.* from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id order by u.ord",
                    [sp["asset_ids"]])
    assert len(assets) == len(sp["slides"]) == 7 <= handlers.IG_CAROUSEL_MAX
    covered = [k for s in sp["slides"] for k in s["signs"]]
    assert sorted(covered) == sorted(signs)                       # every sign once, none dropped
    for k in signs:                                               # visible on the cards themselves
        assert any(names[k].upper() in s["text"] for s in sp["slides"])
        assert any(names[k] in (x["alt_text"] or "") for x in assets)
    # page numbers match the real count and every card's text fits
    v = db.one("select * from article_versions where article_id = %s", [a["id"]])
    _, cards = handlers.horoscope_carousel(v)
    assert [c[1]["page"] for c in cards] == list(range(1, 8)) and {c[1]["total"] for c in cards} == {7}
    tpl = db.one("select * from design_templates where key = 'horoscope_ig'")
    for _, content, _ in cards:
        report = {}
        renderer.render(tpl, content, None, report)
        assert not report.get("overflow"), content["title"]
    # the publishing payload carries all cards and all signs (the horoscope article goes to the site first)
    publishing.approve_article(str(a["id"]), owner, scheduled_for=PAST())
    assert publishing.process_job(str(db.val("select id from publication_jobs where article_id = %s and content_type = 'article'", [a["id"]])))["ok"]
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    job = db.one("select id from publication_jobs where social_post_id = %s", [sp["id"]])
    gate = db.one("select claim_publication_job(%s) r", [job["id"]])["r"]
    assert gate["ok"] and len(gate["payload"]["assets"]) == 7
    assert sorted(k for s in gate["payload"]["slides"] for k in s["signs"]) == sorted(signs)
