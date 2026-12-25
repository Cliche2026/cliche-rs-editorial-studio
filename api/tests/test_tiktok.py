"""TikTok channel (owner request 2026-12-14): Teodora writes the post, Nina's 9:16 slides, same approval gate,
simulated in test mode, and the live adapter never posts twice."""
import io
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from PIL import Image

from app import db
from app.adapters import tiktok
from app.adapters.base import DefiniteFailure, UnknownOutcome
from app.agents import handlers
from app.services import publishing, storage
from test_gate import PAST, make_article


def social_ready_article(title="TikTok tekst"):
    aid = make_article(title)
    db.exec("update articles set state = 'qc_review' where id = %s", [aid])
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    db.exec("update articles set state = 'social_prep' where id = %s", [aid])
    return aid


def test_channel_maps_to_its_own_integration():
    assert db.val("select channel_integration('tiktok')") == "tiktok"
    assert db.val("select channel_integration('facebook')") == "meta"
    assert db.val("select channel_integration('website')") == "wordpress"
    i = db.one("select * from integrations where key = 'tiktok'")
    assert i["mode"] == "test" and i["is_publishing"] and i["config"]["post_mode"] == "MEDIA_UPLOAD"


def test_social_agent_prepares_tiktok_post_with_vertical_slides(owner):
    aid = social_ready_article()
    handlers.prepare_social(aid)
    sp = db.one("select * from social_posts where article_id = %s and channel = 'tiktok'", [aid])
    assert sp and sp["state"] == "awaiting_approval" and sp["caption"] and sp["hashtags"]
    assert 1 <= len(sp["slides"]) <= handlers.TIKTOK_SLIDES_MAX and sp["slides"][0]["post_title"]
    assets = db.all("select a.* from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id order by u.ord",
                    [sp["asset_ids"]])
    assert len(assets) == len(sp["slides"]) and {a["format"] for a in assets} == {"tiktok_photo"}
    assert Image.open(io.BytesIO(storage.read(assets[0]["storage_path"]))).size == (1080, 1920)
    assert (db.one("select meta from articles where id = %s", [aid])["meta"] or {}).get("tiktok_video_concept")


def test_older_agent_output_without_tiktok_still_gets_a_post(owner, monkeypatch):
    from app.agents import mock
    old = mock._social
    monkeypatch.setattr(mock, "_social", lambda ctx: {k: v for k, v in old(ctx).items() if k != "tiktok"})
    aid = social_ready_article("Stara verzija agenta")
    handlers.prepare_social(aid)
    sp = db.one("select * from social_posts where article_id = %s and channel = 'tiktok'", [aid])
    assert sp and len(sp["asset_ids"]) == len(sp["slides"]) >= 1


def test_tiktok_goes_through_gate_and_is_simulated_in_test_mode(owner):
    aid = social_ready_article("TikTok kroz kapiju")
    handlers.prepare_social(aid)
    sp = db.one("select * from social_posts where article_id = %s and channel = 'tiktok'", [aid])
    # this test text has no photo at all, so the post needs her separate word (owner 2026-12-25)
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST(), confirm_no_photo=True)
    job = db.one("select * from publication_jobs where social_post_id = %s", [sp["id"]])
    assert job["mode"] == "simulated" and job["channel"] == "tiktok"
    # the article goes first; then the TikTok job runs
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    publishing.process_due()
    out = {r["job_id"]: r for r in publishing.process_due()}
    assert out[str(job["id"])]["ok"] and out[str(job["id"])]["mode"] == "simulated"
    pub = db.one("select * from publications where job_id = %s", [job["id"]])
    assert pub["external_id"].startswith("sim-tiktok-") and pub["response"]["photos"] == len(sp["asset_ids"])


# ------------------------------------------------------------------ live adapter against a fake TikTok
class R:
    def __init__(self, status, body):
        self.status_code, self._b = status, body
        self.content = b"x"
        self.text = str(body)
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._b


class FakeTikTok:
    def __init__(self):
        self.inits, self.status, self.fail_init = [], ["PROCESSING_DOWNLOAD", "SEND_TO_USER_INBOX"], None

    def post(self, url, json=None, **k):
        if url.endswith("/content/init/"):
            if self.fail_init:
                raise self.fail_init
            self.inits.append(json)
            return R(200, {"data": {"publish_id": f"p_{len(self.inits)}"}, "error": {"code": "ok"}})
        if url.endswith("/status/fetch/"):
            st = self.status.pop(0) if len(self.status) > 1 else self.status[0]
            return R(200, {"data": {"status": st, "fail_reason": "picture_size_check_failed" if st == "FAILED" else None},
                           "error": {"code": "ok"}})
        if url.endswith("/creator_info/query/"):
            return R(200, {"data": {"privacy_level_options": ["SELF_ONLY"], "creator_username": "cliche.rs"}, "error": {"code": "ok"}})
        raise AssertionError(url)


@pytest.fixture
def tt(monkeypatch):
    f = FakeTikTok()
    monkeypatch.setattr(tiktok.httpx, "post", f.post)
    monkeypatch.setattr(tiktok.time, "sleep", lambda s: None)
    monkeypatch.setattr(tiktok, "_access", lambda: "tok")
    old = db.one("select mode::text, live_authorized_at, config from integrations where key = 'tiktok'")
    db.exec("update integrations set mode = 'live', live_authorized_at = now() where key = 'tiktok'")
    yield f
    db.exec("update integrations set mode = %s::integration_mode, live_authorized_at = %s, config = %s where key = 'tiktok'",
            [old["mode"], old["live_authorized_at"], old["config"]])


