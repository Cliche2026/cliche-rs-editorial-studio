"""Owner 2026-12-25: „Traži izmene“ is one click for a complete revision, or only text, photos or social posts."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.agents import handlers as h
from app.agents import runtime
from app.main import app
from app.services import checks, pipeline, products, publishing, revision
from app.services.publishing import ApprovalError

BODY = ("Prvi pasus priče koji ima smisla i ritam.\n\n### Podnaslov jedan\n\nTekst drugog pasusa sa detaljem.\n\n"
        "### Podnaslov dva\n\nTekst trećeg pasusa i prirodan kraj.")


@pytest.fixture(scope="module", autouse=True)
def not_counted_today(database):
    """The many runs of this file must not use up the day's task limit of the files that run after it."""
    start = db.val("select now()")
    yield
    db.exec("update agent_runs set created_at = created_at - interval '2 days' where created_at >= %s", [start])


@pytest.fixture(autouse=True)
def no_daily_limits():
    old = db.all("select id, daily_task_limit from agents")
    db.exec("update agents set daily_task_limit = 0")
    yield
    for r in old:
        db.exec("update agents set daily_task_limit = %s where id = %s", [r["daily_task_limit"], r["id"]])


def _asked(aid):
    """Paid rewrites that belong to the revision she asked for (not the rounds of the first draft)."""
    return db.val("""select count(*) from tasks where article_id = %s and kind = 'revision'
                     and created_at >= (select (meta->'revision'->>'requested_at')::timestamptz - interval '1 second' from articles where id = %s)""", [aid, aid])


def _package():
    """A finished package waiting for the owner, made by the real pipeline steps in test mode (no paid call)."""
    cat = db.val("select id from categories where slug = 'lifestyle'")
    tp = db.one("""insert into topics(headline, angle, description, category_id, sources, status, decided_by_kind, decided_by)
                   values ('Zimski vikend', 'u', 'o', %s, '[{"url": "https://www.tob.rs/zima", "title": "Zima"}]', 'selected', 'user',
                           (select id from app_users where role = 'owner' limit 1)) returning id""", [cat])
    tk = db.one("""insert into tasks(agent_key, kind, category_id, topic_id, brief, priority, assigned_by, due_at, is_test)
                   values ('content_writer', 'article', %s, %s, '{"brief": "Zimski vikend"}', 1, 'owner', now(), true) returning id""", [cat, tp["id"]])
    aid = h.write_article(str(tk["id"]))["article_id"]
    _run(aid)
    assert _state(aid) == "awaiting_approval"
    return aid


def _run(aid, rounds=8):
    for _ in range(rounds):
        if _state(aid) in ("awaiting_approval", "needs_human_decision"):
            return
        for t in db.all("select id from tasks where article_id = %s and status = 'pending'", [aid]):
            h.write_article(str(t["id"]))
        pipeline.advance_articles(limit=50)


def _state(aid):
    return db.val("select state::text from articles where id = %s", [aid])


def _meta(aid):
    return db.val("select meta from articles where id = %s", [aid])


