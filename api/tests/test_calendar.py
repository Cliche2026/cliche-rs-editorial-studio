"""Owner 2026-12-12: the calendar shows only approved texts and posts (scheduled / published), never topics,
work in progress or packages awaiting his decision."""
from datetime import date, datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app import db
from app.main import app
from app.security import hash_password
from app.services import publishing
from test_gate import make_article

c = TestClient(app)


def test_calendar_shows_only_approved_items(owner):
    waiting = make_article("Čeka odluku")                  # awaiting_approval
    approved = make_article("Odobren i zakazan")
    when = datetime.now(timezone.utc) + timedelta(hours=3)
    publishing.approve_article(approved, owner, "OK", when)
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-cal@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    tok = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"}).json()["token"]
    items = c.get(f"/api/calendar?start={date.today() - timedelta(days=1)}&end={date.today() + timedelta(days=2)}",
                  headers={"Authorization": f"Bearer {tok}"}).json()
    ids = {i["id"] for i in items}
    assert approved in ids and waiting not in ids
    assert all(i["status"] in ("approved", "scheduled", "publishing", "published") for i in items)
    assert all(i["type"] in ("article", "social") for i in items)
