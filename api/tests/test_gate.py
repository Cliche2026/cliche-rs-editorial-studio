"""Security tests for the database-enforced approval gate and duplicate-publication protection."""
from datetime import datetime, timedelta, timezone

import psycopg
import pytest

from app import db
from app.adapters.base import DefiniteFailure, UnknownOutcome
from app.adapters import wordpress
from app.services import budget, publishing

PAST = lambda: datetime.now(timezone.utc) - timedelta(seconds=5)  # noqa: E731


def run_job(aid):
    job = db.one("select id from publication_jobs where article_id = %s order by created_at desc limit 1", [aid])
    return publishing.process_job(str(job["id"]))


def make_article(title="Gate test") -> str:
    a = db.one("insert into articles(kind, title, state) values ('article', %s, 'writing') returning id", [title])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description)
               values (%s, 0, 'agent', %s, 'Telo teksta', %s, 'SEO', 'Meta')""", [a["id"], title, "gate-" + str(a["id"])[:8]])
    give_cover(str(a["id"]))
    for s in ("qc_review", "visuals", "awaiting_approval"):
        db.exec("update articles set state = %s where id = %s", [s, a["id"]])
    return str(a["id"])


def give_cover(aid: str) -> None:
    """A real (test) cover photo: since PR 41 no text is approved without one."""
    db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, license, content_hash, is_primary)
               values (%s, 'web_featured', 1600, 900, 'assets/test-cover.jpg', 'image/jpeg', 'template_render', 'Cliché', 'h', true)""",
            [aid])


def test_direct_publication_insert_blocked():
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("""insert into publications(job_id, channel, content_type, content_key, content_hash, mode)
                   values (gen_random_uuid(), 'website', 'article', 'x', 'y', 'live')""")


def test_cannot_jump_to_published():
    a = db.one("insert into articles(kind, title, state) values ('article', 'x', 'writing') returning id")
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update articles set state = 'published' where id = %s", [a["id"]])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update articles set state = 'approved' where id = %s", [a["id"]])


def test_admin_cannot_approve(admin):
    aid = make_article("Admin pokušaj")
    with pytest.raises(psycopg.errors.RaiseException):
        publishing.approve_article(aid, admin)


def test_new_version_invalidates_approval_and_job(owner):
    aid = make_article("Verzija")
    publishing.approve_article(aid, owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=2))
    job = db.one("select * from publication_jobs where article_id = %s", [aid])
    assert job["state"] == "pending"
    publishing.edit_article(aid, owner, {"headline": "Verzija izmenjena"})
    assert db.one("select state from publication_jobs where id = %s", [job["id"]])["state"] == "cancelled"
    assert db.val("select count(*) from approvals where article_id = %s and valid", [aid]) == 0
    assert db.one("select state::text s from articles where id = %s", [aid])["s"] in ("awaiting_approval", "needs_human_decision")


def test_gate_refuses_changed_content(owner):
    aid = make_article("Hash")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    job = db.one("select * from publication_jobs where article_id = %s", [aid])
    # sneak a new image in via SQL: trigger invalidates the approval and cancels the pending job
    db.exec("""insert into visual_assets(article_id, format, storage_path, origin, content_hash)
               values (%s, 'web_featured', 'x.png', 'owner_upload', 'abc')""", [aid])
    r = db.one("select claim_publication_job(%s) r", [job["id"]])["r"]
    assert not r["ok"]


def test_cannot_claim_without_gate(owner):
    aid = make_article("Claim")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    job = db.one("select * from publication_jobs where article_id = %s", [aid])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update publication_jobs set state = 'claimed' where id = %s", [job["id"]])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update publication_jobs set state = 'succeeded' where id = %s", [job["id"]])


def test_live_mode_requires_authorisation(owner):
    aid = make_article("Live")
    publishing.approve_article(aid, owner)
    ap = db.one("select * from approvals where article_id = %s and valid", [aid])
    a = db.one("select * from articles where id = %s", [aid])
    j = db.one("""insert into publication_jobs(channel, content_type, article_id, article_version_id, approval_id, content_key,
                  idempotency_key, mode, scheduled_for) values ('website','article',%s,%s,%s,%s,%s,'live',now()) returning id""",
               [aid, a["current_version_id"], ap["id"], aid, "live-" + aid])
    r = db.one("select claim_publication_job(%s) r", [j["id"]])["r"]
    assert r == {"ok": False, "reason": "live_mode_not_authorized"}


