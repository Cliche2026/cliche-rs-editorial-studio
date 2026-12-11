"""Redakcija (newsroom): the nine agents as journalist personas around one table.

The meeting is built only from the Studio's own records (runs, tasks, topics, articles, reviews, visuals, posts,
publications, reports), so holding a meeting costs nothing: no AI call is made for the "chatter"."""
from datetime import datetime, timedelta, timezone

from .. import db

# Illustrated personas (no photos of real people). Avatar fields drive the SVG drawn in the dashboard.
PERSONAS = [
    {"key": "editor_in_chief", "name": "Vesna Marković", "first": "Vesna", "gender": "f", "title": "Glavna urednica",
     "avatar": {"skin": "#E9C4A4", "hair": "#2B2420", "style": "bob", "shirt": "#111111", "acc": "glasses"}},
    {"key": "trend_intelligence", "name": "Luka Stojanović", "first": "Luka", "gender": "m", "title": "Trendovi i istraživanje",
     "avatar": {"skin": "#D9A982", "hair": "#4A3426", "style": "short", "shirt": "#5D6B7A", "acc": ""}},
    {"key": "content_writer", "name": "Milica Petrović", "first": "Milica", "gender": "f", "title": "Novinarka",
     "avatar": {"skin": "#F0CFB2", "hair": "#7A4A2A", "style": "long", "shirt": "#B89B6A", "acc": "earrings"}},
    {"key": "horoscope", "name": "Zora Nikolić", "first": "Zora", "gender": "f", "title": "Astrolog",
     "avatar": {"skin": "#E2B48E", "hair": "#1E1A2E", "style": "curly", "shirt": "#4B3C6B", "acc": "earrings"}},
    {"key": "quality_control", "name": "Dušan Ilić", "first": "Dušan", "gender": "m", "title": "Lektor i SEO",
     "avatar": {"skin": "#EBC6A6", "hair": "#8A8178", "style": "side", "shirt": "#3F5A4A", "acc": "glasses"}},
    {"key": "designer", "name": "Nina Jovanović", "first": "Nina", "gender": "f", "title": "Art direktorka",
     "avatar": {"skin": "#C99470", "hair": "#111111", "style": "bun", "shirt": "#A3473B", "acc": ""}},
    {"key": "web_publisher", "name": "Marko Pavlović", "first": "Marko", "gender": "m", "title": "Objavljivanje na sajt",
     "avatar": {"skin": "#E6BC98", "hair": "#3A2A1E", "style": "beard", "shirt": "#2F3B4C", "acc": ""}},
    {"key": "social_media", "name": "Teodora Đorđević", "first": "Teodora", "gender": "f", "title": "Društvene mreže",
     "avatar": {"skin": "#F2D3BA", "hair": "#C9A060", "style": "pony", "shirt": "#D99A8C", "acc": "earrings"}},
    {"key": "growth_analytics", "name": "Stefan Lazić", "first": "Stefan", "gender": "m", "title": "Analitika i rast",
     "avatar": {"skin": "#D6A47E", "hair": "#2B2420", "style": "short", "shirt": "#6E5A3C", "acc": "glasses"}},
]
BY_KEY = {p["key"]: p for p in PERSONAS}

# What the owner can ask each person for at the table.
#   article   -> a writing task in Milica's queue (free text brief)
#   directive -> an instruction Vesna takes into her next plan (free text)
#   action    -> the agent's own "do it now" action (the same as "Pokreni agenta" on the agent page)
ASSIGN = {
    "editor_in_chief": {"kind": "directive", "label": "Uputstvo za sledeći plan", "action": "daily_plan",
                        "action_label": "Napravi plan sada"},
    "content_writer": {"kind": "article", "label": "Napiši tekst", "action": "tasks", "action_label": "Počni odmah"},
    "trend_intelligence": {"kind": "action", "action": "trend_scan", "action_label": "Skeniraj izvore sada"},
    "horoscope": {"kind": "action", "action": "horoscope_daily", "action_label": "Napiši sutrašnji horoskop"},
    "quality_control": {"kind": "action", "action": "advance", "action_label": "Proveri tekstove koji čekaju"},
    "designer": {"kind": "action", "action": "advance", "action_label": "Uradi vizuale koji čekaju"},
    "social_media": {"kind": "action", "action": "advance", "action_label": "Pripremi objave koje čekaju"},
    "web_publisher": {"kind": "action", "action": "publish_due", "action_label": "Objavi ono što je odobreno i zakazano"},
    "growth_analytics": {"kind": "action", "action": "report_daily", "action_label": "Napravi izveštaj za juče"},
}


