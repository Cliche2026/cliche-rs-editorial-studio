"""Who started each package waiting for approval (read-only).

  bash deploy/studio.sh poreklo [days]

For every text in Odobravanje: when it was made, which task wrote it, who assigned that task (owner, editor,
agent, quality control, horoscope schedule) and who picked its topic, with the person's name. Then the topic
decisions and newsroom assignments of the last days from the audit log, so the owner can see who clicked what."""
import sys
from zoneinfo import ZoneInfo

from . import db

TZ = ZoneInfo("Europe/Belgrade")


def _t(x) -> str:
    return x.astimezone(TZ).strftime("%d.%m %H:%M")


def report(days: int = 4) -> str:
    out = []
    s = db.setting("production", {}) or {}
    out.append(f"auto_select_topics = {bool(s.get('auto_select_topics', False))}  (mora biti False)")
    c = db.one("""select (select count(*) from articles where state = 'awaiting_approval' and kind = 'article') texts,
                         (select count(*) from articles where state = 'awaiting_approval' and kind = 'horoscope') horoscopes,
                         (select count(*) from articles where state = 'awaiting_approval' and kind not in ('article','horoscope')) other,
                         (select count(*) from social_posts where state = 'awaiting_approval') social""")
    out.append(f"Odobravanje: {c['texts']} tekstova, {c['horoscopes']} horoskopa, {c['other']} ostalo, "
               f"{c['social']} objava za mreže = {c['texts'] + c['horoscopes'] + c['other'] + c['social']}")
    out.append("")
    out.append("TEKSTOVI KOJI ČEKAJU (napravljen | vrsta | ko je dodelio zadatak | ko je izabrao temu | naslov)")
    rows = db.all("""
        select a.created_at, a.kind, a.title, k.assigned_by, k.created_at task_at, k.plan_id is not null from_plan,
               t.decided_by_kind, u.name who, u.role::text who_role, t.decision_note
          from articles a
          left join tasks k on k.id = a.task_id
          left join topics t on t.id = a.topic_id
          left join app_users u on u.id = t.decided_by
         where a.state = 'awaiting_approval'
         order by a.created_at desc""")
    for r in rows:
        if r["kind"] == "horoscope":
            who_task, who_topic = "raspored horoskopa", "-"
        else:
            who_task = (r["assigned_by"] or "?") + (" (dnevni plan)" if r["from_plan"] else "")
            if r["task_at"]:
                who_task += " " + _t(r["task_at"])
            who_topic = r["decided_by_kind"] or "nema teme"
            if r["who"]:
                who_topic += f": {r['who']} ({r['who_role']})"
        out.append(f"{_t(r['created_at'])} | {r['kind']} | {who_task} | {who_topic} | {r['title'][:70]}")
    out.append("")
    out.append(f"KLIKOVI U POSLEDNJIH {days} DANA (izbor tema, zadaci, sastanci)")
    for r in db.all("""
        select l.created_at, l.action, l.actor_kind, coalesce(u.name, l.actor_id) who, l.details
          from audit_logs l left join app_users u on u.id::text = l.actor_id
         where l.created_at > now() - make_interval(days => %s)
           and (l.action like 'topic.%%' or l.action like 'newsroom.%%' or l.action in ('task.retry', 'setting.updated',
                'pipeline.action', 'agent.run_now', 'agent.activated', 'content.reset'))
         order by l.created_at desc limit 60""", [days]):
        out.append(f"{_t(r['created_at'])} | {r['action']} | {r['actor_kind']}: {r['who']} | {r['details']}")
    out.append("")
    out.append("KORISNICI KOJI MOGU DA BIRAJU TEME")
    for r in db.all("""select name, role::text, active, created_at from app_users
                        where role in ('owner', 'editor') order by created_at"""):
        out.append(f"{r['name']} | {r['role']} | aktivan={r['active']} | od {r['created_at']:%d.%m.%Y}")
    return "\n".join(out)


if __name__ == "__main__":
    print(report(int(sys.argv[1]) if len(sys.argv) > 1 else 4))