def test_no_duplicate_publication(owner):
    aid = make_article("Duplikat")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    assert run_job(aid)["ok"]
    ap = db.one("select * from approvals where article_id = %s order by created_at desc limit 1", [aid])
    a = db.one("select * from articles where id = %s", [aid])
    j = db.one("""insert into publication_jobs(channel, content_type, article_id, article_version_id, approval_id, content_key,
                  idempotency_key, mode, scheduled_for) values ('website','article',%s,%s,%s,%s,%s,'simulated',now()) returning id""",
               [aid, a["current_version_id"], ap["id"], aid, "dup-" + aid])
    r = db.one("select claim_publication_job(%s) r", [j["id"]])["r"]
    assert not r["ok"] and r["reason"] in ("already_published", "version_mismatch", "no_valid_approval")


def test_unknown_outcome_is_never_retried_blindly(owner, monkeypatch):
    aid = make_article("Timeout")
    publishing.approve_article(aid, owner, scheduled_for=PAST())

    def boom(job, payload):
        raise UnknownOutcome("timeout posle slanja")
    monkeypatch.setattr(wordpress, "publish", boom)
    r = run_job(aid)
    assert r["reason"] == "unknown_outcome"
    job = db.one("select * from publication_jobs where article_id = %s", [aid])
    assert job["state"] == "unknown"
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("select retry_publication_job(%s)", [job["id"]])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update publication_jobs set state = 'pending' where id = %s", [job["id"]])
    # a second job for the same article cannot be opened while the first is unresolved
    ap = db.one("select * from approvals where article_id = %s and valid", [aid])
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.exec("""insert into publication_jobs(channel, content_type, article_id, article_version_id, approval_id, content_key,
                   idempotency_key, mode) values ('website','article',%s,%s,%s,%s,'x2','simulated')""",
                [aid, job["article_version_id"], ap["id"], aid])
    # reconcile: channel says it exists -> recorded as published exactly once
    monkeypatch.setattr(wordpress, "reconcile", lambda j: wordpress.PublishResult("123", "https://cliche.rs/x", {}))
    assert publishing.reconcile_job(str(job["id"]), owner)["found"]
    assert db.val("select count(*) from publications where content_key = %s", [aid]) == 1


def test_definite_failure_can_retry(owner, monkeypatch):
    aid = make_article("Retry")
    publishing.approve_article(aid, owner, scheduled_for=PAST())

    def bad(job, payload):
        raise DefiniteFailure("400 bad request")
    monkeypatch.setattr(wordpress, "publish", bad)
    run_job(aid)
    job = db.one("select * from publication_jobs where article_id = %s", [aid])
    assert job["state"] == "failed"
    monkeypatch.undo()
    publishing.retry_job(str(job["id"]), owner)
    assert run_job(aid)["ok"]


def test_social_edit_invalidates(owner):
    aid = make_article("Social")
    sp = db.one("insert into social_posts(article_id, channel, caption, state) values (%s,'facebook','Tekst','awaiting_approval') returning id", [aid])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=1))
    publishing.edit_social(str(sp["id"]), owner, "Drugi tekst", None)
    s = db.one("select * from social_posts where id = %s", [sp["id"]])
    assert s["state"] == "awaiting_approval" and s["version_no"] == 2
    assert db.val("select count(*) from approvals where social_post_id = %s and valid", [sp["id"]]) == 0
    assert db.one("select state from publication_jobs where social_post_id = %s", [sp["id"]])["state"] == "cancelled"


def test_audit_log_append_only():
    db.audit("system", None, "test")
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("delete from audit_logs")


def test_budget_blocks_over_limit():
    cfg = db.setting("budget")
    db.set_setting("budget", {**cfg, "monthly_limit_eur": 8})  # fixed costs alone are 7.5
    agent = db.one("select * from agents where key = 'content_writer'")
    with pytest.raises(budget.BudgetBlocked):
        budget.reserve(agent, 1.0, "article", 3, None)
    rid = budget.reserve(agent, 0.2, "article", 3, None)
    assert rid
    budget.release(rid)
    db.set_setting("budget", cfg)


def test_agent_versions_immutable():
    v = db.one("select id from agent_versions limit 1")
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update agent_versions set instructions = 'x' where id = %s", [v["id"]])