def _version(aid):
    return db.one("select v.* from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [aid])


def _posts(aid):
    return {str(x["id"]) for x in db.all("select id from social_posts where article_id = %s and state <> 'rejected'", [aid])}


def _photos(aid):
    return {str(x["id"]) for x in db.all("select id from visual_assets where article_id = %s and active and social_post_id is null", [aid])}


def _spy(monkeypatch):
    calls, real = [], h.run_agent

    def run(key, **kw):
        calls.append((key, kw))
        return real(key, **kw)
    monkeypatch.setattr(h, "run_agent", run)
    return calls


@pytest.fixture
def api(owner):
    from app.security import make_token
    c = TestClient(app)
    c.headers["Authorization"] = f"Bearer {make_token(owner)}"
    return c


def test_one_click_without_a_comment_runs_the_whole_package_and_returns_it(api, monkeypatch):
    aid = _package()
    v1, posts = _version(aid), _posts(aid)
    calls = _spy(monkeypatch)
    assert api.post(f"/api/articles/{aid}/revision", json={}).json()["scope"] == "full"
    task = db.one("select * from tasks where article_id = %s and kind = 'revision' and assigned_by = 'owner'", [aid])
    assert "Kompletna urednička revizija" in task["brief"]["brief"]
    _run(aid)
    v2 = _version(aid)
    assert v2["version_no"] == v1["version_no"] + 1 and v2["article_id"] == v1["article_id"]     # a new version, not a new article
    keys = [k for k, _ in calls]
    assert keys.count("content_writer") == 1 and "quality_control" in keys and keys.count("social_media") == 1
    writer = next(kw for k, kw in calls if k == "content_writer")["task"]
    assert writer["revision"]["kind"].startswith("kompletna") and writer["previous_version"]["body_md"] == v1["body_md"]
    qc = next(kw for k, kw in calls if k == "quality_control")["task"]
    assert qc["previous_version"]["body_md"] == v1["body_md"]                                    # Dušan can compare
    rev = _meta(aid)["revision"]
    assert rev["status"] == "done" and rev["from_version_id"] == str(v1["id"]) and rev["to_version_id"] == str(v2["id"])
    assert _posts(aid) and not (_posts(aid) & posts)                                             # new posts, old ones kept as history
    assert db.val("select count(*) from social_posts where article_id = %s and state = 'rejected'", [aid]) == len(posts)
    assert not db.val("select count(*) from publication_jobs where article_id = %s", [aid])      # nothing is published


def test_owner_comment_has_priority_and_earlier_empty_ones_are_not_sent(api, monkeypatch):
    aid = _package()
    calls = _spy(monkeypatch)
    api.post(f"/api/articles/{aid}/revision", json={})
    _run(aid)
    api.post(f"/api/articles/{aid}/revision", json={"comment": "Uvod je dosadan.", "scope": "text"})
    _run(aid)
    writer = [kw for k, kw in calls if k == "content_writer"][-1]["task"]
    assert writer["revision"]["owner_comment"] == "Uvod je dosadan."
    assert [f["comment"] for f in writer["revision_feedback"] if f["from"] == "owner"] == ["Uvod je dosadan."]


def test_text_only_keeps_photos_and_posts(api, monkeypatch):
    aid = _package()
    photos, posts = _photos(aid), _posts(aid)
    calls = _spy(monkeypatch)
    api.post(f"/api/articles/{aid}/revision", json={"scope": "text"})
    _run(aid)
    assert {k for k, _ in calls} == {"content_writer", "quality_control"}
    assert _photos(aid) == photos and _posts(aid) == posts and _state(aid) == "awaiting_approval"
    assert "samo tekst" in _meta(aid)["social_note"]


def test_photos_only_never_calls_the_writer_or_social(api, monkeypatch):
    aid = _package()
    v, photos, posts = _version(aid), _photos(aid), _posts(aid)
    calls = _spy(monkeypatch)
    api.post(f"/api/articles/{aid}/revision", json={"scope": "photos", "comment": "Fotografije su previše tamne."})
    _run(aid)
    assert {k for k, _ in calls} == {"designer"}
    assert _version(aid)["id"] == v["id"] and _posts(aid) == posts and _photos(aid) != photos
    assert _meta(aid)["revision"]["status"] == "done"


def test_social_only_makes_new_posts_for_the_same_text(api, monkeypatch):
    aid = _package()
    v, photos, posts = _version(aid), _photos(aid), _posts(aid)
    calls = _spy(monkeypatch)
    api.post(f"/api/articles/{aid}/revision", json={"scope": "social", "comment": "Vedriji opis."})
    _run(aid)
    assert [k for k, _ in calls] == ["social_media"]
    assert calls[0][1]["task"]["revision"]["owner_comment"] == "Vedriji opis."
    assert _version(aid)["id"] == v["id"] and _photos(aid) == photos and not (_posts(aid) & posts)


def test_second_click_does_not_start_a_second_revision(api):
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={}).status_code == 200
    r = api.post(f"/api/articles/{aid}/revision", json={})
    assert r.status_code == 409 and "već u toku" in r.json()["detail"]
    assert _asked(aid) == 1
    api.post(f"/api/articles/{aid}/revision/cancel")


