"""Owner 2026-12-15: the daily horoscope is switched off; weekly (humorous) and monthly stay."""
from datetime import date

from app import db
from app.agents import handlers as h
from app.services import actions, newsroom, pipeline


def test_daily_horoscope_is_off_by_default():
    assert db.setting("production")["horoscope_daily"] is False
    assert h.ensure_horoscope_task(date(2031, 1, 7), "daily") is None
    sched = db.val("""select v.schedule from agents a join agent_versions v on v.id = a.active_version_id
                      where a.key = 'horoscope'""")
    assert "horoscope_daily" not in {e["task"] for e in sched}
    assert {"horoscope_weekly", "horoscope_monthly"} <= {e["task"] for e in sched}


def test_scheduled_run_makes_no_daily_but_keeps_weekly():
    made = pipeline.scheduled_horoscopes(date(2031, 1, 9))   # a Thursday
    kinds = {db.val("select kind from tasks where id = %s", [t]) for t in made}
    assert kinds == {"horoscope_weekly"}


def test_run_now_makes_the_humorous_weekly():
    assert actions.RUN_NOW["horoscope"] == "horoscope_weekly"
    assert newsroom.ASSIGN["horoscope"]["action"] == "horoscope_weekly"


def test_migration_queues_one_weekly_and_cancels_pending_daily():
    from pathlib import Path
    text = (Path(__file__).resolve().parents[2] / "db" / "migrations" / "025_daily_horoscope_off.sql").read_text()
    assert "horoscope_daily" in text and "'cancelled'" in text and "'horoscope_weekly'" in text
