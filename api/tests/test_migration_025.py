"""v2026.12.16-3 did not start (502): migration 025 UPDATEd the immutable agent_versions. On a seeded database (as on the
server) it must now run, add a version without the daily schedule and make it active."""
import psycopg
from psycopg.types.json import Jsonb

from app import db
from app.migrate import MIG_DIR


def test_025_runs_on_a_live_database():
    a = db.one("select id, active_version_id from agents where key = 'horoscope'")
    cur = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
    sched = [{"cron": "0 14 * * *", "task": "horoscope_daily", "label": "Dnevni"},
             {"cron": "0 14 * * 4", "task": "horoscope_weekly", "label": "Nedeljni"}]
    with db.tx() as c:
        v = c.execute("""insert into agent_versions(agent_id, version_no, instructions, provider, model, output_schema, schedule)
                         values (%s, (select max(version_no) + 1 from agent_versions where agent_id = %s), %s, %s, %s, %s, %s)
                         returning id""", [a["id"], a["id"], cur["instructions"], cur["provider"], cur["model"],
                                           Jsonb(cur["output_schema"]), Jsonb(sched)]).fetchone()
        c.execute("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    sql = (MIG_DIR / "025_daily_horoscope_off.sql").read_text()
    with db.tx() as c:
        c.execute(sql)
    new = db.one("""select v.schedule, v.change_note from agents a join agent_versions v on v.id = a.active_version_id
                    where a.key = 'horoscope'""")
    assert [e["task"] for e in new["schedule"]] == ["horoscope_weekly"]
    assert db.setting("production", {}).get("horoscope_daily") is False
