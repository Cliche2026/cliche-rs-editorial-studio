"""Named actions: one entry point for the dashboard ("Run agent now"), n8n workflows and the schedule dispatcher."""
from datetime import date, datetime, timedelta, timezone

from .. import db
from ..adapters import analytics as analytics_ad
from ..adapters import notify
from ..adapters import wordpress as wp_ad
from ..agents import handlers as h
from . import budget, pipeline, publishing, scheduler


def _horoscope(period: str) -> dict:
    today = h.today_local()
    if period == "daily":
        day = today + timedelta(days=1)
    elif period == "weekly":
        day = today + timedelta(days=(7 - today.weekday()))
    else:
        day = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    tid = h.ensure_horoscope_task(day, period)
    return {"task": tid, "run": pipeline.run_tasks(limit=3, kinds=(f"horoscope_{period}",))}


def keep_connections_alive() -> dict:
    """Hourly: renew Canva and Google sign-ins, check the WordPress login. A broken one is reported to the owner at once (not mid-design);
    a network hiccup changes nothing."""
    from ..adapters import canva, google_oauth, wordpress
    out = {}
    for name, fn in (("canva", canva.keep_alive), ("google", google_oauth.keep_alive), ("wordpress", wordpress.keep_alive)):
        try:
            out[name] = fn()
        except Exception as e:  # noqa: BLE001 - recorded, never breaks the budget check
            out[name] = f"greška: {str(e)[:120]}"
    return out


def budget_check(**_) -> dict:
    st = budget.status()
    last = db.setting("budget_last_level", "normal")
    if st["level"] != last:
        lvl = {"normal": "info", "economy": "warning", "critical": "warning", "blocked": "error"}[st["level"]]
        notify.send("Promena nivoa budžeta", f"Nivo: {st['level']} — potrošeno/rezervisano {st['committed_eur']:.2f} od {st['limit_eur']:.0f} EUR",
                    lvl, "/budget")
        db.set_setting("budget_last_level", st["level"])
    db.exec("update budget_reservations set status = 'released', settled_at = now() where status = 'held' and created_at < now() - interval '2 hours'")
    keep_connections_alive()
    # old login counters (every failed login from any address leaves a row) are removed once they can no longer matter
    db.exec("""delete from login_attempts where window_start < now() - interval '1 day'
               and (locked_until is null or locked_until < now())""")
    return st


def feedback_weekly(**_) -> dict:
    """WF15: open owner feedback per agent becomes an instruction-improvement proposal for the owner to accept."""
    rows = db.all("""select a.id, a.key, a.name_sr, a.active_version_id, array_agg(f.comment order by f.created_at) comments,
                            avg(f.rating) rating, array_agg(f.id) ids
                       from agent_feedback f join agents a on a.id = f.agent_id
                      where f.status = 'open' and f.comment <> '' group by a.id""")
    made = 0
    for r in rows:
        base = db.one("select instructions from agent_versions where id = %s", [r["active_version_id"]])
        notes = "\n".join(f"- {c}" for c in r["comments"][-10:])
        db.exec("""insert into instruction_proposals(agent_id, base_version_id, proposed_instructions, rationale)
                   values (%s,%s,%s,%s)""",
                [r["id"], r["active_version_id"], base["instructions"] + "\n\n# Dopune na osnovu povratnih informacija vlasnika\n" + notes,
                 f"Sedmični pregled: {len(r['comments'])} komentara, prosečna ocena {float(r['rating'] or 0):.1f}"])
        db.exec("update agent_feedback set status = 'used' where id = any(%s)", [r["ids"]])
        made += 1
    if made:
        notify.send("Predlozi poboljšanja agenata", f"{made} predlog(a) čeka tvoj pregled.", "info", "/agents")
    return {"proposals": made}