def test_canva_only_for_designer_agent():
    """Owner's rule: Canva is wired to the Art Director & Designer agent only."""
    import pytest as _pt
    from app.adapters import canva
    assert canva.ALLOWED_AGENTS == {"designer"}
    for agent in ("content_writer", "social_media", "editor_in_chief", "horoscope", "commercial", ""):
        with _pt.raises(canva.CanvaNotAllowed):
            canva.fill_master("DAHerL2_MB0", {"TITLE": "x"}, {}, "x", agent=agent)
        with _pt.raises(canva.CanvaNotAllowed):
            canva.export_design("DAHerL2_MB0", agent=agent)
        with _pt.raises(canva.CanvaNotAllowed):
            canva.upload_asset("x.png", b"x", agent=agent)


def test_canva_master_copy_sends_only_master_fields(monkeypatch):
    """Owner 2026-12-24: a NEW design from the master (create_from_design); Canva rejects unknown data fields, so only
    the master's own fields are sent, and a missing photo/video field is an error (never silently dropped)."""
    import pytest as _pt
    from app.adapters import canva
    calls = []

    def fake_req(method, path, **kw):
        calls.append((method, path, kw))
        if path.endswith("/dataset"):
            return {"dataset": {"TITLE": {"type": "text"}, "KICKER": {"type": "text"}, "IMAGE": {"type": "image"}}}
        if path == "/autofills":
            return {"job": {"id": "a1"}}
        if path == "/exports":
            return {"job": {"id": "e1"}}
        if path == "/asset-uploads":
            return {"job": {"id": "u1"}}
        return {}

    def fake_poll(path, key="job", tries=30):
        if "autofills" in path:
            return {"result": {"design": {"id": "DNEWCOPY001"}}}
        if "asset-uploads" in path:
            return {"asset": {"id": "MVIDEO1"}}
        return {"urls": ["https://x/1.mp4"]}

    class R:
        content = b"mp4"
        def raise_for_status(self):
            pass

    monkeypatch.setattr(canva, "_req", fake_req)
    monkeypatch.setattr(canva, "_poll", fake_poll)
    monkeypatch.setattr(canva.httpx, "get", lambda *a, **k: R())
    files, new_id = canva.fill_master("DAHerYVsXJs", {"TITLE": "Naslov", "KICKER": "MODA", "BODY": "tekst"},
                                      {"IMAGE": (b"clip", "video", "reel.mp4")}, "t", export="mp4", width=1080, height=1920,
                                      agent="designer")
    assert files == [b"mp4"] and new_id == "DNEWCOPY001"
    body = next(kw["json"] for m, p, kw in calls if p == "/autofills")
    assert body["type"] == "create_from_design" and body["design_id"] == "DAHerYVsXJs"   # the master itself is never edited
    assert set(body["data"]) == {"TITLE", "KICKER", "IMAGE"}          # no BODY: the master has none
    assert body["data"]["IMAGE"] == {"type": "video", "asset_id": "MVIDEO1"}
    ex = next(kw["json"] for m, p, kw in calls if p == "/exports")
    assert ex["design_id"] == "DNEWCOPY001" and ex["format"] == {"type": "mp4", "quality": "vertical_1080p"}
    assert all(m == "GET" for m, p, _ in calls if p.startswith("/designs/"))
    with _pt.raises(DefiniteFailure):
        canva.fill_master("DAHerYVsXJs", {}, {"IMAGE2": (b"x", "image", "x.jpg")}, "t", agent="designer")


def test_old_brand_templates_are_no_longer_used():
    from app import seed
    from app.services import canva_masters
    assert seed.CANVA_BRAND_TEMPLATES == {} and not any(seed.IG_TEMPLATE_UPGRADES.values())
    assert db.val("select count(*) from design_templates where canva_brand_template_id is not null or engine = 'canva'") == 0
    keys = {key for key, *_ in seed.TEMPLATES}
    assert set(canva_masters.MASTERS) <= keys   # every social photo format has a CLICHÉ master, from one place only
    assert {m["design_id"] for m in canva_masters.MASTERS.values()} == {"DAHerL2_MB0", "DAHerPmFms8", "DAHerYVsXJs", "DAHerL0t0N0"}


def test_passed_checks_do_not_carry_failure_text():
    from app.services import checks
    v = {"headline": "Naslov", "body_md": "Uvod.\n\n## Podnaslov\n\n" + "reč " * 600, "seo_title": "SEO", "slug": "naslov",
         "meta_description": "x" * 140, "sources": [{"url": "https://a.rs"}]}
    by = {c["check"]: c for c in checks.run(v)}
    for k in ("latin_script", "structure_h2", "quotes_need_sources", "has_sources"):
        assert by[k]["ok"] and by[k]["message"] == "OK"
    assert "reči" in by["length"]["message"]
