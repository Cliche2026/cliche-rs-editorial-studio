"""Meeting flow: start -> topics with scores -> owner picks -> team works -> presentation (awaiting approval)."""
import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

c = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _keep_daily_limits():
    """Agent runs made here must not use up today's limits of the tests that follow."""
    start = db.val("select now()")
    old = db.val("select daily_task_limit from agents where key = 'content_writer'")
    db.exec("update agents set daily_task_limit = 100 where key = 'content_writer'")   # earlier modules may have used today's
    yield
    db.exec("update agents set daily_task_limit = %s where key = 'content_writer'", [old])
    db.exec("update agent_runs set created_at = created_at - interval '1 day' where created_at >= %s", [start])


def login(email):
    if email == "owner@test.rs":      # other test modules turn 2FA on for the seeded owner; use a second owner here
        email = "owner.newsroom@test.rs"
        if not db.one("select 1 from app_users where email = %s", [email]):
            from app.security import hash_password
            db.exec("insert into app_users(email, name, password_hash, role) values (%s, 'Vlasnik 2', %s, 'owner')",
                    [email, hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": email, "password": "Lozinka-123"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_meeting_flow_to_presentation():
    hd = login("owner@test.rs")
    db.exec("update meetings set status = 'cancelled' where status in ('topics','working','presentation')")
    # a nominated topic with scores, as Luka leaves them (made directly, so later tests' trend scans see no duplicates)
    db.exec("""insert into topics(headline, angle, relevance_score, trend_score, seo_score, social_score, local_score, status)
               values ('Novogodišnji stajling za kancelarijsku zabavu', 'Pet kombinacija iz domaćih radnji', 99, 99, 70, 80, 90, 'nominated')""")
    m = c.post("/api/newsroom/meetings", headers=hd).json()
    assert m["status"] == "topics" and m["topics"], m
    t0 = m["topics"][0]
    assert "relevance_score" in t0 and "seo_score" in t0
    # starting again returns the same open meeting
    assert c.post("/api/newsroom/meetings", headers=hd).json()["id"] == m["id"]
    r = c.post(f"/api/newsroom/meetings/{m['id']}/assign", headers=hd,
               json={"topic_ids": [t0["id"]], "own": [{"headline": "Zimske maske za suvu kožu", "note": "akcenat na domaće brendove"}]})
    assert r.status_code == 200, r.text
    assert len(r.json()["tasks"]) == 2
    assert db.val("select status from topics where id = %s", [t0["id"]]) in ("selected", "used")
    cur = c.get("/api/newsroom/meetings/current", headers=hd).json()
    # the background production ran in the test client: both articles reached the owner, nothing was published
    assert cur["status"] == "presentation", cur
    assert all(i["ready"] for i in cur["items"])
    states = {i["state"] for i in cur["items"]}
    assert states <= {"awaiting_approval", "needs_human_decision", "failed"}, states
    for i in cur["items"]:
        assert db.val("select count(*) from approvals where article_id = %s and decision = 'approved'", [i["article_id"]]) == 0
    # the presentation: topics, visuals, site, social, plan, sponsoring proposal (no AI call, nothing paid)
    runs = db.val("select count(*) from agent_runs")
    db.exec("""update articles set meta = meta || '{"qc_note": "Naslov je i dalje dug."}' where id = %s""", [cur["items"][0]["article_id"]])
    p = c.get(f"/api/newsroom/meetings/{m['id']}/presentation", headers=hd)
    assert p.status_code == 200, p.text
    p = p.json()
    assert len(p["articles"]) == 2 and p["plan"]
    assert {"kind": "qc_note", "text": "Naslov je i dalje dug."} in p["articles"][0]["warnings"] and "samo predlog" in p["sponsoring_note"]
    assert db.val("select count(*) from agent_runs") == runs
    whens = [x["when"] for x in p["plan"] if x["kind"] == "article"]
    assert len(set(whens)) == len(whens)              # one article per slot
    ed = login("editor@test.rs")
    assert c.post(f"/api/newsroom/meetings/{m['id']}/approve-all", headers=ed, json={"plan": []}).status_code == 403
    r = c.post(f"/api/newsroom/meetings/{m['id']}/approve-all", headers=hd,
               json={"plan": [{"kind": x["kind"], "id": x["id"], "when": x["when"]} for x in p["plan"]]})
    assert r.status_code == 200 and not r.json()["errors"], r.text
    for a in p["articles"]:
        st = db.val("select state::text from articles where id = %s", [a["id"]])
        assert st in ("scheduled", "needs_human_decision", "failed"), st     # only what awaited approval is scheduled
    ids = [a["id"] for a in p["articles"]]
    assert db.val("""select count(*) from publications where content_key = any(%s)
                     or content_key in (select id::text from social_posts where article_id::text = any(%s))""", [ids, ids]) == 0
    assert c.post(f"/api/newsroom/meetings/{m['id']}/finish", headers=hd).status_code == 200
    assert c.get("/api/newsroom/meetings/current", headers=hd).json() is None


def test_assign_requires_a_topic():
    hd = login("owner@test.rs")
    db.exec("update meetings set status = 'cancelled' where status in ('topics','working','presentation')")
    m = c.post("/api/newsroom/meetings", headers=hd).json()
    assert c.post(f"/api/newsroom/meetings/{m['id']}/assign", headers=hd, json={"topic_ids": []}).status_code == 400
    assert c.post(f"/api/newsroom/meetings/{m['id']}/finish?cancel=true", headers=hd).status_code == 200


def test_admin_cannot_pick_topics():
    adm = login("admin@test.rs")
    assert c.post("/api/newsroom/meetings", headers=adm).status_code == 403
