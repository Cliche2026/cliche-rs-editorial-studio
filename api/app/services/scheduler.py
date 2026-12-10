"""Agent schedules live in agent_versions.schedule (editable in the dashboard). n8n's dispatcher workflow (WF00)
calls /api/n8n/dispatch every 5 minutes; this module decides which scheduled agent tasks are due and runs them,
so changing a time in the dashboard never requires editing n8n."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .. import db

TZ = ZoneInfo("Europe/Belgrade")


def _field(expr: str, value: int, lo: int, hi: int) -> bool:
    for part in expr.split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/")
            step = int(s)
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            a, b = (int(x) for x in part.split("-"))
        else:
            a = b = int(part)
        if a <= value <= b and (value - a) % step == 0:
            return True
    return False


def cron_matches(expr: str, t: datetime) -> bool:
    mi, h, dom, mon, dow = expr.split()
    return (_field(mi, t.minute, 0, 59) and _field(h, t.hour, 0, 23) and _field(dom, t.day, 1, 31)
            and _field(mon, t.month, 1, 12) and _field(dow, (t.isoweekday() % 7), 0, 6))


def due_entries(since: datetime, until: datetime) -> list[dict]:
    rows = db.all("""select a.key, a.status, v.schedule from agents a join agent_versions v on v.id = a.active_version_id
                     where a.status = 'enabled'""")
    out = []
    t = since.astimezone(TZ).replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = until.astimezone(TZ)
    minutes = []
    while t <= end and len(minutes) < 24 * 60:
        minutes.append(t)
        t += timedelta(minutes=1)
    for r in rows:
        for entry in r["schedule"] or []:
            if entry.get("enabled") is False:
                continue
            hit = next((m for m in minutes if cron_matches(entry["cron"], m)), None)
            if hit:
                out.append({"agent": r["key"], "task": entry["task"], "at": hit.isoformat()})
    return out


def next_runs(entry_cron: str, count: int = 3) -> list[str]:
    t = datetime.now(TZ).replace(second=0, microsecond=0)
    out = []
    for _ in range(60 * 24 * 32):
        t += timedelta(minutes=1)
        if cron_matches(entry_cron, t):
            out.append(t.isoformat())
            if len(out) >= count:
                break
    return out