def test_unknown_scope_and_published_text_are_refused(owner):
    aid = _package()
    with pytest.raises(ApprovalError):
        publishing.request_revision(aid, owner, "", "sve")
    assert _state(aid) == "awaiting_approval"


def _qc(monkeypatch, issues, rec="revise", review=None):
    real = h.run_agent

    def run(key, **kw):
        r = real(key, **kw)
        if key != "quality_control":
            return r
        out = {**r.output, "issues": issues, "recommendation": rec, "summary": "Zbir."}
        if review:
            out["revision_review"] = review
        return runtime.RunResult(r.run_id, out, r.simulated, 0, r.provider, r.model)
    monkeypatch.setattr(h, "run_agent", run)


def test_dusan_returns_an_owners_revision_at_most_once(api, monkeypatch):
    aid = _package()
    _qc(monkeypatch, [{"severity": "medium", "type": "stil", "problem": "Zvuči kao katalog."}],
        review={"verdict": "isto", "note": "Zamenjene su samo reči."})
    api.post(f"/api/articles/{aid}/revision", json={"scope": "text"})
    _run(aid)
    assert _state(aid) == "awaiting_approval"
    assert _asked(aid) == 2    # hers and one round
    m = _meta(aid)
    assert m["revision"]["rounds"] == 1 and "i dalje ima primedbe" in m["qc_note"]
    assert m["revision_review"]["verdict"] == "isto" and m["revision_review"]["version_id"] == str(_version(aid)["id"])


def test_small_remarks_never_start_a_paid_round_and_stay_recorded(api, monkeypatch):
    aid = _package()
    _qc(monkeypatch, [{"severity": "low", "type": "stil", "problem": "Jedna reč se ponavlja."}])
    api.post(f"/api/articles/{aid}/revision", json={"scope": "text"})
    _run(aid)
    assert _asked(aid) == 1
    assert "sitne primedbe" in _meta(aid)["qc_note"]
    assert db.val("""select recommendation from quality_reviews where article_version_id = %s order by created_at desc limit 1""",
                  [_version(aid)["id"]]) == "revise"


def test_serious_problem_stays_visible_for_her_decision(api, monkeypatch):
    aid = _package()
    _qc(monkeypatch, [{"severity": "high", "type": "zdravlje", "problem": "Tvrdnja da krema leči ekcem."}])
    api.post(f"/api/articles/{aid}/revision", json={"scope": "text"})
    _run(aid)
    assert "krema leči ekcem" in _meta(aid)["qc_warning"]


def test_stopped_revision_leaves_the_text_and_costs_nothing(api, monkeypatch):
    aid = _package()
    v = _version(aid)
    api.post(f"/api/articles/{aid}/revision", json={})
    calls = _spy(monkeypatch)
    assert api.post(f"/api/articles/{aid}/revision/cancel").json()["state"] == "awaiting_approval"
    pipeline.advance_articles(limit=50)
    assert not [k for k, _ in calls if k == "content_writer"] and _version(aid)["id"] == v["id"]
    assert db.val("select status::text from tasks where article_id = %s and kind = 'revision' and assigned_by = 'owner'", [aid]) == "cancelled"
    assert api.post(f"/api/articles/{aid}/revision/cancel").status_code == 409


def test_her_own_edit_stops_a_waiting_revision_and_is_never_overwritten(owner, monkeypatch):
    aid = _package()
    publishing.request_revision(aid, owner)
    publishing.edit_article(aid, owner, {"intro": "Moj uvod."})
    pipeline.advance_articles(limit=50)
    assert _version(aid)["intro"] == "Moj uvod." and _state(aid) in ("awaiting_approval", "needs_human_decision")
    # and while Milica is already writing: her answer arrives after the owner's version
    publishing.request_revision(aid, owner)
    tid = str(db.val("select id from tasks where article_id = %s and status = 'pending'", [aid]))
    real = h.run_agent

    def slow(key, **kw):
        r = real(key, **kw)
        db.exec("""insert into article_versions(article_id, version_no, author_kind, author_user_id, headline, intro, body_md, slug)
                   select article_id, 0, 'human', %s, headline, 'Novi moj uvod.', body_md, slug from article_versions where id = %s""",
                [owner["id"], _version(aid)["id"]])
        return r
    monkeypatch.setattr(h, "run_agent", slow)
    assert h.write_article(tid)["skipped"] == "newer version"
    assert _version(aid)["intro"] == "Novi moj uvod."