def _g(p: dict, m: str, f: str) -> str:
    return f if p["gender"] == "f" else m


def _n(n: int, one: str, few: str, many: str) -> str:
    """Serbian plural: 1 tekst, 2 teksta, 5 tekstova (21 tekst, 22 teksta, 11 tekstova)."""
    n = int(n or 0)
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return f"{n} {few}"
    return f"{n} {many}"


def _first_sentence(s: str | None, limit: int = 220) -> str:
    s = (s or "").strip().replace("\n", " ")
    for sep in (". ", "! ", "? "):
        if sep in s:
            s = s.split(sep)[0] + sep.strip()
            break
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _cnt(sql: str, params: list) -> int:
    return int(db.val(sql, params) or 0)


def _report(p: dict, since: datetime) -> dict:
    """First-person meeting line for one persona, from real records since `since`. Returns lines, badges, waiting."""
    k, lines, badges, waiting = p["key"], [], [], 0
    if k == "editor_in_chief":
        plan = db.one("""select p.id, p.summary, (select count(*) from tasks t where t.plan_id = p.id) n
                           from editorial_plans p where p.created_at >= %s order by p.created_at desc limit 1""", [since])
        waiting = _cnt("select count(*) from articles where state = 'awaiting_approval'", []) + \
            _cnt("select count(*) from social_posts where state = 'awaiting_approval'", [])
        if plan:
            lines.append(f"Plan je spreman: {_n(plan['n'], 'zadatak', 'zadatka', 'zadataka')}. {_first_sentence(plan['summary'])}".strip())
            badges.append(("ok", "plan spreman"))
        else:
            lines.append(f"Još nisam {_g(p, 'napravio', 'napravila')} novi plan.")
        stuck = _cnt("""select count(*) from articles where state in ('failed','needs_human_decision')
                        or (state in ('writing','qc_review') and updated_at < now() - interval '3 hours')""", [])
        if stuck:
            lines.append(f"Zapelo je {_n(stuck, 'stvar', 'stvari', 'stvari')}, to pratim.")
        if waiting:
            lines.append(f"Tebe čeka {_n(waiting, 'stvar', 'stvari', 'stvari')} za odobrenje.")
            badges.append(("gold", f"{waiting} čeka tebe"))
    elif k == "trend_intelligence":
        n = _cnt("select count(*) from topics where created_at >= %s", [since])
        top = db.all("""select headline from topics where created_at >= %s and status = 'nominated'
                        order by relevance_score desc nulls last limit 2""", [since])
        if n:
            lines.append(f"{_g(p, 'Pronašao', 'Pronašla')} sam {_n(n, 'temu', 'teme', 'tema')}.")
            if top:
                lines.append("Najjače: " + " i ".join(f"„{t['headline']}“" for t in top) + ".")
            badges.append(("ok", _n(n, "tema", "teme", "tema")))
        else:
            lines.append(f"Od prošlog sastanka nisam {_g(p, 'našao', 'našla')} nove teme.")
    elif k == "content_writer":
        done = _cnt("""select count(distinct v.article_id) from article_versions v
                       where v.author_agent_key = 'content_writer' and v.created_at >= %s""", [since])
        mine = db.all("""select a.state::text s, count(*) n from articles a join tasks t on t.id = a.task_id
                         where t.agent_key = 'content_writer' and a.updated_at >= %s group by 1""", [since])
        st = {r["s"]: r["n"] for r in mine}
        queue = _cnt("select count(*) from tasks where agent_key = 'content_writer' and status in ('pending','in_progress')", [])
        waiting = st.get("awaiting_approval", 0)
        if done:
            lines.append(f"{_g(p, 'Napisao', 'Napisala')} sam {_n(done, 'tekst', 'teksta', 'tekstova')}.")
            badges.append(("ok", _n(done, "tekst", "teksta", "tekstova")))
        else:
            lines.append(f"Od prošlog sastanka nisam {_g(p, 'završio', 'završila')} nijedan tekst.")
        if st.get("revision"):
            lines.append(f"{_n(st['revision'], 'tekst je vraćen', 'teksta su vraćena', 'tekstova je vraćeno')} na doradu.")
        if waiting:
            lines.append(f"{_n(waiting, 'tekst čeka', 'teksta čekaju', 'tekstova čeka')} tvoje odobrenje.")
            badges.append(("gold", f"{waiting} čeka tebe"))
        if queue:
            lines.append(f"U redu imam još {_n(queue, 'zadatak', 'zadatka', 'zadataka')}.")
    elif k == "horoscope":
        n = _cnt("select count(*) from articles where kind = 'horoscope' and created_at >= %s", [since])
        nxt = db.one("""select brief->>'date' d, kind from tasks where agent_key = 'horoscope' and status in ('pending','in_progress')
                        order by due_at nulls last limit 1""")
        lines.append(f"{_g(p, 'Napisao', 'Napisala')} sam {_n(n, 'horoskop', 'horoskopa', 'horoskopa')}." if n
                     else "Od prošlog sastanka nije bilo novog horoskopa.")
        if nxt:
            lines.append(f"Sledeći na redu: horoskop za {nxt['d']}.")
        if n:
            badges.append(("ok", _n(n, "horoskop", "horoskopa", "horoskopa")))
    elif k == "quality_control":
        rows = db.all("select recommendation r, count(*) n from quality_reviews where created_at >= %s group by 1", [since])
        st = {r["r"]: r["n"] for r in rows}
        total = sum(st.values())
        if total:
            lines.append(f"{_g(p, 'Proverio', 'Proverila')} sam {_n(total, 'tekst', 'teksta', 'tekstova')}: "
                         f"{st.get('pass', 0)} u redu, {st.get('revise', 0)} na doradu"
                         + (f", {st['reject']} odbijeno" if st.get("reject") else "") + ".")
            badges.append(("ok", _n(total, "provera", "provere", "provera")))
        else:
            lines.append("Nije bilo tekstova za proveru.")
        q = _cnt("select count(*) from articles where state = 'qc_review'", [])
        if q:
            lines.append(f"Na proveri čeka još {_n(q, 'tekst', 'teksta', 'tekstova')}.")
    elif k == "designer":
        rows = db.all("select origin, count(*) n from visual_assets where created_at >= %s group by 1", [since])
        st = {r["origin"]: r["n"] for r in rows}
        total = sum(st.values())
        if total:
            lines.append(f"{_g(p, 'Napravio', 'Napravila')} sam {_n(total, 'vizual', 'vizuala', 'vizuala')}"
                         + (f", od toga {st['canva']} u Canvi" if st.get("canva") else "") + ".")
            badges.append(("ok", _n(total, "vizual", "vizuala", "vizuala")))
        else:
            lines.append("Nije bilo novih vizuala.")
        q = _cnt("select count(*) from articles where state = 'visuals'", [])
        if q:
            lines.append(f"Čeka me još {_n(q, 'tekst', 'teksta', 'tekstova')} za vizuale.")
    elif k == "social_media":
        n = _cnt("select count(*) from social_posts where created_at >= %s", [since])
        waiting = _cnt("select count(*) from social_posts where state = 'awaiting_approval'", [])
        lines.append(f"{_g(p, 'Pripremio', 'Pripremila')} sam {_n(n, 'objavu', 'objave', 'objava')} za mreže." if n
                     else "Nije bilo novih objava za mreže.")
        if n:
            badges.append(("ok", _n(n, "objava", "objave", "objava")))
        if waiting:
            lines.append(f"{_n(waiting, 'objava čeka', 'objave čekaju', 'objava čeka')} tvoje odobrenje.")
            badges.append(("gold", f"{waiting} čeka tebe"))
    elif k == "web_publisher":
        pub = db.all("select channel::text c, mode, count(*) n from publications where published_at >= %s group by 1, 2", [since])
        live = sum(r["n"] for r in pub if r["mode"] == "live")
        test = sum(r["n"] for r in pub if r["mode"] != "live")
        sched = _cnt("select count(*) from articles where state = 'scheduled'", [])
        failed = _cnt("select count(*) from publication_jobs where state in ('failed','unknown') and created_at >= %s", [since])
        if live:
            lines.append(f"{_g(p, 'Objavio', 'Objavila')} sam {_n(live, 'stvar', 'stvari', 'stvari')} koje si odobrio.")
            badges.append(("ok", f"{live} objavljeno"))
        if test:
            lines.append(f"{_n(test, 'objava je bila', 'objave su bile', 'objava je bilo')} probna (test režim).")
        if not live and not test:
            lines.append("Ništa nije objavljeno, jer ništa novo nije odobreno za objavu.")
        if sched:
            lines.append(f"Zakazano za objavu: {sched}.")
        if failed:
            lines.append(f"{_n(failed, 'objava nije uspela', 'objave nisu uspele', 'objava nije uspelo')}, vidi stranu Objave.")
            badges.append(("err", f"{failed} greška"))
    elif k == "growth_analytics":
        r = db.one("select summary, recommendations from reports where created_at >= %s order by created_at desc limit 1", [since])
        if r:
            lines.append(_first_sentence(r["summary"]) or "Izveštaj je spreman.")
            rec = (r["recommendations"] or [])[:1]
            if rec:
                t = rec[0] if isinstance(rec[0], str) else (rec[0].get("text") or rec[0].get("action") or rec[0].get("title") or "")
                if t:
                    lines.append(f"Predlažem: {_first_sentence(str(t), 160)}")
            badges.append(("ok", "izveštaj"))
        else:
            lines.append("Novi izveštaj još nije gotov.")
    # common: errors and what the owner asked for
    errs = _cnt("""select count(*) from agent_runs r join agents a on a.id = r.agent_id
                   where a.key = %s and r.status = 'failed' and not r.is_test and r.created_at >= %s""", [k, since])
    if errs:
        lines.append(f"{_g(p, 'Imao', 'Imala')} sam {_n(errs, 'grešku', 'greške', 'grešaka')}, detalji su na mojoj strani.")
        badges.append(("err", _n(errs, "greška", "greške", "grešaka")))
    return {"lines": lines, "badges": badges, "waiting": waiting}


