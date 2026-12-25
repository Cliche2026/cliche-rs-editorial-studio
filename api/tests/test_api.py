"""HTTP API tests: auth, roles, agent management, approvals over HTTP, integrations, n8n signing."""
import json

import pyotp
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.security import sign_service

c = TestClient(app)


def login(email):
    r = c.post("/api/auth/login", json={"email": email, "password": "Lozinka-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="module")
def own():
    return login("owner@test.rs")


@pytest.fixture(scope="module")
def adm():
    return login("admin@test.rs")


def test_login_rejects_bad_password():
    assert c.post("/api/auth/login", json={"email": "owner@test.rs", "password": "x"}).status_code == 401


def test_overview_and_agents(own):
    assert c.get("/api/overview", headers=own).status_code == 200
    ag = c.get("/api/agents", headers=own).json()
    assert len(ag) == 11
    assert {a["key"] for a in ag if a["status"] == "disabled"} == {"commercial", "affiliate"}
    d = c.get("/api/agents/content_writer", headers=own).json()
    assert d["version"]["version_no"] >= 1


def test_instruction_versioning_and_rollback(adm):
    r = c.post("/api/agents/content_writer/versions", headers=adm,
               json={"instructions": "Nova instrukcija TEST", "change_note": "test izmena"})
    assert r.status_code == 200, r.text
    v2 = r.json()
    d = c.get("/api/agents/content_writer", headers=adm).json()
    assert d["version"]["id"] == v2["id"]
    v1 = [v for v in d["versions"] if v["version_no"] == 1][0]
    r = c.post("/api/agents/content_writer/rollback", headers=adm, json={"version_id": v1["id"]})
    assert r.status_code == 200
    d = c.get("/api/agents/content_writer", headers=adm).json()
    assert d["version"]["restored_from"] == v1["id"] and "TEST" not in d["version"]["instructions"]


def test_unknown_model_price_rejected(adm):
    r = c.post("/api/agents/content_writer/versions", headers=adm, json={"provider": "openai", "model": "gpt-nepostojeci"})
    assert r.status_code == 400


def test_test_and_compare(own):
    r = c.post("/api/agents/content_writer/test", headers=own, json={})
    assert r.status_code == 200, r.text
    assert r.json()["simulated"] and r.json()["preview"]["headline"]
    r = c.post("/api/agents/social_media/compare", headers=own,
               json={"candidates": [{"provider": "openai", "model": "gpt-6.1-terra"}, {"provider": "openai", "model": "gpt-6-luna"}]})
    assert r.status_code == 200 and len(r.json()["results"]) == 2
    r = c.post("/api/agents/horoscope/test", headers=own, json={})
    assert r.status_code == 200 and "signs" in r.json()["preview"]


def test_commercial_agent_locked(own):
    assert c.patch("/api/agents/commercial", headers=own, json={"status": "enabled"}).status_code == 400


def test_admin_cannot_approve_or_go_live(adm, own):
    a = db.one("insert into articles(kind, title, state) values ('article','HTTP','writing') returning id")
    db.exec("insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug) values (%s,0,'agent','HTTP','x','http')", [a["id"]])
    from tests.test_gate import give_cover
    give_cover(str(a["id"]))   # since PR 41 a text needs a cover photo to be approved
    for s in ("qc_review", "visuals", "awaiting_approval"):
        db.exec("update articles set state = %s where id = %s", [s, a["id"]])
    assert c.post(f"/api/articles/{a['id']}/approve", headers=adm, json={}).status_code == 403
    assert c.put("/api/integrations/wordpress", headers=adm, json={"mode": "live"}).status_code == 403
    # owner without credentials cannot switch live either
    r = c.put("/api/integrations/wordpress", headers=own, json={"mode": "live"})
    assert r.status_code == 400 and "missing_secrets" in r.text
    r = c.post(f"/api/articles/{a['id']}/approve", headers=own, json={"comment": "ok"})
    assert r.status_code == 200, r.text
    # a second approve on an already approved article is refused
    assert c.post(f"/api/articles/{a['id']}/approve", headers=own, json={}).status_code == 409


def test_owner_2fa_flow(own):
    r = c.post("/api/auth/totp/setup", headers=own).json()
    code = pyotp.TOTP(r["secret"]).now()
    assert c.post("/api/auth/totp/enable", headers=own, json={"code": code}).status_code == 200
    assert c.post("/api/auth/login", json={"email": "owner@test.rs", "password": "Lozinka-123"}).json() == {"needs_totp": True}
    r = c.post("/api/auth/login", json={"email": "owner@test.rs", "password": "Lozinka-123", "code": pyotp.TOTP(r["secret"]).now()})
    assert r.status_code == 200


def test_n8n_signature():
    body = json.dumps({"workflow": "WF13", "idempotency_key": "t-1", "payload": {}}).encode()
    assert c.post("/api/n8n/run/budget_check", content=body, headers={"Content-Type": "application/json"}).status_code == 401
    ts, sig = sign_service(body)
    r = c.post("/api/n8n/run/budget_check", content=body,
               headers={"Content-Type": "application/json", "X-Studio-Timestamp": ts, "X-Studio-Signature": sig})
    assert r.status_code == 200, r.text
    ts, sig = sign_service(body)
    r = c.post("/api/n8n/run/budget_check", content=body,
               headers={"Content-Type": "application/json", "X-Studio-Timestamp": ts, "X-Studio-Signature": sig})
    assert r.json().get("duplicate")


def test_dispatch_schedule():
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    from app.services import scheduler
    t = datetime(2026, 12, 11, 6, 0, tzinfo=ZoneInfo("Europe/Belgrade"))
    due = scheduler.due_entries(t - timedelta(minutes=5), t)
    assert {"agent": "trend_intelligence", "task": "scan", "at": t.isoformat()} in due


def test_media_signed(own):
    from app.services import storage
    from app.security import media_url
    storage.save("x/test.png", b"abc")
    assert c.get(media_url("x/test.png")).status_code == 200
    assert c.get("/media/x/test.png?exp=9999999999&sig=bad").status_code == 403


def test_all_read_endpoints(own):
    from datetime import date, timedelta
    art = db.one("select id from articles order by created_at limit 1")
    kbd = c.post("/api/kb", headers=own, json={"title": "Stilski vodič", "body": "Pišemo latinicom.\n\nBez klikbejta.", "kind": "style_guide"}).json()
    assert c.put(f"/api/kb/{kbd['id']}", headers=own, json={"body": "Pišemo latinicom. V2", "change_note": "v2"}).status_code == 200
    urls = ["/api/overview", "/api/topics", "/api/plans", f"/api/calendar?start={date.today()-timedelta(days=7)}&end={date.today()+timedelta(days=7)}",
            "/api/articles", f"/api/articles/{art['id']}", "/api/social", "/api/publishing/jobs", "/api/visuals", "/api/templates",
            "/api/notifications", "/api/kb", f"/api/kb/{kbd['id']}", "/api/kb-search?q=latinica", "/api/sources", "/api/budget",
            "/api/analytics", "/api/settings", "/api/categories", "/api/integrations", "/api/audit", "/api/users",
            "/api/agents/trend_intelligence", "/api/agents/horoscope/runs", "/api/auth/me"]
    for u in urls:
        r = c.get(u, headers=own)
        assert r.status_code == 200, (u, r.text[:300])
    assert c.post("/api/templates/ig_post/preview", headers=own, json={}).status_code == 200
    for a in ["analytics_collect", "report_daily", "budget_check", "feedback_weekly", "archive_import", "horoscope_weekly"]:
        r = c.post(f"/api/pipeline/{a}", headers=own)
        assert r.status_code == 200, (a, r.text[:300])


def test_activity_endpoint(owner_client=None):
    from app.routers.content import activity
    from app import db
    from app.services import actions
    prod = db.setting("production")   # the plan queues tomorrow's daily horoscope only while it is switched on
    db.set_setting("production", {**prod, "horoscope_daily": True})
    try:
        actions.run("trend_scan"); actions.run("daily_plan")
    finally:
        db.set_setting("production", prod)
    r = activity(user={"permissions": ["read"]})
    assert set(r) == {"running", "queue", "recent"}
    assert any(q["status"] == "pending" for q in r["queue"])
    assert all("about" in x for x in r["recent"])
