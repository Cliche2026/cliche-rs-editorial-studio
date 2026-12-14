"""Owner 14.12.: 'who approves these topics?' Every package shows who started it, a writer never starts a text nobody
picked (whatever calls it), and `studio.sh poreklo` lists the origin of everything in Odobravanje."""
from app import db
from app.agents import handlers as h
from app.origin_report import report
from app.routers.content import article_origin


def test_writer_refuses_a_new_text_nobody_picked_even_when_called_directly():
    t = db.one("insert into topics(headline, status, decided_by_kind) values ('Tema koju niko nije izabrao', 'selected', 'agent') returning id")
    tk = db.one("""insert into tasks(topic_id, agent_key, kind, brief, priority, due_at)
                   values (%s, 'content_writer', 'article', '{}', 1, now()) returning id""", [t["id"]])
    r = h.write_article(str(tk["id"]))
    assert r.get("skipped")
    task = db.one("select status, article_id from tasks where id = %s", [tk["id"]])
    assert task["status"] == "cancelled" and task["article_id"] is None
    assert not db.val("select exists(select 1 from articles where task_id = %s)", [tk["id"]])


def test_origin_names_the_person_who_picked_the_topic(owner):
    from tests.test_pipeline import owner_picks
    t = db.one("insert into topics(headline, angle) values ('Patike godine', 'ugao') returning id")
    task_id = owner_picks([str(t["id"])])[0]
    a = db.one("""insert into articles(kind, title, topic_id, task_id, state) values ('article', 'Patike', %s, %s, 'awaiting_approval')
                  returning *""", [t["id"], task_id])
    o = article_origin(a)
    assert o["by"] == "user" and owner["name"] in o["label"]
    assert "Patike" in report()
    db.exec("delete from articles where id = %s", [a["id"]])   # other tests look at the approval queue


def test_origin_flags_agent_pick_and_horoscope_schedule():
    t = db.one("insert into topics(headline, status, decided_by_kind) values ('Agentova tema', 'selected', 'agent') returning id")
    k = db.one("insert into tasks(topic_id, agent_key, kind, brief, assigned_by) values (%s, 'content_writer', 'article', '{}', 'agent') returning id", [t["id"]])
    a = db.one("insert into articles(kind, title, topic_id, task_id, state) values ('article', 'X', %s, %s, 'awaiting_approval') returning *", [t["id"], k["id"]])
    assert article_origin(a)["by"] == "agent"
    hz = db.one("insert into articles(kind, title, state) values ('horoscope', 'Horoskop', 'awaiting_approval') returning *")
    assert article_origin(hz)["by"] == "schedule"
    db.exec("delete from articles where id = any(%s)", [[a["id"], hz["id"]]])


def test_only_the_owner_picks_topics_and_holds_the_meeting():
    from fastapi.testclient import TestClient
    from app.main import app
    from tests.test_review2 import _login, _user
    c = TestClient(app)
    ed = _login(_user("editor"))
    t = db.one("insert into topics(headline) values ('Tema za vlasnika') returning id")
    assert c.post(f"/api/topics/{t['id']}/decision", headers=ed, json={"status": "selected"}).status_code == 403
    assert c.post("/api/newsroom/meetings", headers=ed).status_code == 403
    r = c.post("/api/newsroom/assign", headers=ed, json={"agent_key": "content_writer", "text": "Napiši tekst o patikama"})
    assert r.status_code == 403
    assert db.val("select status from topics where id = %s", [t["id"]]) == "nominated"


def test_writer_refuses_a_topic_picked_by_an_editor():
    ed = db.one("select id from app_users where role = 'editor' limit 1")
    t = db.one("""insert into topics(headline, status, decided_by_kind, decided_by) values ('Urednikova tema', 'selected', 'user', %s)
                  returning id""", [ed["id"]])
    tk = db.one("""insert into tasks(topic_id, agent_key, kind, brief, priority, assigned_by, due_at)
                   values (%s, 'content_writer', 'article', '{}', 1, 'owner', now()) returning id""", [t["id"]])
    assert h.write_article(str(tk["id"])).get("skipped")
    assert db.val("select status from tasks where id = %s", [tk["id"]]) == "cancelled"


def test_migration_017_switches_off_the_editor_in_chief_and_old_settings():
    from pathlib import Path
    db.exec("update settings set value = value || '{\"auto_select_topics\": true, \"ai_images_per_day\": 2}'::jsonb where key = 'production'")
    db.set_setting("editors_can_approve", True)
    sql = (Path(__file__).resolve().parents[2] / "db/migrations/017_owner_only_topics.sql").read_text()
    try:
        with db.tx() as c:
            c.execute(sql)
        assert db.val("select status::text from agents where key = 'editor_in_chief'") == "disabled"
        assert db.setting("editors_can_approve") is None
        p = db.setting("production", {})
        assert "auto_select_topics" not in p and "ai_images_per_day" not in p
    finally:
        db.exec("update agents set status = 'enabled' where key = 'editor_in_chief'")  # other tests run her plan code
    from app.seed import AGENTS
    assert next(a for a in AGENTS if a[0] == "editor_in_chief")[11] == "disabled"   # fresh installs too


def test_designer_makes_the_photo_when_none_is_found_with_no_daily_cap(monkeypatch):
    for _ in range(5):   # well past the old cap of 2 AI images a day
        db.exec("insert into visual_assets(format, width, height, storage_path, origin, license, credit, content_hash) "
                "values ('web_inline', 1, 1, 'x', 'ai_generated', 'x', 'x', md5(random()::text))")
    assert h._ai_ok("normal") and h._ai_ok("economy") and h._ai_ok("critical")
    assert not h._ai_ok("blocked")       # only an exhausted monthly budget stops it
