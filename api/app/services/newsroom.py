"""Redakcija (newsroom): the nine agents as journalist personas around one table.

The meeting is built only from the Studio's own records (runs, tasks, topics, articles, reviews, visuals, posts,
publications, reports), so holding a meeting costs nothing: no AI call is made for the "chatter"."""
from datetime import datetime, timedelta, timezone

from .. import db
from ..security import media_url
from .images import compose

# Illustrated personas (no photos of real people). Avatar fields drive the SVG drawn in the dashboard.
PERSONAS = [
    {"key": "editor_in_chief", "name": "Vesna", "first": "Vesna", "gender": "f", "title": "Glavna urednica",
     "avatar": {"skin": "#F0CFB2", "hair": "#E3C887", "style": "long", "shirt": "#111111", "acc": ""}},
    {"key": "trend_intelligence", "name": "Nikola", "first": "Nikola", "gender": "m", "title": "Trendovi i istraživanje",
     "avatar": {"skin": "#D9A982", "hair": "#4A3426", "style": "short", "shirt": "#5D6B7A", "acc": ""}},
    {"key": "content_writer", "name": "Milica", "first": "Milica", "gender": "f", "title": "Novinarka",
     "avatar": {"skin": "#F0CFB2", "hair": "#7A4A2A", "style": "long", "shirt": "#B89B6A", "acc": "earrings"}},
    {"key": "horoscope", "name": "Zora", "first": "Zora", "gender": "f", "title": "Astrolog",
     "avatar": {"skin": "#EBC3A0", "hair": "#3B2516", "style": "long", "shirt": "#5A2E4A", "acc": "earrings"}},
    {"key": "quality_control", "name": "Dušan", "first": "Dušan", "gender": "m", "title": "Lektor i SEO",
     "avatar": {"skin": "#EBC6A6", "hair": "#8A8178", "style": "side", "shirt": "#3F5A4A", "acc": "glasses"}},
    {"key": "designer", "name": "Nina", "first": "Nina", "gender": "f", "title": "Art direktorka",
     "avatar": {"skin": "#C99470", "hair": "#111111", "style": "bun", "shirt": "#A3473B", "acc": ""}},
    {"key": "web_publisher", "name": "Vuk", "first": "Vuk", "gender": "m", "title": "Objavljivanje na sajt",
     "avatar": {"skin": "#E6BC98", "hair": "#3A2A1E", "style": "beard", "shirt": "#2F3B4C", "acc": ""}},
    {"key": "social_media", "name": "Teodora", "first": "Teodora", "gender": "f", "title": "Društvene mreže",
     "avatar": {"skin": "#F2D3BA", "hair": "#C9A060", "style": "pony", "shirt": "#D99A8C", "acc": "earrings"}},
    {"key": "growth_analytics", "name": "Filip", "first": "Filip", "gender": "m", "title": "Analitika i rast",
     "avatar": {"skin": "#D6A47E", "hair": "#2B2420", "style": "short", "shirt": "#6E5A3C", "acc": "glasses"}},
]
for _p in PERSONAS:  # AI-generated portraits of fictional people (web/public/avatars), SVG drawing is the fallback
    _p["photo"] = f"/avatars/{_p['key']}.jpg"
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
    "horoscope": {"kind": "action", "action": "horoscope_weekly", "action_label": "Napiši šaljivi nedeljni horoskop"},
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
    busy = busy_people(current_meeting())
    for p in PERSONAS:
        a = agents.get(p["key"])
        if not a:
            continue
        r = _report(p, since)
        if a["status"] != "enabled":
            r["lines"].insert(0, f"Trenutno sam {_g(p, 'isključen', 'isključena') if a['status'] == 'disabled' else 'na pauzi'}.")
        people.append({**{k: p[k] for k in ("key", "name", "first", "gender", "title", "avatar", "photo")},
                       "status": "working" if busy.get(p["key"]) else _status(a, p, r["waiting"]), "lines": r["lines"],
                       "working_on": busy.get(p["key"], []),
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


# ======================================================================== the meeting flow
# Počni sastanak -> the trend persona presents topics with scores -> owner picks -> team works -> presentation -> owner approves.
STAGE = {  # article state -> (who is on it, what the owner sees)
    "planned": ("content_writer", "Piše"), "writing": ("content_writer", "Piše"), "revision": ("content_writer", "Dorađuje"),
    "qc_review": ("quality_control", "Proverava"), "visuals": ("designer", "Radi vizuale"),
    "social_prep": ("social_media", "Priprema objave za mreže"),
    "awaiting_approval": (None, "Spremno za prezentaciju"), "needs_human_decision": (None, "Treba tvoja odluka"),
    "approved": ("web_publisher", "Odobreno"), "scheduled": ("web_publisher", "Zakazano"), "publishing": ("web_publisher", "Objavljuje"),
    "published": (None, "Objavljeno"), "rejected": (None, "Odbijeno"), "failed": (None, "Greška"),
}
READY = {"awaiting_approval", "needs_human_decision", "approved", "scheduled", "publishing", "published", "rejected", "failed"}
STEPS = ["Piše", "Proverava", "Radi vizuale", "Priprema objave za mreže", "Spremno"]
STEP_OF = {"planned": 0, "writing": 0, "revision": 0, "qc_review": 1, "visuals": 2, "social_prep": 3}


def candidate_topics(days: int = 4) -> list[dict]:
    return db.all("""select t.id, t.headline, t.angle, t.description, t.relevance_score, t.trend_score, t.seo_score,
                            t.social_score, t.local_score, t.originality_score, t.duplicate_score, t.duplicate_of, t.sources,
                            t.est_cost_eur, t.is_test, t.created_at, c.name_sr category, s.name_sr section
                       from topics t left join categories c on c.id = t.category_id left join categories s on s.id = t.section_id
                      where t.status = 'nominated' and t.created_at > now() - make_interval(days => %s)
                      order by coalesce(t.relevance_score, 0) + coalesce(t.trend_score, 0) desc, t.created_at desc limit 40""",
                  [days])


def _items(m: dict) -> list[dict]:
    if not m["task_ids"]:
        return []
    rows = db.all("""select t.id task_id, t.status task_status, t.last_error, t.brief, tp.headline topic, a.id article_id,
                            a.title, a.state::text state, c.name_sr category,
                            (select storage_path from visual_assets v where v.article_id = a.id and v.is_primary and v.active
                              order by created_at desc limit 1) image_path
                       from unnest(%s::uuid[]) with ordinality u(id, ord) join tasks t on t.id = u.id
                       left join topics tp on tp.id = t.topic_id left join articles a on a.id = t.article_id
                       left join categories c on c.id = coalesce(a.category_id, t.category_id) order by u.ord""", [m["task_ids"]])
    out = []
    for r in rows:
        st = r["state"]
        if not st:
            who, label = ("content_writer", "Čeka na red") if r["task_status"] in ("pending", "in_progress") else (None, "Greška")
            if r["task_status"] == "in_progress":
                label = "Piše"
            step = 0 if who else -1
        else:
            who, label = STAGE.get(st, (None, st))
            step = STEP_OF.get(st, 4 if st in READY and st not in ("failed", "rejected") else -1)
        retry = None
        if r["article_id"] and st in ("planned", "writing", "revision"):
            last = db.one("""select id, status, last_error from tasks where article_id = %s and agent_key = 'content_writer'
                             order by created_at desc limit 1""", [r["article_id"]])
            if last and last["status"] == "failed":
                retry, r["last_error"], r["task_status"] = str(last["id"]), last["last_error"], "failed"
        elif r["task_status"] == "failed":
            retry = str(r["task_id"])
        if retry:
            who, label, step = None, "Zastoj", step
        title = r["title"] or r["topic"] or (r["brief"] or {}).get("brief", "")[:90]
        out.append({"task_id": str(r["task_id"]), "article_id": str(r["article_id"]) if r["article_id"] else None,
                    "title": title, "category": r["category"], "state": st or r["task_status"], "who": who, "label": label,
                    "step": step, "ready": bool(st in READY) or (not st and r["task_status"] == "cancelled"),
                    "error": _human_error(r["last_error"]) if r["task_status"] == "failed" else None, "retry_task_id": retry,
                    "image_url": media_url(r["image_path"]) if r["image_path"] else None})
    return out


def _human_error(e: str | None) -> str | None:
    if not e:
        return e
    if "daily task limit" in e:
        return "Milica je za danas iskoristila dnevni limit zadataka. Nastavlja sutra, ili povećaj limit na njenoj strani."
    if "budget" in e.lower():
        return "Budžet ne dozvoljava još jedan poziv. Pogledaj Budžet i troškove."
    return e[:200]


def writer_capacity() -> dict:
    a = db.one("select id, daily_task_limit from agents where key = 'content_writer'")
    from .budget import runs_today
    used = runs_today(a["id"])
    return {"limit": a["daily_task_limit"], "used": used, "left": max(0, a["daily_task_limit"] - used)}


def current_meeting() -> dict | None:
    m = db.one("select * from meetings where status in ('topics','working','presentation') order by created_at desc limit 1")
    if not m:
        return None
    items = _items(m)
    if m["status"] == "working" and items and all(i["ready"] for i in items):
        db.exec("update meetings set status = 'presentation' where id = %s and status = 'working'", [m["id"]])
        m["status"] = "presentation"
    res = {"id": str(m["id"]), "status": m["status"], "created_at": m["created_at"], "assigned_at": m["assigned_at"],
           "note": m["note"], "items": items, "steps": STEPS}
    if m["status"] == "topics":
        res["topics"] = candidate_topics()
        res["writer"] = writer_capacity()
        res["fresh_scan"] = bool(db.val("select count(*) from topics where created_at > now() - interval '12 hours'"))
    return res


def start_meeting(user_id: str) -> dict:
    if not current_meeting():
        db.exec("insert into meetings(created_by) values (%s)", [user_id])
    return current_meeting()


def assign_topics(meeting_id: str, topic_ids: list[str], own: list[dict], note: str, user_id: str) -> list[str]:
    from psycopg.types.json import Jsonb
    m = db.one("select * from meetings where id = %s", [meeting_id])
    if not m or m["status"] != "topics":
        raise ValueError("meeting_not_open_for_topics")
    tasks, picked = [], []
    with db.tx() as c:
        for tid in topic_ids:
            t = c.execute("""update topics set status = 'selected', decided_by_kind = 'user', decided_by = %s,
                             decision_note = 'Izabrano na sastanku' where id = %s and status = 'nominated' returning *""",
                          [user_id, tid]).fetchone()
            if not t:
                continue
            picked.append(t["id"])
            tasks.append(c.execute(
                """insert into tasks(topic_id, agent_key, kind, category_id, brief, priority, assigned_by, due_at)
                   values (%s, 'content_writer', 'article', %s, %s, 2, 'owner', now()) returning id""",
                [t["id"], t["category_id"], Jsonb({"brief": f"Tema izabrana na sastanku: {t['headline']}. Ugao: {t['angle']}. {note}".strip(),
                                                   "target_words": 475, "section_id": str(t["section_id"]) if t["section_id"] else None})]
            ).fetchone()["id"])
        for o in own:
            head = (o.get("headline") or "").strip()
            if len(head) < 5:
                continue
            t = c.execute("""insert into topics(headline, category_id, angle, description, status, decided_by_kind, decided_by,
                                                decision_note) values (%s, %s, %s, 'Tema vlasnika', 'selected', 'user', %s,
                                                'Tema vlasnika sa sastanka') returning *""",
                          [head, o.get("category_id") or None, (o.get("note") or "").strip(), user_id]).fetchone()
            picked.append(t["id"])
            tasks.append(c.execute(
                """insert into tasks(topic_id, agent_key, kind, category_id, brief, priority, assigned_by, due_at)
                   values (%s, 'content_writer', 'article', %s, %s, 1, 'owner', now()) returning id""",
                [t["id"], t["category_id"], Jsonb({"brief": f"Tema vlasnika: {head}. {o.get('note') or ''} {note}".strip(),
                                                   "target_words": 475})]).fetchone()["id"])
        if not tasks:
            raise ValueError("no_topics_selected")
        c.execute("""update meetings set status = 'working', topic_ids = %s, task_ids = %s, note = %s, assigned_at = now()
                     where id = %s""", [picked, tasks, note, meeting_id])
    db.audit("user", user_id, "newsroom.meeting_assigned", "meeting", meeting_id, {"tasks": len(tasks)})
    return [str(t) for t in tasks]


def work(meeting_id: str, max_rounds: int = 12) -> None:
    """Runs production for a meeting right away (the n8n schedule would get there too; claims are atomic)."""
    from . import pipeline
    for _ in range(max_rounds):
        m = db.one("select * from meetings where id = %s", [meeting_id])
        if not m or m["status"] != "working":
            return
        pipeline.tick()
        if all(i["ready"] for i in _items(m)):
            db.exec("update meetings set status = 'presentation' where id = %s and status = 'working'", [meeting_id])
            db.notify("Prezentacija je spremna", "Ekipa je završila. Tekstovi čekaju tvoje odobrenje u Redakciji.", "info", "/redakcija")
            return


def finish_meeting(meeting_id: str, status: str = "done") -> None:
    db.exec("update meetings set status = %s, finished_at = now() where id = %s and status in ('topics','working','presentation')",
            [status, meeting_id])


def busy_people(m: dict | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i in (m or {}).get("items", []):
        if i["who"] and not i["ready"]:
            out.setdefault(i["who"], []).append(i["title"])
    return out


# ======================================================================== the presentation
# One window, in order: topics, visuals, on the site, on social, publishing plan, sponsoring proposal, decision.
# Everything comes from what the team already made: no AI call. Sponsoring is only a proposal: nothing is paid or started.
CHANNEL_OFFSET_MIN = {"website": 0, "facebook": 15, "instagram_feed": 60, "instagram_carousel": 60, "instagram_story": 180, "tiktok": 120}
AUDIENCE = {
    "Lepota": "žene 20–45, Srbija, interesovanja: nega kože, šminka, kozmetika",
    "Moda": "žene 20–40, Beograd i Novi Sad, interesovanja: moda, šoping, modni brendovi",
    "Zdravlje": "žene i muškarci 25–50, Srbija, interesovanja: zdrav život, fitnes, ishrana",
    "Zabava": "18–40, Srbija, interesovanja: poznati, film, muzika",
    "Lifestyle": "žene 22–45, gradovi u Srbiji, interesovanja: putovanja, dom, restorani",
}


def _slots_from(now_local: datetime, slots: list[str], taken: set[datetime], n: int) -> list[datetime]:
    out, day = [], now_local.date()
    while len(out) < n:
        for s in slots or ["11:00"]:
            hh, mm = (int(x) for x in s.split(":"))
            t = datetime(day.year, day.month, day.day, hh, mm, tzinfo=now_local.tzinfo)
            if t > now_local + timedelta(hours=1) and t not in taken:
                out.append(t)
                taken.add(t)
                if len(out) == n:
                    break
        day += timedelta(days=1)
    return out


def presentation(meeting_id: str) -> dict:
    from zoneinfo import ZoneInfo
    m = db.one("select * from meetings where id = %s", [meeting_id])
    if not m:
        raise ValueError("meeting_not_found")
    items = [i for i in _items(m) if i["article_id"]]
    tz = ZoneInfo("Europe/Belgrade")
    now = datetime.now(tz)
    taken = {r["t"].astimezone(tz) for r in db.all(
        "select scheduled_for t from articles where scheduled_for > now() and state in ('scheduled','approved')") if r["t"]}
    times = iter(_slots_from(now, db.setting("publish_slots", ["08:00", "11:00", "14:00", "18:00", "21:00"]), taken, len(items)))
    articles, plan, promo = [], [], []
    for i in items:
        a = db.one("""select a.id, a.title, a.state::text state, a.is_test, a.scheduled_for, a.topic_id, a.meta, c.name_sr category
                      from articles a left join categories c on c.id = a.category_id where a.id = %s""", [i["article_id"]])
        v = db.one("""select headline, subtitle, intro, body_md, tags, seo_title, meta_description, slug
                      from article_versions where id = (select current_version_id from articles where id = %s)""", [a["id"]]) or {}
        t = db.one("""select headline, angle, relevance_score, trend_score, seo_score, social_score, local_score, originality_score,
                             description from topics where id = %s""", [a["topic_id"]]) if a["topic_id"] else None
        q = db.one("""select q.recommendation, q.summary, q.scores, q.risk_level from quality_reviews q
                      join articles a on a.current_version_id = q.article_version_id where a.id = %s
                      order by q.created_at desc limit 1""", [a["id"]])
        web = [{**x, "url": media_url(x["storage_path"]) if x["storage_path"] else None} for x in db.all(
            """select id, format, origin, alt_text, storage_path, is_primary, placement, sort, caption, credit, license,
                      source_url, source_page_url, third_party from visual_assets
               where article_id = %s and social_post_id is null and active
               order by is_primary desc, sort, created_at desc""", [a["id"]])]
        social = []
        for s in db.all("""select id, channel::text channel, caption, hashtags, slides, asset_ids, state::text state, scheduled_for
                           from social_posts where article_id = %s and state <> 'rejected' order by created_at""", [a["id"]]):
            s["assets"] = [{**x, "url": media_url(x["storage_path"])} for x in db.all(
                """select v.id, v.format, v.storage_path from unnest(%s::uuid[]) with ordinality u(id, ord)
                   join visual_assets v on v.id = u.id order by u.ord""", [s["asset_ids"]])]
            s.pop("asset_ids", None)
            social.append(s)
        when = a["scheduled_for"].astimezone(tz) if a["scheduled_for"] else next(times)
        plan.append({"kind": "article", "id": str(a["id"]), "article_id": str(a["id"]), "channel": "website", "title": v.get("headline") or a["title"],
                     "when": when.isoformat(), "state": a["state"]})
        for s in social:
            st = s["scheduled_for"].astimezone(tz) if s["scheduled_for"] else when + timedelta(minutes=CHANNEL_OFFSET_MIN.get(s["channel"], 60))
            plan.append({"kind": "social", "id": str(s["id"]), "article_id": str(a["id"]), "channel": s["channel"], "title": v.get("headline") or a["title"],
                         "when": st.isoformat(), "state": s["state"]})
        if t:
            score = (t["social_score"] or 0) * 0.6 + (t["trend_score"] or 0) * 0.4
            post = next((s for s in social if s["channel"] in ("instagram_carousel", "instagram_feed")), None)
            if post:
                promo.append({"article_id": str(a["id"]), "post_id": str(post["id"]), "channel": post["channel"],
                              "title": v.get("headline") or a["title"], "score": round(score),
                              "image_url": post["assets"][0]["url"] if post["assets"] else None,
                              "why": f"Ocena za mreže {t['social_score'] or '—'}, trend {t['trend_score'] or '—'}.",
                              "audience": AUDIENCE.get(a["category"] or "", "žene 20–45, Srbija"),
                              "budget": "10–20 € tokom 3 dana" if score >= 75 else "5–10 € tokom 2 dana"})
        meta = a["meta"] or {}
        warnings = [{"kind": k, "text": meta[k]} for k in ("qc_warning", "stuck_reason", "qc_note", "visual_note", "qc_link_note")
                    if meta.get(k)]
        if (links := link_warning(a["id"], meta)):
            warnings.append({"kind": "product_links", "text": links})
        from . import publishing as pub   # local: publishing is imported here lazily elsewhere too
        if (risky := pub.unsafe_links_of(db.one("""select subtitle, intro, body_md, extra from article_versions
                                                  where id = (select current_version_id from articles where id = %s)""", [a["id"]]))):
            danger = any(u["level"] == "opasno" for u in risky)
            warnings.append({"kind": "unsafe_links", "text": ("Link sa tajnim podatkom ili privatnom adresom: " if danger else
                                                              "Linkovi koje treba pogledati pre objave: ") + "; ".join(
                f"„{u['text']}“ ({', '.join(u['reasons'])})" for u in risky[:3])
                + (". Ne može se odobriti dok se ne ukloni ili zameni (Izmeni tekst)." if danger else ". Odobrenje traži tvoju potvrdu.")})
        articles.append({"id": str(a["id"]), "state": a["state"], "is_test": a["is_test"], "category": a["category"],
                         "warnings": warnings,
                         "version": v, "topic": t, "qc": q, "web_assets": web, "social": social,
                         "body_parts": compose(v.get("body_md") or "", [x for x in web if x["format"] in ("web_inline", "web_embed")]),
                         "proposed_time": when.isoformat()})
    promo = sorted(promo, key=lambda p: -p["score"])[:2]
    return {"meeting_id": str(m["id"]), "status": m["status"], "articles": articles,
            "plan": sorted(plan, key=lambda p: p["when"]), "sponsoring": promo,
            "sponsoring_note": "Ovo je samo predlog. Ništa se ne plaća i nijedna reklama se ne pokreće iz Studija."}


def approve_all(meeting_id: str, plan: list[dict], user: dict) -> dict:
    """Owner's "Odobri sve i zakaži po planu": every article and post still awaiting approval is approved and
    scheduled at the time shown in the plan (the owner may have changed it). Goes through the normal approval gate."""
    from . import publishing
    done, errors = [], []
    pres = {p["id"]: p for p in presentation(meeting_id)["plan"]}
    for p in sorted(plan, key=lambda x: 0 if x.get("kind") == "article" else 1):
        if p.get("id") not in pres:
            continue
        when = datetime.fromisoformat(p["when"])
        try:
            if p["kind"] == "article":
                st = db.val("select state::text from articles where id = %s", [p["id"]])
                if st == "awaiting_approval":
                    publishing.approve_article(p["id"], user, "Odobreno na sastanku", when)
                    done.append(p["id"])
            else:
                st = db.val("select state::text from social_posts where id = %s", [p["id"]])
                if st in ("awaiting_approval", "draft"):
                    publishing.approve_social(p["id"], user, when, "Odobreno na sastanku")
                    done.append(p["id"])
        except Exception as e:
            errors.append({"id": p["id"], "error": str(e)[:200]})
    return {"approved": len(done), "errors": errors}

def link_warning(article_id, meta: dict) -> str:
    """Owner 2026-12-18: the decision slide counts product links worth a look (wrong product, unavailable, unconfirmed
    variant, unreported missing link). The latest free re-check of the current version wins over the writing-time one."""
    row = db.one("""select v.id, v.extra->'link_summary' s from articles a join article_versions v on v.id = a.current_version_id
                    where a.id = %s""", [article_id]) or {}
    rc = meta.get("link_recheck") or {}
    s = rc.get("summary") if rc.get("version_id") == str(row.get("id")) else row.get("s")
    n, cw = int((s or {}).get("warnings") or 0), int((s or {}).get("citation_warnings") or 0)
    parts = ([f"{n} {'proizvod ima' if n == 1 else 'proizvoda imaju'} link za proveru (pogledaj „Brendovi i proizvodi u tekstu“)"]
             if n else []) + ([f"{cw} citat(a) ne prolazi proveru, a ostaje u tekstu (pogledaj „SEO i izvori“)"] if cw else [])
    return "; ".join(parts) + "." if parts else ""