ACTIONS = {
    "trend_scan": lambda **kw: h.trend_scan(**kw),
    "trend_quick": lambda **kw: h.trend_scan(quick=True, **kw),
    "daily_plan": lambda **kw: h.daily_plan(**kw),
    "daily_review": lambda **kw: h.daily_review(**kw),
    "tasks": lambda **kw: pipeline.run_tasks(),
    "advance": lambda **kw: pipeline.advance_articles(),
    "tick": lambda **kw: pipeline.tick(),
    "horoscope_daily": lambda **kw: _horoscope("daily"),
    "horoscope_weekly": lambda **kw: _horoscope("weekly"),
    "horoscope_monthly": lambda **kw: _horoscope("monthly"),
    "publish_due": lambda **kw: publishing.process_due(),
    "analytics_collect": lambda **kw: analytics_ad.collect_all(),
    "report_daily": lambda **kw: h.growth_report("daily", **kw),
    "report_weekly": lambda **kw: h.growth_report("weekly", **kw),
    "report_monthly": lambda **kw: h.growth_report("monthly", **kw),
    "budget_check": budget_check,
    "feedback_weekly": feedback_weekly,
    "archive_import": lambda **kw: wp_ad.import_archive(),
}

# schedule entries name a task; map it to an action
SCHEDULE_TASKS = {
    ("editor_in_chief", "daily_plan"): "daily_plan", ("editor_in_chief", "daily_review"): "daily_review",
    ("trend_intelligence", "scan"): "trend_scan", ("trend_intelligence", "scan_quick"): "trend_quick",
    ("horoscope", "horoscope_daily"): "horoscope_daily", ("horoscope", "horoscope_weekly"): "horoscope_weekly",
    ("horoscope", "horoscope_monthly"): "horoscope_monthly", ("web_publisher", "publish_due"): "publish_due",
    ("growth_analytics", "collect"): "analytics_collect", ("growth_analytics", "report_daily"): "report_daily",
    ("growth_analytics", "report_weekly"): "report_weekly", ("growth_analytics", "report_monthly"): "report_monthly",
}

# "Run agent now" from the dashboard
RUN_NOW = {
    "trend_intelligence": "trend_scan", "editor_in_chief": "daily_plan", "content_writer": "tasks",
    "horoscope": "horoscope_weekly", "quality_control": "advance", "designer": "advance", "social_media": "advance",
    "web_publisher": "publish_due", "growth_analytics": "report_daily",
}


def run(action: str, **kw) -> dict:
    fn = ACTIONS[action]
    if action in ("trend_scan", "trend_quick", "daily_plan", "daily_review", "report_daily", "report_weekly", "report_monthly"):
        return {"action": action, "result": fn(**kw)}
    return {"action": action, "result": fn()}


def dispatch(now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    # read and move the window in one locked transaction: two overlapping calls (n8n + internal scheduler, or a
    # retried webhook) can never take the same window and run a paid scan twice (review 2, finding 11)
    with db.tx() as c:
        c.execute("select pg_advisory_xact_lock(777002)")
        last_s = db.setting("scheduler_last", None, c)
        last = datetime.fromisoformat(last_s) if last_s else now - timedelta(minutes=5)
        if now - last > timedelta(hours=2):        # after downtime do not replay a whole day of schedules
            last = now - timedelta(minutes=10)
        if now <= last:
            return {"window": [last.isoformat(), now.isoformat()], "ran": []}
        due = scheduler.due_entries(last, now)
        db.set_setting("scheduler_last", now.isoformat(), conn=c)
    results = []
    for d in due:
        action = SCHEDULE_TASKS.get((d["agent"], d["task"]))
        if not action:
            continue
        try:
            results.append({**d, "ok": True, "result": run(action, trigger="schedule")})
        except Exception as e:
            notify.send("Zakazani zadatak nije uspeo", f"{d['agent']} / {d['task']}: {str(e)[:300]}", "error")
            results.append({**d, "ok": False, "error": str(e)[:300]})
    return {"window": [last.isoformat(), now.isoformat()], "ran": results}