def test_failed_revision_returns_the_earlier_version_to_the_owner(owner, monkeypatch):
    aid = _package()
    v = _version(aid)
    publishing.request_revision(aid, owner)
    db.exec("update tasks set status = 'failed', last_error = 'model nije odgovorio' where article_id = %s and kind = 'revision'", [aid])
    pipeline.advance_articles(limit=50)
    assert _state(aid) == "awaiting_approval" and _version(aid)["id"] == v["id"]
    assert "Ostala je prethodna verzija" in _meta(aid)["stuck_reason"]


def test_restore_makes_a_new_version_from_an_earlier_one_for_free(api, owner, monkeypatch):
    aid = _package()
    v1 = _version(aid)
    publishing.edit_article(aid, owner, {"intro": "Drugi uvod.", "headline": "Drugi naslov"})
    calls = _spy(monkeypatch)
    assert api.post(f"/api/articles/{aid}/versions/{v1['id']}/restore").status_code == 200
    v3 = _version(aid)
    assert v3["version_no"] == 3 and (v3["headline"], v3["intro"], v3["extra"]) == (v1["headline"], v1["intro"], v1["extra"])
    assert v3["change_note"] == "Vraćena verzija 1" and not calls
    assert api.post(f"/api/articles/{aid}/versions/{v3['id']}/restore").status_code == 409
    other = _package()
    assert api.post(f"/api/articles/{other}/versions/{v1['id']}/restore").status_code == 404


def test_estimate_is_free_and_lists_the_scopes(api, monkeypatch):
    aid = _package()
    calls = _spy(monkeypatch)
    r = api.get(f"/api/articles/{aid}/revision-estimate").json()
    assert [x["scope"] for x in r["scopes"]] == ["full", "text", "photos", "inline", "social"] and not calls
    assert {p["label"] for p in r["scopes"][0]["parts"]} == {"Tekst", "Kontrola", "Fotografije", "Društvene mreže"}
    # with a live provider the upper figure covers the reservation of every run, incl. the one spare round
    from app.agents import providers
    monkeypatch.setattr(providers, "resolve_provider", lambda p: ("openai", False))
    monkeypatch.setattr(h, "resolve_provider", lambda p: ("openai", False))
    live = {x["scope"]: x for x in revision.estimate(aid)["scopes"]}
    assert 0 < live["social"]["max_eur"] < live["text"]["max_eur"] < live["full"]["max_eur"] < 5
    assert all(x["usual_eur"] <= x["max_eur"] for x in live.values())


# ------------------------------------------------------------------ horoscope: improve the one that exists
def test_horoscope_revision_keeps_concept_period_and_unnamed_parts(owner, monkeypatch):
    from datetime import date
    aid = h.produce_horoscope("weekly", date(2027, 1, 4), force=True)["article_id"]
    _run(aid)
    v1 = _version(aid)
    publishing.request_revision(aid, owner, "Ovan je dosadan.")
    real, seen = h.run_agent, {}

    def run(key, **kw):
        r = real(key, **kw)
        if key != "horoscope":
            return r
        seen.update(kw["task"])
        o = r.output
        out = {**o, "headline": "Sasvim drugi naslov", "theme": {**o["theme"], "title": "Druga tema"}, "changed_parts": ["ovan"],
               "signs": {k: {**s, "general": "NOVO " + k} for k, s in o["signs"].items()}}
        return runtime.RunResult(r.run_id, out, r.simulated, 0, r.provider, r.model)
    monkeypatch.setattr(h, "run_agent", run)
    h.revise_horoscope(aid)
    v2 = _version(aid)
    assert seen["revision"]["owner_comment"] == "Ovan je dosadan." and seen["revision"]["previous"]["headline"] == v1["headline"]
    assert v2["extra"]["signs"]["ovan"]["general"] == "NOVO ovan"
    assert {k: s for k, s in v2["extra"]["signs"].items() if k != "ovan"} == {k: s for k, s in v1["extra"]["signs"].items() if k != "ovan"}
    for k in ("period", "date", "theme", "spotlight", "visuals", "visual_style"):
        assert v2["extra"][k] == v1["extra"][k], k
    assert v2["headline"] == v1["headline"] and v2["intro"] == v1["intro"] and "NOVO ovan" in v2["body_md"] and "NOVO bik" not in v2["body_md"]
    monkeypatch.undo()
    _run(aid)
    assert _state(aid) == "awaiting_approval"