def live_job(owner, n=2):
    aid = make_article("TikTok uživo")
    sp = db.one("""insert into social_posts(article_id, channel, caption, hashtags, slides, state)
                   values (null, 'tiktok', 'Tri stvari koje treba da znate 💄', '{beograd,lepota}', %s, 'draft') returning id""",
                [[{"title": "Naslov", "post_title": "Naslov objave"}]])
    ids = []
    for i in range(n):
        path = f"assets/{aid}/tt{i}.png"
        buf = io.BytesIO()
        Image.new("RGB", (1080, 1920), "white").save(buf, "PNG")
        storage.save(path, buf.getvalue())
        ids.append(str(db.val("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                                 values (%s,%s,'tiktok_photo',%s,'template_render',%s) returning id""", [aid, sp["id"], path, f"t{i}"])))
    db.exec("update social_posts set asset_ids = %s::uuid[], state = 'awaiting_approval' where id = %s", [ids, sp["id"]])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    job = db.one("select * from publication_jobs where social_post_id = %s", [sp["id"]])
    assert job["mode"] == "live"
    return str(job["id"])


def test_live_photo_post_goes_to_inbox_as_jpeg(owner, tt):
    jid = live_job(owner)
    r = publishing.process_job(jid)
    assert r["ok"], r
    body = tt.inits[0]
    assert body["media_type"] == "PHOTO" and body["post_mode"] == "MEDIA_UPLOAD"
    assert body["post_info"]["title"] == "Naslov objave" and "#beograd #lepota" in body["post_info"]["description"]
    assert len(body["source_info"]["photo_images"]) == 2 and all(".tiktok.jpg" in u for u in body["source_info"]["photo_images"])
    assert db.val("select state::text from publication_jobs where id = %s", [jid]) == "succeeded"


def test_direct_post_refused_when_tiktok_allows_only_private(owner, tt):
    db.exec("update integrations set config = config || '{\"post_mode\": \"DIRECT_POST\"}'::jsonb where key = 'tiktok'")
    jid = live_job(owner)
    r = publishing.process_job(jid)
    assert not r["ok"] and r["reason"] == "failed" and "SELF_ONLY" in r["error"] and not tt.inits


def test_lost_init_answer_is_unknown_never_retried(owner, tt):
    tt.fail_init = httpx.ReadTimeout("timeout")
    jid = live_job(owner)
    assert publishing.process_job(jid)["reason"] == "unknown_outcome"
    assert db.val("select state::text from publication_jobs where id = %s", [jid]) == "unknown"


def test_accepted_then_still_processing_is_reconciled_from_publish_id(owner, tt):
    tt.status = ["PROCESSING_DOWNLOAD"]
    jid = live_job(owner)
    assert publishing.process_job(jid)["reason"] == "unknown_outcome"
    assert db.val("select progress->>'publish_id' from publication_jobs where id = %s", [jid]) == "p_1"
    tt.status = ["PUBLISH_COMPLETE"]
    assert publishing.reconcile_job(jid, owner)["found"]
    assert len(tt.inits) == 1 and db.val("select count(*) from publications where job_id = %s", [jid]) == 1


def test_tiktok_dropped_post_is_a_definite_failure(owner, tt):
    tt.status = ["FAILED"]
    jid = live_job(owner)
    r = publishing.process_job(jid)
    assert r["reason"] == "failed" and "picture_size" in r["error"]


def test_texts_fit_tiktok_limits():
    long = "reč " * 2000
    assert len(tiktok._description({"caption": long, "hashtags": ["a"]}).encode("utf-16-le")) // 2 <= tiktok.DESCRIPTION_MAX
    assert len(tiktok._title({"slides": [{"title": "😀" * 80}]}).encode("utf-16-le")) // 2 <= tiktok.TITLE_MAX


def test_oauth_draft_scope_does_not_request_direct_post(monkeypatch):
    from urllib.parse import parse_qs, urlparse
    monkeypatch.setattr(tiktok, "write_rotating_secret", lambda *args: None)
    monkeypatch.setattr(tiktok, "secret", lambda _: "test-client")
    monkeypatch.setattr(tiktok, "_cfg", lambda: {"post_mode": "MEDIA_UPLOAD"})
    scopes = parse_qs(urlparse(tiktok.start_oauth()).query)["scope"][0].split(",")
    assert scopes == ["user.info.basic", "video.upload"]
    monkeypatch.setattr(tiktok, "_cfg", lambda: {"post_mode": "DIRECT_POST"})
    assert "video.publish" in parse_qs(urlparse(tiktok.start_oauth()).query)["scope"][0].split(",")


def test_basic_profile_uses_basic_scopes_only(monkeypatch):
    monkeypatch.setattr(tiktok, "_access", lambda: "test-token")
    def get(url, **kwargs):
        assert url.endswith("/v2/user/info/")
        assert kwargs["params"] == {"fields": "open_id,display_name"}
        assert kwargs["headers"]["Authorization"] == "Bearer test-token"
        return R(200, {"data": {"user": {"open_id": "test", "display_name": "Cliché"}}, "error": {"code": "ok"}})
    monkeypatch.setattr(tiktok.httpx, "get", get)
    assert tiktok.basic_profile()["display_name"] == "Cliché"
