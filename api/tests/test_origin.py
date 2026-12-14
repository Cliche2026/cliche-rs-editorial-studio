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