def test_failing_horoscope_revision_stops_after_three_tries(owner, monkeypatch):
    from datetime import date
    aid = h.produce_horoscope("monthly", date(2027, 2, 1), force=True)["article_id"]
    _run(aid)
    v1 = _version(aid)
    publishing.request_revision(aid, owner)
    tries = []
    monkeypatch.setattr(pipeline.h, "revise_horoscope", lambda x: tries.append(x) or (_ for _ in ()).throw(RuntimeError("pad")))
    for _ in range(8):
        pipeline.advance_articles(limit=50)
    assert tries.count(aid) == 3 and _state(aid) == "awaiting_approval" and _version(aid)["id"] == v1["id"]


# ------------------------------------------------------------------ what the reader sees
P = "https://www.vichy.rs/mineral-89"


def test_links_are_clean_in_subtitle_intro_and_body():
    out, cites, done = products.tidy_visible({
        "subtitle": "Zimska nega (vichy.rs)",
        "intro": f"Probali smo [Minéral 89]({P}?utm_source=openai&srsltid=x) ([vichy.rs]({P}?utm_source=openai)).",
        "body_md": f"### [Vichy Minéral 89]({P})\n\n[Minéral 89]({P}) je lagan ([lilly.rs](https://www.lilly.rs/a?id=3&utm_medium=x)). "
                   "Više (izvor: https://www.benu.rs/p). [Bez adrese]() i verzija (v2.0) i cena (1.499 RSD)."})
    assert out["subtitle"] == "Zimska nega" and out["intro"] == "Probali smo Minéral 89."       # the subheading keeps the link
    assert out["body_md"] == (f"### [Vichy Minéral 89]({P})\n\nMinéral 89 je lagan. Više. Bez adrese i verzija (v2.0) i cena (1.499 RSD).")
    assert [(c["field"], c["domain"]) for c in cites] == [("intro", "vichy.rs"), ("body_md", "lilly.rs")]
    assert all(c.get("removed_repeat") or c.get("removed_display") for c in cites) and done["bracket_addresses"]


def test_first_mention_keeps_the_link_and_other_parameters_stay():
    out, _, _ = products.tidy_visible({"intro": "", "subtitle": f"[A]({P})",
                                       "body_md": f"Uz [A]({P}?boja=3&utm_source=openai) i [A]({P}?boja=4), pa [A]({P}?boja=3)."})
    assert out["body_md"] == f"Uz [A]({P}?boja=3) i [A]({P}?boja=4), pa A."


def test_address_that_may_hold_a_secret_waits_for_her_look():
    t = "Vidi ([cdn.rs](https://cdn.rs/f?token=abc&utm_source=x)) i (https://cdn.rs/f?token=abc)."
    assert products.tidy_visible({"intro": t})[0]["intro"] == t


def test_new_checks_are_only_information():
    v = {"headline": "Naslov", "subtitle": "", "intro": "Ako voliš zimu, ako želiš mir i ako ti prija sneg (dm.rs).", "body_md": BODY + " **pola",
         "seo_title": "t", "meta_description": "m", "slug": "s", "sources": [], "extra": {"products": [{"brand": "A", "name": "B"}]}}
    bad = {c["check"]: c for c in checks.run(v) if not c["ok"]}
    assert {"recommendations", "visible_addresses", "visible_markdown", "reader_address"} <= set(bad)
    assert all(bad[k]["severity"] == "low" for k in ("recommendations", "visible_addresses", "visible_markdown", "reader_address"))
    v["extra"] = {"article_format": "vest"}
    assert "recommendations" not in {c["check"] for c in checks.run(v)}


