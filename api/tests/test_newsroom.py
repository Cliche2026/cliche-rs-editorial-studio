"""Redakcija: meeting reports from real records (no AI calls), owner tasks at the table, directives into the plan."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.services import newsroom

c = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _keep_daily_limits():
    """Agent runs made here must not use up today's limits of the tests that follow."""
    start = db.val("select now()")
    yield
    db.exec("update agent_runs set created_at = created_at - interval '1 day' where created_at >= %s", [start])


def login(email):
    if email == "owner@test.rs":      # other test modules turn 2FA on for the seeded owner; use a second owner here
        email = "owner.newsroom@test.rs"
        if not db.one("select 1 from app_users where email = %s", [email]):
            from app.security import hash_password
            db.exec("insert into app_users(email, name, password_hash, role) values (%s, 'Vlasnik 2', %s, 'owner')",
                    [email, hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": email, "password": "Lozinka-123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_plural_forms():
    assert newsroom._n(1, "tekst", "teksta", "tekstova") == "1 tekst"
    assert newsroom._n(3, "tekst", "teksta", "tekstova") == "3 teksta"
    assert newsroom._n(5, "tekst", "teksta", "tekstova") == "5 tekstova"
    assert newsroom._n(12, "tekst", "teksta", "tekstova") == "12 tekstova"
    assert newsroom._n(21, "tekst", "teksta", "tekstova") == "21 tekst"


def test_meeting_has_nine_people_and_costs_nothing():
    h = login("owner@test.rs")
    runs_before = db.val("select count(*) from agent_runs")
    r = c.get("/api/newsroom/meeting?hours=48", headers=h)
    assert r.status_code == 200, r.text
    m = r.json()
    assert [p["key"] for p in m["people"]] == [p["key"] for p in newsroom.PERSONAS]
    assert all(p["lines"] for p in m["people"])
    assert all(p["status"] in ("ok", "working", "waiting", "away") for p in m["people"])
    assert db.val("select count(*) from agent_runs") == runs_before      # a meeting never calls an agent


def test_writer_task_from_table_goes_to_queue_not_published():
    h = login("owner@test.rs")
    r = c.post("/api/newsroom/assign", headers=h, json={"agent_key": "content_writer",
                                                          "text": "Tekst o zimskim maskama za suvu kožu", "target_words": 900})
    assert r.status_code == 200, r.text
    t = db.one("select * from tasks where id = %s", [r.json()["task_id"]])
    assert t["agent_key"] == "content_writer" and t["assigned_by"] == "owner" and t["status"] == "pending"
    assert "zimskim maskama" in t["brief"]["brief"] and t["brief"]["target_words"] == 900
    reqs = c.get("/api/newsroom/meeting", headers=h).json()["requests"]
    assert reqs[0]["text"].startswith("Tekst o zimskim") and reqs[0]["status"] == "open"
    # cancel while still waiting
    assert c.post(f"/api/newsroom/requests/{r.json()['request_id']}/cancel", headers=h).status_code == 200
    assert db.val("select status from tasks where id = %s", [t["id"]]) == "cancelled"


def test_directive_reaches_next_plan_and_closes():
    h = login("owner@test.rs")
    r = c.post("/api/newsroom/assign", headers=h, json={"agent_key": "editor_in_chief", "text": "Ove nedelje više lepote i nege kože."})
    assert r.status_code == 200, r.text
    rid = r.json()["request_id"]
    assert db.val("select status from owner_requests where id = %s", [rid]) == "open"
    from app.agents import handlers as hd
    out = hd.daily_plan(trigger="manual")
    run = db.one("select input from agent_runs where id = %s", [out["run_id"]])
    assert "Ove nedelje više lepote" in str(run["input"])
    assert db.val("select status from owner_requests where id = %s", [rid]) == "done"


def test_action_runs_agent_and_is_recorded():
    h = login("owner@test.rs")
    r = c.post("/api/newsroom/assign", headers=h, json={"agent_key": "growth_analytics", "text": ""})
    assert r.status_code == 200, r.text
    assert db.val("select status from owner_requests where id = %s", [r.json()["request_id"]]) == "done"


def test_viewer_and_admin_limits():
    adm = login("admin@test.rs")      # technical admin can run agents but not write editorial tasks
    r = c.post("/api/newsroom/assign", headers=adm, json={"agent_key": "content_writer", "text": "Neki tekst o modi"})
    assert r.status_code == 403
    assert c.post("/api/newsroom/assign", headers=adm, json={"agent_key": "nepostoji", "text": "x"}).status_code == 404


def test_only_designer_persona_is_canva_capable():
    from app.adapters import canva
    assert set(canva.ALLOWED_AGENTS) == {"designer"}
    assert newsroom.BY_KEY["designer"]["name"] == "Nina"