def _status(agent: dict, p: dict, waiting: int) -> str:
    if agent["status"] != "enabled":
        return "away"
    busy = _cnt("""select (select count(*) from tasks where agent_key = %s and status = 'in_progress')
                        + (select count(*) from agent_runs r join agents a on a.id = r.agent_id
                           where a.key = %s and r.status = 'running' and r.created_at > now() - interval '30 minutes')""",
                [p["key"], p["key"]])
    if busy:
        return "working"
    return "waiting" if waiting else "ok"


def requests_view(limit: int = 30) -> list[dict]:
    return db.all("""select r.id, r.agent_key, r.kind, r.text, r.result, r.created_at, r.done_at,
                            case when r.task_id is null then r.status
                                 when t.status = 'done' then 'done' when t.status in ('failed','cancelled') then 'failed'
                                 else 'open' end as status,
                            a.title article_title, a.state::text article_state
                       from owner_requests r left join tasks t on t.id = r.task_id
                       left join articles a on a.id = t.article_id
                      order by r.created_at desc limit %s""", [limit])


def meeting(hours: int = 24) -> dict:
    hours = max(1, min(int(hours), 24 * 31))
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    agents = {a["key"]: a for a in db.all("select key, status::text status from agents")}
    people = []
    for p in PERSONAS:
        a = agents.get(p["key"])
        if not a:
            continue
        r = _report(p, since)
        if a["status"] != "enabled":
            r["lines"].insert(0, f"Trenutno sam {_g(p, 'isključen', 'isključena') if a['status'] == 'disabled' else 'na pauzi'}.")
        people.append({**{k: p[k] for k in ("key", "name", "first", "gender", "title", "avatar")},
                       "status": _status(a, p, r["waiting"]), "lines": r["lines"],
                       "badges": [{"tone": t, "text": x} for t, x in r["badges"]],
                       "assign": ASSIGN.get(p["key"])})
    plan = db.one("""select p.id, p.plan_date, p.summary from editorial_plans p where p.period = 'day'
                     order by p.plan_date desc, p.created_at desc limit 1""")
    kinds = db.all("select kind, count(*) n from tasks where plan_id = %s group by 1", [plan["id"]]) if plan else []
    table = {
        "plan_date": plan["plan_date"].isoformat() if plan else None,
        "articles": sum(r["n"] for r in kinds if r["kind"] in ("article", "revision")),
        "horoscopes": sum(r["n"] for r in kinds if r["kind"].startswith("horoscope")),
        "awaiting": _cnt("select count(*) from articles where state = 'awaiting_approval'", [])
        + _cnt("select count(*) from social_posts where state = 'awaiting_approval'", []),
        "social_drafts": _cnt("select count(*) from social_posts where state in ('draft','awaiting_approval')", []),
    }
    return {"since": since.isoformat(), "hours": hours, "people": people, "table": table, "requests": requests_view()}


def open_directives() -> list[dict]:
    return db.all("""select id::text, text, created_at from owner_requests
                     where agent_key = 'editor_in_chief' and kind = 'directive' and status = 'open' order by created_at""")


def close_directives(ids: list[str], plan_id: str) -> None:
    if ids:
        db.exec("""update owner_requests set status = 'done', done_at = now(), result = %s
                   where id = any(%s::uuid[]) and status = 'open'""", [f"Uključeno u plan {plan_id}", ids])