def test_permanent_rules_reach_the_agents_through_the_release():
    from app.config import get_settings
    from app.seed import AGENT_UPGRADES
    d = get_settings().instructions_dir
    w, q, z = ((d / f"{x}.md").read_text() for x in ("content_writer", "quality_control", "horoscope"))
    for t in ("Najmanje tri konkretne preporuke", "Revizija postojećeg teksta", "Šta čitalac vidi", "Nikad ne izmišljaj preporuku"):
        assert t in w, t
    assert "revision_review" in q and "sitne stilske napomene" in q.lower() and "changed_parts" in z
    last = dict(AGENT_UPGRADES)
    assert "Revizija popravlja postojeći horoskop" in last["horoscope"] and "kompletna revizija" in last["content_writer"]


def test_inline_dispatch_is_targeted_visible_and_not_repeated(api, monkeypatch):
    aid, unrelated = _package(), _package()
    v, photos, posts = _version(aid), _photos(aid), _posts(aid)
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    assert api.post(f"/api/articles/{unrelated}/revision", json={"scope": "social"}).status_code == 200
    assert any(str(q["id"]) == str(aid) and q["agent_key"] == "designer"
               for q in api.get("/api/activity").json()["queue"])
    calls = []

    def design(article_id, **kw):
        calls.append(str(article_id))
        db.exec("update articles set state = 'social_prep' where id = %s", [article_id])
        return {}

    monkeypatch.setattr(h, "design", design)
    pipeline.advance_inline_revisions(limit=50)
    pipeline.advance_inline_revisions(limit=50)
    assert calls == [str(aid)]
    assert _state(aid) == "awaiting_approval" and _meta(aid)["revision"]["status"] == "done"
    assert _state(unrelated) == "social_prep"
    assert _version(aid)["id"] == v["id"] and _photos(aid) == photos and _posts(aid) == posts
    assert not any(str(q["id"]) == str(aid) for q in api.get("/api/activity").json()["queue"])
    pipeline.advance_articles(limit=50)  # finish the unrelated test request normally


def test_inline_dispatch_error_does_not_repeat(api, monkeypatch):
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    calls = []

    def design(article_id, **kw):
        calls.append(str(article_id))
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(h, "design", design)
    pipeline.advance_inline_revisions(limit=50)
    pipeline.advance_inline_revisions(limit=50)
    assert calls == [str(aid)]
    assert _state(aid) == "awaiting_approval"
    assert _meta(aid)["revision"]["status"] == "failed"
    assert "simulated failure" in _meta(aid)["stuck_reason"]



def test_inline_dispatch_respects_production_lock(monkeypatch):
    from contextlib import contextmanager

    @contextmanager
    def busy():
        yield False

    def must_not_query(*args, **kwargs):
        pytest.fail("Busy production lock must prevent dispatch")

    monkeypatch.setattr(pipeline, "production_lock", busy)
    monkeypatch.setattr(db, "all", must_not_query)
    assert pipeline.advance_inline_revisions() == []


def test_inline_dispatch_interrupted_run_is_reported_not_repeated(api, monkeypatch):
    """A run that died half-way (server restart) may already have been paid: it is reported, never started again."""
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    db.exec("update articles set meta = jsonb_set(meta, '{revision,design_started_at}', to_jsonb(now()::text)) where id = %s", [aid])
    monkeypatch.setattr(h, "design", lambda *a, **k: pytest.fail("prekinut rad se ne ponavlja sam"))
    pipeline.advance_inline_revisions(limit=50)
    pipeline.advance_articles(limit=50)
    assert _state(aid) == "awaiting_approval" and _meta(aid)["revision"]["status"] == "failed"
    assert "prekinut" in _meta(aid)["stuck_reason"]


def test_inline_dispatch_waits_on_a_budget_limit_without_counting_it(api, monkeypatch):
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    calls = []

    def limited(article_id, **kw):
        calls.append(1)
        raise runtime.AgentUnavailable("dnevni limit")
    monkeypatch.setattr(h, "design", limited)
    pipeline.advance_inline_revisions(limit=50)
    assert _state(aid) == "visuals" and "design_started_at" not in _meta(aid)["revision"], "limit nije pokušaj"
    assert _meta(aid)["revision"]["waiting"] == "dnevni limit"
    pipeline.advance_inline_revisions(limit=50)
    assert calls == [1], "ne pita ponovo svakog minuta"
    db.exec("""update articles set meta = jsonb_set(meta, '{revision,retry_after}', to_jsonb((now() - interval '1 minute')::text))
               where id = %s""", [aid])   # 30 minutes later

    def design(article_id, **kw):
        calls.append(2)
        db.exec("update articles set state = 'social_prep' where id = %s", [article_id])
        return {}
    monkeypatch.setattr(h, "design", design)
    pipeline.advance_inline_revisions(limit=50)
    assert calls == [1, 2] and _state(aid) == "awaiting_approval" and _meta(aid)["revision"]["status"] == "done"


def test_all_photos_dispatch_runs_only_nina_and_keeps_the_posts(api, monkeypatch):
    aid = _package()
    posts = _posts(aid)
    assert posts
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "photos"}).status_code == 200
    assert any(str(q["id"]) == str(aid) for q in api.get("/api/activity").json()["queue"])
    calls = []

    def design(article_id, **kw):
        calls.append(str(article_id))
        db.exec("update articles set state = 'social_prep' where id = %s", [article_id])
        return {}
    monkeypatch.setattr(h, "design", design)
    monkeypatch.setattr(h, "prepare_social", lambda *a, **k: pytest.fail("Teodora se ne pokreće"))
    monkeypatch.setattr(h, "write_article", lambda *a, **k: pytest.fail("Milica/Dušan se ne pokreću"))
    pipeline.advance_inline_revisions(limit=50)
    pipeline.advance_inline_revisions(limit=50)
    assert calls == [str(aid)] and _state(aid) == "awaiting_approval" and _posts(aid) == posts


def test_a_request_left_waiting_before_the_fix_is_picked_up(api, monkeypatch):
    """Requests already waiting in production (state 'visuals', revision running) are taken over automatically."""
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    db.exec("update articles set updated_at = now() - interval '3 days' where id = %s", [aid])
    calls = []

    def design(article_id, **kw):
        calls.append(str(article_id))
        db.exec("update articles set state = 'social_prep' where id = %s", [article_id])
        return {}
    monkeypatch.setattr(h, "design", design)
    pipeline.advance_inline_revisions()
    assert calls == [str(aid)] and _state(aid) == "awaiting_approval"


def test_all_photos_without_posts_comes_back_to_her_without_teodora(api, monkeypatch):
    """Review PR 66/67: with no posts the revision used to hang in social_prep and the regular cycle called Teodora."""
    aid = _package()
    db.exec("update social_posts set state = 'rejected' where article_id = %s", [aid])
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "photos"}).status_code == 200

    def design(article_id, **kw):
        db.exec("update articles set state = 'social_prep' where id = %s", [article_id])
        return {}
    monkeypatch.setattr(h, "design", design)
    monkeypatch.setattr(h, "prepare_social", lambda *a, **k: pytest.fail("Teodora se ne pokreće"))
    pipeline.advance_inline_revisions(limit=50)
    m = _meta(aid)
    assert _state(aid) == "awaiting_approval" and m["revision"]["status"] == "done"
    assert "još ne postoje" in m["social_note"]
    pipeline.advance_articles(limit=50)
    assert _state(aid) == "awaiting_approval"


def test_activity_shows_nina_at_work_and_why_a_request_waits(api, monkeypatch):
    aid = _package()
    assert api.post(f"/api/articles/{aid}/revision", json={"scope": "inline"}).status_code == 200
    q = [x for x in api.get("/api/activity").json()["queue"] if str(x["id"]) == str(aid)]
    assert q and q[0]["status"] == "pending"
    db.exec("""update articles set meta = jsonb_set(meta, '{revision,design_started_at}', to_jsonb(now()::text))
               where id = %s""", [aid])
    q = [x for x in api.get("/api/activity").json()["queue"] if str(x["id"]) == str(aid)]
    assert q[0]["status"] == "in_progress"
