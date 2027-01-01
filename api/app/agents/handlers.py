"""Domain logic of each agent: what it reads, the model call (via runtime.run_agent) and what it writes.
Agents never call each other; they read and write the shared database, and the pipeline/n8n moves work along."""
import contextvars
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .. import db
from ..adapters import canva as canva_ad
from ..adapters import notify
from ..adapters.base import is_live
from ..services import (brand_store, budget, canva_masters, checks, cover, cover_art, dedupe, ephemeris, images, master_look,
                       photo_checks, product_match, product_sources, products, renderer, rss, storage)
from ..services import (brand_library, brand_media, editorial_edit, inline_art, page_images, photo_edits, photo_review, revision,
                        social_photos, visual_qc)
from .mock import slugify
from .providers import ProviderError, QuotaExhausted, get_provider, resolve_provider
from .runtime import (AgentUnavailable, NoCredits, _notify_no_credits, _quota_exhausted,
                      _quota_probe, _quota_recovered, run_agent)
from .schemas import HOROSCOPE, HOROSCOPE_WEEKLY, horoscope_revision

TZ = ZoneInfo("Europe/Belgrade")


def today_local() -> date:
    return datetime.now(TZ).date()


def _cat_map() -> dict:
    m = {}
    rows = db.all("""select c.id, c.slug, c.name_sr, c.name_en, c.kind, p.name_sr parent_name, p.slug parent_slug
                     from categories c left join categories p on p.id = c.parent_id where c.active""")
    # A name supplied by the agent wins over a slug (Poznati and Stil poznatih have different WP IDs).
    for c in rows:
        m[c["slug"]] = c
    for c in rows:
        for k in (c["name_sr"].lower(), c["name_en"].lower()):
            m[k] = c
        if c["parent_name"]:
            m[f"{c['parent_name']} > {c['name_sr']}".lower()] = c
    return m


def _refine_topic_category(cat, sec, headline: str, cm: dict):
    """Choose the narrower real WP category for a local guide even when an older nomination says Lifestyle."""
    if cat and cat["kind"] == "category" and cat["slug"] != "lifestyle":
        return cat
    local_guide = bool(sec and sec["slug"] == "the-belgrade-edit") or bool(
        re.search(r"beograd", headline or "", re.I) and
        re.search(r"obilaz|šetnj|setnj|restoran|kafe|kafić|gde|izlazak|mesta|vikend", headline or "", re.I))
    return (cm.get("beograd") or cat) if local_guide else cat


def topic_category_id(topic: dict):
    cm = _cat_map()
    rows = {str(c["id"]): c for c in cm.values()}
    cat, sec = rows.get(str(topic.get("category_id"))), rows.get(str(topic.get("section_id")))
    picked = _refine_topic_category(cat, sec, topic.get("headline") or "", cm)
    return picked["id"] if picked and picked["kind"] == "category" else topic.get("category_id")


def _set_state(article_id: str, state: str, conn=None) -> None:
    db.exec("update articles set state = %s where id = %s", [state, article_id], conn)


# ======================================================================== 02 Trend
def trend_scan(*, trigger: str = "workflow", user_id: str | None = None, quick: bool = False, fetch: bool = True,
               is_test: bool = False, execution_id: str | None = None) -> dict:
    fetched = rss.fetch_all() if fetch else []
    items = db.all("""select i.id::text, i.title, i.summary, i.url, i.published_at, s.name source, s.language, s.region
                        from source_items i join sources s on s.id = i.source_id
                       where i.used_in_topic is null and i.fetched_at > now() - interval '36 hours'
                       order by s.trust desc, i.published_at desc nulls last limit 120""")
    if not items and resolve_provider("openai")[1]:
        rss.simulate_items()
        items = db.all("""select i.id::text, i.title, i.summary, i.url, i.published_at, s.name source
                            from source_items i join sources s on s.id = i.source_id
                           where i.used_in_topic is null and i.fetched_at > now() - interval '36 hours' limit 120""")
    prod = db.setting("production", {})
    count = 6 if quick else int(prod.get("topics_per_scan", 18))
    cats = db.all("""select c.name_sr, c.slug, c.kind, c.description, p.name_sr parent_name
                     from categories c left join categories p on p.id = c.parent_id where c.active order by c.sort""")
    recent = [r["headline"] for r in db.all("select headline from topics where created_at > now() - interval '30 days' order by created_at desc limit 80")]
    archive = [r["title"] for r in db.all("select title from wp_archive order by published_at desc nulls last limit 150")]
    task = {"date": today_local().isoformat(), "count": count, "mode": "quick" if quick else "full",
            "categories": [c["name_sr"] for c in cats if c["kind"] == "category"],
            "category_hierarchy": [{"name": c["name_sr"], "parent": c["parent_name"]} for c in cats if c["kind"] == "category"],
            "category_rule": "Izaberi najprecizniju postojeću kategoriju iz liste, odnosno podkategoriju kada odgovara temi. Lokalni vodiči kroz Beograd idu pod Beograd, ne Lifestyle. Rubrika je odvojena od kategorije.",
            "sections": [{"name": c["name_sr"], "description": c["description"]} for c in cats if c["kind"] == "section"],
            "recent_topics": recent, "archive_titles": archive}
    res = run_agent("trend_intelligence", task=task, external=items, trigger=trigger, user_id=user_id, is_test=is_test,
                    task_kind="scan", knowledge_query="trendovi publika Cliché",
                    mock_context={"items": items, "categories": task["categories"], "date": task["date"], "count": count},
                    workflow_execution_id=execution_id)
    if is_test:
        return {"run_id": res.run_id, "preview": res.output, "fetched": fetched}
    cm = _cat_map()
    created = []
    urls = {i["url"]: i["id"] for i in items}
    for t in res.output.get("topics", []):
        cat = cm.get((t.get("category") or "").strip().lower())
        sec = cm.get((t.get("section") or "").strip().lower())
        cat = _refine_topic_category(cat, sec, t["headline"], cm)
        # only keep source URLs that actually came from the fetched data (no invented sources)
        srcs = [s for s in t.get("sources", []) if s.get("url") in urls]
        dup = dedupe.check(t["headline"])
        rd = t.get("recommended_date")
        try:
            rd = date.fromisoformat(rd) if rd else None
        except ValueError:
            rd = None
        row = db.one("""insert into topics(headline, category_id, section_id, angle, description, sources, relevance_score,
                        trend_score, seo_score, social_score, local_score, originality, originality_score, recommended_date,
                        est_cost_eur, duplicate_of, duplicate_score, run_id, is_test)
                        values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                     [t["headline"], cat["id"] if cat and cat["kind"] == "category" else None,
                      sec["id"] if sec and sec["kind"] == "section" else None, t.get("angle", ""), _with_brands(t),
                      _j(srcs), t.get("relevance_score"), t.get("trend_score"), t.get("seo_score"), t.get("social_score"),
                      t.get("local_score"), t.get("originality", ""), t.get("originality_score"), rd, t.get("est_cost_eur"),
                      (dup["match"] or {}).get("title") if dup["score"] >= 0.45 else None, dup["score"], res.run_id, res.simulated])
        for s in srcs:
            db.exec("update source_items set used_in_topic = %s where id = %s", [row["id"], urls[s["url"]]])
        created.append(str(row["id"]))
    db.audit("agent", "trend_intelligence", "topics.nominated", "agent_run", res.run_id, {"count": len(created)})
    return {"run_id": res.run_id, "topics": created, "simulated": res.simulated, "fetched": fetched}


def _with_brands(t: dict) -> str:
    """The brands a topic would present (owner 2026-12-15) travel in its description: the owner sees them when choosing
    and the writer gets them with the topic."""
    brands = [b.strip() for b in (t.get("brands") or []) if isinstance(b, str) and b.strip()][:8]
    d = (t.get("description") or "").strip()
    return d + ("\nBrendovi: " + ", ".join(brands) if brands else "")


# ======================================================================== 01 Editor-in-Chief
def daily_plan(*, plan_date: date | None = None, trigger: str = "workflow", user_id: str | None = None,
               is_test: bool = False, execution_id: str | None = None) -> dict:
    d = plan_date or today_local()
    # the weekly and monthly schedules call this same plan; a scheduled run on a day that already has a plan is
    # skipped, so Mondays and the 1st no longer get two or three plans (owner's review 2026-12-12)
    if trigger in ("workflow", "schedule") and not is_test and db.val(
            "select exists(select 1 from editorial_plans where period = 'day' and plan_date = %s)", [d]):
        return {"skipped": "plan za danas već postoji", "tasks": [], "recommended": []}
    topics = db.all("""select t.id::text, t.headline, c.name_sr category, s.name_sr section, t.angle, t.description,
                              t.relevance_score, t.trend_score, t.seo_score, t.social_score, t.local_score, t.originality_score,
                              t.duplicate_score, t.duplicate_of, t.recommended_date
                         from topics t left join categories c on c.id = t.category_id left join categories s on s.id = t.section_id
                        where t.status = 'nominated' and t.created_at > now() - interval '4 days'
                        order by t.created_at desc limit 60""")
    mix = db.all("""select c.name_sr category, c.target_share, count(a.id) last_7_days from categories c
                    left join categories leaf on leaf.id = c.id or (leaf.parent_id = c.id and leaf.target_share = 0)
                    left join articles a on a.category_id = leaf.id and a.created_at > now() - interval '7 days' and a.kind = 'article'
                    where c.kind = 'category' and (c.parent_id is null or c.target_share > 0)
                    group by c.name_sr, c.target_share, c.sort order by c.sort""")
    prod = db.setting("production", {})
    level = budget.status()["level"]
    per_day = int(prod.get("articles_per_day", 4))
    if level == "economy":
        per_day = max(1, per_day - 2)
    elif level in ("critical", "blocked"):
        per_day = 1 if level == "critical" else 0
    report = db.one("select summary, recommendations from reports order by created_at desc limit 1")
    backlog = db.all("select state::text, count(*) n from articles where state not in ('published','rejected') group by state")
    feedback = db.all("""select a.key agent, f.rating, f.comment from agent_feedback f join agents a on a.id = f.agent_id
                         where f.status = 'open' order by f.created_at desc limit 20""")
    from ..services import newsroom
    directives = newsroom.open_directives()     # instructions the owner gave the Editor-in-Chief at the newsroom table
    task = {"date": d.isoformat(), "articles_per_day": per_day, "budget_level": level, "category_mix": mix,
            "pipeline_backlog": backlog, "latest_growth_report": report, "owner_feedback": feedback,
            "publish_slots": db.setting("publish_slots", []),
            "owner_instructions": [x["text"] for x in directives]}
    res = run_agent("editor_in_chief", task=task, external=topics, trigger=trigger, user_id=user_id, is_test=is_test,
                    task_kind="daily_plan", priority=1, knowledge_query="urednička politika plan kategorije",
                    mock_context={**task, "topics": topics}, workflow_execution_id=execution_id)
    if is_test:
        return {"run_id": res.run_id, "preview": res.output}
    out = res.output
    valid_ids = {t["id"] for t in topics}
    tasks = []
    # Owner rules (2026-12-12, 2026-12-14): texts are written only for topics the owner picked; nobody else picks, no
    # setting turns automatic selection back on. The Editor-in-Chief (switched off on 14.12.) could only RECOMMEND.
    auto = False
    recommended = []
    with db.tx() as c:
        plan = c.execute("""insert into editorial_plans(period, plan_date, summary, notes, run_id, is_test)
                            values ('day', %s, %s, %s, %s, %s) returning id""",
                         [d, out.get("summary", ""), {"category_balance": out.get("category_balance_note"),
                                                      "bottlenecks": out.get("bottlenecks", []), "rejected": out.get("rejected", []),
                                                      "auto_select": auto},
                          res.run_id, res.simulated]).fetchone()
        for i, s in enumerate(out.get("selected", [])[:per_day]):
            if s["topic_id"] not in valid_ids:
                continue
            if not auto:
                c.execute("""update topics set decision_note = %s where id = %s and status = 'nominated'""",
                          ["Preporuka urednice: " + (s.get("reason") or ""), s["topic_id"]])
                recommended.append(s["topic_id"])
                continue
            t = c.execute("update topics set status = 'selected', decided_by_kind = 'agent', decision_note = %s where id = %s returning category_id, section_id",
                          [s.get("reason", ""), s["topic_id"]]).fetchone()
            slot = s.get("publish_slot") or "11:00"
            try:
                hh, mm = (int(x) for x in slot.split(":"))
            except ValueError:
                hh, mm = 11, 0
            due = datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ)
            tk = c.execute("""insert into tasks(plan_id, topic_id, agent_key, kind, category_id, brief, priority, due_at, is_test)
                              values (%s,%s,'content_writer','article',%s,%s,%s,%s,%s) returning id""",
                           [plan["id"], s["topic_id"], t["category_id"],
                            {"brief": s["brief"], "target_words": s.get("target_words", 475), "publish_slot": slot,
                             "section_id": str(t["section_id"]) if t["section_id"] else None},
                            s.get("priority", 3), due, res.simulated]).fetchone()
            tasks.append(str(tk["id"]))
        for r in out.get("rejected", []) if auto else []:   # without auto-select every topic stays for the owner
            if r["topic_id"] in valid_ids:
                c.execute("update topics set status = 'deferred', decided_by_kind = 'agent', decision_note = %s where id = %s and status = 'nominated'",
                          [r.get("reason", ""), r["topic_id"]])
        for p in out.get("instruction_proposals", []) or []:
            ag = c.execute("select id, active_version_id from agents where key = %s", [p["agent_key"]]).fetchone()
            if ag:
                base = c.execute("select instructions from agent_versions where id = %s", [ag["active_version_id"]]).fetchone()
                c.execute("""insert into instruction_proposals(agent_id, base_version_id, proposed_instructions, rationale, proposed_by_run)
                             values (%s,%s,%s,%s,%s)""",
                          [ag["id"], ag["active_version_id"], base["instructions"] + "\n\n# Predlog dopune\n" + p["proposal"],
                           p["rationale"], res.run_id])
    ensure_horoscope_task(d + timedelta(days=1))
    newsroom.close_directives([x["id"] for x in directives], str(plan["id"]))
    if recommended and not res.simulated:
        db.notify("Teme čekaju tvoj izbor", f"Vesna preporučuje {len(recommended)} od {len(topics)} predloženih tema. "
                  "Pisanje počinje tek kad ih izabereš.", "info", "/redakcija")
    return {"run_id": res.run_id, "plan_id": str(plan["id"]), "tasks": tasks, "recommended": recommended,
            "simulated": res.simulated}


def daily_horoscope_on() -> bool:
    """Owner 2026-12-15: the daily horoscope is switched off (Podešavanja → production.horoscope_daily)."""
    return bool((db.setting("production", {}) or {}).get("horoscope_daily", False))


def ensure_horoscope_task(day: date, period: str = "daily") -> str | None:
    if period == "daily" and not daily_horoscope_on():
        return None
    kind = f"horoscope_{period}"
    ex = db.one("select id from tasks where kind = %s and brief->>'date' = %s and status <> 'cancelled'", [kind, day.isoformat()])
    if ex:
        return None
    cat = db.one("select id from categories where slug = 'horoskop'")
    r = db.one("""insert into tasks(agent_key, kind, category_id, brief, priority, due_at)
                  values ('horoscope', %s, %s, %s, 1, %s) returning id""",
               [kind, cat["id"] if cat else None, {"date": day.isoformat(), "period": period},
                datetime(day.year, day.month, day.day, 6, 30, tzinfo=TZ)])
    return str(r["id"])


# ======================================================================== 03 Writer
def notify_when_all_ready() -> None:
    """Owner's rule: one message when every chosen topic is a finished package (text, visuals, social, time), not piece by piece."""
    busy = db.val("""select (select count(*) from articles where kind = 'article' and state in ('writing','qc_review','revision','visuals','social_prep'))
                          + (select count(*) from tasks where kind in ('article','revision') and status in ('pending','in_progress')
                             and (due_at is null or due_at <= now() + interval '18 hours'))""")
    if busy:
        return
    n = db.val("select count(*) from articles where state = 'awaiting_approval'")
    if n and not db.val("select exists(select 1 from notifications where title = 'Sve je spremno za pregled' and created_at > now() - interval '30 minutes')"):
        notify.send("Sve je spremno za pregled", f"{n} paket(a): tekst, vizuali, objave za mreže i predlog vremena. Otvori Redakciju ili Odobravanje.",
                    "info", "/redakcija" if db.val("select exists(select 1 from meetings where status in ('working','presentation'))") else "/approvals")


def internal_link_candidates(text: str, category: str | None, limit: int = 8) -> list[dict]:
    """Real cliche.rs posts (public archive) related by title, topped up with recent posts of the same category."""
    ensure_archive()
    rows = db.all("""select title, url, categories from wp_archive where not is_simulated and similarity(title, %s) > 0.08
                     order by similarity(title, %s) desc limit %s""", [text, text, limit])
    if len(rows) < limit and category:
        seen = {r["url"] for r in rows}
        rows += [r for r in db.all("""select title, url, categories from wp_archive where not is_simulated and %s = any(categories)
                                      order by published_at desc nulls last limit %s""", [category, limit]) if r["url"] not in seen]
    return [{"title": r["title"], "url": r["url"]} for r in rows[:limit]]


def ensure_archive() -> None:
    """Keep the read-only archive of existing posts fresh (weekly), so internal links point to real pages."""
    if not is_live("wp_archive"):
        return
    fresh = db.val("select count(*) >= 20 and max(imported_at) > now() - interval '7 days' from wp_archive where not is_simulated")
    if fresh:
        return
    try:
        from ..adapters.wordpress import import_archive
        import_archive()
    except Exception as e:  # the site being slow must not stop writing
        notify.send("Arhiva cliche.rs nije osvežena", str(e)[:200], "warning")


def with_source_excerpts(sources: list) -> list:
    """Add the fetched summary of each source, so writer and QC can check what the source actually says."""
    out = []
    for src in sources or []:
        if isinstance(src, dict) and src.get("url") and not src.get("excerpt"):
            it = db.one("select summary from source_items where url = %s order by fetched_at desc limit 1", [src["url"]])
            if it and it["summary"]:
                src = {**src, "excerpt": it["summary"][:1500]}
        out.append(src)
    return out


def write_article(task_id: str, *, trigger: str = "workflow", user_id: str | None = None, execution_id: str | None = None) -> dict:
    t = db.one("select * from tasks where id = %s", [task_id])
    topic = db.one("select * from topics where id = %s", [t["topic_id"]]) if t["topic_id"] else None
    if t["kind"] == "article" and not t["article_id"]:
        # Old selected topics/tasks and direct assignments also receive the narrower known local category.
        cid = topic_category_id({**(topic or {}), "category_id": t["category_id"],
                                 "headline": (topic or {}).get("headline") or (t["brief"] or {}).get("brief", "")})
        if cid != t["category_id"]:
            db.exec("update tasks set category_id = %s where id = %s", [cid, task_id])
            if topic:
                db.exec("update topics set category_id = %s where id = %s", [cid, topic["id"]])
            t["category_id"] = cid
    cat = db.one("""select c.*, p.slug parent_slug, p.name_sr parent_name from categories c
                     left join categories p on p.id = c.parent_id where c.id = %s""", [t["category_id"]]) if t["category_id"] else None
    article = db.one("select * from articles where id = %s", [t["article_id"]]) if t["article_id"] else None
    # Owner rules (2026-12-12, 2026-12-14), checked again right where writing starts, whatever started this call: a NEW
    # text is written only for a task the owner gave or a topic the owner picked. Revisions of existing texts go on.
    picked_by_owner = bool(topic and topic["decided_by_kind"] == "user" and db.val(
        "select role::text = 'owner' from app_users where id = %s", [topic["decided_by"]]))
    if t["kind"] == "article" and not article and not (t["assigned_by"] == "owner" and (not topic or picked_by_owner)):
        db.exec("""update tasks set status = 'cancelled', last_error = 'otkazano: temu nije izabrao vlasnik' where id = %s""",
                [task_id])
        return {"skipped": "temu nije izabrao vlasnik", "task_id": task_id}
    feedback, previous = [], None
    if article:
        prev = db.one("select * from article_versions where id = %s", [article["current_version_id"]])
        previous = {k: prev[k] for k in ("headline", "subtitle", "intro", "body_md", "seo_title", "meta_description", "slug")} if prev else None
        qr = db.one("select issues, summary from quality_reviews where article_version_id = %s order by created_at desc limit 1",
                    [article["current_version_id"]])
        if qr:
            feedback.append({"from": "quality_control", "summary": qr["summary"], "issues": qr["issues"]})
        for a in db.all("select comment from approvals where article_id = %s and decision = 'revision_requested' order by created_at desc limit 3", [article["id"]]):
            if (a["comment"] or "").strip():   # "Traži izmene" without a comment: the permanent rules apply (2026-12-25)
                feedback.append({"from": "owner", "comment": a["comment"]})
    links = internal_link_candidates(topic["headline"] if topic else t["brief"].get("brief", ""), cat["name_sr"] if cat else None)
    prod = db.setting("production", {}) or {}
    # owner 2026-12-15: most texts promote brands and their products, with links; the writer finds the pages on the web
    web = ({"max_calls": int(prod.get("writer_max_searches", 8)), "country": "RS", "context": "low"}
           if prod.get("writer_web_search", True) else None)
    task = {"date": today_local().isoformat(), "brief": t["brief"], "category": cat["name_sr"] if cat else None,
            "parent_category": cat.get("parent_name") if cat else None,
            "topic": {k: topic[k] for k in ("headline", "angle", "description")} if topic else None,
            "web_search": bool(web), "internal_link_candidates": links, "revision_feedback": feedback,
            "previous_version": previous}
    earlier: set[str] = set()       # pages the earlier version already used and checked (sources, product links)
    earlier_sources: set[str] = set()
    if previous and article:
        # owner 2026-12-25: „Traži izmene“ is a complete editorial revision by the permanent rules; her remark, when she
        # wrote one, comes first. Dušan's round after it only settles his remarks, so it searches less.
        rev, limits = revision.active(article), revision.cfg()
        by_owner = t["assigned_by"] == "owner"
        task["revision"] = {"kind": "kompletna urednička revizija" if by_owner else "dorada po primedbama kontrole kvaliteta",
                            "owner_comment": (rev or {}).get("comment", ""),
                            "rules": "odeljak „Revizija postojećeg teksta“ u instrukcijama"}
        if web:
            web["max_calls"] = min(web["max_calls"], limits["max_searches" if by_owner else "round_searches"])
            task["web_search"] = bool(web["max_calls"])
            web = web if web["max_calls"] else None
        prev_extra = prev["extra"] or {}
        task["previous_products"] = prev_extra.get("products", [])
        # owner 2026-12-21: a revision of an existing text keeps what was already researched. Its sources stay
        # sources even if the new search does not return them again, and a product link that worked before is not
        # dropped only because the site now refuses the check or answers late (a 404 still removes it).
        earlier_sources = {s["url"] for s in prev["sources"] or [] if isinstance(s, dict) and s.get("url")}
        earlier = earlier_sources | set(prev_extra.get("verified_links") or []) | {
            p[k] for p in prev_extra.get("products") or [] if isinstance(p, dict) for k in ("url", "shop_url") if p.get(k)}
    from ..services import shops   # owner 2026-12-25 (imported here: keeps the import block as it was)
    if shops.is_beauty((cat.get("parent_slug") or cat["slug"]) if cat else None, (topic or {}).get("headline", ""), t["brief"].get("brief", "")):
        # owner 2026-12-22/25: for beauty products, checked shops in Serbia before regional or global pages
        task["domestic_shops"] = shops.domestic_shops()
    external = with_source_excerpts(topic["sources"] if topic else [])
    db.exec("update tasks set status = 'in_progress', attempts = attempts + 1 where id = %s", [task_id])
    try:
        res = run_agent("content_writer", task=task, external=external, trigger=trigger, user_id=user_id, task_id=task_id,
                        task_kind="article", priority=t["priority"], knowledge_query=(topic or {}).get("headline", ""),
                        category_id=str(t["category_id"]) if t["category_id"] else None,
                        mock_context={"brief": t["brief"].get("brief", ""), "topic": topic, "category": cat["name_sr"] if cat else None,
                                      "sources": external, "feedback": feedback}, workflow_execution_id=execution_id,
                        # first draft of a task: if saving failed after a paid call, the retry reuses that text
                        idempotency_key=f"writer:{task_id}:{'revision' if article else 'draft'}", web_search=web)
    except (AgentUnavailable, budget.BudgetBlocked) as e:  # a limit, not a failure: the task waits for the next run
        db.exec("update tasks set status = 'pending', attempts = greatest(attempts - 1, 0), last_error = %s where id = %s",
                [str(e)[:500], task_id])
        raise
    except Exception as e:
        db.exec("update tasks set status = case when attempts >= 2 then 'failed' else 'pending' end, last_error = %s where id = %s",
                [str(e)[:500], task_id])
        raise
    o = res.output
    found = set((o.get("_web") or {}).get("sources") or []) | earlier
    found_n = {products.norm(u) for u in found}
    keep = {s.get("url") for s in external if isinstance(s, dict) and s.get("url")} | {x["url"] for x in links}
    report: dict = {}
    # owner 2026-12-25: subtitle and intro follow the same link rules as the body, so all three are checked together
    parts = [o.get("subtitle") or "", o.get("intro") or "", o["body_md"]]
    if res.simulated:   # test mode never opens outside pages
        prods, kept, link_notes = products.offline(o.get("products") or []), [], []
    else:
        whole, prods, kept, link_notes = products.verify(FIELD_BREAK.join(parts), o.get("products") or [], keep=keep, found=found,
                                                         media=images.media_hosts(), report=report,
                                                         comparison=shops.comparison_hosts())
        parts = whole.split(FIELD_BREAK)
    # owner 2026-12-25: what the reader sees has no domains in brackets, bare addresses, tracking parameters or repeated
    # links; every citation's record (source, sentence, check) stays here for Dušan, Nina and the owner
    shown, cites, tidied = products.tidy_visible(dict(zip(("subtitle", "intro", "body_md"), parts)), report.get("links"))
    body = shown["body_md"]
    kept = sorted({products.strip_tracking(u) for u in kept})
    for p in prods:
        p.update({k: products.strip_tracking(p[k]) for k in ("url", "shop_url") if p.get(k)})
    extra = {"products": prods, "verified_links": kept, "link_check": link_notes,
             "web_searches": (o.get("_web") or {}).get("searches", 0), "citations": cites,
             "link_summary": products.summary(prods, cites), "link_network": report.get("network"),
             **({"visible_cleanup": tidied} if tidied else {}),
             **({"recommendations_note": o["recommendations_note"][:400]} if o.get("recommendations_note") else {}),
             **({"article_format": o["article_format"]} if o.get("article_format") else {})}
    with db.tx() as c:
        if article and previous:
            now_ = c.execute("select current_version_id from articles where id = %s for update", [article["id"]]).fetchone()
            if now_["current_version_id"] != article["current_version_id"]:
                # she changed the text herself while Milica was writing: her version stays (owner 2026-12-25)
                c.execute("""update tasks set status = 'cancelled', last_error = 'tekst je u međuvremenu izmenjen; tvoja verzija ostaje'
                             where id = %s""", [task_id])
                return {"run_id": res.run_id, "article_id": str(article["id"]), "skipped": "newer version"}
        if not article:
            article = c.execute("""insert into articles(kind, title, category_id, section_id, topic_id, task_id, state, is_test)
                                   values ('article', %s, %s, %s, %s, %s, 'writing', %s) returning *""",
                                [o["headline"], t["category_id"], (t["brief"] or {}).get("section_id"), t["topic_id"], task_id,
                                 res.simulated]).fetchone()
            c.execute("update tasks set article_id = %s where id = %s", [article["id"], task_id])
            if t["topic_id"]:
                c.execute("update topics set status = 'used' where id = %s", [t["topic_id"]])
        else:
            if article["state"] in ("revision", "needs_human_decision", "failed"):
                c.execute("update articles set state = 'writing' where id = %s", [article["id"]])
        srcs = o.get("sources", [])
        allowed = {s.get("url") for s in external} | earlier_sources
        verified_sources = [s for s in srcs if s.get("url") in allowed or products.norm(s.get("url") or "") in found_n]
        c.execute("""insert into article_versions(article_id, version_no, author_kind, author_agent_key, run_id, headline, subtitle,
                     intro, body_md, category_id, tags, seo_title, meta_description, slug, sources, internal_links,
                     visual_brief, social_angle, extra, change_note)
                     values (%s, 0, 'agent', 'content_writer', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                  [article["id"], res.run_id, o["headline"], shown["subtitle"], shown["intro"], body,
                   t["category_id"], o.get("tags", [])[:12], o.get("seo_title", ""), o.get("meta_description", ""),
                   slugify(o.get("slug") or o["headline"]), _j(verified_sources), _j(o.get("internal_links", [])),
                   o.get("visual_brief", ""), o.get("social_angle", ""), _j(extra), o.get("revision_notes", "") or "Nacrt"])
        c.execute("update articles set state = 'qc_review' where id = %s", [article["id"]])
        c.execute("update tasks set status = 'done', last_error = null where id = %s", [task_id])
    return {"run_id": res.run_id, "article_id": str(article["id"]), "simulated": res.simulated}


FIELD_BREAK = "\n\n\x1e\n\n"     # between subtitle, intro and body while their links are checked together


def _j(x):
    from psycopg.types.json import Jsonb
    return Jsonb(x)


# ======================================================================== 04 Horoscope
PERIOD_SR = {"daily": "Dnevni", "weekly": "Nedeljni", "monthly": "Mesečni", "yearly": "Godišnji", "love": "Ljubavni"}
# Owner 2026-12-14: the weekly horoscope is humorous, built around a theme current on cliche.rs, with humorous AI visuals
# in one of three styles a week (rotated). Daily and monthly keep the elegant format.
WEEKLY_STYLES = ("zivotinje", "ilustracija", "ljudi")
MONTHS_SR = ["januar", "februar", "mart", "april", "maj", "jun", "jul", "avgust", "septembar", "oktobar", "novembar", "decembar"]
MAX_SIGN_VISUALS = 3     # cover + 3 sign cards + 6 cards with all signs = 10, Instagram's carousel limit


def _horoscope_body(o: dict, signs: list[dict], weekly: bool = False) -> str:
    if weekly:
        return _horoscope_weekly_body(o, signs)
    names = {s["key"]: s["name_sr"] for s in signs}
    return (o.get("astro_context") or "") + "\n\n" + "\n\n".join(
        _sign_section(names[k], v, None) for k, v in o["signs"].items() if k in names) + f"\n\n---\n\n*{o['disclaimer']}*"


ALL_SIGNS_HEADING = "## Svih 12 znakova ove nedelje"
RELATED_LINE = re.compile(r"^Inspiracija za ovu nedelju: .*$", re.M)


def _sign_section(name: str, v: dict, theme: str | None) -> str:
    """One sign of the text; theme = the weekly theme's title, None for the daily and monthly horoscope."""
    if theme is None:
        return (f"## {name}\n\n**Opšte:** {v['general']}\n\n**Ljubav:** {v['love']}\n\n**Posao:** {v['career']}\n\n"
                f"**Blagostanje:** {v['wellbeing']}\n\n*{v['inspiration']}*")
    take = f"\n\n**{theme}:** {v['theme_take']}" if v.get("theme_take") else ""
    return f"### {name}\n\n{v.get('general', '')}{take}\n\n*{v.get('punchline', '')}*"


def _related_line(th: dict) -> str:
    return f"Inspiracija za ovu nedelju: [{th.get('site_topic') or 'pročitaj na Cliché'}]({th['related_url']})" if th.get("related_url") else ""


def _spotlight_block(o: dict, names: dict) -> list[str]:
    return [f"## {(o.get('theme') or {}).get('title') or 'U fokusu ove nedelje'}"] + [
        f"### {_spotlight_heading(names, s)}\n\n{s.get('text', '')}" for s in o["spotlight"] if s.get("sign") in names]


def _spotlight_heading(names: dict, s: dict) -> str:
    return f"{names.get(s['sign'], s['sign'])}: {s.get('title', '').strip()}".rstrip(": ")


def _horoscope_weekly_body(o: dict, signs: list[dict]) -> str:
    """Theme first (the signs in focus), then every sign with its take on the theme and a punchline."""
    names = {s["key"]: s["name_sr"] for s in signs}
    th = o.get("theme") or {}
    parts = [o.get("astro_context") or ""]
    if o.get("spotlight"):
        parts += _spotlight_block(o, names)
    parts.append(ALL_SIGNS_HEADING)
    parts += [_sign_section(names[k], v, th.get("title", "Tema nedelje")) for k, v in o["signs"].items() if k in names]
    parts.append(_related_line(th))
    return "\n\n".join(p for p in parts if p.strip()) + f"\n\n---\n\n*{o['disclaimer']}*"


# The text of a horoscope is what stands in body_md: „Izmeni tekst“ changes it and not the fields it was made from. A
# revision therefore works on the text itself (independent review of PR 47, point 1).
def _horoscope_parts(body: str, names: dict, weekly: bool) -> tuple[list[str], str, dict[str, int], int | None]:
    """(sections, ending, sign key -> its section, the section that opens "all signs"). Joined, they are the same text."""
    chunks = re.split(r"(?m)^(?=#{2,3} )", body)
    m = RELATED_LINE.search(chunks[-1]) or re.search(r"(?m)^---\s*$", chunks[-1])
    tail = ""
    if m:
        chunks[-1], tail = chunks[-1][:m.start()], chunks[-1][m.start():]
    head = [c.split("\n", 1)[0].strip() for c in chunks]
    # a sign in focus may carry the bare name too, so in a weekly text the last section with that name is the sign's own
    at = {k: max(i for i, x in enumerate(head) if x.lstrip("# ") == n) for k, n in names.items() if any(x.lstrip("# ") == n for x in head)}
    whole = None
    if weekly:
        whole = next((i for i, x in enumerate(head) if x == ALL_SIGNS_HEADING), None)
        if whole is None and at:   # she renamed it: the last large heading before the first sign
            whole = max((i for i, x in enumerate(head) if x.startswith("## ") and i < min(at.values())), default=None)
    return chunks, tail, at, whole


def _signs_as_written(ex: dict, body: str, names: dict, weekly: bool) -> dict:
    """The signs with the words that stand in the text now; what can't be recognised keeps its recorded value."""
    chunks, _, at, _ = _horoscope_parts(body, names, weekly)
    out = {}
    for k, v in ex["signs"].items():
        paras = [p.strip() for p in chunks[at[k]].split("\n\n")[1:] if p.strip()] if k in at else []
        if not paras:
            out[k] = v
            continue
        labels = {f"**{(ex.get('theme') or {}).get('title', 'Tema nedelje')}:**": "theme_take"} if weekly else \
            {"**Opšte:**": "general", "**Ljubav:**": "love", "**Posao:**": "career", "**Blagostanje:**": "wellbeing"}
        last, found, field = "punchline" if weekly else "inspiration", {}, "general"
        for p in paras:
            if m := re.fullmatch(r"\*([^*].*?)\*", p, re.S):
                found.setdefault(last, []).append(m.group(1))
                continue
            label = next((x for x in labels if p.startswith(x)), None)
            field = labels[label] if label else "general" if weekly else field
            found.setdefault(field, []).append(p[len(label):].strip() if label else p)
        out[k] = {**v, **{f: "\n\n".join(x) for f, x in found.items()}}
    return out


def _revised_body(body: str, old: dict, new: dict, changed: set, names: dict, weekly: bool) -> tuple[str, list[str]]:
    """Only the sections named as changed are written again; every other word stays as it stands, hers included. Returns
    the text and the parts that have no place in it any more (she removed or renamed them), which are not put back."""
    chunks, tail, at, whole = _horoscope_parts(body, names, weekly)
    title = (new.get("theme") or {}).get("title", "Tema nedelje") if weekly else None
    was = (old.get("theme") or {}).get("title", "Tema nedelje") if weekly else None
    missing = [names[k] for k in names if k in changed and k not in at]
    for k, i in at.items():
        if k in changed:
            chunks[i] = _sign_section(names[k], new["signs"][k], title) + "\n\n"
        elif title != was:
            chunks[i] = chunks[i].replace(f"**{was}:**", f"**{title}:**")
    if weekly and "theme" in changed:
        line = _related_line(new.get("theme") or {})
        if RELATED_LINE.search(tail):
            tail = RELATED_LINE.sub(lambda _: line, tail, count=1).lstrip("\n")
        elif line:
            tail = f"{line}\n\n{tail}"
    if weekly and changed & {"theme", "spotlight"} and new.get("spotlight"):
        first = next((i for i, c in enumerate(chunks[:whole]) if c.startswith("## ")), whole) if whole is not None else None
        if first is None:
            missing.append("znakovi u fokusu")
        elif "spotlight" in changed:
            chunks[first:whole] = [x + "\n\n" for x in _spotlight_block(new, names)]
        elif first < whole:
            chunks[first] = f"## {title}\n" + (chunks[first].split("\n", 1) + [""])[1]
    text = "".join(chunks)
    return (text.rstrip("\n") + "\n\n" + tail if tail else text), missing


def _site_topics(day: date) -> list[dict]:
    """What cliche.rs is about right now, for the weekly theme: the most-read pages of the last 7 days (GA4), the newest
    published posts, texts in production and the topics the owner picked in the last two weeks. Titles only."""
    since = day - timedelta(days=14)
    out: list[dict] = []
    for r in db.all("""select coalesce(max(w.title), m.dimension_value) title, max(w.url) url, sum(m.value) views
                       from analytics_metrics m left join wp_archive w on not w.is_simulated and w.url like '%%' || m.dimension_value
                       where m.source = 'ga4' and m.metric = 'pageviews' and m.dimension = 'page' and not m.is_simulated
                         and m.date >= %s and length(m.dimension_value) > 1
                       group by m.dimension_value order by views desc limit 8""", [day - timedelta(days=10)]):
        out.append({"kind": "najčitanije", "title": r["title"], "url": r["url"]})
    for r in db.all("""select title, url, categories from wp_archive where not is_simulated and published_at >= %s
                       order by published_at desc limit 10""", [since]):
        out.append({"kind": "objavljeno", "title": r["title"], "url": r["url"], "categories": r["categories"]})
    for r in db.all("""select v.headline title, c.name_sr category from articles a join article_versions v on v.id = a.current_version_id
                       left join categories c on c.id = a.category_id
                       where a.kind = 'article' and not a.is_test and a.created_at >= %s and a.state not in ('rejected', 'failed')
                       order by a.created_at desc limit 10""", [since]):
        out.append({"kind": "u pripremi", "title": r["title"], "category": r["category"]})
    for r in db.all("""select t.headline title, c.name_sr category from topics t left join categories c on c.id = t.category_id
                       where t.status in ('selected', 'used') and not t.is_test and t.created_at >= %s
                       order by t.created_at desc limit 8""", [since]):
        out.append({"kind": "izabrana tema", "title": r["title"], "category": r["category"]})
    return out


def _recent_weekly() -> list[dict]:
    return db.all("""select v.extra->'theme'->>'title' theme, v.extra->>'visual_style' style from articles a
                     join article_versions v on v.id = a.current_version_id
                     where a.kind = 'horoscope' and v.extra->>'period' = 'weekly' and v.extra ? 'theme'
                     order by a.created_at desc limit 6""")


def _clean_weekly(o: dict, site: list[dict]) -> dict:
    """Keep only what the Studio can use: a cliche.rs link the agent was given, valid signs, one cover and at most
    MAX_SIGN_VISUALS sign images (one per sign)."""
    th = dict(o.get("theme") or {})
    urls = {t.get("url") for t in site if t.get("url")}
    if th.get("related_url") not in urls:
        th.pop("related_url", None)
    spot = [s for s in (o.get("spotlight") or []) if isinstance(s, dict) and s.get("sign") in o.get("signs", {})][:4]
    cover, signs_v, seen = None, [], set()
    for vis in o.get("visuals") or []:
        if not isinstance(vis, dict) or not vis.get("image_prompt"):
            continue
        if vis.get("slot") == "cover" and cover is None:
            cover = vis
        elif vis.get("slot") == "sign" and vis.get("sign") in o.get("signs", {}) and vis["sign"] not in seen \
                and len(signs_v) < MAX_SIGN_VISUALS:
            seen.add(vis["sign"])
            signs_v.append(vis)
    if cover is None and signs_v:   # the first image becomes the cover rather than leaving the card without a photo
        cover = {**signs_v.pop(0), "slot": "cover"}
    style = o.get("visual_style") if o.get("visual_style") in WEEKLY_STYLES else WEEKLY_STYLES[0]
    return {**o, "theme": th, "spotlight": spot, "visuals": ([cover] if cover else []) + signs_v, "visual_style": style}


def produce_horoscope(period: str, day: date, *, task_id: str | None = None, trigger: str = "workflow",
                      user_id: str | None = None, force: bool = False, is_test: bool = False,
                      execution_id: str | None = None, revision_of: dict | None = None) -> dict:
    existing = db.one("""select a.id from articles a join article_versions v on v.id = a.current_version_id
                         where a.kind = 'horoscope' and v.extra->>'period' = %s and v.extra->>'date' = %s
                           and a.state <> 'rejected'""", [period, day.isoformat()])
    if existing and not force and not is_test:
        return {"article_id": str(existing["id"]), "skipped": "exists"}
    eph = ephemeris.for_day(day)
    recent = db.all("""select v.extra->'signs'->'ovan'->>'general' g from articles a join article_versions v on v.id = a.current_version_id
                       where a.kind = 'horoscope' order by a.created_at desc limit 14""")
    signs = db.all("select key, name_sr, date_range, element, modality, ruler, traits from zodiac_signs order by ord")
    task = {"period": period, "date": day.isoformat(), "label": PERIOD_SR.get(period, period), "signs_reference": signs,
            "ephemeris": eph, "avoid_repeating": [r["g"] for r in recent if r["g"]]}
    weekly = period == "weekly"
    site: list[dict] = []
    if weekly:   # owner 2026-12-14: humorous, themed on what is current on cliche.rs (the site topics come as data)
        site = _site_topics(day)
        prev = _recent_weekly()
        last = prev[0]["style"] if prev and prev[0]["style"] in WEEKLY_STYLES else WEEKLY_STYLES[-1]
        task.update({"format": "šaljivi tematski nedeljni horoskop", "week": f"{day.isoformat()} – {(day + timedelta(days=6)).isoformat()}",
                     "month": MONTHS_SR[day.month - 1], "recent_weekly": prev,
                     "visual_style_suggestion": WEEKLY_STYLES[(WEEKLY_STYLES.index(last) + 1) % len(WEEKLY_STYLES)],
                     "max_sign_visuals": MAX_SIGN_VISUALS})
    if revision_of:   # owner 2026-12-25: a revision improves the horoscope that exists, it does not write another one
        task["revision"] = revision_of
        if url := (revision_of["previous"].get("theme") or {}).get("related_url"):
            site = site + [{"kind": "tema prethodne verzije", "title": "", "url": url}]
    res = run_agent("horoscope", task=task, external=site or None, trigger=trigger, user_id=user_id, is_test=is_test, task_id=task_id,
                    task_kind="horoscope_daily" if period == "daily" else "horoscope", priority=1,
                    knowledge_query="horoskop ton", mock_context={"period": period, "date": day.isoformat(), "ephemeris": eph, "site_topics": site,
                                                                "revision": revision_of},
                    idempotency_key=f"horoscope-revision:{revision_of['id']}" if revision_of else
                    None if (force or is_test) else f"horoscope:{period}:{day.isoformat()}",
                    workflow_execution_id=execution_id,
                    schema_override=horoscope_revision(HOROSCOPE_WEEKLY if weekly else HOROSCOPE) if revision_of
                    else HOROSCOPE_WEEKLY if weekly else None)
    o = _clean_weekly(res.output, site) if weekly else res.output
    if is_test:
        return {"run_id": res.run_id, "preview": o}
    body = _horoscope_body(o, signs, weekly)
    cat = db.one("select id from categories where slug = 'horoskop'")
    extra = {"period": period, "date": day.isoformat(), "signs": o["signs"], "disclaimer": o["disclaimer"],
             "ephemeris": {"moon": eph["moon"], "retrograde": eph["retrograde"], "upcoming": eph["upcoming_moon_phases"]}}
    if weekly:
        extra.update({k: o.get(k) for k in ("theme", "spotlight", "visual_style", "visuals")})
    with db.tx() as c:
        a = c.execute("""insert into articles(kind, title, category_id, task_id, state, is_test)
                         values ('horoscope', %s, %s, %s, 'writing', %s) returning id""",
                      [o["headline"], cat["id"] if cat else None, task_id, res.simulated]).fetchone()
        c.execute("""insert into article_versions(article_id, version_no, author_kind, author_agent_key, run_id, headline, intro,
                     body_md, category_id, tags, seo_title, meta_description, slug, extra, social_angle, visual_brief)
                     values (%s,0,'agent','horoscope',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  [a["id"], res.run_id, o["headline"], o.get("intro", ""), body, cat["id"] if cat else None,
                   ["horoskop", PERIOD_SR.get(period, "").lower()], o.get("seo_title") or o["headline"][:60],
                   o.get("meta_description", ""), slugify(o.get("slug") or o["headline"]), _j(extra),
                   o.get("social_teaser", ""),
                   f"Šaljivi nedeljni horoskop, tema: {o['theme'].get('title', '')}" if weekly else "Horoskop kartice po znacima"])
        c.execute("update articles set state = 'qc_review' where id = %s", [a["id"]])
        if task_id:
            c.execute("update tasks set status = 'done', article_id = %s where id = %s", [a["id"], task_id])
    return {"run_id": res.run_id, "article_id": str(a["id"]), "simulated": res.simulated}


# ======================================================================== 05 QC
LINK_ISSUE_TYPES = {"link", "linkovi", "link proizvoda", "linkovi proizvoda", "product_link", "product link"}
# words of a link problem: the page, its address, what it answers, which product or variant it shows
LINK_WORDS = ("link", "url", "adres", "stranic", "404", "410", "403", "429", "preusmer", "ne otvara", "ne radi",
              "nedostup", "varijant", "nijans", "prodavnic", "naslovn", "kategorij", "vodi na", "otvara")
# words that make a "link" issue look like a factual, health, price or legal claim in the TEXT (owner 2026-12-19:
# in doubt the recommendation stays as Dušan gave it; it is never softened quietly)
CLAIM_WORDS = ("zdrav", "leci", "lecenj", "lek ", "lekov", "terap", "bolest", "ekcem", "akn", "dermat", "klinick",
               "istrazivanj", "studij", "netacn", "tvrdnj", "tvrdi", "cena", "cene", "cenu", "popust", "akcij", "dostupn",
               "ovlasc", "distribut", "partner", "sastav", "sadrz", "procen", "citat", "izjav", "garant", "kleveta",
               "sponzor", "placen", "health", "cure", "claim", "price", "discount")


def _row_key(it: dict) -> str:
    return products.norm(products.mask(str(it.get("link") or ""))) if it.get("link") else ""


def link_review(prods: list, qc_items: list, reviewed_at: str = "") -> list[dict]:
    """One row per LINK (official page, shop) and one per product without a link: Studio's status, Dušan's status and
    note, and the status shown, always the lower of the two (owner 2026-12-18/19). Dušan's rating is tied to a link by
    its address; a rating without an address is used only when the product has exactly one link and one rating.
    A rating that fits no link is kept as its own row and never shows better than "nije_provereno"."""
    items = [it for it in qc_items if isinstance(it, dict) and it.get("product")]
    used: set[int] = set()
    rows: list[dict] = []

    def named(it: dict, keys: set[str]) -> bool:
        k = product_match.fold(it["product"])
        return bool(k) and (k in keys or any(x and (x in k or k in x) for x in keys))

    def row(label: str, rec: dict | None, studio: str, it: dict | None) -> dict:
        dusan = it.get("status") if it and it.get("status") in products.LINK_STATUSES else ""
        return {"product": label, "role": (rec or {}).get("role", ""), "url": (rec or {}).get("url", ""), "studio": studio,
                "title": str((rec or {}).get("title") or "")[:160],
                "dusan": dusan, "dusan_note": str((it or {}).get("note") or "")[:300], "reviewed_at": reviewed_at,
                "shown": products.lower(studio, dusan) if dusan else studio}

    for p in prods:
        if not isinstance(p, dict):
            continue
        label = f"{p.get('brand') or ''} {p.get('name') or ''}".strip()
        keys = {product_match.fold(label), product_match.fold(p.get("name") or "")}
        mine = [i for i, it in enumerate(items) if i not in used and named(it, keys)]
        recs = [r for r in p.get("links") or [] if isinstance(r, dict)]
        if not recs:
            i = mine[0] if mine else None
            if i is not None:
                used.add(i)
            rows.append(row(label, None, p.get("status") or "bez_linka", items[i] if i is not None else None))
            continue
        for rec in recs:
            key = products.norm(rec.get("url") or "")
            i = next((i for i in mine if i not in used and _row_key(items[i]) == key), None)
            if i is None and len(recs) == 1:
                i = next((i for i in mine if i not in used and not items[i].get("link")), None)
            if i is not None:
                used.add(i)
            rows.append(row(label, rec, rec.get("status") or "nije_provereno", items[i] if i is not None else None))
    for i, it in enumerate(items):
        if i not in used and it.get("status") in products.LINK_STATUSES:
            rows.append({**row(str(it["product"])[:120], {"url": products.mask(str(it.get("link") or ""))}, "", it),
                         "unmatched": True, "shown": products.lower("nije_provereno", it["status"])})
    return rows


# The only words a purely technical link problem needs (folded: no accents). Owner 2026-12-19, second review: a "link"
# issue becomes a warning instead of a paid revision ONLY when every word of it is one of these, a word of the product's
# name (Milica's record) or of the site's name. Never words of the outside page (title, address path). Any other word ("izaziva osip", "kaže da leči") means
# Studio cannot be sure it is only a technical link problem, and Dušan's recommendation stays.
TECH_WORDS = set("""
link linka linku linkom linkovi linkova linkove url urla adresa adresu adrese adresi stranica stranicu stranice stranici
strana stranu vodi vode vodio odvodi na ka za je su se ne nije nisu i ili a da u o sa s od do iz po pre posle kod uz
ovaj ova ovo ovu ovog ovom taj ta to tu tog tom koji koja koje koju kojoj kao bez samo umesto vec jos tek
drugu drugi druga drugo drugom drugog drugoj drugacij drugaciju drugaciji drugacija drugacije pogresan pogresnu pogresna
pogresno pogresnog pogresnom pogresne proizvod proizvoda proizvodu proizvodom proizvode varijanta varijantu varijante
varijanti nijansa nijansu nijanse nijansi velicina velicinu zapremina zapreminu pakovanje verzija verziju verzije model
modela modelu prodavnica prodavnicu prodavnice prodavnici zvanicna zvanicnu zvanicni zvanicnoj zvanican brend brenda
naslovnu naslovna naslovnoj pocetnu pocetna kategoriju kategorija kategoriji preusmerava preusmeren preusmerena
preusmerenje otvara otvori otvoriti otvaraju radi rade postoji postoje nedostupan nedostupna nedostupno nedostupnu
nepotvrdjena nepotvrdjen nepotvrdjeno potvrdjena potvrdjen potvrdjeno potvrditi potvrdi potvrdjuje proveren provereno
proveriti proveri proverava proverena zameni zameniti zamenite zamenu ukloni ukloniti uklonite dodaj dodati dodajte
staviti stavi ispravan ispravnu ispravna ispravno tacan tacnu tacna tacno odgovarajuci odgovarajucu direktan direktnu
direktno greska greske gresku http https www html prikazuje prikazana pokazuje navodi naveden navedena navedenu
srbiju srbija srbiji globalnu globalna regionalnu regionalna mora treba trebalo moze bi bio bila nadjen nadjena pronadjen
pronadjena nema ima imaju error not found ok status ga njega njim njemu stranicom zvanicnom prodavnicom adresom
naslovnom kategorijom varijantom nijansom isti ista isto istu istom iste neki neka neku nekom novi nova novu novom
ispravnim ispravnom tacnim tacnom direktnim direktnom linkom vise manje sada sad
""".split())


STUDIO_BROKEN = ("nedostupan_link", "pogresan_proizvod")   # Studio's OWN check found the link technically wrong


def link_issue_decision(issues: list, rows: list[dict]) -> tuple[str, list[str]]:
    """("hold", []) or ("keep", reasons). Owner 2026-12-19, round 4: Dušan's recommendation is NEVER changed from his
    words. "hold" only means the paid revision is not started by itself: Dušan's "revise" stays recorded and shown, and
    the owner decides. It needs Studio's own evidence: EVERY medium/high issue is typed "link" AND points (by the
    product's name from Milica's record or the site's name) to a link that Studio's own check found unavailable or
    leading to another product. Words can only ADD doubt (a claim, a word that is not technical): never remove it.
    Anything else ("keep"): the existing control decides, the paid revision runs as before."""
    serious = [i for i in issues if isinstance(i, dict) and i.get("severity") in ("medium", "high")]
    if not serious:
        return "keep", []
    broken = [r for r in rows if r.get("role") and r.get("studio") in STUDIO_BROKEN]
    bad = {n for n in (product_match.fold(r["product"]) for r in broken) if len(n) >= 3}
    hosts = {(r.get("url") or "").split("/")[2].removeprefix("www.") for r in broken if (r.get("url") or "").count("/") >= 2}
    # only Studio's own words count: the product's name from Milica's record and the site's name (host). The page title
    # and the address path come from the outside page, so they are never proof that a remark is only technical
    known = set(TECH_WORDS)
    for r in broken:
        known |= set(product_match.fold(str(r["product"])).split())
    for h in hosts:
        known |= set(product_match.fold(h.replace(".", " ").replace("-", " ")).split())
    doubts: list[str] = []
    for i in serious:
        raw = " ".join(str(i.get(k) or "") for k in ("location", "problem", "suggestion"))
        about = " " + product_match.fold(raw) + " "
        if product_match.fold(str(i.get("type") or "")) not in LINK_ISSUE_TYPES:
            return "keep", []          # an ordinary serious problem (also in a mixed list): the existing control decides
        claim = [w.strip() for w in CLAIM_WORDS if re.search(r"(?<![a-z0-9])" + re.escape(w), about)] + (["%"] if "%" in raw else [])
        words = set(product_match.fold(re.sub(r"https?://\S+", " ", raw)).split())
        other = sorted(w for w in words if w not in known and not w.isdigit() and len(w) > 1)
        if not (any(n in about for n in bad) or any(h and h in raw.lower() for h in hosts)):
            doubts.append(f"„{raw[:120]}“ je označeno kao link, ali se ne odnosi na link koji je Studio sam utvrdio kao "
                          f"neispravan")
        elif claim:
            doubts.append(f"„{raw[:120]}“ je označeno kao link, ali pominje tvrdnju u tekstu ({', '.join(claim[:3])})")
        elif not any(re.search(r"(?<![a-z0-9])" + re.escape(w), about) for w in LINK_WORDS):
            doubts.append(f"„{raw[:120]}“ je označeno kao link, ali ne opisuje problem linka")
        elif other:
            doubts.append(f"„{raw[:120]}“ je označeno kao link, ali sadrži opis koji nije samo tehnički ({', '.join(other[:4])})")
    return ("keep", doubts) if doubts else ("hold", [])


def only_link_issues(issues: list, review_items: list) -> bool:
    return link_issue_decision(issues, review_items)[0] == "hold"

def review(article_id: str, *, trigger: str = "workflow", user_id: str | None = None, deterministic_only: bool = False,
           execution_id: str | None = None) -> dict:
    a = db.one("select * from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    sec = db.one("select slug from categories where id = %s", [a["section_id"]]) if a["section_id"] else None
    vd = {**v, "section_slug": sec["slug"] if sec else None}
    det = checks.run(vd, a["kind"])
    if deterministic_only:
        blocking = checks.blocking(det)
        db.exec("""insert into quality_reviews(article_version_id, deterministic_checks, risk_level, recommendation, blocking, summary)
                   values (%s,%s,%s,%s,%s,%s)""",
                [v["id"], det, "high" if blocking else "low", "revise" if blocking else "pass", blocking,
                 "Automatske provere posle izmene vlasnika."])
        return {"recommendation": "revise" if blocking else "pass", "checks": det}
    payload = {k: v[k] for k in ("headline", "subtitle", "intro", "body_md", "tags", "seo_title", "meta_description", "slug")}
    payload["kind"] = a["kind"]
    if (v["extra"] or {}).get("article_format"):   # owner 2026-12-21: Dušan judges structure and length by the kind of text
        payload["article_format"] = v["extra"]["article_format"]
    topic = db.one("select headline from topics where id = %s", [a["topic_id"]]) if a.get("topic_id") else None
    qc_cat = db.val("select name_sr from categories where id = %s", [a["category_id"]]) if a.get("category_id") else None
    payload["internal_link_candidates"] = internal_link_candidates((topic or {}).get("headline") or v["headline"], qc_cat)
    payload["sources_with_excerpts"] = with_source_excerpts(v["sources"] or [])
    if a["kind"] == "article":
        # owner 2026-12-18: Dušan sees each product's links and what Studio found on their pages, and the citations
        ex = v["extra"] or {}
        payload["product_checks"] = [{k: p.get(k) for k in ("brand", "name", "product_type", "variant", "link_kind",
                                                             "link_status", "no_link_reason", "status", "links") if p.get(k)}
                                     for p in ex.get("products") or [] if isinstance(p, dict)]
        payload["citations"] = [{k: c[k] for k in ("domain", "url", "sentence", "paragraph", "maybe_redundant")}
                                for c in ex.get("citations") or [] if not c.get("removed_repeat")]
        # sources taken out of the visible text (owner 2026-12-25): still the evidence for the sentence they stood in
        for x, c in zip(payload["citations"], [c for c in ex.get("citations") or [] if not c.get("removed_repeat")]):
            x["in_text"] = not c.get("removed_display")
        if ex.get("recommendations_note"):
            payload["recommendations_note"] = ex["recommendations_note"]
    rev = revision.active(a)
    before = None
    if v["author_kind"] == "agent" and v["version_no"] > 1:
        # owner 2026-12-25: Dušan compares with the text before the revision and says whether it is really better
        before = db.one("""select headline, subtitle, intro, body_md from article_versions
                           where article_id = %s and (id = %s or (%s::uuid is null and version_no < %s))
                           order by version_no desc limit 1""",
                        [article_id, (rev or {}).get("from_version_id"), (rev or {}).get("from_version_id"), v["version_no"]])
    note = ("Ocene daj na skali 0–100. Interni linkovi smeju biti samo iz internal_link_candidates; "
            "ako lista postoji a tekst nema link, predloži konkretan link iz nje.")
    if a["kind"] == "horoscope" and (v["extra"] or {}).get("period") == "weekly":
        # owner 2026-12-14: the weekly horoscope is meant to be funny; QC judges the humour and its taste, not seriousness
        note += (" Ovo je nedeljni horoskop koji je namerno šaljiv i tematski (odluka vlasnika): ocenjuj da li je duhovit, "
                 "sa ukusom i bez uvreda, a ne traži ozbiljan ton. Šale ne smeju da se rugaju izgledu, zdravlju, grupama ljudi "
                 "ni stvarnim osobama.")
    res = run_agent("quality_control", task={"article": payload,
                                             "automatic_checks_failed": [d for d in det if not d["ok"]],
                                             "note": note,
                                             **({"previous_version": before, "owner_comment": (rev or {}).get("comment", "")}
                                                if before else {}),
                                             "revision_count": a["revision_count"]},
                    external=v["sources"], trigger=trigger, user_id=user_id, task_kind="qc", priority=2,
                    knowledge_query="pravopis stil Cliché", mock_context={"version": payload, "checks": det},
                    category_id=str(a["category_id"]) if a["category_id"] else None, workflow_execution_id=execution_id)
    o = res.output
    sc = {k: v_ for k, v_ in (o.get("scores") or {}).items() if isinstance(v_, (int, float))}
    if sc and max(sc.values()) <= 10:  # some answers use 1-10; the Studio shows 0-100
        o["scores"] = {k: int(round(v_ * 10)) for k, v_ in sc.items()}
    blocking = checks.blocking(det) or o["recommendation"] == "reject"
    rec = o["recommendation"]
    if checks.blocking(det) and rec == "pass":
        rec = "revise"
    link_meta = {}
    hold = False
    if a["kind"] == "article":
        now = datetime.now(timezone.utc).isoformat()
        review_items = link_review((v["extra"] or {}).get("products") or [], o.get("product_review") or [], now)
        link_meta["product_review"] = {"version_id": str(v["id"]), "reviewed_at": now, "items": review_items}
        # owner 2026-12-19: a problem with a product link alone never starts a paid revision; any other medium or high
        # problem (facts, health claims, invented quotes, legal, unlabelled paid content, language) still does, and in
        # doubt Dušan's recommendation stays as he gave it, with the reason shown to the owner
        if rec == "revise" and not checks.blocking(det):
            decision, doubts = link_issue_decision(o.get("issues") or [], review_items)
            if decision == "hold":
                hold = True
                link_meta["qc_link_note"] = ("Dušan preporučuje doradu (revise) i ta preporuka ostaje. Svi njegovi ozbiljni "
                                             "nalazi odnose se na linkove koje je i Studio utvrdio kao neispravne, pa plaćena "
                                             "dorada nije pokrenuta sama (pravilo vlasnika); odluka je tvoja: „Traži izmene“ "
                                             "ili ispravka kroz „Izmeni tekst“. Pogledaj „Brendovi i proizvodi u tekstu“.")
            elif doubts:
                link_meta["qc_link_note"] = ("Preporuka kontrole je zadržana i dorada ide: " + "; ".join(doubts[:3]) + ".")
    if before and isinstance(o.get("revision_review"), dict):
        link_meta["revision_review"] = {**o["revision_review"], "version_id": str(v["id"])}
    # owner 2026-12-25: small remarks alone never start another paid round; Dušan's "revise" is recorded and shown
    if rec == "revise" and not hold and not checks.blocking(det) and \
            not any(isinstance(i, dict) and i.get("severity") in ("medium", "high") for i in o.get("issues") or []):
        hold = True
        link_meta["qc_note"] = "Dušan ima samo sitne primedbe, pa plaćena dorada nije pokrenuta sama: " + (o.get("summary") or "")
    serious = "; ".join(str(i.get("problem") or "")[:200] for i in o.get("issues") or [] if isinstance(i, dict) and i.get("severity") == "high")
    # a revision she asked for goes back to Milica at most auto_rounds times; a first draft keeps qc_max_revisions
    max_rev = int(db.setting("qc_max_revisions", 2))
    again = rev["rounds"] < revision.cfg()["auto_rounds"] if rev else a["revision_count"] < max_rev
    with db.tx() as c:
        c.execute("""insert into quality_reviews(article_version_id, run_id, scores, issues, deterministic_checks, risk_level,
                     recommendation, blocking, summary) values (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  [v["id"], res.run_id, _j(o.get("scores", {})), _j(o.get("issues", [])), _j(det), o["risk_level"], rec,
                   blocking, o.get("summary", "")])
        if link_meta:
            c.execute("update articles set meta = (meta - 'qc_link_note') || %s where id = %s", [_j(link_meta), article_id])
        if rec == "pass":
            c.execute("update articles set state = 'visuals' where id = %s", [article_id])
            nxt = "visuals"
        elif rec == "revise" and hold:
            # Dušan's "revise" is recorded unchanged; only the paid revision waits for the owner (note above)
            c.execute("update articles set state = 'visuals' where id = %s", [article_id])
            nxt = "visuals"
        elif rec == "revise" and again:
            c.execute("update articles set state = 'revision', revision_count = revision_count + 1 where id = %s", [article_id])
            if rev:
                c.execute("update articles set meta = jsonb_set(meta, '{revision,rounds}', to_jsonb(%s::int)) where id = %s",
                          [rev["rounds"] + 1, article_id])
            if a["kind"] == "article":
                c.execute("""insert into tasks(agent_key, kind, category_id, brief, priority, article_id, topic_id, assigned_by, is_test)
                             values ('content_writer', 'revision', %s, %s, 2, %s, %s, 'quality_control', %s)""",
                          [a["category_id"], _j({"brief": "Revizija prema primedbama kontrole kvaliteta."}), article_id,
                           a["topic_id"], a["is_test"]])
            nxt = "revision"
        elif rec == "revise" and not blocking:
            # revisions used up and nothing blocking: the text moves on to visuals and the owner decides,
            # with QC's remaining remarks shown at approval
            c.execute("update articles set state = 'visuals', meta = meta || %s where id = %s",
                      [_j({"qc_note": "Kontrola kvaliteta posle " + str(a["revision_count"]) + " revizije i dalje ima primedbe: "
                           + (o.get("summary") or ""),
                           # a serious problem (facts, health, legal) stays visible beside her decision
                           **({"qc_warning": "Ozbiljan problem koji traži tvoju odluku: " + serious} if serious else {})}), article_id])
            nxt = "visuals"
        else:
            # owner's rule (2026-12-11): no decisions mid-way. Even a "reject" or a blocking check after the revisions
            # goes on into the full package, with a clear warning; the owner decides once, on the finished package.
            why = "; ".join(d["message"] for d in det if not d["ok"] and d["severity"] == "high") or (o.get("summary") or "")
            if serious:   # what Dušan found himself is shown too, not only the automatic check
                why = "; ".join(x for x in (why, serious) if x)
            c.execute("update articles set state = 'visuals', meta = meta || %s where id = %s",
                      [_j({"qc_warning": f"Kontrola kvaliteta ne preporučuje objavu ({rec}): {why}"}), article_id])
            nxt = "visuals"
    return {"run_id": res.run_id, "recommendation": rec, "next": nxt}


def revise_horoscope(article_id: str) -> dict:
    """Horoscope revisions are regenerated by the Horoscope agent with QC feedback (same article, new version)."""
    a = db.one("select a.*, v.extra from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [article_id])
    day = date.fromisoformat(a["extra"]["date"])
    weekly = a["extra"]["period"] == "weekly"
    if a["state"] != "revision":
        return {"article_id": article_id, "skipped": "already handled"}
    # owner 2026-12-25: until now the whole horoscope was written again from nothing, without anyone's remarks. The
    # agent gets the text that exists, Dušan's findings and her comment, and changes only what they ask for.
    old = db.one("select id, headline, intro, body_md, extra from article_versions where id = %s", [a["current_version_id"]])
    signs = db.all("select key, name_sr from zodiac_signs order by ord")
    names = {s["key"]: s["name_sr"] for s in signs}
    written = _signs_as_written(old["extra"], old["body_md"], names, weekly)
    qr = db.one("select issues, summary from quality_reviews where article_version_id = %s order by created_at desc limit 1", [old["id"]])
    rev = revision.active(a)
    ask = {"id": f"{old['id']}:{(rev or {}).get('id', 'qc')}:{(rev or {}).get('rounds', 0)}",
           "previous": {"headline": old["headline"], "intro": old["intro"], "body_md": old["body_md"], "signs": written,
                        **{k: old["extra"][k] for k in ("theme", "spotlight", "visual_style", "visuals") if old["extra"].get(k)}},
           "quality_control": {"summary": qr["summary"], "issues": qr["issues"]} if qr else None,
           "owner_comment": (rev or {}).get("comment", "")}
    res = produce_horoscope(a["extra"]["period"], day, force=True, is_test=True, revision_of=ask)
    o = res["preview"]
    with db.tx() as c:
        # only from 'revision': another production run may already have handled this article
        # and only on the version it was written for: a text she changed or restored in the meantime stays hers
        if not c.execute("""update articles set state = 'writing' where id = %s and state = 'revision' and current_version_id = %s
                            returning id""", [article_id, old["id"]]).fetchone():
            return {"article_id": article_id, "skipped": "already handled"}
        cur = c.execute("select * from article_versions where id = %s", [old["id"]]).fetchone()
        # the period, the date, the concept and every part the agent did not name as changed stay word for word
        ex, changed = cur["extra"], set(o.get("changed_parts") or [])
        signs_now = {**written, **{k: o["signs"][k] for k in changed if k in written and o["signs"].get(k)}}
        headline = o["headline"] if weekly and "headline" in changed else cur["headline"]
        intro = (o.get("intro") if "intro" in changed else cur["intro"]) or cur["intro"]
        extra = {**ex, "signs": signs_now}
        other_pictures = False
        if weekly:
            for k in ("theme", "spotlight"):
                if k in changed and o.get(k):
                    extra[k] = o[k]
            if "theme" in changed:   # only another theme needs other pictures
                other_pictures = bool(o.get("visuals")) and o["visuals"] != ex.get("visuals")
                extra.update({k: o.get(k) for k in ("visual_style", "visuals") if o.get(k)})
        body, missing = _revised_body(cur["body_md"], ex, extra, changed, names, weekly)
        left = ""
        if not changed and (rev or {}).get("comment"):
            left = ("Horoskop nije promenjen: agent nije označio nijedan deo koji menja zbog tvoje primedbe. Napiši tačnije šta "
                    "da se promeni (znak, uvod, tema) ili to izmeni sama.")
        elif missing:
            left = f"Ovi delovi više ne postoje u tekstu pod tim naslovom, pa izmena za njih nije uneta: {', '.join(missing)}."
        c.execute("""insert into article_versions(article_id, version_no, author_kind, author_agent_key, run_id, headline, intro, body_md,
                     category_id, tags, seo_title, meta_description, slug, extra, social_angle, visual_brief, change_note)
                     values (%s,0,'agent','horoscope',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                  [article_id, res["run_id"], headline, intro, body, cur["category_id"], cur["tags"],
                   cur["seo_title"], cur["meta_description"], cur["slug"], _j(extra), cur["social_angle"], cur["visual_brief"],
                   "Revizija: ništa nije promenjeno" if not changed else
                   ("Revizija: " + o["revision_notes"][:300]) if o.get("revision_notes") else "Revizija"])
        # another theme: the pictures of the earlier one are made again (photo_review.needs_work)
        c.execute("update articles set state = 'qc_review', meta = meta || %s where id = %s",
                  [_j({**({"visuals_stale": True} if other_pictures else {}), **({"stuck_reason": left} if left else {})}), article_id])
    return {"article_id": article_id}


# ======================================================================== 06 Designer
def _ai_images_today() -> int:
    return db.val("select count(*) from visual_assets where origin = 'ai_generated' and created_at >= date_trunc('day', now())")


def _render_pages(template_key: str, content: dict, photos: dict[str, bytes | None], *, canva_ok: bool = True,
                  run_id: str | None = None) -> tuple[dict, list[bytes], str, dict]:
    """Owner 2026-12-24: a social visual from her CLICHÉ master (services/canva_masters). The photo is first cropped to the
    format and, only where the text would not read, gets a discreet gradient (master_look.prepare_photo). Canva makes a
    NEW design from the master (the master stays untouched) when Canva is live, the photo may go to an outside service
    (canva_ok) and today's limit allows it; otherwise the Studio draws the same layout itself. Returns the template row,
    one PNG per page, the origin and a report (crop, gradient, which design)."""
    tpl = db.one("select * from design_templates where key = %s and active", [template_key])
    m = canva_masters.master_for(template_key)
    texts = canva_masters.fields(template_key, content)
    # Canva keeps its required autofill fields, but the final Studio PNG for a
    # supporting TikTok photo has only the logo and the category. No guessed
    # captions and no repeated headline. The editable Canva copy is unaffected.
    display_texts = {**texts}
    if template_key == "tiktok_cover":
        role = content.get("tt_role")
        if role == "excerpt":
            excerpt = content.get("excerpt") or ""
            if not excerpt:
                raise ValueError("Nedostaje odlomak iz članka.")
            pages, fitted = master_look.render_tiktok_excerpt(excerpt, texts.get("KICKER", ""))
            return tpl, pages, "template_render", {"master": m["design_id"], "layout_version": master_look.LAYOUT_VERSION,
                                                  "role": "excerpt", "fit": fitted}
        if role == "cta":
            display_texts["TITLE"] = master_look.TIKTOK_CTA
        elif content.get("photo_only"):
            display_texts["TITLE"] = ""
    report: dict = {"master": m["design_id"], "texts": sorted(texts)}
    if content.get("product_safe") and template_key in master_look.LAYOUTS:
        if not renderer._logo_file():
            raise ValueError("Originalni Cliché logo nije dostupan.")
        pages, fitted = master_look.render_fitted(template_key, display_texts, photos, product_safe=True)
        return tpl, pages, "template_render", {**report, "layout_version": master_look.LAYOUT_VERSION, "fit": fitted,
                                               "product_safe": True, **({"role": content["tt_role"]} if content.get("tt_role") else {})}
    if template_key == "tiktok_cover" and content.get("tt_role"):
        report["role"] = content["tt_role"]
    prepared: dict[str, bytes | None] = {}
    for field in m["images"]:
        raw = photos.get(field)
        if raw is None:
            prepared[field] = None
            continue
        prepared[field], report[field] = master_look.prepare_photo(raw, template_key, image_field=field)
    have_all = all(prepared.get(f) is not None for f in m["images"])
    w, h = m["size"]
    missing_text = [k for k in m["texts"] if not texts.get(k)]
    if missing_text:
        report["canva_skipped"] = "nedostaje tekst za: " + ", ".join(missing_text)   # Canva would keep its sample text
    # control of PR 41: one atomic reservation of today's quota per attempt (failures count; parallel calls can't exceed)
    if canva_ok and have_all and not missing_text and is_live("canva") and canva_masters.reserve(template_key, m["design_id"], run_id=run_id):
        try:
            media = {f: (prepared[f], "image", f"{template_key}-{f.lower()}.jpg") for f in m["images"]}
            pages, new_id = canva_ad.fill_master(m["design_id"], texts, media, content.get("title") or "Cliché",
                                                  export="png", width=w, height=h, agent="designer",
                                                  required_texts=m["texts"], pages=m["pages"])
            pages, fitted = master_look.render_fitted(template_key, display_texts, prepared, exports=pages)
            return tpl, pages, "canva", {**report, "canva_design": new_id,
                                        "layout_version": master_look.LAYOUT_VERSION, "fit": fitted}
        except Exception as e:  # noqa: BLE001  one bounded try; the Studio's own drawing takes over
            notify.send("Canva nije uspela — vizual je nacrtao Studio", str(e)[:300], "warning", "/visuals")
            report["canva_error"] = str(e)[:200]
    pages, fitted = master_look.render_fitted(template_key, display_texts, prepared)
    return tpl, pages, "template_render", {**report, "layout_version": master_look.LAYOUT_VERSION, "fit": fitted}


def _render_png(template_key: str, content: dict, photo: bytes | None, *, canva_ok: bool = True,
                run_id: str | None = None, report: dict | None = None) -> tuple[dict, bytes, str]:
    """One image for a template. Portal cover: the clean photo alone (owner 2026-12-22/24: no panel, title or logo).
    Social formats with a CLICHÉ master: _render_pages. Anything else: the Studio's template cards (horoscope cards).
    canva_ok=False: never sent to Canva (a photo whose permission the owner has not confirmed)."""
    if template_key == "web_featured":
        if photo is None:   # the portal cover is a photo or nothing (control of PR 41, point 1)
            raise ValueError("Naslovna bez fotografije se ne pravi.")
        tpl = db.one("select * from design_templates where key = 'web_featured'")
        return tpl, master_look.clean_cover(photo, tpl["width"], tpl["height"]), "template_render"
    if canva_masters.master_for(template_key):
        tpl, pages, origin, rep = _render_pages(template_key, content, {"IMAGE": photo}, canva_ok=canva_ok, run_id=run_id)
        if report is not None:
            report.update(rep)
        return tpl, pages[0], origin
    tpl = db.one("select * from design_templates where key = %s and active", [template_key])
    return tpl, renderer.render(tpl, content, photo), "template_render"


def _input_hash(template_key: str, content: dict, photos: list[bytes | None], local: bool) -> str:
    """What a visual is made from: the same template, master, texts and photos give the same visual, so it is reused
    instead of being made (and paid) again."""
    import hashlib
    m = canva_masters.master_for(template_key) or {}
    parts = [template_key, m.get("design_id", ""), master_look.LAYOUT_VERSION if m else "", "local" if local else "any",
             json.dumps(canva_masters.fields(template_key, content) if m else content, sort_keys=True, default=str),
             str(bool(content.get("photo_only")))]
    if content.get("product_safe"):
        parts += ["product-safe-v1"]
    if template_key == "tiktok_cover" and content.get("tt_role"):
        parts += ["tiktok-editorial-v1", content["tt_role"], content.get("excerpt") or ""]
    parts += [hashlib.sha256(p).hexdigest() if p else "-" for p in photos]
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def _reuse(article_id: str | None, ih: str, force: bool) -> dict | None:
    if force or not article_id:
        return None
    r = db.one("""select storage_path, content_hash, origin, mime, render_report from visual_assets
                  where article_id = %s and input_hash = %s order by created_at desc limit 1""", [article_id, ih])
    return r if r and storage.resolve(r["storage_path"]) else None


def _render_asset(article_id: str | None, template_key: str, content: dict, photo: bytes | None, alt: str, *,
                  social_post_id: str | None = None, run_id: str | None = None, primary: bool = False,
                  origin_photo: str | None = None, photo_source: dict | None = None, composition: dict | None = None,
                  force: bool = False, photo_path: str | None = None, flags: dict | None = None) -> dict:
    # owner 2026-12-21: a photo taken from someone else (a brand's photo alone, or a composition of them) whose
    # permission she has not confirmed never goes to Canva, an outside service: the internal renderer draws the same
    # template here, and the record says so. Pixabay/Pexels photos (known free licence) and Cliché's own keep Canva.
    ps = photo_source or {}
    local = bool(content.get("product_safe")) or (bool(composition) and not composition.get("rights_ok")) or (bool(ps) and not ps.get("stock") and not ps.get("canva_ok"))
    # canva_ok (owner 2026-12-25): she recorded that exactly this photo may be processed and sent to Canva
    if composition:
        composition = {**composition, "rendered_by": "interni crtač Studija (Canvi nije poslato)" if local else "Canva ili interni crtač"}
    ih = _input_hash(template_key, content, [photo], local)
    report: dict = {}
    # what it was made from, so this one visual can be made again on its own (POST /visual-assets/{id}/regenerate)
    inp = {"template": template_key, "content": content, "photos": {"IMAGE": photo_path} if photo_path else {}, "local": local,
           "rights": [ps["rights"]] if ps.get("rights") else []}   # whose permission is checked again before sending
    if old := _reuse(article_id, ih, force):   # owner 2026-12-24: unchanged content -> the visual already made
        tpl = db.one("select * from design_templates where key = %s", [template_key])
        path, h, origin, mime = old["storage_path"], old["content_hash"], old["origin"], old["mime"]
        report = {**(old["render_report"] or {}), "reused": True}
    else:
        tpl, data, origin = _render_png(template_key, content, photo, canva_ok=not local, run_id=run_id, report=report)
        if origin_photo in ("ai_generated", "placeholder") and origin == "template_render":
            origin = origin_photo
        jpeg = data[:3] == b"\xff\xd8\xff"
        mime = "image/jpeg" if jpeg else "image/png"
        path, h = storage.save(f"assets/{article_id or 'misc'}/{template_key}-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
                               f"{'.jpg' if jpeg else '.png'}", data)
    if composition:   # owner 2026-12-21: a composition of brands' photos — each part with its own source and rights
        lic, credit = cover.license_text(composition), cover.credit(composition)
    elif ps:
        lic, credit = images.license_for(ps), images.credit_for(ps)
    else:
        lic = "AI generisano (OpenAI), vlasništvo Cliché" if origin == "ai_generated" else "Cliché šablon"
        credit = "Cliché" if origin != "ai_generated" else "Cliché / AI"
    w, hh = (tpl["width"], tpl["height"])
    return db.one("""insert into visual_assets(article_id, social_post_id, template_id, format, width, height, storage_path, mime, origin,
                     license, credit, alt_text, content_hash, is_primary, run_id, source_url, source_page_url, third_party, composition,
                     input_hash, render_report)
                     values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                  [article_id, social_post_id, tpl["id"], "web_featured" if template_key == "web_featured" else tpl["format"],
                   w, hh, path, mime, origin, lic, credit, alt, h, primary, run_id,
                   photo_checks.safe_url(ps.get("image_url")) or None, photo_checks.safe_url(ps.get("page_url")) or None,
                   bool(ps) or bool(composition), _j(composition) if composition else None, ih,
                   _j({**{k: x for k, x in report.items() if k not in ("photo_missing", "photo_note")}, "input": inp, **(flags or {})})])


def _carousel_assets(article_id: str | None, content: dict, photos: dict[str, dict], *, social_post_id: str,
                     run_id: str | None, force: bool = False, flags: dict | None = None) -> list[dict]:
    """The 3-card carousel from the CLICHÉ master: one Canva copy (or one local drawing) gives the three pages; each page
    becomes its own visual. The photos come from services/social_photos: Canva is used only when all of them may go there."""
    key = "ig_carousel"
    raw = {f: x["data"] for f, x in photos.items()}
    local = bool(content.get("product_safe")) or not all(x["canva_ok"] for x in photos.values())
    src = [y for x in photos.values() if (y := social_photos.source_of(x))]
    rights = list(dict.fromkeys(y["rights"] for y in src if y.get("rights")))
    ih = _input_hash(key, content, [raw.get("IMAGE"), raw.get("IMAGE2")], local)
    inp = {"template": key, "content": content, "photos": {f: x["path"] for f, x in photos.items()}, "local": local,
           "rights": rights}
    credit = "; ".join(dict.fromkeys(images.credit_for(y) for y in src)) or "Cliché"
    lic = " ".join(dict.fromkeys(images.license_for(y) for y in src)) or "Cliché šablon"
    prev = [] if force else db.all("""select storage_path, content_hash, origin, mime, render_report from visual_assets
                                      where article_id = %s and input_hash like %s order by created_at desc limit 3""",
                                   [article_id, ih + ":%"])
    tpl = db.one("select * from design_templates where key = %s", [key])
    if len(prev) == 3 and all(storage.resolve(r["storage_path"]) for r in prev):
        made = sorted(prev, key=lambda r: (r["render_report"] or {}).get("page", 0))
        files = [(r["storage_path"], r["content_hash"], r["origin"], {**(r["render_report"] or {}), "reused": True}) for r in made]
    else:
        tpl, pages, origin, rep = _render_pages(key, content, raw, canva_ok=not local, run_id=run_id)
        stamp = datetime.now().strftime('%Y%m%d%H%M%S%f')
        files = [(*storage.save(f"assets/{article_id or 'misc'}/ig_carousel-{stamp}-{i + 1}.png", pg), origin, {**rep, "page": i})
                 for i, pg in enumerate(pages)]
    out = []
    for i, (path, h, origin, rep) in enumerate(files):
        out.append(db.one("""insert into visual_assets(article_id, social_post_id, template_id, format, width, height, storage_path,
                             origin, license, credit, third_party, alt_text, content_hash, run_id, input_hash, render_report)
                             values (%s,%s,%s,'ig_carousel',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                          [article_id, social_post_id, tpl["id"], tpl["width"], tpl["height"], path, origin, lic, credit, bool(src),
                           content.get("title", ""), h, run_id, f"{ih}:{i}",
                           _j({**{k: x for k, x in rep.items() if k not in ("photo_missing", "photo_note")}, "page": i,
                               "input": {**inp, "page": i}, **(flags or {})})]))
    return out


def _claim(article_id: str, key: str, minutes: int = 15) -> bool:
    """A short claim on one piece of work (a regenerate, a video), so a second click while it runs is refused instead
    of calling Canva again. Expires by itself after `minutes` if a process died."""
    return bool(db.val("""update articles set meta = jsonb_set(coalesce(meta, '{}'::jsonb), '{busy}',
                              coalesce(meta->'busy', '{}'::jsonb) || jsonb_build_object(%s::text, now()::text))
                          where id = %s and (meta->'busy'->>%s is null
                                             or (meta->'busy'->>%s)::timestamptz < now() - make_interval(mins => %s))
                          returning true""", [key, article_id, key, key, minutes]))


def _release(article_id: str, key: str) -> None:
    db.exec("update articles set meta = jsonb_set(meta, '{busy}', coalesce(meta->'busy', '{}'::jsonb) - %s) where id = %s",
            [key, article_id])


def regenerate_asset(asset_id: str, *, title: str | None = None, user_id: str | None = None) -> dict:
    """Owner 2026-12-24: one social visual made again on its own, from what it was made from (or with a new title):
    no agent runs and nothing else changes. The new visual takes the old one's place in its post (which then needs
    approval again, by the database rule), and the old one is switched off, never deleted."""
    old = db.one("select * from visual_assets where id = %s", [asset_id])
    if not old or not old["active"] or not old["social_post_id"]:
        raise LookupError("Vizual nije pronađen među aktivnim vizualima društvenih mreža.")
    sp = db.one("select state::text, channel::text channel, asset_ids from social_posts where id = %s", [old["social_post_id"]])
    if not sp or sp["state"] in ("publishing", "published", "rejected"):
        raise PermissionError("Objavljena ili odbijena objava se ne menja.")
    inp = (old["render_report"] or {}).get("input")
    if not inp:
        raise ValueError("Ovaj vizual je napravljen pre ove mogućnosti; za njega koristi „Napravi vizual ponovo“.")
    key = inp["template"]
    if not canva_masters.master_for(key):
        raise ValueError("Pojedinačno se ponovo prave vizuali iz CLICHÉ mastera; za horoskop koristi „Napravi vizual ponovo“.")
    content = {**inp["content"], **({"title": title.strip()[:200]} if title and title.strip() else {})}
    if key == "tiktok_cover" and not content.get("tt_role"):
        # Also correct older cards that were created before photo_only existed.
        content["photo_only"] = str(asset_id) != str((sp["asset_ids"] or [asset_id])[0])
    photos = {}
    for f, p in (inp.get("photos") or {}).items():
        try:
            photos[f] = storage.read(p)
        except FileNotFoundError:   # control of PR 41, point 3: never silently a picture without its photo
            raise ValueError("Fotografija od koje je ovaj vizual napravljen više nije sačuvana; vizual je ostao kakav je. "
                             "Za novu fotografiju koristi „Napravi vizual ponovo“.")
    # owner 2026-12-25: a permission withdrawn (or narrowed) meanwhile holds for a visual made again too
    local = bool(inp.get("local"))
    for sha in inp.get("rights") or []:
        p = social_photos.permission(sha, social_photos.platform_of(sp["channel"]))
        if not p or not p["edit_allowed"]:
            raise PermissionError("Dozvola za ovu fotografiju na ovoj mreži više ne važi; vizual je ostao kakav je.")
        local = local or not p["canva_allowed"]
    inp = {**inp, "local": local}
    # a post of an older cliche.rs text has no article here; two clicks are then stopped by the check under lock at the end
    aid, claim = str(old["article_id"]) if old["article_id"] else None, f"regen:{asset_id}"
    if aid and not _claim(aid, claim):
        raise PermissionError("Ova slika se već pravi ponovo; sačekaj da se završi.")
    try:
        rep = {}
        if key == "ig_carousel":
            tpl, pages, origin, rep = _render_pages(key, content, photos, canva_ok=not inp.get("local"))
            data = pages[min(inp.get("page", 0), len(pages) - 1)]
            rep["page"] = inp.get("page", 0)
        else:
            tpl, data, origin = _render_png(key, content, photos.get("IMAGE"), canva_ok=not inp.get("local"), report=rep)
        jpeg = data[:3] == b"\xff\xd8\xff"
        path, h = storage.save(f"assets/{aid or 'misc'}/{key}-{datetime.now().strftime('%Y%m%d%H%M%S%f')}"
                               f"{'.jpg' if jpeg else '.png'}", data)
        try:
            new_id = _commit_regenerated(old, inp, content, rep, tpl, path, h, jpeg, origin, user_id)
        except Exception:
            if f := storage.resolve(path):
                f.unlink()
            raise
    finally:
        if aid:
            _release(aid, claim)
    return {"asset_id": new_id, "origin": origin}


def _commit_regenerated(old, inp, content, rep, tpl, path, h, jpeg, origin, user_id) -> str:
    """The new visual takes the old one's place, in one transaction, only if the post and the old visual are unchanged."""
    with db.tx() as c:
        # control of PR 41, point 6: checked again at the end, under lock: the post may have gone out meanwhile
        now = c.execute("select state::text from social_posts where id = %s for update", [old["social_post_id"]]).fetchone()
        still = c.execute("select active from visual_assets where id = %s for update", [old["id"]]).fetchone()
        if not now or now["state"] in ("publishing", "published", "rejected") or not still["active"]:
            raise PermissionError("Objava se u međuvremenu promenila (objavljena, odbijena ili slika već zamenjena); "
                                  "ništa nije izmenjeno.")
        new = c.execute("""insert into visual_assets(article_id, social_post_id, template_id, format, width, height, storage_path,
                           mime, origin, license, credit, alt_text, content_hash, source_url, source_page_url, third_party,
                           input_hash, render_report)
                           values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,null,%s) returning *""",
                        [old["article_id"], old["social_post_id"], tpl["id"], old["format"], old["width"], old["height"], path,
                         "image/jpeg" if jpeg else "image/png", origin, old["license"], old["credit"], old["alt_text"], h,
                         old["source_url"], old["source_page_url"], old["third_party"],
                         _j({**rep, "input": {**inp, "content": content}, "regenerated_from": str(old["id"]),
                             **{k: x for k, x in (old["render_report"] or {}).items() if k in ("photo_missing", "photo_note")}})]).fetchone()
        c.execute("update visual_assets set active = false where id = %s", [old["id"]])
        c.execute("update social_posts set asset_ids = array_replace(asset_ids, %s::uuid, %s::uuid) where id = %s",
                  [old["id"], new["id"], old["social_post_id"]])
        db.audit("user" if user_id else "system", str(user_id or "studio"), "visual.regenerated", "visual_asset",
                 str(old["id"]), {"new": str(new["id"])}, conn=c)
    return str(new["id"])



# This replaces only the selected pending social post's images, including legacy posts with no render report.
SOCIAL_REFRESH_MASTERS = {"instagram_feed": "ig_post", "instagram_carousel": "ig_carousel",
                          "instagram_story": "ig_story", "facebook": "ig_post", "tiktok": "tiktok_cover"}


def _carousel_excerpt(v: dict) -> str:
    """Use a complete, verbatim excerpt from the approved article, never social slide copy."""
    import re
    for value in (v.get("intro"), v.get("subtitle"), v.get("body_md")):
        if not value:
            continue
        # The intro/subtitle are plain editorial text. A body fallback may contain Markdown.
        for paragraph in str(value).split("\n\n"):
            # The simulated provider prepends a test marker, not Markdown from an article.
            # Exclude it from the markup check, but retain the exact stored excerpt.
            paragraph = paragraph.strip()
            plain = paragraph.removeprefix("[TEST] ")
            if not plain or plain.startswith(("#", "|", "!", "-")):
                continue
            if any(x in plain for x in ("[", "]", "*", "http")):
                continue
            if len(paragraph) <= 280:
                return paragraph
            sentences = re.split(r"(?<=[.!?])\s+", paragraph)
            excerpt = ""
            for sentence in sentences:
                if len((excerpt + " " + sentence).strip()) > 280:
                    break
                excerpt = (excerpt + " " + sentence).strip()
            if excerpt:
                return excerpt
    raise ValueError("Nema kratkog odlomka iz odobrenog teksta za drugu karticu.")


def _tiktok_card_plan(items: list, content: dict, version: dict) -> list:
    """3 cards with up to two photos, 4 with three or more.
    The excerpt is always penultimate and the CTA always last."""
    if not items:
        return []

    def card(role, item=None):
        return ({**content, "tt_role": role, "photo_only": role != "cover",
                 **({"excerpt": _carousel_excerpt(version)} if role == "excerpt" else {})}, item)

    plan = [card("cover", items[0])]
    if len(items) >= 3:
        plan.append(card("photo", items[1]))
    plan.append(card("excerpt"))
    plan.append(card("cta", items[-1] if len(items) > 1 else None))
    return plan


def _saved_social_groups(sp: dict, key: str, allowed: list[dict], category: str, *, previous: bool = False):
    """Use the exact stored render inputs, not the newly sorted article photo list.
    The previous carousel is deliberately limited to a complete, unambiguous three-page batch."""
    active = []
    for asset_id in sp["asset_ids"] or []:
        row = db.one("select * from visual_assets where id = %s and social_post_id = %s and active",
                     [asset_id, sp["id"]])
        if not row:
            raise ValueError("Nedostaje aktivni vizual; slike nisu menjane.")
        active.append(row)
    if not active:
        raise ValueError("Nema postojećih vizuala. Izaberi zamenu fotografija.")
    rows = active
    if previous:
        if key != "ig_carousel":
            raise ValueError("Vraćanje prethodnih fotografija dostupno je za Instagram karusel.")
        rows = db.all("""select * from visual_assets where social_post_id = %s and not active
                         and created_at < %s order by created_at desc, id desc limit 3""",
                      [sp["id"], min(r["created_at"] for r in active)])
        if len(rows) != 3:
            raise ValueError("Nije pronađen kompletan prethodni karusel; postojeće slike nisu menjane.")
    inputs = [(r["render_report"] or {}).get("input") for r in rows]
    if any(not i or i.get("template") != key or not isinstance(i.get("content"), dict) for i in inputs):
        raise ValueError("Izvorna fotografija nije zabeležena za ovaj stari vizual. Slike nisu menjane; izaberi zamenu fotografija.")
    if key == "ig_carousel":
        if len(inputs) != 3 or sorted(i.get("page", -1) for i in inputs) != [0, 1, 2]:
            raise ValueError("Ne postoji kompletan prethodni karusel; slike nisu menjane.")
        inputs = sorted(inputs, key=lambda i: i["page"])
        if any(i.get("photos") != inputs[0].get("photos") or i["content"] != inputs[0]["content"] for i in inputs):
            raise ValueError("Kartice nemaju isti izvorni paket; slike nisu menjane.")
        inputs = inputs[:1]
    import hashlib
    by_hash = {x["sha"]: x for x in allowed}
    def recorded_photo(path):
        # An immutable social-src copy may have a different path from the current article photo.
        # Require identical bytes and use the recorded source, never the article's new selection.
        if not path or not storage.resolve(path):
            return None
        data = storage.read(path)
        match = by_hash.get(hashlib.sha256(data).hexdigest())
        return {**match, "path": path, "data": data} if match else None

    groups = []
    for inp in inputs:
        paths = inp.get("photos") or {}
        # Text-only TikTok excerpt intentionally has no photo; all other cards need their recorded image.
        fields = ("IMAGE", "IMAGE2") if key == "ig_carousel" else ("IMAGE",)
        content = {**inp["content"], "category": category}
        if key == "tiktok_cover" and (content.get("tt_role") == "excerpt" or
                                      (content.get("tt_role") == "cta" and not paths.get("IMAGE"))):
            groups.append((content, []))
            continue
        photos = [recorded_photo(paths.get(f)) for f in fields]
        if any(p is None for p in photos):
            raise ValueError("Originalna fotografija više nije dostupna sa važećom dozvolom. Slike nisu menjane.")
        groups.append((content, photos))
    return groups


def refresh_social_visuals(post_id: str, *, user_id: str, tiktok_mode: str = "carousel",
                           replace_photos: bool = False, previous: bool = False, photo_hash: str | None = None,
                           local_only: bool = False) -> dict:
    sp = db.one("select * from social_posts where id = %s", [post_id])
    if not sp:
        raise LookupError("Objava nije pronađena.")
    key = SOCIAL_REFRESH_MASTERS.get(sp["channel"])
    if not key or sp["state"] not in ("draft", "awaiting_approval"):
        raise PermissionError("Osvežavanje je dostupno samo za nacrte društvenih mreža koji čekaju odobrenje.")
    if tiktok_mode not in ("single", "carousel") or (key != "tiktok_cover" and tiktok_mode != "carousel"):
        raise ValueError("Izaberi jedan vizual ili karusel samo za TikTok.")
    if not sp["article_id"]:   # a post of an older cliche.rs text
        raise ValueError("Za stariji tekst sa sajta koristi „Fotografije za mreže“ → „Napravi slike objava ponovo“.")
    aid = str(sp["article_id"])
    a = db.one("select * from articles where id = %s", [aid])
    if not a or not a["current_version_id"]:
        raise ValueError("Tekst nema sačuvanu verziju.")
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    cat = db.one("select name_sr from categories where id = %s", [a["category_id"]]) if a["category_id"] else None
    # Re-render saved photo inputs by default. A different photo requires the explicit replacement action.
    # Current per-network edit permission remains mandatory; never send photos outside the Studio on refresh.
    need = 2 if key == "ig_carousel" else 1
    limit = 4 if key == "tiktok_cover" and tiktok_mode == "carousel" else need
    platform = social_photos.platform_of(sp["channel"])
    items = social_photos.of_article(aid)
    allowed, _ = social_photos.split(items, platform)
    if previous and replace_photos:
        raise ValueError("Izaberi ili prethodne ili nove fotografije.")
    if photo_hash and not replace_photos:
        raise ValueError("Izbor fotografije zahteva izričitu zamenu.")
    eligible = allowed
    if photo_hash:
        chosen = next((x for x in allowed if x["sha"] == photo_hash), None)
        if chosen is None:
            raise ValueError("Izabrana fotografija nije dostupna sa važećom dozvolom za ovu mrežu.")
        eligible = [chosen, *[x for x in allowed if x["sha"] != photo_hash]]
    picked = eligible[:limit]
    if replace_photos and len(picked) < need:
        why = social_photos.missing_note(items, [platform]) or "uz tekst nema dovoljno različitih fotografija"
        raise ValueError(f"Vizuali nisu menjani: {why}. Dozvolu upisuješ u kartici „Fotografije za mreže“.")
    title = v["headline"].replace("[TEST] ", "")
    horoscope = a["kind"] == "horoscope"
    category = cat["name_sr"] if cat else ("Horoskop" if horoscope else "Cliché")
    product_safe = a["kind"] == "article" and _is_product_text(v)
    content = {"title": title, "category": category, "product_safe": product_safe}
    if key == "ig_carousel":
        slides = sp["slides"] or []
        mid = slides[1] if len(slides) > 1 else (slides[0] if slides else {})
        end = slides[-1] if len(slides) > 2 else {}
        content.update(body_title=title,
                       body=_carousel_excerpt(v),
                       title2=(v["subtitle"] or title) if horoscope else (end.get("title") or end.get("text") or v["subtitle"] or title))
    saved_groups = None
    if not replace_photos:
        saved_groups = _saved_social_groups(sp, key, allowed, category, previous=previous)
        saved_groups = [({**cc, "product_safe": product_safe}, group) for cc, group in saved_groups]
        picked = list({x["sha"]: x for _, group in saved_groups for x in group}.values())
        if not renderer._logo_file():
            raise ValueError("Originalni Cliché logo nije dostupan. Slike nisu menjane.")
    claim = f"refresh-social:{post_id}"
    if not _claim(aid, claim):
        raise PermissionError("Ovi vizuali se već prave; sačekaj.")
    saved = []
    try:
        # TikTok: full-bleed photos plus an intentional excerpt card and final CTA.
        # Facebook uses the approved Feed master for its draft preview; its link publishing mode is unchanged.
        if saved_groups is not None:
            groups = saved_groups
        elif key == "tiktok_cover":
            groups = ([(dict(content, tt_role="cover"), picked)] if tiktok_mode == "single"
                      else [(cc, [item] if item else []) for cc, item in _tiktok_card_plan(picked, content, v)])
        else:
            groups = [(content, picked)]
        rendered = []
        rights = {x["sha"] for x in picked if x["permission"]}
        canva_rights = set()
        for card_content, group in groups:
            photos = {f: x["data"] for f, x in zip(("IMAGE", "IMAGE2"), group)}
            intentional_text = key == "tiktok_cover" and not group and card_content.get("tt_role") in ("excerpt", "cta")
            local = local_only or product_safe or saved_groups is not None or intentional_text or any(not x["canva_ok"] for x in group)
            if local and not renderer._logo_file():
                raise ValueError("Originalni Cliché logo nije dostupan za lokalni šablon; vizuali nisu menjani.")
            tpl, pages, origin, rep = _render_pages(key, card_content, photos, canva_ok=not local)
            if origin != ("template_render" if local else "canva") or len(pages) != canva_masters.master_for(key)["pages"]:
                raise ValueError("Nije napravljen kompletan novi dizajn; postojeći vizuali nisu menjani.")
            if not local:
                canva_rights.update(x["sha"] for x in group if x["permission"])
            paths = {f: x["path"] for f, x in zip(photos, group)}
            for i, data in enumerate(pages):
                # Carousel middle card is text only. Every TikTok card has its own source and render report.
                source = social_photos.source_of(group[0] if group and i == 0 else group[1] if key == "ig_carousel" and i == 2 else None) or {}
                inp = {"template": key, "content": card_content, "photos": paths, "local": local, "page": i,
                       "rights": [x["sha"] for x in group if x["permission"]]}
                rendered.append((data, source, inp, rep, i, origin))
        for i, (data, _, _, _, _, _) in enumerate(rendered):
            saved.append(storage.save(f"assets/{aid}/{key}-refresh-{datetime.now().strftime('%Y%m%d%H%M%S%f')}-{i}.png", data))
        with db.tx() as c:
            now_a = c.execute("select state::text, current_version_id from articles where id = %s for update", [aid]).fetchone()
            now = c.execute("select * from social_posts where id = %s for update", [post_id]).fetchone()
            if (not now_a or now_a["current_version_id"] != a["current_version_id"] or now_a["state"] != a["state"]
                    or not now or now["state"] not in ("draft", "awaiting_approval")
                    or now["version_no"] != sp["version_no"] or now["asset_ids"] != sp["asset_ids"]):
                raise PermissionError("Tekst ili objava su se u međuvremenu promenili; vizuali nisu zamenjeni.")
            still = {x["sha"] for x in social_photos.of_article(aid)}
            if any(x["sha"] not in still for x in picked):
                raise PermissionError("Fotografija se promenila; vizuali nisu zamenjeni.")
            if any(not (grant := social_photos.permission(sha, platform, conn=c)) or not grant["edit_allowed"] or (sha in canva_rights and not grant["canva_allowed"]) for sha in rights):
                raise PermissionError("Dozvola za fotografiju je u međuvremenu povučena; vizuali nisu zamenjeni.")
            ids = []
            for (path, digest), (_, source, inp, rep, i, origin) in zip(saved, rendered):
                row = c.execute("""insert into visual_assets(article_id, social_post_id, template_id, format, width, height,
                               storage_path, mime, origin, license, credit, alt_text, content_hash, source_url, source_page_url,
                               third_party, render_report)
                               values (%s,%s,%s,%s,%s,%s,%s,'image/png',%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                                [aid, post_id, tpl["id"], tpl["format"], tpl["width"], tpl["height"], path, origin,
                                 images.license_for(source) if source else "Cliché šablon", images.credit_for(source) if source else "Cliché",
                                 title, digest, photo_checks.safe_url(source.get("image_url")) or None,
                                 photo_checks.safe_url(source.get("page_url")) or None,
                                 bool(source), _j({**rep, "page": i, "input": inp})]).fetchone()
                ids.append(str(row["id"]))
            c.execute("update visual_assets set active = false where social_post_id = %s and id = any(%s::uuid[])",
                      [post_id, sp["asset_ids"]])
            if horoscope and saved_groups is None:
                # Replace legacy slide metadata along with the new images; preserve caption, hashtags and link.
                if key == "ig_carousel":
                    slides = [{"title": title, "text": ""}, {"title": "", "text": content["body"]},
                              {"title": content["title2"], "text": "Više na cliche.rs"}]
                elif key == "tiktok_cover":
                    slides = [{"title": title if cc.get("tt_role") == "cover" else
                               master_look.TIKTOK_CTA if cc.get("tt_role") == "cta" else "",
                               "text": cc.get("excerpt", "")} for cc, _ in groups]
                elif key == "ig_story":
                    slides = [{"title": title, "text": ""}]
                else:
                    slides = []
                c.execute("update social_posts set asset_ids = %s::uuid[], slides = %s, state = 'awaiting_approval' where id = %s",
                          [ids, _j(slides), post_id])
            else:
                c.execute("update social_posts set asset_ids = %s::uuid[], state = 'awaiting_approval' where id = %s", [ids, post_id])
            db.audit("user", str(user_id), "social.visuals_refreshed", "social_post", post_id,
                     {"master": rep.get("master"), "photos": [x["sha"] for x in picked], "old": [str(i) for i in sp["asset_ids"] or []], "new": ids}, conn=c)
        return {"asset_ids": ids, "origin": "canva" if any(r[-1] == "canva" for r in rendered) else origin, "canva_design": rep.get("canva_design")}
    except Exception:
        for path, _ in saved:
            if f := storage.resolve(path):
                f.unlink()
        raise
    finally:
        _release(aid, claim)


def _research_enabled() -> bool:
    """Reading brand pages and free photo libraries happens only when the Designer really runs (not in simulation/test mode)
    and the owner has not switched it off (Podešavanja → production.image_research)."""
    prov = db.val("""select v.provider from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    return bool(prov) and not resolve_provider(prov)[1] and db.setting("production", {}).get("image_research", True) is not False


def _stock() -> tuple[str, str] | None:
    """Free photo library in use: Pixabay first, then Pexels. Each is used when its key is on the server
    (studio.sh secret PIXABAY_API_KEY / PEXELS_API_KEY) and the owner set the integration to Uživo."""
    from ..config import get_settings
    for name, env in (("pixabay", "PIXABAY_API_KEY"), ("pexels", "PEXELS_API_KEY")):
        key = get_settings().secret(env)
        if key and is_live(name):
            return name, key
    return None


def _stocks() -> list[tuple[str, str]]:
    """Every free library in use (owner 2026-12-25): with both on, Nina sees photos of both and picks the better one."""
    from ..config import get_settings
    first = _stock()
    if not first:
        return []
    more = [(name, key) for name, env in (("pixabay", "PIXABAY_API_KEY"), ("pexels", "PEXELS_API_KEY"))
            if name != first[0] and (key := get_settings().secret(env)) and is_live(name)]
    return [first, *more]


def _own_pages(v: dict) -> list[str]:
    """Pages Milica already found for this text that belong to the place or brand it is about (its name is in the site's
    address: langouste.rs for „Langouste“). News sites and platforms never count."""
    from urllib.parse import urlsplit
    text = images._fold(f"{v.get('headline') or ''} {v.get('subtitle') or ''} {v.get('body_md') or ''}").replace(" ", "")
    out = []
    for u, _, removed in product_sources.known_urls(v):
        host = (urlsplit(u).hostname or "").lower().removeprefix("www.")
        name = re.sub(r"[^a-z0-9]", "", host.split(".")[-2]) if host.count(".") >= 1 else ""
        if not removed and len(name) >= 4 and name in text and not images.is_media(u) and u not in out:
            out.append(u)
    return out[:3]


def _article_hosts(v: dict) -> set[str]:
    """Hosts of the article's own sources: news sites, never a source of photos."""
    from urllib.parse import urlsplit
    urls = [s.get("url") for s in (v.get("sources") or []) if isinstance(s, dict) and s.get("url")]
    return {(urlsplit(u).hostname or "").lower().removeprefix("www.") for u in urls} - {""}


# Owner 2026-12-14: every text gets 3–4 photos (featured + 2–3 in the text). Brand and free photos come first; AI fills
# what is still missing (no daily cap since migration 017; only the monthly budget stops it).
MIN_INLINE = 2
FEATURED_SIZE = "1024x1024"   # square: the horoscope's meme cards (caption above the image)
COVER_SIZE = "1536x1024"      # owner 2026-12-24: the portal cover is the photo alone over the whole 16:9 frame
INLINE_SIZE = "1536x1024"
# GPT Image 2.6 (OpenAI, 2026-11-04): Sunburst has the most detail (~50 s), Flare is close to it in ~10 s. gpt-image-2 is
# deprecated (shutdown 2027-02-10). The owner can change them: settings production.ai_model_featured / ai_model_inline.
AI_MODELS = {"featured": "gpt-image-2.6-sunburst", "inline": "gpt-image-2.6-flare"}


def _ai_ok(level: str) -> bool:
    """Owner 2026-12-14: when no fitting photo is found the Designer makes one herself, every time. No daily cap;
    only the monthly budget stops it (a blocked budget refuses the reservation in _ai_image). At the economy level
    the images are always low quality (see _ai_quality)."""
    return level != "blocked"


def _ai_quality(which: str, level: str = "normal") -> str:
    """Owner 2026-12-12: featured image medium, photos in the text low (≈ 8x cheaper). Economy budget: low everywhere."""
    if level == "economy":
        return "low"
    p = db.setting("production", {})
    q = p.get("ai_quality_featured", "medium") if which == "featured" else p.get("ai_quality_inline", "low")
    return q if q in ("low", "medium", "high") else "medium"


def _ai_model(which: str) -> str:
    m = db.setting("production", {}).get(f"ai_model_{which}") or AI_MODELS[which]
    return m if isinstance(m, str) and m.startswith("gpt-image") else AI_MODELS[which]


def _save_inline(article_id: str, n: int, data: bytes, w: int, h: int, *, origin: str, alt: str, caption: str, placement: str,
                 run_id: str, source: dict | None = None, composition: dict | None = None, original: bytes | None = None,
                 person: bool = False, report: dict | None = None) -> dict:
    stamp = datetime.now().strftime('%Y%m%d%H%M%S%f')
    path, hsh = storage.save(f"assets/{article_id}/inline-{n + 1}-{stamp}.jpg", data)
    if composition and original is not None:   # the source photo itself stays for „Napravi novu naslovnu“
        composition = {**composition, "source_path": storage.save(f"assets/{article_id}/inline-src-{n + 1}-{stamp}.jpg", original)[0]}
    src = source or {}
    lic = (images.license_for(src) if src else
           "AI generisano (OpenAI), vlasništvo Cliché" if origin == "ai_generated" else "Probna slika (test režim)")
    credit = images.credit_for(src) if src else ("Cliché / AI" if origin == "ai_generated" else "Cliché")
    return db.one("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, license, credit, caption,
                     alt_text, content_hash, run_id, placement, sort, source_url, source_page_url, third_party, composition,
                     render_report)
                     values (%s,'web_inline',%s,%s,%s,'image/jpeg',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                  [article_id, w, h, path, origin, lic + (f" {composition['processing_note']}" if composition else ""), credit, caption,
                   alt, hsh, run_id, placement, n, photo_checks.safe_url(src.get("image_url")) or None,
                   photo_checks.safe_url(src.get("page_url")) or None, bool(src), _j(composition) if composition else None,
                   # reviewer 2026-12-28: Nina saw a person or a campaign shot (never cut or stylized later either)
                   _j({**(report or {}), **({"person": True} if person or (source or {}).get("person") else {})})
                   if report or person or (source or {}).get("person") else None])


def _save_embed(article_id: str, n: int, c: dict, *, alt: str, caption: str, placement: str, run_id: str) -> dict:
    return db.one("""insert into visual_assets(article_id, format, storage_path, mime, origin, license, credit, caption,
                     alt_text, content_hash, run_id, placement, sort, source_url, source_page_url, third_party)
                     values (%s,'web_embed','','text/html','instagram_embed',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true) returning *""",
                  [article_id, f"Ugrađena Instagram objava (ostaje na Instagramu); pronađena na zvaničnoj stranici {c.get('page_url')}.",
                   f"Instagram: {c.get('publisher')}", caption, alt, images.embed_hash(c["image_url"]), run_id, placement, n,
                   c["image_url"], c.get("page_url")])


MAX_PREVIEWS = 30
PRODUCT_WORKERS = 2       # products of one text searched at the same time (PR 34; as in the photo test)


def _product_pages(v: dict) -> list[str]:
    return [p["url"] for p in ((v.get("extra") or {}).get("products") or [])
            if isinstance(p, dict) and p.get("url") and p.get("link_ok") is not False]


MAX_PRODUCT_IMAGES = 6


def _is_product_text(v: dict) -> bool:
    """A text about concrete products (Milica listed them): decided from the text alone, never from the search settings."""
    return not photo_review.editorial_beauty(v) and any(isinstance(p, dict) and (p.get("name") or p.get("brand")) for p in ((v.get("extra") or {}).get("products") or []))


def _product_slots(v: dict, headings: list[str], limit: int = MAX_PRODUCT_IMAGES) -> list[dict]:
    """Owner 2026-12-15 („5 maskara … pokažeš slike“): in a product text each product gets a photo of that product.
    Owner 2026-12-17: the place does not depend on headings. In order: the heading that names the product, the first
    paragraph or list that names it (photo right after it, placement "¶ <name>"), the heading that names its brand, the
    first paragraph that names the brand. A product whose link was removed still gets its slot (fallback sources)."""
    free = list(headings)
    body = v.get("body_md") or ""
    paras = [" " + images._fold(x) + " " for x in re.split(r"\n\s*\n", body) if x.strip() and not x.lstrip().startswith("#")]
    out = []
    for p in ((v.get("extra") or {}).get("products") or []):
        if len(out) >= limit:
            break
        if not isinstance(p, dict) or not (p.get("name") or p.get("brand")):
            continue
        name, brand = images._norm(p.get("name") or ""), images._norm(p.get("brand") or "")
        fname, fbrand = images._fold(p.get("name") or ""), images._fold(p.get("brand") or "")
        in_para = lambda w: bool(w) and any(f" {w} " in x for x in paras)  # noqa: E731
        hd = next((h for h in free if name and name in images._norm(h)), None)
        if hd:
            place = hd
        elif in_para(fname):
            place = "¶ " + (p.get("name") or "")
        else:
            hd = next((h for h in free if brand and brand in images._norm(h)), None)
            place = hd or ("¶ " + p["brand"] if in_para(fbrand) else "")
        if hd:
            free.remove(hd)
        label = f"{p.get('brand', '')} {p.get('name', '')}".strip()
        out.append({"after_heading": place, "source": "product", "page": p.get("url"), "alt_text": label, "caption": label,
                    # PR 33: the same product fields as the photo test (variant, volume, identifiers... when Milica gave them)
                    "product": product_match.product_fields(p)})
    return out


def _collect(slots: list[dict], o: dict, v: dict, research: bool, problems: list[str]) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """Candidates per slot, in the owner's order: official brand/place pages, then the free library (Pixabay/Pexels). Returns (candidates by id,
    candidate ids per slot). Each image candidate gets a small preview for the Designer to look at."""
    by_id: dict[str, dict] = {}
    per_slot: dict[str, list[str]] = {s["slot"]: [] for s in slots}
    product_text = any(s["source"] == "product" for s in slots)
    if photo_review.editorial_beauty(v):
        for s in slots:
            if s["source"] in ("brand", "instagram", "product"):
                s["source"] = "stock"
    if not research:
        for s in slots:   # owner 2026-12-17: without the search a product still never gets a stand-in
            if s["source"] == "product" or s.get("product_text"):
                s["why"] = "pretraga fotografija je isključena (podešavanje ili probni režim)"
        return by_id, per_slot
    brand: list[dict] = []
    # product pages from the text (checked when it was written) carry the brand's own product photos: read them first
    pages = list(dict.fromkeys(_product_pages(v)[:2] + [u for u in (o.get("brand_pages") or []) if isinstance(u, str)]))
    media = product_sources.media_hosts_for(v)
    if not product_text and (own := _own_pages(v)):   # owner 2026-12-25: Milica's sources of the place itself come first
        pages = list(dict.fromkeys(own + pages))
        media = media - {images._base_host(u.split("/")[2]) for u in own}
    net = product_sources.production_budget()   # every request of the product search, robots and sitemaps included
    # a product text takes its photos only through the product search (classified, checked sources): no general brand pages
    if not product_text and any(s["source"] in ("brand", "instagram") for s in slots) and pages:
        brand, bp = images.gather_candidates(pages, exclude_hosts=media)
        problems += bp
        for c in brand:
            by_id[c["id"]] = c
    stocks = _stocks()
    previews = 0
    # PR 34: all products of the text are searched together: each gets its basic search first, then those without a
    # good candidate, then more photos, in parallel, within the article's one budget (shared pages read once)
    prod_slots = [s for s in slots if s["source"] == "product"]
    # PR 35: the brand library (pages that worked, Milica's already-paid search results, pauses, confirmed sites); it
    # never stops the search: without it Nina searches exactly as before
    # Review 18.12., point 7: if the library can't be read in full, only the owner's rejections and pauses are used (and
    # that is reported); if even those can't be read, this step fails and is retried later — never a search that could
    # open a source the owner rejected.
    memory = None
    if prod_slots:
        memory = brand_store.load(v, "produkcija")
        if memory.degraded:
            problems.append(memory.degraded)
    found_all = product_sources.search_many(
        [s.get("product") or {} for s in prod_slots], v, media, net, product_sources.production_prepare, workers=PRODUCT_WORKERS,
        memory=memory)
    if memory is not None:
        saved = brand_store.record(memory, found_all, v)   # what this search learned (checks, pauses, pages that worked)
        if not saved.get("saved"):   # third review, point 3: a failed save is reported, never shown as saved
            problems.append(saved.get("error") or "biblioteka brendova nije sačuvala ovu pretragu")
    searches = dict(zip((s["slot"] for s in prod_slots), found_all))
    for s in slots:
        ids: list[str] = []
        if s["source"] == "instagram":
            ids = [c["id"] for c in brand if c["kind"] == "instagram"]
        if s["source"] == "brand":
            ids = [c["id"] for c in brand if c["kind"] == "image"]
        if s["source"] == "product":   # that product's own pages: Milica's link, then official fallbacks (owner 17.12.)
            found, attempts, bad = searches[s["slot"]].finish()
            found = [c for c in found if not product_sources.proven_other(c)]   # never offered (already left out by the search)
            # owner 2026-12-25: first the photos of this very product she already approved with another article
            found = (photo_review.library(s.get("product") or {}, str(v["article_id"])) if v.get("article_id") else []) + found
            s["attempts"] = attempts
            failed = [f"{a['role']}: {a.get('result', '')}" for a in attempts if a.get("ok") is False]
            problems += [f"{s.get('want', '')} — {x}"[:200] for x in failed[:3]]
            s["why"] = "" if found else ("; ".join(failed[:2]) or (f"nijedna pronađena fotografija nije upotrebljiva ({bad[0]['reason']})"
                                                                   if bad else "na stranicama nema dovoljno velikih fotografija"))
            for i, c in enumerate(found):
                c["id"] = f"p{s['slot']}{i + 1}"
                c["product_brand"] = (s.get("product") or {}).get("brand") or ""
                c["photo_product"] = s.get("product") or {}
                by_id[c["id"]] = c
                ids.append(c["id"])
        if s["source"] in ("brand", "stock") and not ids and stocks and s.get("stock_query") and not s.get("no_stock"):
            found = []
            for name, key in stocks:
                try:
                    found += images.stock_search(name, s["stock_query"], key)
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{name} ({s['stock_query']}): {str(e)[:100]}")
            for i, c in enumerate(found):
                c["id"] = f"s{s['slot']}{i + 1}"
                by_id[c["id"]] = c
                ids.append(c["id"])
        elif s["source"] == "stock" and not stocks:
            problems.append("Besplatne fotografije nisu povezane (PIXABAY_API_KEY i režim Uživo)")
        per_slot[s["slot"]] = ids
    # owner 2026-12-21: what she recorded for a product's source in the brand library holds for EVERY use of its photos —
    # the featured photo, a photo in the text, a composition: a refused or expired source of that product's own brand,
    # or one whose terms limit editing, is never offered (a source of another brand on the same domain doesn't count)
    seen_rights: dict[tuple[str, str], dict] = {}
    for c in by_id.values():
        if c["kind"] != "image" or c.get("stock") or not str(c.get("id", "")).startswith("p"):
            continue
        key = (c.get("page_url") or "", c.get("product_brand") or "")
        if key not in seen_rights:
            seen_rights[key] = cover.source_rights(key[0], key[1])
        c["rights"] = seen_rights[key]
        ok, why = cover.eligible(c["rights"])
        if not ok:
            c["refused_rights"] = why
    refused = {i for i, c in by_id.items() if c.get("refused_rights")}
    if refused:
        for s in slots:   # never offered to her; the owner still sees them, marked as not allowed
            s["refused"] = [i for i in per_slot[s["slot"]] if i in refused]
            per_slot[s["slot"]] = [i for i in per_slot[s["slot"]] if i not in refused]
        for why in sorted({by_id[i]["refused_rights"] for i in refused}):
            problems.append(f"izostavljene fotografije: {why}")
    # previews: brand photos are downloaded once (kept for later), libraries send a small size; a product's own photos first
    for c in sorted(by_id.values(), key=lambda c: 0 if str(c.get("id", "")).startswith("p") else 1):
        if c["kind"] != "image" or previews >= MAX_PREVIEWS or c.get("preview"):
            continue
        try:
            if c.get("stock"):
                c["preview"] = images.fetch_preview(c["preview_url"])
            else:
                c["data"], c["w"], c["h"] = images.download_image(c["image_url"])
                c["preview"] = images.thumbnail(c["data"])
            previews += 1
        except Exception as e:  # noqa: BLE001 - a photo that can't be read is not offered
            c["unusable"] = str(e)[:100]
    for c in by_id.values():   # owner 2026-12-28 (V10): Nina knows before she looks whether it is a scene or a packshot
        if c["kind"] == "image" and not c.get("look") and (c.get("data") or c.get("preview")):
            c["look"] = inline_art.look(c.get("data") or c["preview"])
    for s in slots:   # a product text: its featured photo may only be a photo of its products or of the brand
        if s.get("product_text") and s["slot"] == "featured":
            # PR 33: only photos that fill the featured size (seed web_featured) by cropping, never enlarged
            fits = [i for i in by_id if i.startswith("p") and (by_id[i].get("formats") or {}).get("featured", {}).get("ok", True)
                    and not product_sources.proven_other(by_id[i]) and not by_id[i].get("refused_rights")
                    and by_id[i].get("data") and _single_editorial([(by_id[i]["data"], {})])]
            per_slot["featured"] = list(dict.fromkeys(per_slot["featured"] + fits))
    for s in slots:
        if s["source"] == "product" and per_slot[s["slot"]] and not any(by_id[i].get("preview") for i in per_slot[s["slot"]]):
            bad = next((by_id[i]["unusable"] for i in per_slot[s["slot"]] if by_id[i].get("unusable")), "")
            s["why"] = f"fotografije sa stranice nisu mogle da se preuzmu ({bad})" if bad else "fotografije nisu pregledane"
            problems.append(f"{s.get('want', '')}: {s['why']}")
        per_slot[s["slot"]] = [i for i in per_slot[s["slot"]] if by_id[i]["kind"] == "instagram" or by_id[i].get("preview")]
        # owner 2026-12-28: authentic editorial and campaign photos first, a catalogue packshot last (never the default)
        per_slot[s["slot"]].sort(key=lambda i: (by_id[i].get("look") or {}).get("look") == "katalog")
    return by_id, per_slot


PICK_SCHEMA = {"type": "object", "properties": {"picks": {"type": "array", "items": {"type": "object", "properties": {
    "slot": {"type": "string"}, "candidate_id": {"type": "string"}, "reason": {"type": "string"},
    # owner 2026-12-17: a product's photo is used only when the Designer is sure it shows exactly that product
    "identity": {"type": "string", "enum": ["tacan", "model_tacan", "slican", "nesigurno"]},
    # reviewer 2026-12-28: a person or campaign shot on a studio backdrop stays as it is; an object alone is a packshot
    "person": {"type": "boolean"},
    # owner 2026-12-29 (V12): Nina as art director: her own scene for this product's editorial processing (materials,
    # light, mood fitting the product's character); used only if the photo needs processing
    "scene": {"type": "string"}},
    "required": ["slot", "candidate_id"]}},
    # owner 2026-12-29: every offered photo that shows a person (also one already in the text): never cut or restyled
    "people": {"type": "array", "items": {"type": "string"}}}, "required": ["picks"]}


def _verified_car_model(candidate: dict) -> bool:
    """Official car model photo; engine or equipment may be visually unverifiable, never contradict the source."""
    product = candidate.get("photo_product") or {}
    ident = product_match.Identity(product)
    match = candidate.get("match") or {}
    models = set(ident.codes[:1] or ident.letter_codes[:1])
    return bool(ident.is_car and models & set(match.get("hits") or [])
                and match.get("level") in ("tacno", "delimicno")
                and product_sources.is_brand_host(candidate.get("host") or "", ident.brand)
                and not product_sources.proven_other(candidate))


def _photo_label(candidate: dict | None, alt: str, caption: str) -> tuple[str, str]:
    if candidate and candidate.get("model_only"):
        label = "Fotografija modela; motor i paket opreme nisu potvrđeni."
        return f"{alt} — {label}", f"{caption or alt}. {label}"[:200]
    return alt, caption


def _checked_inline(c: dict, data: bytes, label: str, slot: dict, picks: dict, *, theme: str, key: str) -> dict | None:
    """Owner 2026-12-28 (V10): Nina checks a chosen photo for the text herself before the owner sees it. An editorial
    photo goes in as it is when it is big and sharp; a catalogue packshot is stylized (only when its source allows
    editing) or not used. A photo that is not used stays among the suggestions, with the reason on its place."""
    if c.get("kind") == "instagram":
        return {"data": data, "w": 0, "h": 0, "composition": None, "original": None, "note": ""}
    r = inline_art.prepare_inline(data, c, label, theme=theme, key=f"{label}|{c.get('image_url') or ''}", art=key,
                                  edits=_edits_on(), local_fallback=_local_fallback())
    if r["ok"]:
        return r
    if r.get("pending") and _edits_on() and not slot.get("pending"):   # owner 2026-12-29 (V12): planned for Nina's editorial processing (free here)
        sort, placement = slot.get("_place") or (0, "")
        src = {"image_url": c.get("image_url") or "", "page_url": c.get("page_url") or "", "publisher": c.get("publisher") or ""}
        q = _queue_edit(_EDITING.get()["article_id"], sort, data, label, placement, src, r["plan"],
                        rights=c.get("rights") or cover.source_rights(c.get("page_url") or "", c.get("product_brand") or ""),
                        identity="Ninin izbor (" + str(c.get("identity") or "tacan") + ")")
        if q["state"] == "obradjeno":   # this very photo of this product was processed before: reused, free
            got = _reuse_edit(q["row"])
            if got:
                return got
        slot["pending"] = q["state"]
    slot["why"] = r["why"]
    picks.pop(slot["slot"], None)   # not used: photo_review.save keeps it as a suggestion
    return None


def _pending_status(place: str, made: dict) -> dict:
    kind = "neuspela_obrada" if made.get("pending") == "neuspelo" else "ceka_obradu"
    return {"place": place, "kind": kind, "why": made["why"], "edit_id": made.get("edit_id")}


def photo_review_state(state: str) -> str:
    return {"neuspelo": "ranija editorial obrada ove fotografije nije prošla Ninu proveru (ne ponavlja se automatski)",
            "u_obradi": "obrada je u toku"}.get(state, photo_edits.STATE_LABEL.get(state, state))


def _reuse_edit(row: dict, v: dict | None = None) -> dict | None:
    """A processed photo from the library (photo_edits), as _checked_inline's answer: no new cost. Never when the
    source's rights no longer allow the processing (reviewer 2026-12-29)."""
    if not _rights_now(row, v)[0]:
        return None
    try:
        data = storage.read(row["result_path"])
        orig = storage.read(row["original_path"])
    except Exception:  # noqa: BLE001
        return None
    from PIL import Image as _Image
    import io as _io
    w, h = _Image.open(_io.BytesIO(data)).size
    comp = {**(row["qc"] or {}).get("composition", {}), "reused_edit": str(row["id"])}
    return {"ok": True, "data": data, "w": w, "h": h, "composition": comp or {"reused_edit": str(row["id"])}, "original": orig,
            "note": f"„{row['product']}“: upotrebljena je ranije editorial obrađena fotografija iz biblioteke (bez novog troška)."}


MAX_FALLBACKS = 2


def _first_good(c: dict, s: dict, picks: dict, by_id: dict, per_slot: dict, label: str, *, theme: str,
                key: str) -> tuple[dict, dict | None]:
    """The chosen photo after Nina's check, or (reviewer 2026-12-28) the next photo of the same place that passes it:
    only one from the same product page as the chosen one (the same product, which the Designer confirmed), or for a
    free-library place the next free photo. At most MAX_FALLBACKS more are looked at; nothing is paid for."""
    data, _, _ = _materialize(c)
    placed = _checked_inline(c, data, label or c.get("alt", ""), s, picks, theme=theme, key=key)
    if placed or c.get("kind") == "instagram":
        return c, placed
    first_why = s.get("why") or ""
    tried = 0
    for i in per_slot.get(s["slot"]) or []:
        c2 = by_id.get(i)
        if tried >= MAX_FALLBACKS or not c2 or c2 is c or c2.get("kind") != "image" or c2.get("refused_rights") \
                or c2.get("existing"):
            continue
        # reviewer 2026-12-28: a page often shows similar products too; only a photo whose own words name exactly
        # this product ("tacno") may stand in, otherwise the place stays empty with its reason. Owner 2026-12-29: from
        # any source of the place (another page, a shop, a photo she approved before), not only the same page
        same = (c.get("stock") and c2.get("stock") and not s.get("product_text") and s.get("source") != "product") or \
            (not c2.get("stock") and (c2.get("match") or {}).get("level") == "tacno" and not product_sources.proven_other(c2))
        if not same:
            continue
        tried += 1
        try:
            d2, _, _ = _materialize(c2)
        except Exception:  # noqa: BLE001
            continue
        if placed := _checked_inline(c2, d2, label or c2.get("alt", ""), s, picks, theme=theme, key=key):
            picks[s["slot"]] = i
            s["why"] = ""
            if s.pop("pending", None) and _edits_on():   # an editorial photo of the product makes the processing needless
                db.exec("""update photo_edits set state = 'odbaceno', updated_at = now() where article_id = %s
                           and lower(product) = lower(%s) and state = 'ceka' and target = 'u_tekstu'""",
                        [_EDITING.get()["article_id"], label])
            placed["note"] = (placed["note"] + " " if placed["note"] else "") + \
                f"„{label}“: izabrana fotografija nije prošla proveru ({first_why}), pa je stavljena sledeća iz izvora " \
                f"{c2.get('host') or 'proizvoda'} (njen opis navodi baš ovaj proizvod)."
            return c2, placed
    s["why"] = first_why
    return c, None


def _instagram_library(article_id: str, v: dict, notes: list[str], problems: list[str]) -> None:
    """Owner 2026-12-28: the official Instagram posts and Reels of the text's products go to the library (free Graph API
    reads, each account at most once in brand_media.REFRESH_DAYS). Never stops the visuals."""
    try:
        r = brand_media.discover_for_article(article_id, (v.get("extra") or {}).get("products") or [])
        notes += r["notes"][:2]
    except Exception as e:  # noqa: BLE001
        problems.append(f"Instagram biblioteka: {str(e)[:120]}")


def _instagram_embed(article_id: str, sort: int, slot: dict, *, alt: str, caption: str, placement: str, run_id) -> dict | None:
    """An empty product place in the text gets the brand's own Instagram post of exactly that product, embedded (the
    post stays on Instagram, nothing is copied). Only from the library: official account, exact product, not refused."""
    if slot.get("source") != "product" or not slot.get("product"):
        return None
    try:
        rows = brand_media.for_product(slot["product"], kinds=("objava", "reel", "karusel"))
    except Exception:  # noqa: BLE001 - the library is an extra, never a reason to fail
        return None
    if not rows:
        return None
    m = rows[0]
    return _save_embed(article_id, sort, {"image_url": m["permalink"], "page_url": f"https://www.instagram.com/{m['account']}/",
                                          "publisher": f"@{m['account']}"}, alt=alt, caption=caption, placement=placement, run_id=run_id)


class PhotoLinkError(ValueError):
    """Why a photo from a link the owner sent is not placed (shown to her as it is)."""

    def __init__(self, msg: str, status: int = 422) -> None:
        super().__init__(msg)
        self.status = status


def place_from_url(article_id: str, image_url: str, *, page_url: str = "", product: str = "", placement: str = "",
                   replace_id: str = "", confirm_identity: bool = False, user_id: str | None = None) -> dict:
    """See _place_from_url. A catalogue packshot from her link gets Nina's editorial edit (one paid image edit, under
    the Budget); an editorial photo goes in as it is (free)."""
    tok = _EDITING.set({"article_id": str(article_id)})
    try:
        return _place_from_url(article_id, image_url, page_url=page_url, product=product, placement=placement,
                               replace_id=replace_id, confirm_identity=confirm_identity, user_id=user_id)
    finally:
        _EDITING.reset(tok)


def _place_from_url(article_id: str, image_url: str, *, page_url: str = "", product: str = "", placement: str = "",
                    replace_id: str = "", confirm_identity: bool = False, user_id: str | None = None) -> dict:
    """Owner 2026-12-29: she sends the direct address of a photo (and, best, the page it is on); Nina downloads it the
    normal way (no protection is bypassed), records the source, checks that it shows exactly the product (the words of
    the address and of the page; otherwise only with her confirmation), checks it like her own picks (quality, the
    catalogue look: a packshot is edited when the source allows editing, never placed as it is) and puts it in the
    product's section. Raises PhotoLinkError with the reason."""
    from urllib.parse import urlsplit
    a = db.one("select * from articles where id = %s", [article_id])
    if not a:
        raise PhotoLinkError("Članak ne postoji.", 404)
    if a["state"] in ("publishing", "published"):
        raise PhotoLinkError("Objavljen tekst se ne menja.", 409)
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    # PR 64 review: the real addresses are opened; the masked ones (no token, signature or key) go into records and messages
    raw_img, raw_page = image_url.strip(), page_url.strip()
    img_url, page = photo_checks.safe_url(raw_img), photo_checks.safe_url(raw_page)
    if not img_url or not raw_img.lower().startswith(("https://", "http://")):
        raise PhotoLinkError("Upiši ispravnu adresu fotografije (https://…).", 400)
    if raw_page and (why := photo_checks.source_page_error(raw_page)):
        raise PhotoLinkError(f"Stranica izvora: {why}.", 400)
    media = images.media_hosts()
    for u in (raw_img, raw_page):   # never from a media or photo-agency site (standing rule), also with her confirmation
        if u and images.is_media(u, media):
            raise PhotoLinkError(f"{urlsplit(u).hostname} je medijski sajt ili foto-agencija: odatle se fotografije ne uzimaju. "
                                 "Pošalji fotografiju sa sajta brenda ili pouzdane prodavnice.", 400)
    prods = [p for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict)]
    want = images._fold(product or "")
    prod = next((p for p in prods if want and want in images._fold(f"{p.get('brand') or ''} {p.get('name') or ''}")), None)
    if product and prod is None:
        raise PhotoLinkError(f"Proizvod „{product}“ nije među proizvodima teksta.", 400)
    old = None
    if replace_id:
        old = db.one("""select * from visual_assets where id = %s and article_id = %s and social_post_id is null and active
                        and format in ('web_inline', 'web_embed')""", [replace_id, article_id])
        if not old:
            raise PhotoLinkError("Fotografija koju menjaš nije (više) u tekstu.", 404)
    host = (urlsplit(raw_page or raw_img).hostname or "").removeprefix("www.")
    rights = cover.source_rights(page or img_url, (prod or {}).get("brand") or "")
    bad = rights.get("source_state") if rights.get("source_state") in ("odbijeno", "isteklo") else ""
    if not bad and not prod:   # no brand to match: any refused or expired source on this host and path counts
        bad = next((st for u in (page or img_url, img_url) if (st := cover.refused_on_host(u))), "")
    if bad:   # refused before anything is downloaded
        raise PhotoLinkError(f"Izvor {host}: {cover.SOURCE_TEXT.get(bad, bad)}, pa se njegove fotografije ne koriste. "
                             "Promeni stanje izvora u Biblioteci brendova ako to više ne važi.", 409)
    try:
        data, w, hh = images.download_image(raw_img)
    except images.ImageRejected as e:
        refused = re.search(r"\b(401|403|429|503)\b|odbija|zaštit", str(e))
        raise PhotoLinkError(f"Fotografija nije preuzeta: {e}." + (
            " Studio ne zaobilazi zaštitu sajta; sačuvaj je sa stranice i dodaj „Sa računara“ kao tuđu fotografiju "
            "sa adresom izvora." if refused else "")) from e
    alt_on_page, title = "", ""
    if page:   # the page's own words about this photo (one normal request; a refusal only means fewer words)
        try:
            body, _, final = images._get(raw_page, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES)
            pg = page_images.read(body.decode("utf-8", "replace"), final)
            title = pg.get("title") or ""
            key = raw_img.split("?")[0]
            alt_on_page = next((im.get("alt") or im.get("card") or "" for im in pg["images"] if im["url"].split("?")[0] == key), "")
        except Exception:  # noqa: BLE001
            pass
    label = f"{(prod or {}).get('brand') or ''} {(prod or {}).get('name') or ''}".strip()
    identity, ident_note = "", ""
    if prod:
        ident = product_match.Identity(product_match.product_fields(prod))
        j = product_match.judge(ident, alt_on_page, "", f"{title} {urlsplit(page).path if page else ''}", product_page=bool(page),
                                file_text=product_sources._file_words(raw_img))
        if j["level"] == "pogresno":
            raise PhotoLinkError(f"Fotografija prikazuje drugi proizvod: {j.get('reason') or ''}", 409)
        if j["level"] == "tacno":
            identity, ident_note = "tacno", "adresa i stranica navode baš ovaj proizvod"
        elif confirm_identity:
            identity, ident_note = "vlasnica", "vlasnica je potvrdila da je na fotografiji baš ovaj proizvod"
        else:
            raise PhotoLinkError(f"Iz adrese i stranice se ne vidi da je na fotografiji baš „{label}“ "
                                 f"({j.get('reason') or 'nema naziva proizvoda'}). Pošalji i stranicu proizvoda, ili potvrdi da je to taj proizvod.", 409)
    cat = db.val("select name_sr from categories where id = %s", [a["category_id"]]) if a.get("category_id") else ""
    art_key = inline_art.category_key(cat or "", v["headline"] or "", prods)
    r = inline_art.prepare_inline(data, {"rights": rights, "alt": alt_on_page, "page_title": title}, label or v["headline"],
                                  theme=f"{v['headline']} {cat or ''}", key=f"{img_url}", art=art_key,
                                  edits=_edits_on(), local_fallback=_local_fallback())
    if not r["ok"] and not r.get("pending"):
        raise PhotoLinkError(f"Nina je proverila fotografiju i ne stavlja je u tekst: {r['why']}.")
    where = placement.strip() or (old["placement"] if old else "")
    if not where and prod:
        slot = next((x for x in _product_slots(v, photo_review.headings(v.get("body_md"))) if x["alt_text"] == label), None)
        where = (slot or {}).get("after_heading") or ""
    if not old and where:
        there = db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                          and format in ('web_inline', 'web_embed') and placement = %s order by sort""", [article_id, where])
        if any(photo_review.by_owner(x) for x in there):
            raise PhotoLinkError(f"Na kraju odeljka „{where.removeprefix('¶ ')}“ već je tvoja fotografija: izaberi drugi "
                                 "odeljak ili prvo ukloni tu fotografiju.", 409)
        # PR 64 review: her photo takes the place of Nina's there (a catalogue photo, an AI illustration, an embed)
        old = there[0] if there else None
        if len(there) > 1:
            db.exec("update visual_assets set active = false where id = any(%s)", [[x["id"] for x in there[1:]]])
    sort = old["sort"] if old else (db.val("""select coalesce(max(sort), 0) + 1 from visual_assets where article_id = %s and active
                                              and social_post_id is null and format in ('web_inline', 'web_embed')""", [article_id]))
    src = {"image_url": img_url, "page_url": page or img_url, "publisher": host, "host": host}
    if r.get("pending"):   # owner 2026-12-29 (V12): a packshot from her link waits for the processing she starts
        q = _queue_edit(article_id, sort, data, label or (v["headline"] or ""), where, src, r["plan"], rights=rights,
                        identity=identity or "vlasnica", replaces=str(old["id"]) if old else None)
        if q["state"] != "obradjeno" or not (got := _reuse_edit(q["row"])):
            est = float(q["row"]["est_eur"] or 0)
            db.audit("user" if user_id else "system", str(user_id or "studio"), "inline_photo.from_url_queued", "article",
                     article_id, {"edit_id": str(q["row"]["id"]), "image_url": img_url, "identity": identity})
            return {"ok": True, "pending": True, "edit_id": str(q["row"]["id"]), "state": q["state"], "placement": where,
                    "identity": identity, "est_eur": est, "stylized": False, "replaced_id": "",
                    "note": (f"Kataloška fotografija čeka Ninu editorial obradu (procena {est:.2f} €). Pokreni je u "
                             "„Obrada fotografija“." if q["state"] == "ceka" else photo_review_state(q["state"]))}
        r = got
    if old and not db.one("update visual_assets set active = false where id = %s and active returning id", [old["id"]]):
        raise PhotoLinkError("Fotografija koju menjaš je u međuvremenu promenjena.", 409)
    row = _save_inline(article_id, sort, r["data"], r["w"], r["h"], origin="source_image", alt=label or (v["headline"] or ""),
                       caption=label, placement=where, run_id=None, source=src, composition=r["composition"],
                       original=r["original"],
                       report={"from": photo_review.OWNER_LINK, "identity": identity or "bez_proizvoda", "identity_note": ident_note})
    db.audit("user" if user_id else "system", str(user_id or "studio"), "inline_photo.from_url", "article", article_id,
             {"asset_id": str(row["id"]), "image_url": img_url, "identity": identity, "stylized": bool(r["composition"])})
    qc = visual_qc.check(article_id, v, None, art_key)
    visual_qc.save(article_id, qc)
    return {"ok": True, "asset_id": str(row["id"]), "placement": where, "stylized": bool(r["composition"]),
            "identity": identity, "note": r["note"] or "", "qc": qc["summary"],
            "replaced_id": str(old["id"]) if old else ""}


def _illustrations_made(article_id: str) -> int:
    """How many of Cliché's illustrations the text already has: the next one gets another view."""
    return int(db.val("""select count(*) from visual_assets where article_id = %s and active and social_post_id is null
                         and format = 'web_inline' and caption = %s""", [article_id, inline_art.AI_CAPTION]) or 0)


def _kept_illustration(article_id: str, placement: str, taken: set[str]) -> str:
    """The id of Cliché's AI illustration that already stands in this place (not yet kept for another place), or ""."""
    rid = db.val("""select id from visual_assets where article_id = %s and active and social_post_id is null and format = 'web_inline'
                    and caption = %s and coalesce(placement, '') = %s and not (id::text = any(%s)) order by sort limit 1""",
                 [article_id, inline_art.AI_CAPTION, placement or "", list(taken)])
    return str(rid) if rid else ""


def _ig_first(article_id: str, sort: int, s: dict, c: dict | None, *, alt: str, caption: str, placement: str,
              run_id) -> dict | None:
    """Owner 2026-12-29: the brand's own Instagram post of exactly this product (an editorial or campaign photo) comes
    before a stylized catalogue packshot."""
    if not c or c.get("kind") != "image" or c.get("person") or s.get("source") != "product" \
            or (c.get("look") or {}).get("look") != "katalog":
        return None
    return _instagram_embed(article_id, sort, s, alt=alt, caption=caption, placement=placement, run_id=run_id)


def _from_library(article_id: str, sort: int, *, product: dict, alt: str, placement: str, run_id, art_key: str,
                  theme: str, notes: list[str], status: dict) -> dict | None:
    """Owner 2026-12-29 (V12): before a place stays without a product photo, the photos Nina already has of exactly this
    product: her earlier suggestions for this text (exact product, not refused) and the same product's photos in other
    texts (from their saved original). Each goes through the same editorial processing; nothing is enlarged. Free."""
    label = f"{product.get('brand') or ''} {product.get('name') or ''}".strip()
    if not label:
        return None
    place = alt or placement or label
    rows = db.all("""select id, image_url, page_url, publisher, credit, license, stock, full_path, rights_state
                     from photo_candidates where article_id = %s and status = 'predlog' and identity = 'tacan'
                     and rights_state <> 'zabranjeno' and downloadable and proposed_use = 'u_tekstu' and product = %s
                     order by created_at limit 3""", [article_id, label])
    # the library: the same product's photo in another text that she approved (approved, scheduled or published), still
    # active there, never one whose identity was not confirmed
    others = db.all("""select v.id, v.storage_path, v.composition, v.source_url, v.source_page_url, v.credit from visual_assets v
                       join articles x on x.id = v.article_id
                       where v.article_id <> %s and v.format = 'web_inline' and v.origin = 'source_image' and v.alt_text = %s
                       and v.active and v.storage_path is not null
                       and x.state in ('approved', 'scheduled', 'publishing', 'published')
                       and coalesce(v.render_report->>'identity', '') not in ('nepotvrdjen', 'nesigurno', 'slican')
                       order by v.created_at desc limit 3""", [article_id, label])
    done = photo_edits.done_for(label)
    if done and (got := _reuse_edit(done)):
        src = {"image_url": done["image_url"], "page_url": done["page_url"], "publisher": done["publisher"],
               "host": brand_library_host(done["page_url"])}
        row = _save_inline(article_id, sort, got["data"], got["w"], got["h"], origin="source_image", alt=label, caption=label,
                           placement=placement, run_id=run_id, source=src, composition=got["composition"],
                           original=got["original"], report={"from_library": "obrada", "edit_id": str(done["id"])})
        notes.append(got["note"])
        status["ok"].append({"place": place, "how": "editorial obrada iz biblioteke (bez novog troška)", "kind": "obrada"})
        return row
    tries = [("predlog", r) for r in rows] + [("biblioteka", r) for r in others]
    for kind, r in tries:
        page = r.get("page_url") or r.get("source_page_url") or ""
        rights = cover.source_rights(page, product.get("brand") or "") if page else {}
        if rights.get("source_state") in ("odbijeno", "isteklo"):
            continue
        try:
            if kind == "predlog":
                data, _, _ = images.normalize(storage.read(r["full_path"])) if r["full_path"] else photo_review._download(r)
            else:
                orig = (r.get("composition") or {}).get("source_path") or r["storage_path"]
                data = storage.read(orig)
        except Exception:  # noqa: BLE001 - a photo that can't be read is skipped
            continue
        got = inline_art.prepare_inline(data, {"rights": rights}, label, theme=theme, key=f"lib|{r['id']}", art=art_key,
                                        edits=_edits_on(), local_fallback=_local_fallback())
        if got.get("pending") and not photo_edits.waiting(article_id, label, "u_tekstu"):
            _queue_edit(article_id, sort, data, label, placement,
                        {"image_url": r.get("image_url") or r.get("source_url") or page, "page_url": page,
                         "publisher": (r.get("publisher") or r.get("credit") or "").removeprefix("Foto: ")}, got["plan"],
                        rights=rights, identity="biblioteka (" + kind + ")")
        if not got["ok"]:
            continue
        src = {"image_url": r.get("image_url") or r.get("source_url") or page, "page_url": page,
               "publisher": (r.get("publisher") or r.get("credit") or "").removeprefix("Foto: "), "host": brand_library_host(page)}
        row = _save_inline(article_id, sort, got["data"], got["w"], got["h"], origin="source_image", alt=label, caption=label,
                           placement=placement, run_id=run_id, source=src, composition=got["composition"],
                           original=got["original"], report={"from_library": kind})
        if kind == "predlog":
            db.exec("update photo_candidates set status = 'iskorisceno', updated_at = now() where id = %s", [r["id"]])
        notes.append(f"Za „{place}“ je upotrebljena " + ("ranije pronađena fotografija ovog proizvoda (predlog)" if kind == "predlog"
                     else "fotografija istog proizvoda iz biblioteke (drugi tekst)") +
                     (", editorial stilizovana." if got["composition"] else "."))
        status["ok"].append({"place": place, "how": "stilizovana fotografija proizvoda" if got["composition"] else "fotografija proizvoda",
                             "kind": "obrada" if got["composition"] else "proizvod"})
        return row
    return None


def _place_fallback(article_id: str, sort: int, *, product: dict | None, alt: str, placement: str, run_id, level: str,
                    art_key: str, palette, notes: list[str], status: dict, why: str, theme: str = "",
                    atmosphere: bool = True) -> dict | None:
    """A place in the text without a good photo. Owner 2026-12-29 (V12): for a PRODUCT the real sources come first and
    are exhausted: the brand's official Instagram post of exactly that product, then the photos Nina already has of it
    (suggestions, the library). An AI illustration is never a stand-in for a product photo, and no credit is spent on
    one for a product that was not found: the place is reported as unresolved. Only a place that is not about a product
    may get ONE atmosphere illustration per text (marked as AI, no product)."""
    place = alt or placement or "fotografija u tekstu"
    if product:
        # owner 2026-12-29 (V12) order: Cliché's library first (an already processed photo of the product is free), then
        # the brand's official Instagram post; a planned processing waits for her; else the product is skipped, unpaid
        lib = _from_library(article_id, sort, product=product, alt=alt, placement=placement, run_id=run_id, art_key=art_key,
                            theme=theme, notes=notes, status=status)
        if lib:
            return lib
        emb = _instagram_embed(article_id, sort, {"source": "product", "product": product}, alt=alt, caption="",
                               placement=placement, run_id=run_id)
        if emb:
            notes.append(f"Za „{place}“ je ugrađena objava sa zvaničnog Instagram naloga brenda (ostaje na Instagramu).")
            status["ok"].append({"place": place, "how": "Instagram objava brenda", "kind": "proizvod"})
            return emb
        label = f"{product.get('brand') or ''} {product.get('name') or ''}".strip()
        if (w := photo_edits.waiting(article_id, label, "u_tekstu")):
            est = sum(float(x["est_eur"] or 0) for x in w)
            status["unresolved"].append({"place": place, "product": label, "kind": "ceka_obradu", "edit_id": str(w[0]["id"]),
                                         "why": f"originalna fotografija je pronađena i čeka editorial obradu (procena {est:.2f} €, "
                                                "pokrećeš je ti)"})
            return None
    elif atmosphere and _ai_ok(level) and _illustrations_made(article_id) == 0:
        data, origin = _ai_image(inline_art.illustration_prompt(art_key, 0), run_id, INLINE_SIZE, _ai_quality("inline", level),
                                 model=_ai_model("inline"), palette=palette, style=None, role="inline")
        if data is not None:
            data, w, h = images.normalize(data)
            d = inline_art.direction(art_key)
            row = _save_inline(article_id, sort, data, w, h, origin=origin or "placeholder",
                               alt=f"AI ilustracija ({d['kategorija']})", caption=inline_art.AI_CAPTION, placement=placement,
                               run_id=run_id)
            notes.append(f"Za „{place}“ je stavljena jedna Cliché AI ilustracija atmosfere (označena kao AI, bez proizvoda).")
            status["ok"].append({"place": place, "how": "AI ilustracija atmosfere (Cliché)", "kind": "atmosfera"})
            return row
    status["unresolved"].append({"place": place, "why": (why or "nije nađena odgovarajuća fotografija") +
                                 ("; preskočeno, bez troška (AI ilustracija nije zamena za fotografiju proizvoda)" if product else ""),
                                 **({"kind": "nema_fotografije"} if product else {}),
                                 **({"product": f"{product.get('brand') or ''} {product.get('name') or ''}".strip()} if product else {})})
    return None


def _restyle_existing(article_id: str, asset: dict, sort: int, *, theme: str, key: str, run_id: str | None,
                      brand: str = "", person: bool = False) -> dict:
    """A catalogue photo that already stands in the text, stylized from its own saved file (free: no download, no AI).
    Only a photo of Nina's, from a source whose recorded terms allow editing. {"ok", "note"} or {"ok": False, "why"}."""
    if photo_review.by_owner(asset) or not asset.get("storage_path") or asset.get("composition"):
        return {"ok": False, "why": "fotografiju je postavila vlasnica ili je već obrađena"}
    try:
        data = storage.read(asset["storage_path"])
    except FileNotFoundError:
        return {"ok": False, "why": "sačuvana fotografija više ne postoji"}
    page = asset.get("source_page_url") or ""
    rights = cover.source_rights(page, brand) if asset.get("third_party") else {}
    stock = asset.get("origin") == "stock_photo"
    person = person or bool((asset.get("render_report") or {}).get("person"))
    if person:   # owner 2026-12-29: a campaign photo of a person stays as it is, never cut onto a new scene
        if not (asset.get("render_report") or {}).get("person"):   # remembered, so later checks don't call it a catalogue photo
            db.exec("""update visual_assets set render_report = coalesce(render_report, '{}'::jsonb) || '{"person": true}'::jsonb
                       where id = %s""", [asset["id"]])
        return {"ok": False, "person": True, "why": "na fotografiji je osoba (kampanjski kadar): ostaje kakva jeste"}
    r = inline_art.prepare_inline(data, {"rights": rights, "stock": stock, "person": person}, asset.get("alt_text") or "", theme=theme,
                                  key=f"{asset.get('alt_text')}|{asset.get('content_hash')}", art=key,
                                  edits=_edits_on(), local_fallback=_local_fallback())
    if r.get("pending"):   # owner 2026-12-29 (V12): the photo stays until Nina's editorial processing replaces it
        src = {"image_url": asset.get("source_url") or page, "page_url": page,
               "publisher": (asset.get("credit") or "").removeprefix("Foto: ")}
        q = _queue_edit(article_id, sort, data, asset.get("alt_text") or "", asset.get("placement") or "", src, r["plan"],
                        rights=rights, identity="izabrala vlasnica iz predloga" if photo_review.chosen_by_owner(asset)
                        else "u tekstu", replaces=str(asset["id"]))
        if q["state"] == "obradjeno" and (got := _reuse_edit(q["row"])):
            r = got
        else:
            return {"ok": False, "pending": q["state"], "edit_id": str(q["row"]["id"]),
                    "why": r["why"] if q["state"] == "ceka" else photo_review_state(q["state"])}
    if not r["ok"]:
        return r
    src = {"image_url": asset.get("source_url") or page, "page_url": page,
           "publisher": (asset.get("credit") or "").removeprefix("Foto: "), "host": brand_library_host(page)}
    chosen = ({k: x for k, x in ((asset.get("render_report") or {}).get("input") or {}).items() if k != "photos"}
              if photo_review.chosen_by_owner(asset) else None)
    _save_inline(article_id, sort, r["data"], r["w"], r["h"], origin=asset["origin"], alt=asset.get("alt_text") or "",
                 caption=asset.get("caption") or "", placement=asset.get("placement") or "", run_id=run_id,
                 source=src if asset.get("third_party") else None, composition=r["composition"], original=r["original"],
                 report={"input": chosen, "restyled_from": str(asset["id"])} if chosen else {"restyled_from": str(asset["id"])})
    return {"ok": True, "note": r["note"] or f"„{asset.get('alt_text')}“: fotografija je stilizovana."}


# Set only by the worker of her targeted photo revisions: there a pause/limit in the photo choice makes the request
# wait. Every other caller (regular production, social posts, refresh) goes on as before without the choice.
LIMIT_WAITS: contextvars.ContextVar[bool] = contextvars.ContextVar("limit_waits", default=False)


def _pick(slots: list[dict], by_id: dict, per_slot: dict, art: dict, *, trigger: str, user_id: str | None,
          execution_id: str | None, problems: list[str], remark: str = "", looks: list[str] | None = None) -> dict[str, str]:
    """The Designer looks at the previews and picks a photo per slot (or none). One small call with low-detail images.
    looks (owner 2026-12-29): photos already in the text that only need her look (is it a person?), in the same call."""
    offered = sorted({i for ids in per_slot.values() for i in ids if by_id[i]["kind"] == "image"} | set(looks or []))
    if not offered:
        return {}
    product_text = any(s["source"] == "product" or s.get("product_text") for s in slots)
    art_key = inline_art.category_key(art.get("category") or "", art.get("headline") or "", [s.get("product") or {} for s in slots])
    cand_info = [{"id": i, "za_mesta": [s for s, ids in per_slot.items() if i in ids], "izvor": by_id[i].get("publisher"),
                  "izgled": (by_id[i].get("look") or {}).get("look") or "nepoznat",
                  "opis": by_id[i].get("alt", ""), "stranica": by_id[i].get("page_title", ""),
                  "proizvod": by_id[i].get("photo_product") or {}, "auto_model_dozvoljen": _verified_car_model(by_id[i]),
                  # PR 33: what the text around the photo says (a hint only: the look at the photo decides)
                  **({"provera_teksta": by_id[i]["match"]["reason"]} if by_id[i].get("match") else {})} for i in offered]
    task = {"korak": "izbor_fotografija",
            "uputstvo": ("Pogledaj priložene slike. Za svako mesto izaberi candidate_id fotografije koja zaista prikazuje ono o "
                         "čemu je to mesto (naslov sekcije, opis), u Cliché stilu. Ako nijedna ne odgovara, vrati 'none'. "
                          "Odgovori za svako mesto, uz razlog i kada biraš none. Ne biraj istu sliku dvaput unutar teksta. "
                         "Ne biraj plakate, oglase, kolaže, mutne ili male slike ni slike sa dodatim tekstom ili logom preko slike. "
                         + inline_art.pick_rules(art_key) + " Prednost imaju kampanjske i "
                         "editorijalne fotografije sa atmosferom i dobrim svetlom. Naslovna se seče na skoro kvadratni "
                         "isečak sa sredine: glavni motiv mora biti u sredini. Ako nijedna nije dovoljno dobra, 'none' je "
                         "bolji izbor od slabe slike: " + ("tada mesto ostaje prazno i vlasnica dodaje fotografiju (tekst je o "
                         "stvarnim proizvodima: AI i besplatne fotografije se ne koriste). " if product_text else
                         "tada sliku pravi AI u Cliché stilu. ") + "Za mesto proizvoda (kandidati p…) izaberi "
                         "sliku na kojoj je baš taj proizvod, oštru i veliku, najbolje u editorial ili kampanjskom kadru. Za svaki izbor upiši "
                         "identity: 'tacan' samo kada si sigurna da je na slici baš taj proizvod, model i varijanta (ili baš "
                         "to mesto), 'model_tacan' isključivo za automobil kada je auto_model_dozvoljen=true, jasno se vidi taj model i generacija, a samo motor ili paket opreme nije moguće videti. "
                         "Ne koristi model_tacan za drugi model, generaciju ili dokazano drugu varijantu. 'slican' je drugi model ili varijanta; 'nesigurno' kada ne možeš da proceniš. "
                         "Upiši person=true samo kada je na izabranoj fotografiji osoba (model, kampanjski ili modni kadar); "
                         "predmet sam na pozadini (torba, cipele, nakit, sat, bočica) je person=false. "
                         "U listu people upiši candidate_id SVIH ponuđenih fotografija na kojima je osoba (model, kampanjski "
                         "ili modni kadar), i onih koje nisi izabrala. "
                         "Stari idealni opis kadra nije uslov: bitno je da fotografija verno prikazuje stvarni predmet. Dozvolu vlasnica potvrđuje kasnije; ne odbacuj predlog samo zato što još nije upisana. "
                         "Za lokacije biraj stvarni enterijer ili eksterijer baš te lokacije, nikad filmski plakat ili generičku salu. "
                         "Kao art direktorka, za svaki izabran proizvod na jednobojnoj ili beloj pozadini upiši scene: jednu rečenicu "
                         "na engleskom o editorial kadru koji odgovara karakteru baš tog proizvoda (materijali, svetlo, senke, "
                         "raspoloženje; za parfem staklo, svila, kamen ili drvo prema karakteru mirisa; za beauty teksture i "
                         "reklamno svetlo; za modu minimalizam, arhitektura, premium materijali), različitu za svaki proizvod, "
                         "bez teksta, logotipa, ljudi i drugih proizvoda. Sam proizvod se ne menja."
                         + (" Kandidat koji počinje sa „e“ je fotografija koja već stoji u tekstu: izaberi je kada i dalje odgovara, "
                            "a zameni je samo kada je druga ponuđena zaista bolja." if any(by_id[i].get("existing") for i in offered) else "")
                         + (f" Primedba urednice: {remark}" if remark else "")),
            "tekst": {"headline": art["headline"], "category": art["category"]},
            "mesta": [{"slot": s["slot"], "gde": s["where"], "sta_treba": s["want"], "proizvod": s.get("product") or {}, "kandidati": per_slot[s["slot"]]}
                      for s in slots if per_slot[s["slot"]]]}
    try:
        res = run_agent("designer", task=task, external=cand_info, trigger=trigger, user_id=user_id, task_kind="visuals",
                        images=[(i, by_id[i]["preview"]) for i in offered], schema_override=PICK_SCHEMA,
                        mock_context={"pick": True, "per_slot": per_slot, "offered": offered}, workflow_execution_id=execution_id)
        raw = res.output.get("picks", [])
        for i in res.output.get("people") or []:
            if isinstance(i, str) and i in by_id:
                by_id[i]["person"] = True
    except Exception as e:  # noqa: BLE001 - owner 2026-12-17: without a look nothing is taken (never "the first one")
        if isinstance(e, (AgentUnavailable, budget.BudgetBlocked)) and LIMIT_WAITS.get():
            raise   # her photo revision: a pause or a limit is not "no photo found", the request waits (review PR 66/67)
        problems.append(f"izbor fotografija nije uspeo, nijedna fotografija nije uzeta: {str(e)[:120]}")
        for s in slots:
            if per_slot[s["slot"]]:
                s["why"] = "vizuelna provera nije uspela, fotografija nije potvrđena"
        return {}
    picks = {str(p.get("slot")): p for p in raw if isinstance(p, dict)}
    out, used = {}, set()
    for s in sorted(slots, key=lambda slot: slot["slot"] == "featured"):
        ids, p = per_slot[s["slot"]], picks.get(s["slot"]) or {}
        choice = p.get("candidate_id") or "none"   # a slot the Designer did not answer stays empty
        strict = s["source"] == "product" or s.get("product_text")
        if choice in ids:   # what she thought of the one she looked at closest is shown to the owner with the suggestion
            s["looked"] = {choice: p.get("identity") if p.get("identity") in ("tacan", "slican", "nesigurno") else "nesigurno"}
        if strict and choice in ids and product_sources.proven_other(by_id[choice]):
            # PR 33 review: proof in the page's text (another variant or product) outranks the look at the preview
            s["why"] = "tekst stranice dokazuje drugu varijantu ili drugi proizvod: " + \
                       ((by_id[choice].get("match") or {}).get("reason") or "")[:120]
            continue
        model_only = strict and choice in ids and p.get("identity") == "model_tacan" and _verified_car_model(by_id[choice])
        if strict and choice in ids and p.get("identity") != "tacan" and not model_only:
            s["why"] = "dizajnerka nije sigurna da je na fotografiji baš taj proizvod" + \
                       (" (drugi model ili varijanta)" if p.get("identity") == "slican" else "")
            continue
        if choice in ids and (choice not in used or s["slot"] == "featured"):
            if model_only:
                by_id[choice]["model_only"] = True
            by_id[choice]["person"] = p.get("person") is True
            if isinstance(p.get("scene"), str) and p["scene"].strip():
                by_id[choice]["scene"] = p["scene"].strip()[:400]
            out[s["slot"]] = choice
            used.add(choice)
        elif ids and not s.get("why"):
            s["why"] = str(p.get("reason") or "dizajnerka nije izabrala fotografiju")[:200]
    return out


def _missing_bodies(bodies: list[dict], headings: list[str], base_prompt: str, notes: list[str]) -> list[dict]:
    """Owner 2026-12-14: at least MIN_INLINE photos in the text. When the Designer planned fewer, the missing ones go to
    sections it left without a photo (or are spread over the text), made by AI from the featured photo's scene."""
    if len(bodies) >= MIN_INLINE:
        return []
    used = {images._norm(b.get("after_heading") or "") for b in bodies}
    free = [hd for hd in headings if images._norm(hd) not in used]
    extra = []
    while len(bodies) + len(extra) < MIN_INLINE:
        hd = free.pop(0) if free else ""
        extra.append({"after_heading": hd, "source": "ai", "alt_text": hd or "Ilustracija uz tekst", "visual_style": "still_life",
                      "image_prompt": f"{base_prompt}. A close, quiet detail" + (f" for the section: {hd}" if hd else "")})
    notes.append(f"Dizajner je predložio {len(bodies)} {'sliku' if len(bodies) == 1 else 'slika'} u tekstu; "
                 f"dodato još {len(extra)} da tekst ima 3–4 slike.")
    return extra


COVER_STYLES = ("auto", "p1", "p2", "p3")


def _atmosphere_cover(v: dict) -> tuple[str, str] | None:
    """Atmospheric covers for beauty roundups, not substitutes for named product photos in the article."""
    # owner 2026-12-29 (V12): a product text never gets a generic AI picture in place of its real products; the cover
    # comes from an original editorial photo or Nina's processing of a product's original photo. Only where she turns
    # it on (production.atmosphere_cover) the old AI atmosphere cover is made.
    if (db.setting("production", {}) or {}).get("atmosphere_cover") is not True:
        return None
    title = images._fold(v.get("headline") or "")
    if re.search(r"\b(?:parfem\w*|miris\w*)\b", title):
        return ("perfume still life amber glass bottle natural window light",
                "Single sophisticated editorial still life, generic unlabelled amber fragrance bottle by a window, "
                "natural light and tactile fabric. No named products, labels, logos, text, collage or panels.")
    if re.search(r"\b(?:maskar\w*|ajlajner\w*|smink\w*|ruz\w*|trepavic\w*)\b", title):
        return ("natural makeup close up eyes subtle lashes editorial portrait",
                "Single sophisticated fashion and beauty editorial photograph of a fictional adult model, natural "
                "eyes, lightly defined realistic lashes, visible skin texture, soft window light. No packaging, "
                "brands, logos, text or collage.")
    return None


def _single_editorial(entries, editorial=None):
    """Choose one original scene rather than an automatic product composition."""
    for entry in ([editorial] if editorial else []) + entries:
        try:
            if cover_art.editorial_fit(cover_art.prepare(entry[0], "", cut=False)):
                return entry
        except Exception:
            continue
    return None


def _cover_composition(slots: list[dict], picks: dict, by_id: dict, theme: dict, notes: list[str],
                       requested: str = "auto") -> tuple[bytes | None, dict | None]:
    """Owner 2026-12-21 / 2026-12-22: the portal cover of a product text is a clean 1600 × 900 visual (services/cover_art)
    from the photos Nina already picked for it (her paid look at the previews confirmed each one; nothing new is
    searched or downloaded): her pick for the featured photo when it is a good editorial / campaign photo, otherwise a
    composition of up to 5 of the text's products (one photo per product, in the text's order) or one dominant
    product. A product whose source was refused, whose permission expired or whose recorded terms limit editing stays
    out. Nothing usable: (None, None) and the caller reports it. Switch: Podešavanja → production.cover_composition."""
    if db.setting("production", {}).get("cover_composition", True) is False:
        return None, None
    entries, left_out, seen = [], [], set()
    for s in slots:
        if s["slot"] == "featured" or s.get("source") != "product":
            continue
        c = by_id.get(picks.get(s["slot"], ""))
        label = (s.get("bi") or {}).get("alt_text") or ""
        if not c or c.get("kind") != "image" or label in seen:
            continue
        rights = c.get("rights") or cover.source_rights(c.get("page_url") or "", (s.get("product") or {}).get("brand") or "")
        ok, why = cover.eligible(rights)
        if not ok:
            left_out.append(f"{label} ({why})")
            continue
        try:
            data, _, _ = _materialize(c)
        except Exception:  # noqa: BLE001 - that product simply stays out of the cover
            continue
        seen.add(label)
        entries.append((data, cover.part_of(c, label, rights)))
        if len(entries) == cover.MAX_PARTS:
            break
    editorial = None
    fc = by_id.get(picks.get("featured", ""))
    if fc and fc.get("kind") == "image" and not fc.get("refused_rights"):
        rights = fc.get("rights") or cover.source_rights(fc.get("page_url") or "", fc.get("product_brand") or "")
        if cover.eligible(rights)[0]:
            try:
                data, _, _ = _materialize(fc)
                editorial = (data, cover.part_of(fc, fc.get("alt") or "Fotografija brenda", rights))
            except Exception:  # noqa: BLE001 - the products make the cover then
                editorial = None
    if left_out:
        notes.append("Naslovna: izostavljeno — " + "; ".join(left_out) + ".")
    if requested == "auto":
        single = _single_editorial(entries, editorial)
        if not single:
            # owner 2026-12-29 (V12): no original editorial photo: Nina makes one from the main product's ORIGINAL photo
            # (OpenAI Image Edits, product protected, its pixels kept), never a mosaic or a collage
            return _edited_cover(entries, theme, notes)
        entries = [single]
        editorial = single
    if not entries and editorial:
        entries = [editorial]
    if not entries:
        return None, None
    try:
        img, desc = cover.build(entries, theme=theme.get("text", ""), category=theme.get("category", ""),
                                key=theme.get("key", ""), requested=requested, editorial=editorial)
    except Exception as e:  # noqa: BLE001 - never without a cover because of the drawing: the single photo follows
        notes.append(f"Naslovna kompozicija nije napravljena ({str(e)[:100]}); korišćena je jedna fotografija.")
        return None, None
    if requested == "auto" and desc.get("style") != "foto":
        return None, None
    notes.append(f"Naslovna: {desc['style_label']} ({desc['style_why']}).")
    if not desc["rights_ok"]:
        notes.append("Naslovna je od tuđih fotografija: " + desc["rights_note"])
    return img, desc


def _edited_cover(entries: list, theme: dict, notes: list[str]) -> tuple[bytes | None, dict | None]:
    """No original editorial photo for the cover: Nina plans an editorial processing of the main product's original
    packshot (1600 × 900, no text or logo). Free here; the cover is made when the processing runs."""
    if not _edits_on():
        return None, None
    article_id = _EDITING.get()["article_id"]
    for data, part in entries[:2]:
        rights = part.get("rights") or {}
        if not inline_art.may_process(rights)[0] or inline_art.look(data)["look"] != "katalog":
            continue
        try:
            pl = editorial_edit.plan(data, part["product"], art_key=theme.get("category", ""), theme=theme.get("text", ""),
                                     key=f"cover|{theme.get('key', '')}|{part['product']}", size=editorial_edit.COVER_SIZE)
        except editorial_edit.NotProcessable as e:
            notes.append(f"Naslovna od „{part['product']}“: editorial obrada nije moguća ({e}).")
            continue
        q = _queue_edit(article_id, 0, data, part["product"], "naslovna", part, pl, rights=rights, identity="Ninin izbor",
                        target="naslovna")
        notes.append(f"Naslovna: editorial obrada originalne fotografije „{part['product']}“ "
                     + ("čeka tvoje odobrenje troška." if q["state"] == "ceka" else f"({photo_edits.STATE_LABEL[q['state']]})."))
        return None, None
    return None, None


def _cover_theme(article_id: str, v: dict, cat_names: str) -> dict:
    """What the cover's colours and arrangement follow: the headline, the category and the products' names."""
    names = " ".join(f"{p.get('brand', '')} {p.get('name', '')}" for p in ((v.get("extra") or {}).get("products") or [])
                     if isinstance(p, dict))
    return {"text": f"{v.get('headline') or ''} {names}", "category": cat_names, "key": str(article_id)}


def _save_cover(article_id: str, img: bytes, composition: dict, alt: str, *, run_id: str | None = None,
                conn=None, stored: tuple[str, str] | None = None) -> dict:
    """The clean portal cover (owner 2026-12-22): the photo itself, 1600 × 900, no title, category or text. Drawn here
    with Pillow and never sent to Canva (third-party photos whose permission she has not confirmed). With conn: inside
    the caller's transaction (the old cover is switched off in the same one)."""
    tpl = db.one("select * from design_templates where key = 'web_featured'", conn=conn)
    composition = {**composition, "rendered_by": "interni crtač Studija (Canvi nije poslato)"}
    path, h = stored or storage.save(f"assets/{article_id}/cover-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.jpg", img)
    return db.one("""insert into visual_assets(article_id, template_id, format, width, height, storage_path, mime, origin, license,
                     credit, alt_text, content_hash, is_primary, run_id, third_party, composition)
                     values (%s,%s,'web_featured',%s,%s,%s,'image/jpeg','source_image',%s,%s,%s,%s,true,%s,true,%s) returning *""",
                  [article_id, tpl["id"] if tpl else None, cover_art.W, cover_art.H, path, cover.license_text(composition),
                   cover.credit(composition), alt, h, run_id, _j(composition)], conn=conn)


def new_cover(article_id: str, style: str = "auto", *, user_id: str | None = None) -> dict:
    """„Napravi novu naslovnu“ (owner 2026-12-22): a new clean cover for a text that is already prepared, from the product
    photos already found and kept with it (its active photos in the text). Free: no agent runs, nothing is searched or
    downloaded, the text, the photos in the text and the social posts stay as they are; only the cover is replaced.
    A changed cover invalidates an approval (database trigger) and needs her rights confirmation again."""
    if style not in COVER_STYLES:
        raise ValueError(f"nepoznat stil naslovne: {style}")
    a = db.one("select * from articles where id = %s", [article_id])
    if not a:
        raise LookupError("article_not_found")
    if a["state"] in ("publishing", "published"):
        raise PermissionError("Objavljen tekst se ne menja.")
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    names = " ".join(x["name_sr"] for x in db.all("select name_sr from categories where id = any(%s)",
                                                     [[i for i in (a["section_id"], a["category_id"]) if i]])).lower()
    products = [p for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict)]
    rows = db.all("""select * from visual_assets where article_id = %s and social_post_id is null and active and format = 'web_inline'
                     and origin = 'source_image' order by sort, created_at""", [article_id])
    entries, left_out, notes = [], [], []
    for r in rows:
        if len(entries) == cover.MAX_PARTS:
            break
        label = r["alt_text"] or r["caption"] or ""
        host = brand_library_host(r["source_page_url"] or "")
        fl = images._fold(label)
        brand = next((p.get("brand") or "" for p in products if p.get("brand") and images._fold(p["brand"]) in fl), "") or \
            next((p.get("brand") or "" for p in products if p.get("url") and brand_library_host(p["url"]) == host), "")
        rights = cover.source_rights(r["source_page_url"] or "", brand)
        ok, why = cover.eligible(rights)
        if not ok:
            left_out.append(f"{label} ({why})")
            continue
        try:   # a stylized photo in the text (owner 2026-12-28): the cover is made from its untouched source photo
            data = storage.read((r["composition"] or {}).get("source_path") or r["storage_path"])
        except FileNotFoundError:
            continue
        part = {"product": label, "image_url": r["source_url"] or "", "page_url": r["source_page_url"] or "", "host": host,
                "publisher": "", "credit": (r["credit"] or "").removeprefix("Foto: "), "rights": rights}
        entries.append((data, part))
    if left_out:
        notes.append("Naslovna: izostavljeno — " + "; ".join(left_out) + ".")
    if not entries:
        raise LookupError("Tekst nema sačuvane fotografije proizvoda od kojih bi se napravila naslovna; dodaj fotografiju.")
    theme = _cover_theme(article_id, v, names)
    editorial = _single_editorial(entries) if style == "auto" else None
    if style == "auto" and not editorial:
        raise LookupError("Nema odgovarajuće pojedinačne editorial fotografije; mozaik se ne pravi automatski.")
    img, desc = cover.build([editorial] if editorial else entries, theme=theme["text"], category=theme["category"],
                            key=theme["key"], requested=style, editorial=editorial)
    if style == "auto" and desc.get("style") != "foto":
        raise LookupError("Nema odgovarajuće pojedinačne editorial fotografije.")
    note = " ".join(notes + [f"Naslovna: {desc['style_label']} ({desc['style_why']}).", desc["rights_note"]])
    asset = _replace_cover(article_id, img, desc, v.get("headline") or "", note, user_id=user_id, action="cover.new",
                           details={"style": style, "made": desc["style"]})
    return {"asset_id": str(asset["id"]), "style": desc["style"], "style_label": desc["style_label"], "why": desc["style_why"],
            "parts": len(desc["parts"]), "note": note}


def _replace_cover(article_id: str, img: bytes, desc: dict, alt: str, note: str, *, user_id: str | None, action: str,
                   details: dict) -> dict:
    """Astra's review of PR 39, point 1: the old cover is switched off in the SAME transaction that records the new one;
    if anything fails, nothing changes (the old cover stays active) and the new file is removed again. Astra's review of
    PR 40, point 2: Cliché's own photo kept for the social cards (photo.png: only an own AI, uploaded or stock photo is
    ever saved there) stays on disk; the new cover is never written there, so a brand's photo still never reaches the social
    cards. Owner 2026-12-25: the posts follow the cover, so the earlier photo is no longer offered to them."""
    stored = storage.save(f"assets/{article_id}/cover-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.jpg", img)
    try:
        with db.tx() as c:
            c.execute("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
                         and format = 'web_featured'""", [article_id])
            asset = _save_cover(article_id, img, desc, alt, run_id=None, conn=c, stored=stored)
            c.execute("update articles set meta = meta || %s where id = %s", [_j({"cover_note": note}), article_id])
            retire_social_photo(article_id, conn=c)
            db.audit("user", user_id, action, "article", article_id, {**details, "asset_id": str(asset["id"])}, conn=c)
    except Exception:
        if f := storage.resolve(stored[0]):
            f.unlink()
        raise
    return asset


READY_MAX_PARTS = 8


def _limited_sources_on(host: str, page: str) -> list[str]:
    """Brands whose library source for this page (host and path) is refused, expired or has edit limits."""
    from urllib.parse import urlsplit
    from ..services import brand_library
    path = urlsplit(page).path or "/"
    rows = db.all("""select s.path_prefix, s.rights_status, s.rights, b.name from brand_sources s join brands b on b.id = s.brand_id
                     where s.host = %s""", [host]) if host else []
    out = []
    for r in rows:
        if r["path_prefix"] and not path.startswith(r["path_prefix"]):
            continue
        st = brand_library.rights_state(r["rights_status"], r["rights"] or {})
        if not cover.eligible({"source_state": st, "source_label": st, "edit_restrictions": str((r["rights"] or {}).get("edit_restrictions") or "").strip()})[0]:
            out.append(r["name"])
    return sorted(set(out))


def ready_cover(article_id: str, data: bytes, parts: list[dict], processing: str, *, user_id: str | None = None) -> dict:
    """„Postavi gotovu naslovnu“ (owner 2026-12-22): a finished clean cover she chose (e.g. a P2 made outside the
    production run) becomes the portal cover — the photo itself, no title, category or text; never on the social cards,
    never sent to Canva. She names every product shown with the page its photo came from and says what was done to
    the photos; each part gets the source information of its brand's library entry, a refused or expired source or one
    with recorded edit limits is refused, and the rights stay NOT confirmed until she confirms them at approval.
    Free: no agent, no AI, nothing downloaded; the text and its photos stay."""
    from io import BytesIO
    from PIL import Image
    a = db.one("select * from articles where id = %s", [article_id])
    if not a:
        raise LookupError("article_not_found")
    if a["state"] in ("publishing", "published"):
        raise PermissionError("Objavljen tekst se ne menja.")
    processing = (processing or "").strip()
    if not processing:
        raise ValueError("Napiši šta je urađeno sa fotografijama (npr. pozadina uklonjena, bedž odsečen, dodata senka).")
    if not 1 <= len(parts) <= READY_MAX_PARTS:
        raise ValueError(f"Navedi 1–{READY_MAX_PARTS} proizvoda sa adresom stranice sa koje je fotografija.")
    try:
        im = Image.open(BytesIO(data))
        w, h = im.size   # header only, before decoding
        if w * h > 40_000_000:
            raise ValueError(f"slika je prevelika ({w}x{h})")
        im = images.flatten(im)
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"nije ispravna slika: {str(e)[:80]}") from e
    if w < cover_art.W or h < cover_art.H or abs(w / h - 16 / 9) > 0.01:
        raise ValueError(f"naslovna mora biti 16:9 i najmanje {cover_art.W}×{cover_art.H} (ova je {w}×{h}); ne uvećava se")
    if (w, h) != (cover_art.W, cover_art.H):
        im = im.resize((cover_art.W, cover_art.H), Image.LANCZOS)
    buf = BytesIO()
    im.save(buf, "JPEG", quality=92, optimize=True, progressive=True)
    full = []
    for i, p in enumerate(parts):
        product, page, brand = (p.get("product") or "").strip(), (p.get("page_url") or "").strip(), (p.get("brand") or "").strip()
        if not brand or not product or not page.startswith("https://"):
            raise ValueError(f"red {i + 1}: treba brend, naziv proizvoda i adresa stranice (https://…)")
        if why := photo_checks.source_page_error(page, https_only=True):
            raise ValueError(f"red {i + 1}: {why}")
        rights = cover.source_rights(page, brand)
        ok, why = cover.eligible(rights)
        if not ok:
            raise PermissionError(f"{product}: {why} — ta fotografija ne sme na naslovnu")
        host = brand_library_host(page)
        if rights["source_id"] is None and (limited := _limited_sources_on(host, page)):
            # Astra's review of PR 40, point 1: a brand name typed differently must never skip a recorded limit of the
            # page's source; until the name matches the library, a limited source of any brand on that page refuses it
            raise PermissionError(f"{product}: brend „{brand}” se ne poklapa sa bibliotekom, a izvor ove stranice "
                                  f"({', '.join(limited)}) ima evidentirano ograničenje — upiši brend kao u biblioteci")
        full.append({"product": product, "image_url": "", "page_url": photo_checks.safe_url(page) or "", "host": host,
                     "publisher": brand, "credit": brand or host, "rights": rights,
                     "processing": {"part_index": i, "manual": True, "note": processing[:500]}})
    n = len(full)
    desc = {"kind": "gotova", "trial": False, "style": "gotova", "style_label": "gotova naslovna (postavila vlasnica)",
            "style_why": "izbor vlasnice", "arrangement": "", "palette": "", "layout": f"gotova naslovna, {n} proizvoda",
            "size": [cover_art.W, cover_art.H], "clean": True, "parts": full, "rights_ok": False,
            "unconfirmed": [x["product"] for x in full], "processing_note": "Obrada (po navodu vlasnice): " + processing[:500],
            "card_note": "Naslovna za portal je čist vizual 1600 × 900, bez naslova, kategorije i teksta preko fotografije.",
            "rights_note": (f"Dozvola nije potvrđena ni za {'jednu fotografiju' if n == 1 else f'jedan od {n} delova'} (za "
                            "konkretnu fotografiju, portal i ovu obradu). Naslovna nije odobrena za objavljivanje dok ne "
                            "proveriš stvarne dozvole i to ne potvrdiš pri odobravanju.")}
    note = f"Naslovna: gotova naslovna koju je postavila vlasnica ({n} proizvoda). " + desc["rights_note"]
    v = db.one("select headline from article_versions where id = %s", [a["current_version_id"]]) or {}
    asset = _replace_cover(article_id, buf.getvalue(), desc, v.get("headline") or "", note, user_id=user_id,
                           action="cover.ready", details={"parts": [x["product"] for x in full]})
    return {"asset_id": str(asset["id"]), "parts": n, "note": note}


def brand_library_host(url: str) -> str:
    from ..services import brand_library
    return brand_library.host_of(url or "") or ""


def _materialize(c: dict) -> tuple[bytes, int, int]:
    if c.get("data"):
        return c["data"], c["w"], c["h"]
    return images.download_image(c["image_url"])


def _visual_plan(a: dict, v: dict, art: dict, *, fashion: bool, level: str, research: bool, extra: dict | None = None,
                 trigger: str, user_id: str | None, execution_id: str | None):
    """The Designer's plan for the article's visuals: what each photo shows and where it is looked for."""
    product_text = a["kind"] == "article" and _is_product_text(v)
    ai_allowed = _ai_ok(level) and (not product_text or _atmosphere_cover(v) is not None)
    return run_agent("designer", task={"article": art, "ai_image_allowed": ai_allowed, "budget_level": level,
                                       # owner 2026-12-14: 3–4 photos per text (featured + body images)
                                       "body_images_wanted": "3" if fashion else "2-3", "total_images_wanted": "3-4",
                                       "stock_available": bool(research and _stocks()),
                                       # owner 2026-12-15: product texts show the products, photographed by the brand
                                       "products": [{k: p.get(k) for k in ("brand", "name", "url")}
                                                    for p in ((v.get("extra") or {}).get("products") or [])][:8] if product_text else [],
                                       **({"editorial_rule": "Ovo je tekst o tehnici šminkanja, ne o proizvodu. Različiti jasni kadrovi očiju sa tamnoplavim, bordo i maslinastim ajlajnerom, prirodna koža, bez ambalaže, brenda i logotipa. Stock ili originalna generička ilustracija tehnike, nikada AI imitacija imenovanog proizvoda. Opis mora jasno reći da je AI ilustracija ako se generiše."} if photo_review.editorial_beauty(v) else {}), **(extra or {})},
                     trigger=trigger, user_id=user_id, task_kind="visuals", knowledge_query="vizuelni identitet",
                     mock_context={"article": art}, workflow_execution_id=execution_id)


def _existing_candidate(slot: dict, asset: dict, by_id: dict, per_slot: dict) -> None:
    """The photo that already stands there is offered next to the new ones, so Nina keeps it when it is the better one."""
    if not asset.get("storage_path") or not per_slot.get(slot["slot"]):
        return   # nothing new to compare it with: it stays without a (paid) look
    try:
        data = storage.read(asset["storage_path"])
        preview = images.thumbnail(data)
    except Exception:  # noqa: BLE001  a file that can't be read is not offered
        return
    cid = f"e{slot['slot']}"
    by_id[cid] = {"id": cid, "kind": "image", "existing": True, "preview": preview, "alt": asset.get("alt_text") or "",
                  "look": {"look": "editorial"} if asset.get("composition") else inline_art.look(data),
                  "publisher": "fotografija koja već stoji u tekstu"}
    per_slot[slot["slot"]] = [cid, *per_slot[slot["slot"]]]


def _improve_visuals(a: dict, v: dict, art: dict, found: dict, rev: dict | None, *, cat_names: str, fashion: bool, level: str,
                     research: bool, trigger: str, user_id: str | None, execution_id: str | None, move_state: bool) -> dict:
    """Owner 2026-12-25: an article that already has its visuals keeps the good ones. Only what no longer fits, what is
    missing, or what she asked for is looked for; a photo that is not replaced by a better one stays where it is
    (except a product that left the text). Nothing she put in herself is touched, and no AI picture is made here unless
    a place would stay empty in a text that is not about products."""
    article_id = str(a["id"])
    spec_old = a["design_spec"] or {}
    product_text = bool(found["products"])
    remark = (rev or {}).get("comment") or ""
    problems, notes = [], []
    keep, flagged = list(found["keep"]), list(found["flagged"])
    # owner 2026-12-28: „Samo fotografije u tekstu“ never touches the cover
    need_cover = (found["cover"] is None or bool(found["cover_why"])) and not found.get("inline_only")
    o, run_id = dict(spec_old), None
    slots: list[dict] = []
    if product_text:
        shown = {photo_review.shows(x, v) for x in keep} - {""}
        waiting = {f["product"]: f for f in flagged if f["product"] and not f["drop"]}
        bodies = [(b, waiting.get(b["alt_text"])) for b in _product_slots(v, art["headings"]) if b["alt_text"] not in shown]
        if need_cover:
            atmosphere = _atmosphere_cover(v)
            slots.append({"slot": "featured", "source": "stock" if atmosphere else "brand",
                          "stock_query": atmosphere[0] if atmosphere else None, "no_stock": not atmosphere,
                          "product_text": not atmosphere, "where": "jedna editorial naslovna fotografija bez mozaika",
                          "want": atmosphere[0] if atmosphere else spec_old.get("alt_text") or v["headline"]})
    else:
        res = _visual_plan(a, v, art, fashion=fashion, level=level, research=research, trigger=trigger, user_id=user_id,
                           execution_id=execution_id,
                           extra={"revizija_fotografija": {
                               "primedba_urednice": remark,
                               "ostaju": [{"posle": x["placement"], "sta": x["alt_text"]} for x in keep],
                               "traze_zamenu": [{"posle": f["asset"]["placement"], "sta": f["asset"]["alt_text"], "zasto": f["why"]} for f in flagged],
                               "naslovna": "ostaje: menjaju se samo fotografije u tekstu" if found.get("inline_only") else
                               found["cover_why"] or ("nedostaje" if found["cover"] is None else "ostaje")}})
        o, run_id = res.output, res.run_id
        fp = o.get("featured_photo") or {}
        if need_cover and (fp.get("source") in ("brand", "stock") or fp.get("stock_query")):
            slots.append({"slot": "featured", "source": "brand" if fp.get("source") == "brand" else "stock", "stock_query": fp.get("stock_query"),
                          "where": "naslovna slika (fotografija preko celog formata, bez teksta)", "want": o.get("alt_text", "")})
        taken = {images._norm(x["placement"] or "") for x in keep}
        plan = [b for b in (o.get("body_images") or []) if isinstance(b, dict) and images._norm(b.get("after_heading") or "") not in taken]
        bodies = []
        for f in flagged:
            b = next((b for b in plan if images._norm(b.get("after_heading") or "") == images._norm(f["asset"]["placement"] or "")), None) \
                or (plan[0] if plan else None)
            if b is not None:
                plan.remove(b)
                bodies.append((b, f))
        for b in plan[:max(0, MIN_INLINE - len(keep) - len(flagged))]:
            bodies.append((b, None))
    for n, (bi, f) in enumerate(bodies):
        slots.append({"slot": str(n + 1), "source": bi.get("source") if bi.get("source") != "ai" or f is None else "stock",
                      "stock_query": bi.get("stock_query"), "page": bi.get("page"), "where": f"posle sekcije „{bi.get('after_heading', '')}“",
                      "want": bi.get("alt_text", ""), "n": n, "bi": bi, "product": bi.get("product"), "replaces": f})
    by_id, per_slot = _collect(slots, o, v, research, problems)
    theme = f"{v['headline']} {cat_names}"
    art_key = inline_art.category_key(art["category"], v["headline"], (v.get("extra") or {}).get("products") or [])
    if product_text and research:
        _instagram_library(article_id, v, notes, problems)
    for s in slots:
        old = found["cover"] if s["slot"] == "featured" and not found["cover_drop"] else (s.get("replaces") or {}).get("asset")
        if old and not (s["slot"] == "featured" and (old.get("composition") or {}).get("style") in ("p1", "p2", "p3")):
            _existing_candidate(s, old, by_id, per_slot)
    # owner 2026-12-29: a catalogue photo she asked about that has no place of its own in this round is looked at in
    # the same call (is it a person's campaign photo?) before anything is done with it
    handled = {str(s["replaces"]["asset"]["id"]) for s in slots if s.get("replaces")}
    leftovers, looks = [], []
    for n, f in enumerate(fl for fl in flagged if fl.get("catalogue") and not fl["drop"] and str(fl["asset"]["id"]) not in handled):
        cid = f"k{n + 1}"
        try:
            data = storage.read(f["asset"]["storage_path"])
            by_id[cid] = {"id": cid, "kind": "image", "existing": True, "preview": images.thumbnail(data),
                          "alt": f["asset"].get("alt_text") or "", "look": inline_art.look(data),
                          "publisher": "fotografija koja već stoji u tekstu"}
            looks.append(cid)
        except Exception:  # noqa: BLE001 - a file that can't be read is handled without a look
            cid = ""
        leftovers.append((f, cid))
    # PR 62 review nit: an older catalogue-looking photo with nothing new to compare it with is looked at too, so a
    # person's campaign shot from before Nina marked people is never cut out by the restyle
    for s_ in slots:
        f = s_.get("replaces")
        cid = f"e{s_['slot']}"
        if f and f.get("catalogue") and not f["drop"] and cid not in by_id and f["asset"].get("storage_path"):
            try:
                data = storage.read(f["asset"]["storage_path"])
                by_id[cid] = {"id": cid, "kind": "image", "existing": True, "preview": images.thumbnail(data),
                              "alt": f["asset"].get("alt_text") or "", "look": inline_art.look(data),
                              "publisher": "fotografija koja već stoji u tekstu"}
                looks.append(cid)
            except Exception:  # noqa: BLE001
                pass
    picks = _pick(slots, by_id, per_slot, art, trigger=trigger, user_id=user_id, execution_id=execution_id, problems=problems,
                  remark=remark, looks=looks)
    off = [f["asset"] for f in flagged if f["drop"]]
    top = max([x["sort"] for x in keep + [f["asset"] for f in flagged]] or [0])
    added = stayed = 0
    status: dict = {"ok": [], "unresolved": []}
    products = (v.get("extra") or {}).get("products") or []

    def product_of(label: str) -> dict:
        return next((p for p in products if isinstance(p, dict) and label
                     and label == f"{p.get('brand') or ''} {p.get('name') or ''}".strip()), {})

    kept_ai: set[str] = set()

    def fallback(sort: int, *, product: dict | None, alt: str, placement: str, why: str) -> bool:
        return _place_fallback(article_id, sort, product=product or None, alt=alt, placement=placement, run_id=run_id,
                               level=level, art_key=art_key, palette=o.get("palette"), notes=notes, status=status,
                               why=why, theme=theme) is not None
    for s in slots:
        if s["slot"] == "featured":
            continue
        bi, f = s["bi"], s.get("replaces")
        heading, alt, caption = (bi.get("after_heading") or "").strip(), bi.get("alt_text") or "", (bi.get("caption") or "")[:200]
        c = by_id.get(picks.get(s["slot"], ""))
        if f and f.get("chosen") and c and not c.get("existing"):
            c = None   # owner 2026-12-29 (V12): the photo she chose from the suggestions stays; it is processed below
        alt, caption = _photo_label(c, alt, caption)
        sort = f["asset"]["sort"] if f else top + 1 + s["n"]
        place = alt or heading
        if c and not c.get("existing"):
            try:
                if c["kind"] == "instagram":
                    _save_embed(article_id, sort, c, alt=alt, caption=caption, placement=heading, run_id=run_id)
                    placed = {"note": "", "how": "Instagram objava"}
                elif _ig_first(article_id, sort, s, c, alt=alt, caption=caption, placement=heading, run_id=run_id):
                    placed = {"note": f"Za „{place}“ je zvanična Instagram objava brenda imala prednost pred kataloškom "
                                      "fotografijom (kataloška ostaje među predlozima).", "how": "Instagram objava brenda"}
                    picks.pop(s["slot"], None)
                else:
                    s["_place"] = (sort, heading)
                    c, placed = _first_good(c, s, picks, by_id, per_slot, alt or c.get("alt", ""), theme=theme, key=art_key)
                    if placed:
                        _save_inline(article_id, sort, placed["data"], placed["w"], placed["h"],
                                     origin="stock_photo" if c.get("stock") else "source_image", alt=alt or c.get("alt", ""),
                                     caption=caption, placement=heading, run_id=run_id, source=c, composition=placed["composition"],
                                     original=placed["original"])
                        placed["how"] = "stilizovana fotografija proizvoda" if placed["composition"] else "editorial fotografija"
                if placed:
                    if placed["note"]:
                        notes.append(placed["note"])
                    status["ok"].append({"place": place, "how": placed["how"]})
                    added += 1
                    if f:
                        off.append(f["asset"])
                    continue
                c = None
            except Exception as e:  # noqa: BLE001
                problems.append(f"{c.get('host')}: {str(e)[:100]}")
        if c and c.get("existing") and f and not f.get("catalogue"):
            stayed += 1   # she keeps the photo that is there: it is the better one
            continue
        # owner 2026-12-28/29: a catalogue photo already in the text with nothing better found is stylized itself, when its
        # source allows editing (the product is not changed); otherwise another source, the brand's Instagram post or
        # Cliché's AI illustration takes the place; an unchanged catalogue photo is never a finished revision
        if f and f.get("catalogue"):
            ecand = by_id.get(f"e{s['slot']}") or {}
            made = _restyle_existing(article_id, f["asset"], sort, theme=theme, key=art_key, run_id=run_id,
                                     brand=(s.get("product") or {}).get("brand") or "", person=bool(ecand.get("person")))
            if made.get("ok"):
                notes.append(made["note"])
                status["ok"].append({"place": place, "how": "stilizovana fotografija proizvoda"})
                added += 1
                off.append(f["asset"])
                continue
            if made.get("pending"):
                status["unresolved"].append(_pending_status(place, made))
                notes.append(f"„{place}“: {made['why']}.")
                stayed += 1
                continue
            if made.get("person"):
                status["ok"].append({"place": place, "how": "kampanjski kadar osobe (ostaje)", "kind": "proizvod"})
                stayed += 1
                continue
            why = (made or {}).get("why") or s.get("why") or "nije moguće stilizovati"
            if f.get("chosen"):   # her choice is never swapped for another source or an illustration
                notes.append(f"NEREŠENO: „{f['asset']['alt_text']}“ (izabrala si je iz predloga) ima kataloški izgled, a "
                             f"editorial obrada nije moguća ({why}). Fotografija ostaje dok ne odlučiš.")
                status["unresolved"].append({"place": place, "why": f"kataloški izgled, obrada nije moguća ({why})"})
                stayed += 1
                continue
            if fallback(sort, product=s.get("product") if product_text else None, alt=alt, placement=heading, why=why):
                added += 1
                off.append(f["asset"])
                continue
            notes.append(f"NEREŠENO: „{f['asset']['alt_text']}“ i dalje ima kataloški izgled ({why}); fotografija privremeno ostaje, "
                         "a mesto nije rešeno: dodaj editorial fotografiju (i preko direktnog linka) ili je ukloni.")
            stayed += 1
            continue
        # nothing better was found, or she prefers the one that is there. A new AI picture replaces an AI picture only
        # when the owner wrote what is wrong with it
        again = f and remark and found["everything"] and f["asset"]["origin"] in ("ai_generated", "placeholder") and not c
        if f and not again:
            stayed += 1
            continue
        if product_text and not f and not remark and (kept := _kept_illustration(article_id, heading, kept_ai)):
            # PR 64 review: Cliché's illustration already stands there and nothing real was found: it stays (no new paid
            # picture with the same prompt); a new one only when she writes what is wrong with it
            kept_ai.add(kept)
            status["ok"].append({"place": place, "how": "AI ilustracija (Cliché), ostaje dok se ne nađe stvarna fotografija"})
            stayed += 1
            continue
        if product_text:
            why = s.get("why") or ("dizajnerka nije našla dovoljno dobru među ponuđenim" if per_slot.get(s["slot"]) else
                                   "nije nađena potvrđena fotografija proizvoda")
            if fallback(sort, product=s.get("product"), alt=alt, placement=heading, why=why):
                added += 1
                if f:
                    off.append(f["asset"])
                continue
            notes.append(f"NEREŠENO: za „{alt}“ nije nađena potvrđena fotografija ({why}); pogledaj predloge ili je dodaj "
                         "(i preko direktnog linka) pre odobravanja.")
            continue
        if _ai_ok(level) and bi.get("image_prompt"):
            prompt = inline_art.ai_prompt(bi["image_prompt"], art_key)
            if photo_review.editorial_beauty(v):
                prompt += ". Generic illustration of eyeliner technique; no product, packaging, logo or brand."
                caption = "AI ilustracija tehnike šminkanja."
            data, origin = _ai_image(prompt, run_id, INLINE_SIZE, _ai_quality("inline", level), model=_ai_model("inline"),
                                     palette=o.get("palette"), style=bi.get("visual_style"), role="inline")
            if data is not None:
                data, w, h = images.normalize(data)
                _save_inline(article_id, sort, data, w, h, origin=origin or "placeholder", alt=alt, caption=caption, placement=heading, run_id=run_id)
                status["ok"].append({"place": place, "how": "AI fotografija (Cliché)"})
                added += 1
                if f:
                    off.append(f["asset"])
                continue
        if f:
            stayed += 1
        else:
            status["unresolved"].append({"place": place, "why": "nije napravljena (budžet ili AI nije uspeo)"})
    # every catalogue photo she asked about is handled, also one that had no place of its own in this round
    for f, cid in leftovers:
        prod = product_of(f["product"])
        place = f["asset"]["alt_text"] or f["asset"]["placement"] or "fotografija u tekstu"
        made = _restyle_existing(article_id, f["asset"], f["asset"]["sort"], theme=theme, key=art_key, run_id=run_id,
                                 brand=prod.get("brand") or "", person=bool((by_id.get(cid) or {}).get("person")))
        if made.get("ok"):
            notes.append(made["note"])
            status["ok"].append({"place": place, "how": "stilizovana fotografija proizvoda"})
            added += 1
            off.append(f["asset"])
        elif made.get("pending"):
            status["unresolved"].append(_pending_status(place, made))
            notes.append(f"„{place}“: {made['why']}.")
            stayed += 1
        elif made.get("person"):
            status["ok"].append({"place": place, "how": "kampanjski kadar osobe (ostaje)", "kind": "proizvod"})
            stayed += 1
        elif f.get("chosen"):
            notes.append(f"NEREŠENO: „{place}“ (izabrala si je iz predloga) ima kataloški izgled, a editorial obrada nije "
                         f"moguća ({made.get('why') or 'nije moguće stilizovati'}). Fotografija ostaje dok ne odlučiš.")
            status["unresolved"].append({"place": place, "why": "kataloški izgled, obrada nije moguća"})
            stayed += 1
        elif fallback(f["asset"]["sort"], product=prod or None, alt=f["asset"]["alt_text"] or "",
                      placement=f["asset"]["placement"] or "", why=made.get("why") or "nije moguće stilizovati"):
            added += 1
            off.append(f["asset"])
        else:
            notes.append(f"NEREŠENO: „{place}“ i dalje ima kataloški izgled ({made.get('why') or 'nije moguće stilizovati'}); "
                         "fotografija privremeno ostaje: dodaj editorial fotografiju ili je ukloni.")
            stayed += 1
    # a product text whose AI or general pictures now have real photos beside them no longer needs them
    if product_text and added:
        off += [f["asset"] for f in flagged if not f["product"] and not f["drop"] and str(f["asset"]["id"]) not in kept_ai]
    if off:
        db.exec("update visual_assets set active = false where id = any(%s)", [list({x["id"] for x in off})])
    cover_note, cover_changed = _improve_cover(a, v, art, found, need_cover, slots, picks, by_id, o, run_id, level, cat_names, notes, problems)
    photo_review.save(article_id, slots, by_id, per_slot, picks, run_id)
    has_cover = bool(db.val("""select 1 from visual_assets where article_id = %s and active and social_post_id is null and is_primary
                               and format = 'web_featured'""", [article_id]))
    if not has_cover:
        notes.append(NO_COVER_NOTE)
    kept = len(keep) + stayed
    notes.insert(0, f"Nina je pregledala fotografije: zadržano {kept}, novih {added}"
                 + (", naslovna zamenjena" if cover_changed else ", naslovna ostaje" if has_cover else "") + ".")
    if off and (gone := [f["asset"]["alt_text"] for f in flagged if f["drop"]]):
        notes.append("Uklonjeno jer proizvod više nije u tekstu: " + ", ".join(gone) + ".")
    plan_out = o if run_id else {}
    if found.get("inline_only"):   # the cover's plan (alt text, kicker, palette) stays exactly as approved
        plan_out = {k: o[k] for k in ("body_images",) if k in o} if run_id else {}
    spec = {**spec_old, **plan_out, "made_for_headline": v["headline"], "cover_missing": not has_cover, "picks": {**(spec_old.get("picks") or {}), **picks} if found.get("inline_only") else picks,
            "products_searched": found["products"], "image_research_problems": [photo_checks.scrub_text(x) for x in problems[:8]]}
    if run_id and spec_old.get("palette") and not cover_changed:   # the kept cover keeps its look on the social cards too
        spec["palette"] = spec_old["palette"]
    qc = visual_qc.check(article_id, v, status, art_key)   # owner 2026-12-29: Nina checks before the owner sees it
    notes.insert(1, qc["summary"])
    visual_qc.save(article_id, qc)
    _finish_design(article_id, spec, " ".join(notes), move_state, cover_note)
    return {"run_id": run_id, "kept": kept, "added": added, "cover_changed": cover_changed}


def _improve_cover(a, v, art, found, need_cover, slots, picks, by_id, o, run_id, level, cat_names, notes, problems) -> tuple[str, bool]:
    """The cover part of _improve_visuals. Returns (note about the cover's composition, was it replaced)."""
    if not need_cover:
        return "", False
    article_id = str(a["id"])
    c = by_id.get(picks.get("featured", ""))
    alt = o.get("alt_text") or v["headline"]
    if c and c.get("photo_product"):
        product = c["photo_product"]
        alt = f"{product.get('brand', '')} {product.get('name', '')}".strip()
        alt, _ = _photo_label(c, alt, "")
    if c and c.get("existing"):
        return "", False
    atmosphere = _atmosphere_cover(v) if found["products"] else None
    if found["products"] and not atmosphere:
        if c:   # her pick alone, only when it is good enough to fill the cover by itself
            img, desc = _cover_composition([s for s in slots if s["slot"] == "featured"], picks, by_id, _cover_theme(article_id, v, cat_names), [])
            if desc and desc["style"] == "foto":
                _replace_cover(article_id, img, desc, alt, "", user_id=None, action="cover.new", details={"by": "nina", "made": "foto"})
                drop_social_photo(article_id)
                return desc["rights_note"], True
        if found["cover"] is not None and not found["cover_drop"]:
            old_style = (found["cover"].get("composition") or {}).get("style")
            if found["cover"]["origin"] != "ai_generated" and old_style not in ("p1", "p2", "p3"):
                return "", False
        try:
            r = new_cover(article_id)   # from the photos now kept with the text; free
            drop_social_photo(article_id)
            return r["note"], True
        except LookupError as e:
            notes.append(f"Naslovna: {e}")
            if found["cover_drop"]:
                db.exec("update visual_assets set active = false where id = %s", [found["cover"]["id"]])
                drop_social_photo(article_id)
            return "", False
    photo = source = origin = None
    if c:
        try:
            photo, _, _ = _materialize(c)
            source = c
        except Exception as e:  # noqa: BLE001
            problems.append(f"naslovna: {c.get('host')}: {str(e)[:100]}")
    again = found["cover"] is not None and found["everything"] and found["remark"] and not c \
        and found["cover"]["origin"] in ("ai_generated", "placeholder", "template_render", "canva") and not found["cover"]["third_party"]
    obsolete = (found["cover"] or {}).get("composition") or {}
    if photo is None and (found["cover"] is None or again or (atmosphere and obsolete.get("style") in ("p1", "p2", "p3"))) and _ai_ok(level):
        fp = o.get("featured_photo") or {}
        photo, origin = _ai_image(atmosphere[1] if atmosphere else fp.get("image_prompt") or o.get("image_prompt") or f"Editorial magazine photograph for the article: {v['headline']}",
                                  run_id, COVER_SIZE, _ai_quality("featured", level), model=_ai_model("featured"), palette=o.get("palette"),
                                  style=fp.get("visual_style"), role="featured")
    if photo is None:
        return "", False
    db.exec("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
               and format = 'web_featured'""", [article_id])
    content = {"kicker": o.get("kicker"), "title": o.get("overlay_title") or v["headline"].replace("[TEST] ", ""), "palette": o.get("palette", "ivory")}
    _render_asset(article_id, "web_featured", content, photo, alt, run_id=run_id, primary=True, origin_photo=origin, photo_source=source,
                  photo_path=_src_path(article_id, photo))
    _keep_social_photo(article_id, photo, source)
    return "", True


def _keep_social_photo(article_id: str, photo: bytes | None, source: dict | None) -> None:
    """Social cards reuse Cliché's own photo, and (owner 2026-12-25) one from a free library, whose licence covers social
    networks. A brand's photo goes to a network only with a permission recorded for it (services/social_photos)."""
    if photo is not None and (source is None or source.get("stock")):
        save_social_photo(article_id, photo, "nina" if source is None else source["stock"])
    else:
        drop_social_photo(article_id)   # an earlier photo no longer matches this featured image


def _finish_design(article_id: str, spec: dict, note: str, move_state: bool, cover_note: str = "") -> None:
    with db.tx() as c:
        if move_state:
            c.execute("update articles set design_spec = %s, state = 'social_prep' where id = %s", [_j(spec), article_id])
        else:
            c.execute("update articles set design_spec = %s where id = %s", [_j(spec), article_id])
        c.execute("update articles set meta = (meta - 'cover_note' - 'visual_note' - 'visuals_stale') || %s where id = %s",
                  [_j({**({"visual_note": note} if note else {}), **({"cover_note": cover_note} if cover_note else {})}), article_id])


def design(article_id: str, *, trigger: str = "workflow", user_id: str | None = None, execution_id: str | None = None,
           move_state: bool = True) -> dict:
    """Nina's work on one text; while it runs she may edit real product photos (see _editor)."""
    tok = _EDITING.set({"article_id": str(article_id)})
    try:
        out = _design(article_id, trigger=trigger, user_id=user_id, execution_id=execution_id, move_state=move_state)
        if photo_edits.settings()["auto"]:   # only once she turned it on: Nina processes within the article's maximum
            try:
                out["edits"] = run_photo_edits(article_id, None, auto=True)
            except EditRunError as e:   # reviewer 2026-12-29: the design is done; the processing just waits for her
                out["edits"] = {"done": [], "failed": [], "skipped": [], "cost_eur": 0.0, "note": str(e)}
        return out
    finally:
        _EDITING.reset(tok)


def _design(article_id: str, *, trigger: str = "workflow", user_id: str | None = None, execution_id: str | None = None,
            move_state: bool = True) -> dict:
    """move_state=False: the owner's rule (2026-12-11) — the visual is made from the first draft while QC and revisions
    run, without waiting for them; the article's pipeline state is left alone.
    Owner's rules 2026-12-12: besides the featured image the text gets 1–3 photos (fashion/beauty 2–3). Sources in order:
    official brand/place pages (press photos), Pixabay/Pexels, AI (featured medium quality, text photos low). Never media sites.
    The Designer sees small previews before choosing. Every photo not made by Cliché is credited and marked."""
    a = db.one("select * from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    cat = db.one("select name_sr from categories where id = %s", [a["section_id"] or a["category_id"]]) if (a["section_id"] or a["category_id"]) else None
    main_cat = db.one("""select c.name_sr, p.name_sr parent_name from categories c left join categories p on p.id = c.parent_id
                          where c.id = %s""", [a["category_id"]]) if a["category_id"] else None
    cat_names = " ".join([x["name_sr"] for x in (cat, main_cat) if x] + ([main_cat["parent_name"]] if main_cat and main_cat["parent_name"] else [])).lower()
    fashion = any(w in cat_names for w in ("moda", "lepota", "stil"))
    art = {"headline": v["headline"], "subtitle": v["subtitle"], "category": main_cat["name_sr"] if main_cat else "Cliché",
           "visual_brief": v["visual_brief"], "body_md": v["body_md"][:6000], "kind": a["kind"],
           "headings": [m.group(2).strip() for m in re.finditer(r"^(#{2,4})\s+(.*)$", v["body_md"] or "", re.M)]}
    level = budget.status()["level"]
    product_text = a["kind"] == "article" and _is_product_text(v)
    atmosphere = _atmosphere_cover(v) if product_text else None
    ai_allowed = _ai_ok(level) and (not product_text or atmosphere is not None)
    # owner 2026-12-25: free photos fit horoscopes and every other lifestyle category too
    research = a["kind"] in ("article", "horoscope") and _research_enabled()
    rev = revision.active(a)
    inline_only = bool(rev and rev["scope"] == "inline")
    if a["kind"] == "article" and trigger != "manual":   # „Nove vizuale“ (manual) makes everything again, as it says
        asks_photos = bool(rev and (rev["scope"] == "photos" or photo_review.PHOTO_WORDS.search(rev.get("comment") or ""))) \
            and not inline_only
        found = photo_review.audit(a, v, asked=bool(rev), everything=asks_photos, inline_only=inline_only)
        if found["any"] or inline_only:   # owner 2026-12-28: the targeted revision never makes the whole package again
            found["remark"] = (rev or {}).get("comment") or ""
            return _improve_visuals(a, v, art, found, rev, cat_names=cat_names, fashion=fashion, level=level, research=research,
                                    trigger=trigger, user_id=user_id, execution_id=execution_id, move_state=move_state)
    res = _visual_plan(a, v, art, fashion=fashion, level=level, research=research, trigger=trigger, user_id=user_id,
                       execution_id=execution_id)
    o = res.output
    problems: list[str] = []
    notes: list[str] = []
    fp = o.get("featured_photo") or {}
    base_prompt = fp.get("image_prompt") or o.get("image_prompt") or ""
    slots: list[dict] = []
    if a["kind"] == "article":
        # owner 2026-12-17: a text about concrete products, whatever its category and whether the search runs or not
        product = _product_slots(v, art["headings"])
        product_text = bool(product) and not photo_review.editorial_beauty(v)
        if atmosphere:
            slots.append({"slot": "featured", "source": "stock", "stock_query": atmosphere[0],
                          "where": "jedna editorial fotografija bez ambalaže brenda, teksta i mozaika",
                          "want": atmosphere[0]})
        elif fp.get("source") in ("brand", "stock") or product_text:
            slots.append({"slot": "featured", "source": "brand" if product_text else fp["source"],
                          "stock_query": fp.get("stock_query"), "no_stock": product_text, "product_text": product_text,
                          "where": "naslovna slika (fotografija preko celog formata, bez teksta)" + (": fotografija proizvoda iz teksta" if product_text else ""),
                          "want": o.get("alt_text", "")})
        bodies = [b for b in (o.get("body_images") or []) if isinstance(b, dict)][:images.MAX_INLINE]
        if product_text:   # every product shows itself (owner 2026-12-15); no stock/AI stand-ins (owner 2026-12-17)
            bodies = product
        else:
            bodies += _missing_bodies(bodies, art["headings"], base_prompt or art["visual_brief"] or art["headline"], notes)
        for n, bi in enumerate(bodies):
            slots.append({"slot": str(n + 1), "source": bi.get("source"), "stock_query": bi.get("stock_query"), "page": bi.get("page"),
                          "where": f"posle sekcije „{bi.get('after_heading', '')}“", "want": bi.get("alt_text", ""), "n": n, "bi": bi, "product": bi.get("product")})
    hw = _weekly_horoscope(a, v)
    mine = None   # a horoscope's cover she chose herself stays when a new theme asks for other pictures
    if a["kind"] == "horoscope" and trigger != "manual":
        mine = next((x for x in db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                                          and format = 'web_featured' and is_primary""", [article_id]) if photo_review.kept_by_owner(x)), None)
    if hw and mine:
        hw = {**hw, "visuals": [x for x in hw["visuals"] if x.get("slot") != "cover"]}
    if a["kind"] == "horoscope" and research and _stocks():
        slots += _horoscope_slots(hw, fp, o)
    by_id, per_slot = _collect(slots, o, v, research, problems)
    picks = _pick(slots, by_id, per_slot, art, trigger=trigger, user_id=user_id, execution_id=execution_id, problems=problems,
                  remark=(rev or {}).get("comment") or "")
    theme = f"{v['headline']} {cat_names}"
    art_key = inline_art.category_key(art["category"], v["headline"], (v.get("extra") or {}).get("products") or [])
    if a["kind"] == "article" and _is_product_text(v) and research:
        _instagram_library(article_id, v, notes, problems)

    photo, photo_origin, photo_source, composition = None, None, None, None
    product_text = a["kind"] == "article" and _is_product_text(v)
    if atmosphere and (fp.get("source") == "ai" or not o.get("alt_text")):
        o["alt_text"] = "Atmosferična editorial fotografija, bez prikaza konkretnog proizvoda"
    if product_text and not atmosphere:   # only one authentic editorial scene
        photo, composition = _cover_composition(slots, picks, by_id, _cover_theme(article_id, v, cat_names), notes)
        if composition:
            photo_source = {"composition": True}
    if a["kind"] == "article" and photo is None:
        if "featured" in picks:
            c = by_id[picks["featured"]]
            try:
                data, _, _ = _materialize(c)
                if not product_text or atmosphere or _single_editorial([(data, {})]):
                    photo, photo_source = data, c
            except Exception as e:  # noqa: BLE001
                problems.append(f"naslovna: {c.get('host')}: {str(e)[:100]}")
        if photo is None and product_text and not atmosphere:
            fwhy = next((x.get("why") for x in slots if x["slot"] == "featured" and x.get("why")), "")
            notes.append("Naslovna: nije nađena potvrđena fotografija proizvoda ili brenda" + (f" ({fwhy})" if fwhy else "")
                         + "; AI i besplatne fotografije se za tekstove o proizvodima ne koriste kao zamena za konkretan proizvod. Potreban je jedan stvaran editorial kadar, bez mozaika. Dodaj fotografiju pre odobravanja.")
        elif photo is None and ai_allowed:   # no photo found or none planned: the Designer makes it (owner 14.12.)
            prompt = atmosphere[1] if atmosphere else base_prompt or f"Editorial magazine photograph for the article: {v['headline']}"
            photo, photo_origin = _ai_image(prompt, res.run_id, COVER_SIZE, _ai_quality("featured", level),
                                            model=_ai_model("featured"), palette=o.get("palette"),
                                            style=fp.get("visual_style"), role="featured")
            if photo is None:
                notes.append("Naslovna fotografija nije napravljena (AI slika nije uspela ili je mesečni budžet potrošen).")
        if photo is None and not product_text:
            photo = renderer.placeholder_photo(v["headline"], 1024, 1024) if resolve_provider("openai")[1] else None
    sign_shots: list[tuple[dict, bytes]] = []
    if a["kind"] == "horoscope" and not hw and "featured" in picks:   # daily and monthly: a free photo that carries the mood
        try:
            photo, _, _ = _materialize(by_id[picks["featured"]])
            photo_source = by_id[picks["featured"]]
        except Exception as e:  # noqa: BLE001
            problems.append(f"naslovna: {str(e)[:100]}")
    if hw:   # owner 2026-12-14: the humorous weekly horoscope brings its own image ideas (cover + signs)
        photo, photo_origin, photo_source, sign_shots = _horoscope_shots(hw, res.run_id, level, o.get("palette"), notes, picks, by_id)
        if photo is None and not mine:
            photo = renderer.placeholder_photo(v["headline"], 1024, 1024) if resolve_provider("openai")[1] else None
    # owner 2026-12-25 (PR 42): photos she put into the text herself (from her computer or Canva) stay; Nina's own
    # visuals are made again
    db.exec("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
               and not (format = 'web_inline' and coalesce(render_report->'input'->>'from', '') in ('računar', 'canva', 'predlog'))
               and id is distinct from %s""", [article_id, mine["id"] if mine else None])
    content = {"kicker": o.get("kicker"), "title": o.get("overlay_title") or v["headline"].replace("[TEST] ", ""),
               "palette": o.get("palette", "ivory")}
    asset = None
    if mine:
        asset = mine
    elif composition:
        asset = _save_cover(article_id, photo, composition, o.get("alt_text", ""), run_id=res.run_id)
    elif photo is not None:
        asset = _render_asset(article_id, "web_featured", content, photo, o.get("alt_text", ""), run_id=res.run_id,
                              primary=True, origin_photo=("placeholder" if a["kind"] == "horoscope" and not photo_source and not photo_origin else photo_origin),
                              photo_source=photo_source, photo_path=_src_path(article_id, photo))
    else:   # control of PR 41, point 1: never a title card instead of a photo; approval waits for a real one
        notes.append(NO_COVER_NOTE)

    inline: list[dict] = []
    status: dict = {"ok": [], "unresolved": []}
    for s in slots:
        if s["slot"] == "featured":
            continue
        n, bi = s["n"], s["bi"]
        heading, alt, caption = (bi.get("after_heading") or "").strip(), bi.get("alt_text") or "", (bi.get("caption") or "")[:200]
        c = by_id.get(picks.get(s["slot"], ""))
        alt, caption = _photo_label(c, alt, caption)
        place = alt or heading
        if c and c["kind"] == "instagram":
            inline.append(_save_embed(article_id, n, c, alt=alt, caption=caption, placement=heading, run_id=res.run_id))
            status["ok"].append({"place": place, "how": "Instagram objava"})
            continue
        if c and (emb := _ig_first(article_id, n, s, c, alt=alt, caption=caption, placement=heading, run_id=res.run_id)):
            inline.append(emb)   # owner 2026-12-29: the brand's own post before a stylized catalogue packshot
            picks.pop(s["slot"], None)
            notes.append(f"Za „{place}“ je zvanična Instagram objava brenda imala prednost pred kataloškom fotografijom.")
            status["ok"].append({"place": place, "how": "Instagram objava brenda"})
            continue
        if c:
            try:
                s["_place"] = (n, heading)
                c, placed = _first_good(c, s, picks, by_id, per_slot, alt or c.get("alt", ""), theme=theme, key=art_key)
                if placed:
                    inline.append(_save_inline(article_id, n, placed["data"], placed["w"], placed["h"],
                                               origin="stock_photo" if c.get("stock") else "source_image", alt=alt or c.get("alt", ""),
                                               caption=caption, placement=heading, run_id=res.run_id, source=c,
                                               composition=placed["composition"], original=placed["original"]))
                    if placed["note"]:
                        notes.append(placed["note"])
                    status["ok"].append({"place": place, "how": "stilizovana fotografija proizvoda" if placed["composition"]
                                         else "editorial fotografija"})
                    continue
            except Exception as e:  # noqa: BLE001
                problems.append(f"{c.get('host')}: {str(e)[:100]}")
        if bi.get("source") == "product":   # AI never draws a brand's product: Instagram, an AI illustration of the topic, or unresolved
            why = s.get("why") or ("dizajnerka nije našla dovoljno dobru među ponuđenim" if per_slot.get(s["slot"]) else
                                   "nije nađena potvrđena fotografija proizvoda")
            row = _place_fallback(article_id, n, product=s.get("product"), alt=alt, placement=heading, run_id=res.run_id,
                                  level=level, art_key=art_key, palette=o.get("palette"), notes=notes, status=status, why=why,
                                  theme=f"{v['headline']} {art.get('category') or ''}", atmosphere=False)
            if row is not None:
                inline.append(row)
            else:
                notes.append(f"NEREŠENO: za „{alt}“ nije nađena dobra fotografija ({why}); dodaj je (i preko direktnog linka) "
                             "pre odobravanja.")
            continue
        # nothing fitting from the brand or the free library: AI, last
        if not _ai_ok(level):
            notes.append(f"Slika posle „{heading}“ nije napravljena: nema odgovarajuće fotografije, a mesečni budžet je potrošen.")
            continue
        prompt = bi.get("image_prompt") or (f"{base_prompt}. A detail for the section: {heading}" if base_prompt
                                            else f"Editorial photograph for the section: {heading}")
        prompt = inline_art.ai_prompt(prompt, art_key)   # owner 2026-12-28: the category's look, never a real product
        if photo_review.editorial_beauty(v):
            prompt += ". Generic illustration of eyeliner technique; no product, packaging, logo or brand."
            caption = "AI ilustracija tehnike šminkanja."
        data, origin = _ai_image(prompt, res.run_id, INLINE_SIZE, _ai_quality("inline", level), model=_ai_model("inline"),
                                 palette=o.get("palette"), style=bi.get("visual_style"), role="inline")
        if data is None:
            notes.append(f"Slika posle „{heading}“ nije napravljena (AI slika nije uspela ili je mesečni budžet potrošen).")
            continue
        data, w, h = images.normalize(data)
        inline.append(_save_inline(article_id, n, data, w, h, origin=origin or "placeholder", alt=alt, caption=caption,
                                   placement=heading, run_id=res.run_id))
        status["ok"].append({"place": place, "how": "AI fotografija (Cliché)"})

    if hw:
        inline += _save_sign_shots(article_id, hw, sign_shots, res.run_id)

    if a["kind"] == "article" and (made := (1 if photo is not None else 0) + len(inline)) < 3:
        notes.append(f"Tekst ima {made} {({0: 'slika', 1: 'sliku'}).get(made, 'slike')}, a cilj je 3–4: "
                     "dodaj fotografiju pre odobravanja.")
    spec = {**o, "photo_asset": None, "has_photo": bool(mine) or photo is not None, "made_for_headline": v["headline"],
            "body_images_made": len(inline), "third_party_images": sum(1 for x in inline if x["third_party"]) + (1 if photo_source else 0),
            "picks": picks, "image_research_problems": [photo_checks.scrub_text(x) for x in problems[:8]],
            "cover_missing": asset is None, "products_searched": [x for x, _ in photo_review.product_labels(v)] if a["kind"] == "article" else []}
    photo_review.save(article_id, slots, by_id, per_slot, picks, res.run_id)
    if a["kind"] == "article":   # owner 2026-12-29: Nina checks the visuals before the owner sees them
        qc = visual_qc.check(article_id, v, status, art_key)
        notes.insert(0, qc["summary"])
        visual_qc.save(article_id, qc)
    _finish_design(article_id, spec, " ".join(notes), move_state)
    if not mine:
        _keep_social_photo(article_id, photo if asset is not None and asset["origin"] != "placeholder" else None, photo_source)
    return {"run_id": res.run_id, "asset_id": str(asset["id"]) if asset else None,
            "inline_asset_ids": [str(x["id"]) for x in inline]}


NO_COVER_NOTE = ("Naslovna fotografija nedostaje: Studio ne pravi naslovnu bez fotografije. Postavi fotografiju "
                 "(„Postavi svoju fotografiju“ ili „Postavi gotovu naslovnu“) pre odobravanja.")


def save_social_photo(article_id: str, data: bytes, origin: str, *, conn=None) -> None:
    """Control of PR 41, point 2: the photo the social cards may use (Cliché's own) is kept together with a record of
    where it came from and its hash. Only a photo with this record is ever read for social (social_photo)."""
    import hashlib
    path, _ = storage.save(f"assets/{article_id}/photo.png", data)
    db.exec("update articles set meta = meta || %s where id = %s",
            [_j({"social_photo": {"own": True, "from": origin, "sha256": hashlib.sha256(data).hexdigest()}}), article_id], conn)


def retire_social_photo(article_id: str, *, conn=None) -> None:
    """Another cover took its place: the posts follow the new one (services/social_photos), never the earlier photo."""
    db.exec("""update articles set meta = jsonb_set(meta, '{social_photo}', (meta->'social_photo') || '{"own": false, "replaced": true}')
               where id = %s and meta ? 'social_photo'""", [article_id], conn)
    if db.val("select exists(select 1 from social_posts where article_id = %s and state in ('draft', 'awaiting_approval'))", [article_id], conn):
        db.exec("update articles set meta = meta || %s where id = %s",
                [_j({"social_note": "Naslovna je promenjena, a objave još nose prethodnu fotografiju. U „Fotografije za mreže“ "
                                    "napravi slike ponovo (besplatno)."}), article_id], conn)


def drop_social_photo(article_id: str, *, conn=None) -> None:
    if old := storage.resolve(f"assets/{article_id}/photo.png"):
        old.unlink()
    db.exec("update articles set meta = meta - 'social_photo' where id = %s", [article_id], conn)


def _src_path(article_id: str | None, data: bytes | None) -> str | None:
    """An unchanging copy (by hash) of a photo a visual is made from, so the visual records its photo (horoscope cards
    too) and can be made again from the very same one."""
    if data is None:
        return None
    import hashlib
    path = f"assets/{article_id or 'misc'}/social-src-{hashlib.sha256(data).hexdigest()[:24]}.png"
    if not storage.resolve(path):
        storage.save(path, data)
    return path


def social_photo(article_id: str) -> tuple[bytes, str] | None:
    """Cliché's own photo for the social cards, or None. Unknown origin (no record, or a file that is not the recorded
    one) is never used. Returns the bytes and an unchanging copy's path (by hash), which a visual keeps as its input."""
    import hashlib
    rec = (db.val("select meta->'social_photo' from articles where id = %s", [article_id]) or {})
    try:
        data = storage.read(f"assets/{article_id}/photo.png")
    except FileNotFoundError:
        return None
    sha = hashlib.sha256(data).hexdigest()
    if not (isinstance(rec, dict) and rec.get("own") is True and rec.get("sha256") == sha):
        return None
    return data, _src_path(article_id, data)


def _weekly_horoscope(a: dict, v: dict) -> dict | None:
    """The extra of a humorous weekly horoscope that carries image ideas, else None."""
    ex = v.get("extra") or {}
    return ex if a["kind"] == "horoscope" and ex.get("period") == "weekly" and ex.get("visuals") else None


def _horoscope_slots(hw: dict | None, fp: dict, o: dict) -> list[dict]:
    """Owner 2026-12-25: a horoscope may use photos of the free library too, when they carry the mood of THIS text (its
    theme, season, humour); a general picture of stars, zodiac wheels or crystal balls is worse than none."""
    rule = "; mora da nosi temu i raspoloženje baš ovog horoskopa. Zvezdano nebo, zodijački krug, tarot i kristalne kugle nisu dobar izbor"
    if not hw:
        return [{"slot": "featured", "source": "stock", "stock_query": fp.get("stock_query"), "where": "naslovna fotografija horoskopa",
                 "want": (o.get("alt_text") or "") + rule}] if fp.get("stock_query") else []
    out = []
    for x in hw["visuals"]:
        if x.get("stock_query"):
            cover = x.get("slot") == "cover"
            out.append({"slot": "featured" if cover else f"znak-{x.get('sign')}", "source": "stock", "stock_query": x["stock_query"],
                        "where": "naslovna fotografija horoskopa" if cover else f"fotografija uz znak {x.get('sign')}",
                        "want": f"{x.get('alt_text') or ''} (uz rečenicu: {x.get('caption') or ''})" + rule,
                        "bi": {"alt_text": x.get("alt_text") or ""}})
    return out


def _horoscope_shots(hw: dict, run_id: str, level: str, palette: str | None, notes: list[str], picks: dict,
                     by_id: dict) -> tuple[bytes | None, str | None, dict | None, list[tuple[dict, bytes]]]:
    """Images for the weekly horoscope, in the week's humorous style: the cover and up to MAX_SIGN_VISUALS signs. A free
    photo Nina found fitting comes first; the rest is made by AI (cover Sunburst, signs Flare), square, because they sit
    under the caption on the meme cards. Same budget rules as articles (no daily cap; the monthly budget stops it)."""
    style = images.HOROSCOPE_STYLE.get(hw.get("visual_style") or "", "humor_animals")
    photo, origin, source, shots = None, None, None, []
    for vis in hw["visuals"]:
        cover = vis.get("slot") == "cover"
        data = None
        if c := by_id.get(picks.get("featured" if cover else f"znak-{vis.get('sign')}", "")):
            try:
                data, _, _ = _materialize(c)
                org = "stock_photo"
            except Exception as e:  # noqa: BLE001
                notes.append(f"Horoskop: fotografija iz besplatne biblioteke nije preuzeta ({str(e)[:80]}).")
                c = None
        if data is None:
            c = None
            if not _ai_ok(level):
                notes.append("Horoskop: " + ("naslovna slika" if cover else f"slika za znak {vis.get('sign')}")
                             + " nije napravljena (mesečni budžet za AI slike je potrošen).")
                continue
            data, org = _ai_image(vis["image_prompt"], run_id, FEATURED_SIZE, _ai_quality("featured", level),
                                  model=_ai_model("featured" if cover else "inline"), palette=palette, style=style, role="featured")
        if data is None:
            continue
        if cover:
            photo, origin, source = data, None if c else org, c
        else:
            shots.append(({**vis, "origin": org, "source": c}, data))
    return photo, origin, source, shots


def _save_sign_shots(article_id: str, hw: dict, shots: list[tuple[dict, bytes]], run_id: str) -> list[dict]:
    """Sign images go into the text after that sign's section (its spotlight section when it has one) and are kept
    for the Instagram meme cards (assets/<id>/sign-<key>.png)."""
    names = {r["key"]: r["name_sr"] for r in db.all("select key, name_sr from zodiac_signs")}
    spot = {s["sign"]: s for s in hw.get("spotlight") or []}
    for k in names:   # images of an earlier design must not reach this week's cards
        if old := storage.resolve(f"assets/{article_id}/sign-{k}.png"):
            old.unlink()
    out = []
    for n, (vis, data) in enumerate(shots):
        key = vis["sign"]
        storage.save(f"assets/{article_id}/sign-{key}.png", data)
        heading = _spotlight_heading(names, spot[key]) if key in spot else names.get(key, key)
        jpg, w, h = images.normalize(data)
        out.append(_save_inline(article_id, n, jpg, w, h, origin=vis.get("origin") or "placeholder", alt=vis.get("alt_text", ""),
                                caption=(vis.get("caption") or "")[:200], placement=heading, run_id=run_id, source=vis.get("source")))
    return out


def _ai_image(prompt: str, run_id: str, size: str = INLINE_SIZE, quality: str = "medium", *, model: str = AI_MODELS["inline"],
              palette: str | None = None, style: str | None = None, role: str = "inline") -> tuple[bytes | None, str | None]:
    """Reserved at the price for this model and quality (Budžet → Cene modela, e.g. gpt-image-2.6-flare:low), charged at
    the tokens OpenAI reports (the model's token prices) when the answer carries usage. The Designer's scene gets the
    Cliché look for its palette and style (images.ai_prompt). A temporary provider error is retried once."""
    prov, simulated = resolve_provider("openai")
    try:
        quota_lease = _quota_probe(prov)
    except NoCredits:
        # Keep the existing missing-image path, but do not contact the empty account.
        return None, None
    qprice = budget.price_for("openai", f"{model}:{quality}")
    tokens = budget.price_for("openai", model)
    if not simulated and not (qprice and qprice.get("per_image_usd")):
        # same rule as text models: no price, no paid call (review 2)
        notify.send("AI slika nije generisana", f"Cena za {model}:{quality} nije uneta u Budžet → Cene modela.", "warning", "/budget")
        return None, None
    est = 0.0 if simulated else budget.usd_to_eur(float(qprice["per_image_usd"]))
    agent = db.one("select * from agents where key = 'designer'")
    try:
        res_id = budget.reserve(agent, est, "visuals", 3, run_id)
    except budget.BudgetBlocked:
        return None, None
    usage: dict = {}
    full_prompt = images.ai_prompt(prompt, palette=palette, style=style, role=role)
    data = None
    for attempt in (1, 2):
        try:
            data = get_provider(prov).image(full_prompt, size, model=model, quality=quality, usage=usage)
            _quota_recovered(quota_lease)
            break
        except QuotaExhausted as e:
            budget.release(res_id)
            if prov == "openai":
                _quota_exhausted()
            _notify_no_credits(e)
            return None, None
        except ProviderError as e:
            if attempt == 1 and e.retryable:
                time.sleep(3)
                continue
            err = e
        except Exception as e:  # noqa: BLE001
            err = e
        budget.release(res_id)
        notify.send("AI slika nije generisana", f"{model}: {str(err)[:300]}", "warning")
        return None, None
    cost = est
    if not simulated and tokens and usage.get("output_tokens"):
        cost = budget.usd_to_eur((float(usage.get("input_tokens") or 0) * float(tokens["input_per_m_usd"])
                                  + float(usage["output_tokens"]) * float(tokens["output_per_m_usd"])) / 1_000_000)
    budget.record_cost(run_id=run_id, agent_key="designer", provider="openai" if not simulated else "mock",
                       model=f"{model}:{quality}", kind="image",
                       units={"images": 1, "size": size, "quality": quality, **{k: usage[k] for k in ("input_tokens", "output_tokens") if k in usage}},
                       est=est, cost=cost, is_test=simulated)
    budget.settle(res_id)
    return data, "ai_generated" if not simulated else None


# owner 2026-12-29 (V12): Nina's editorial processing of a real product photo goes through OpenAI Image Edits with GPT
# Image 2.6 Sunburst (medium) by default, one image per call, under the Budget and the article's maximum
# (services/photo_edits: settings "photo_edit", changeable in the Studio). While Nina designs a text she only PLANS a
# processing (free); it is paid when the owner starts it after seeing the estimate, or by Nina herself once the owner
# turned "auto" on. One paid try per photo, never repeated automatically.
_EDITING: contextvars.ContextVar = contextvars.ContextVar("nina_editing", default=None)


def _edits_on() -> bool:
    return _EDITING.get() is not None


def _ai_edit(image_png: bytes, mask_png: bytes | None, prompt: str, size: str, *, model: str, quality: str,
             run_id: str | None, out: dict) -> bytes | None:
    """One paid edit of an existing photo: reserved at the estimate, charged at the tokens OpenAI reports (text input,
    image input and image output separately). out gets "est", "cost", "usage", "error"."""
    level = budget.status()["level"]
    if not _ai_ok(level):
        out["error"] = "mesečni budžet je potrošen"
        return None
    prov, simulated = resolve_provider("openai")
    try:
        quota_lease = _quota_probe(prov)
    except NoCredits:
        out["error"] = "OpenAI nalog nema kredita"
        return None
    est = photo_edits.estimate_eur(model, quality)
    if est is None and not simulated:
        out["error"] = f"cena za {model}:{quality} nije uneta u Budžet → Cene modela"
        return None
    est = 0.0 if simulated else est
    agent = db.one("select * from agents where key = 'designer'")
    try:
        res_id = budget.reserve(agent, est, "visuals", 3, run_id)
    except budget.BudgetBlocked:
        out["error"] = "budžet ne dozvoljava novi trošak"
        return None
    usage: dict = {}
    data = None
    try:   # one call; a temporary error is NOT retried here (one paid try per photo)
        data = get_provider(prov).edit_image(image_png, prompt, mask_png=mask_png, size=size, model=model,
                                             quality=quality, usage=usage)
        out["called"] = True   # from here on the call counts as paid, whatever happens next
        _quota_recovered(quota_lease)
    except QuotaExhausted as e:
        budget.release(res_id)
        if prov == "openai":
            _quota_exhausted()
        _notify_no_credits(e)
        out["error"] = "OpenAI nalog nema kredita"
        return None
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:300]
        if not getattr(e, "billed_unknown", False):
            budget.release(res_id)   # OpenAI refused the request: nothing was billed
            return None
        # reviewer 2026-12-29: a lost connection or an answer without a picture may well be billed: it counts as paid
        # at the estimate (as runtime.py does for texts), in the monthly budget, and is never tried again by itself
        out.update({"called": True, "billed_unknown": True, "est": est, "cost": est, "simulated": simulated})
        try:
            budget.record_cost(run_id=run_id, agent_key="designer", provider="openai" if not simulated else "mock",
                               model=f"{model}:{quality}", kind="image",
                               units={"images": 1, "size": size, "quality": quality, "edit": True, "billed_unknown": True},
                               est=est, cost=est, is_test=simulated)
        except Exception as e2:  # noqa: BLE001
            notify.send("Trošak obrade fotografije nije upisan", str(e2)[:300], "warning", "/budget")
        budget.settle(res_id)
        return None
    cost, parts = photo_edits.cost_eur(model, usage, est)
    cost = 0.0 if simulated else cost
    try:   # the picture is paid for: a failing cost record must not lose it
        budget.record_cost(run_id=run_id, agent_key="designer", provider="openai" if not simulated else "mock",
                           model=f"{model}:{quality}", kind="image",
                           units={"images": 1, "size": size, "quality": quality, "edit": True, **parts},
                           est=est, cost=cost, is_test=simulated)
    except Exception as e:  # noqa: BLE001
        notify.send("Trošak obrade fotografije nije upisan", str(e)[:300], "warning", "/budget")
    budget.settle(res_id)
    out.update({"est": est, "cost": cost, "usage": {**parts, "raw": usage}, "simulated": simulated})
    return data


def _queue_edit(article_id: str, sort: int, data: bytes, label: str, placement: str, source: dict, plan: dict, *,
                rights: dict, identity: str, replaces: str | None = None, target: str = "u_tekstu") -> dict:
    """Nina's planned processing of one photo (free). A product photo processed before is placed again for free."""
    a = db.one("select current_version_id from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]]) if a and a["current_version_id"] else None
    rights = {**(rights or {}), "brand": (rights or {}).get("brand") or _product_brand(v, label)}
    q = photo_edits.queue(article_id, product=label, placement=placement, sort=sort, data=data, plan=plan, source=source,
                          identity=identity, rights=rights, target=target, replaces=replaces)
    return q


class EditRunError(Exception):
    def __init__(self, msg: str, status: int = 409):
        super().__init__(msg)
        self.status = status


def estimate_photo_edits(article_id: str, ids: list[str] | None = None) -> dict:
    """What a run would cost before it runs: per photo and in all, and what is left of the article's maximum."""
    info = photo_edits.listed(article_id)
    pick = [i for i in info["items"] if i["state"] == "ceka" and (ids is None or i["id"] in ids)]
    total = round(sum(i["est_eur"] for i in pick), 4)
    return {**info, "selected": [i["id"] for i in pick], "total_eur": total,
            "fits": total <= info["left_eur"] + 1e-9 and info["estimate_one_eur"] is not None}


def _product_brand(v: dict | None, label: str) -> str:
    fl = images._fold(label or "")
    for p in ((v or {}).get("extra") or {}).get("products") or []:
        if isinstance(p, dict) and p.get("brand") and images._fold(p["brand"]) in fl:
            return p["brand"]
    return ""


def _rights_now(row: dict, v: dict | None = None) -> tuple[bool, str]:
    """Reviewer 2026-12-29: the source's rights as they are NOW (she may have refused the source after Nina planned the
    processing), checked right before a paid call and before any reuse of a processed photo."""
    r = row.get("rights") or {}
    brand = r.get("brand") or _product_brand(v, row.get("product") or "")
    now = cover.source_rights(row.get("page_url") or row.get("image_url") or "", brand)
    if r.get("source_id") and now.get("source_id") != r.get("source_id"):
        src = db.one("select rights_status, rights from brand_sources where id = %s", [r["source_id"]])
        if src:
            st = brand_library.rights_state(src["rights_status"], src["rights"] or {})
            if st in ("odbijeno", "isteklo"):
                now = {**now, "source_state": st, "source_label": cover.SOURCE_TEXT.get(st, st)}
    return inline_art.may_process(now)


def _in_text(v: dict, product: str) -> bool:
    """Is the product still in the current version of the text? Its product list decides (a name with a shade or a
    size need not appear word for word in a heading, reviewer 2026-12-29); only a text without a list is searched."""
    fp = images._fold(product or "")
    if not fp:
        return True
    listed = [images._fold(p["name"]) for p in ((v.get("extra") or {}).get("products") or [])
              if isinstance(p, dict) and p.get("name")]
    if listed:
        return any(fn and (fn in fp or fp in fn) for fn in listed)
    return fp in images._fold(" ".join([v.get("headline") or "", v.get("body_md") or ""]))


def _ever_approved(article_id: str) -> bool:
    return bool(db.val("""select exists(select 1 from approvals where article_id = %s and content_type = 'article'
                          and decision = 'approved')""", [article_id]))


def _edit_not_needed(a: dict, v: dict, row: dict) -> str:
    """Reviewer 2026-12-29: before anything is paid, does this place still need the processing? '' = yes; otherwise the
    reason it is dropped (free)."""
    article_id = str(a["id"])
    ok, why = _rights_now(row, v)
    if not ok:
        return f"izvor fotografije sada ne dozvoljava obradu ({why})"
    if not row["replaces_asset_id"] and not _in_text(v, row["product"]):   # a photo already in the text stands for itself
        return "proizvod više nije u tekstu"
    if row["target"] == "naslovna":
        cur = db.one("""select * from visual_assets where article_id = %s and active and is_primary and format = 'web_featured'
                        and social_post_id is null""", [article_id])
        if cur and (photo_review.kept_by_owner(cur) or cur["origin"] not in ("ai_generated", "placeholder")):
            return "tekst već ima naslovnu (tvoju ili od originalne fotografije)"
        if cur and _ever_approved(article_id):
            return "naslovnu ovog teksta si već odobrila: obrada je ne menja"
        return ""
    if row["replaces_asset_id"] and not db.val("select active from visual_assets where id = %s", [row["replaces_asset_id"]]):
        return "fotografija koju je trebalo obraditi više nije u tekstu (zamenjena ili uklonjena)"
    fp, fpl = images._fold(row["product"] or ""), images._fold(row["placement"] or "")
    for x in db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                       and format in ('web_inline', 'web_embed')""", [article_id]):
        if row["replaces_asset_id"] and str(x["id"]) == str(row["replaces_asset_id"]):
            continue
        same_place = bool(fpl) and images._fold(x["placement"] or "") == fpl
        same_product = bool(fp) and fp in images._fold(" ".join([x["alt_text"] or "", x["caption"] or ""]))
        if (photo_review.by_owner(x) and (same_place or same_product)) or (same_product and (same_place or not fpl)):
            return "to mesto u tekstu već ima fotografiju ovog proizvoda"
    return ""


def _claim_edit(article_id: str, row: dict, s: dict, est1: float, user_id: str | None, cap: float) -> tuple[dict | None, str]:
    """Takes one waiting photo for processing under a per-article lock (two runs at once never pass the maximum):
    (row, "") or (None, reason)."""
    with db.tx() as c:
        db.one("select pg_advisory_xact_lock(hashtext('photo_edits:' || %s))", [article_id], conn=c)
        spent = float(db.val("""select coalesce(sum(coalesce(cost_eur, est_eur)), 0) from photo_edits where article_id = %s
                                and state in ('u_obradi', 'obradjeno', 'neuspelo')""", [article_id], conn=c) or 0)
        if spent + est1 > cap + 1e-9:
            return None, f"maksimum po članku ({cap:.2f} €) bi bio pređen"
        got = db.one("""update photo_edits set state = 'u_obradi', model = %s, quality = %s, est_eur = %s, requested_by = %s,
                        updated_at = now() where id = %s and state = 'ceka' returning *""",
                     [s["model"], s["quality"], est1, user_id, row["id"]], conn=c)
        return got, "" if got else "već je u obradi ili obrađena"


def _drop_edit(row_id, why: str) -> None:
    db.exec("""update photo_edits set state = 'odbaceno', qc = coalesce(qc, '{}'::jsonb) || %s, updated_at = now()
               where id = %s and state = 'ceka'""", [_j({"dropped": why}), row_id])


def run_photo_edits(article_id: str, ids: list[str] | None, *, confirm_eur: float | None = None, auto: bool = False,
                    user_id: str | None = None) -> dict:
    """Owner 2026-12-29 (V12): Nina's editorial processing of the photos waiting for it (ids, or all), each ONE paid call
    (OpenAI Image Edits), after the owner confirmed the estimate (confirm_eur ≥ the estimate) and within the article's
    maximum; auto: only as many as the maximum allows, no confirmation (setting photo_edit.auto). A processing that does
    not pass Nina's comparison is not shown as done and is not tried again automatically.
    Reviewer 2026-12-29: before paying, each place is checked again (rights now, product still in the text, her own
    photo or an approved cover there); the paid result and its cost are written at once, before it is placed."""
    a = db.one("select * from articles where id = %s", [article_id])
    if not a:
        raise EditRunError("Članak ne postoji.", 404)
    if a["state"] in ("publishing", "published"):
        raise EditRunError("Objavljen tekst se ne menja.")
    if a["state"] in ("approved", "scheduled"):
        raise EditRunError("Tekst je odobren: obrada fotografija bi poništila tvoje odobrenje. Pokreni je pre odobravanja.")
    photo_edits.recover_stale()
    s = photo_edits.settings()
    rows = photo_edits.waiting(article_id)
    if ids is not None:
        rows = [r for r in rows if str(r["id"]) in set(ids)]
        if not rows:
            raise EditRunError("Izabrane fotografije ne čekaju obradu (već su obrađene ili odbačene).")
    empty = {"done": [], "failed": [], "skipped": [], "dropped": [], "cost_eur": 0.0}
    if not rows:
        return empty
    prov, simulated = resolve_provider("openai")
    est1 = photo_edits.estimate_eur(s["model"], s["quality"])
    if est1 is None and not simulated:
        msg = f"Cena za {s['model']}:{s['quality']} nije uneta u Budžet → Cene modela: bez cene nema plaćenog poziva."
        if auto:
            return {**empty, "note": msg}
        raise EditRunError(msg)
    est1 = float(est1 or 0)
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    dropped, keep = [], []
    for r in rows:
        why = _edit_not_needed(a, v, r)
        if why:
            _drop_edit(r["id"], why)
            dropped.append({"id": str(r["id"]), "product": r["product"], "why": why})
        else:
            keep.append(r)
    rows = keep
    cap = s["article_max_eur"]
    if auto and est1 > 0:   # only as many as the maximum allows (the lock below holds it when runs overlap)
        n = max(0, int((cap - photo_edits.spent_eur(article_id) + 1e-9) // est1))
        rows, over = rows[:n], rows[n:]
        skipped_auto = [str(r["id"]) for r in over]
    else:
        skipped_auto = []
    if not auto and rows:
        total = est1 * len(rows)
        left = cap - photo_edits.spent_eur(article_id)
        if confirm_eur is None or float(confirm_eur) + 1e-9 < total:
            raise EditRunError(f"Procena troška je {total:.2f} € za {len(rows)} fotografija: potvrdi je pre pokretanja.")
        if total > left + 1e-9:
            raise EditRunError(f"Procena {total:.2f} € prelazi maksimum po članku ({cap:.2f} €, ostalo {max(0, left):.2f} €).")
    done, failed, skipped, spent = [], [], list(skipped_auto), 0.0
    for r in rows:
        prior = db.one("""select * from photo_edits where source_hash = %s and target = %s and id <> %s
                          and state in ('obradjeno', 'neuspelo', 'u_obradi') order by done_at desc nulls last limit 1""",
                       [r["source_hash"], r["target"], r["id"]])
        if prior:   # this very photo was (or is being) processed in another text: never paid twice
            if prior["state"] == "obradjeno" and (got := _reuse_edit(prior, v)):
                comp = {**got["composition"], "edit_id": str(prior["id"]), "cost_eur": 0.0}
                asset_id = _place_edit(a, v, r, got, comp)
                _drop_edit(r["id"], f"upotrebljena ranija obrada iste fotografije ({prior['id']}), bez troška")
                done.append({"id": str(r["id"]), "product": r["product"], "asset_id": asset_id, "cost_eur": 0.0, "reused": True})
            elif prior["state"] == "neuspelo":
                _drop_edit(r["id"], "obrada iste fotografije ranije nije prošla Ninu proveru (ne ponavlja se)")
                dropped.append({"id": str(r["id"]), "product": r["product"], "why": "ranija obrada nije prošla proveru"})
            else:
                skipped.append(str(r["id"]))
            continue
        try:
            claimed, why = _claim_edit(article_id, r, s, est1, user_id, cap)
        except Exception:  # noqa: BLE001 - the same photo is being processed right now: never paid twice
            claimed, why = None, "ista fotografija je upravo u obradi"
        if not claimed:
            skipped.append(str(r["id"]))
            continue
        out: dict = {}
        pl = (claimed["qc"] or {}).get("plan") or {}
        try:
            data = storage.read(claimed["original_path"])
            res = editorial_edit.execute(data, claimed["product"], {**pl, "prompt": claimed["prompt"], "size": claimed["size"]},
                                         lambda img, m, pr, sz: _ai_edit(img, m, pr, sz, model=s["model"], quality=s["quality"],
                                                                         run_id=None, out=out))
        except Exception as e:  # noqa: BLE001
            res = {"ok": False, "why": f"greška obrade ({str(e)[:120]})"}
        cost = out.get("cost")
        if not out.get("called"):
            # nothing was paid (no price, budget, OpenAI refused the request): it waits again, nothing is lost
            db.exec("update photo_edits set state = 'ceka', updated_at = now() where id = %s", [claimed["id"]])
            failed.append({"id": str(claimed["id"]), "product": claimed["product"], "why": out.get("error") or res["why"], "paid": False})
            continue
        spent += float(cost or 0)
        # paid: the cost is written at once, whatever happens next
        db.exec("update photo_edits set cost_eur = %s, usage = %s, updated_at = now() where id = %s",
                [cost, _j(out.get("usage") or {}), claimed["id"]])
        why_fail = "" if res["ok"] else (res["why"] if not out.get("billed_unknown") else
                                         f"OpenAI nije vratio obrađenu fotografiju ({out.get('error') or 'veza prekinuta'}); "
                                         "poziv se računa kao plaćen po proceni i ne ponavlja se")
        qc = {"plan": pl, "composition": res.get("composition") or {}, "why": [why_fail] if why_fail else [],
              "checks": (res.get("composition") or {}).get("checks") or {}}
        if not res["ok"]:
            db.exec("update photo_edits set state = 'neuspelo', qc = %s, done_at = now(), updated_at = now() where id = %s",
                    [_j(qc), claimed["id"]])
            failed.append({"id": str(claimed["id"]), "product": claimed["product"], "why": why_fail, "paid": True})
            continue
        path = None
        try:
            path, _ = storage.save(f"assets/{article_id}/edit-{str(claimed['id'])[:8]}.jpg", res["data"])
            db.exec("update photo_edits set result_path = %s, qc = %s where id = %s", [path, _j(qc), claimed["id"]])
            comp = {**res["composition"], "edit_id": str(claimed["id"]), "cost_eur": cost, "model": s["model"], "quality": s["quality"]}
            asset_id = _place_edit(a, v, claimed, res, comp)
        except Exception as e:  # noqa: BLE001 - paid, but not placed: kept as failed with its cost, never paid again
            why_fail = f"obrada je plaćena, ali fotografija nije sačuvana ili postavljena ({str(e)[:120]})"
            db.exec("""update photo_edits set state = 'neuspelo', qc = %s, result_path = %s, done_at = now(), updated_at = now()
                       where id = %s""", [_j({**qc, "why": [why_fail]}), path, claimed["id"]])
            failed.append({"id": str(claimed["id"]), "product": claimed["product"], "why": why_fail, "paid": True})
            continue
        db.exec("""update photo_edits set state = 'obradjeno', result_asset_id = %s, done_at = now(), updated_at = now()
                   where id = %s""", [asset_id, claimed["id"]])
        done.append({"id": str(claimed["id"]), "product": claimed["product"], "asset_id": asset_id, "cost_eur": cost})
    db.audit("user" if user_id else "system", str(user_id or "nina"), "photo_edits.run", "article", article_id,
             {"done": len(done), "failed": len(failed), "skipped": len(skipped), "dropped": len(dropped),
              "cost_eur": round(spent, 4), "auto": auto})
    if done or failed or dropped:
        _refresh_visual_qc(a, v)
    return {"done": done, "failed": failed, "skipped": skipped, "dropped": dropped, "cost_eur": round(spent, 4)}


def _refresh_visual_qc(a: dict, v: dict) -> None:
    art_key = inline_art.category_key(db.val("select name_sr from categories where id = %s", [a["category_id"]]) or "",
                                      v["headline"] or "", (v.get("extra") or {}).get("products") or [])
    visual_qc.save(str(a["id"]), visual_qc.check(str(a["id"]), v, None, art_key))


def dismiss_photo_edit(article_id: str, edit_id: str) -> bool:
    """„Odbaci“: the planned processing is dropped (free) and Nina's report is refreshed."""
    n = db.exec("""update photo_edits set state = 'odbaceno', updated_at = now() where id = %s and article_id = %s
                   and state = 'ceka'""", [edit_id, article_id])
    a = db.one("select * from articles where id = %s", [article_id])
    if a and a["current_version_id"]:
        _refresh_visual_qc(a, db.one("select * from article_versions where id = %s", [a["current_version_id"]]))
    return bool(n)


def _place_edit(a: dict, v: dict, row: dict, res: dict, comp: dict) -> str | None:
    """The processed photo goes where its original was planned; Nina's catalogue photo there is switched off. A cover
    is placed only when the text has no cover, or an AI one that was never approved and is not hers (reviewer
    2026-12-29); otherwise the result stays in the library for her."""
    article_id = str(a["id"])
    src = {"image_url": row["image_url"], "page_url": row["page_url"], "publisher": row["publisher"],
           "host": brand_library_host(row["page_url"])}
    if row["target"] == "naslovna":
        cur = db.one("""select * from visual_assets where article_id = %s and active and is_primary and format = 'web_featured'
                        and social_post_id is null""", [article_id])
        if cur and (cur["origin"] not in ("ai_generated", "placeholder") or photo_review.kept_by_owner(cur)
                    or _ever_approved(article_id)):
            return None   # kept in the library (result_path) for her; the cover she has stays
        part = {"product": row["product"], "image_url": row["image_url"], "page_url": row["page_url"],
                "host": src["host"], "publisher": row["publisher"], "credit": f"Foto: {row['publisher']}" if row["publisher"] else "",
                "rights": row["rights"] or {}}
        desc = cover.describe([part], [{**comp, "part_index": 0}],
                              {"style": "obrada", "style_label": "editorial obrada originalne fotografije proizvoda",
                               "why": "nema originalne editorial fotografije; obrađena je fotografija proizvoda"})
        desc["edit_id"] = comp["edit_id"]
        with db.tx() as c:
            db.exec("""update visual_assets set active = false where article_id = %s and active and is_primary
                       and format = 'web_featured' and social_post_id is null""", [article_id], c)
            got = _save_cover(article_id, res["data"], desc, row["product"], conn=c)
        return str(got["id"])
    old = db.one("select * from visual_assets where id = %s and active", [row["replaces_asset_id"]]) if row["replaces_asset_id"] else None
    if row["replaces_asset_id"] and (not old or photo_review.by_owner(old)):
        return None   # her own photo is never replaced, and a photo she removed is not brought back: kept in the library
    chosen = ({k: x for k, x in ((old.get("render_report") or {}).get("input") or {}).items() if k != "photos"}
              if old and photo_review.chosen_by_owner(old) else None)
    report = {"edit_id": comp["edit_id"], **({"input": chosen} if chosen else {}),
              **({"restyled_from": str(old["id"])} if old else {})}
    if old:
        db.exec("update visual_assets set active = false where id = %s", [old["id"]])
    got = _save_inline(article_id, old["sort"] if old else row["sort"], res["data"], res["w"], res["h"], origin="source_image",
                       alt=row["product"], caption=(old or {}).get("caption") or row["product"],
                       placement=(old or {}).get("placement") or row["placement"], run_id=None, source=src, composition=comp,
                       original=res["original"], report=report)
    return str(got["id"])


def _local_fallback() -> bool:
    """The old cut-out on a drawn backdrop only where the owner turned it on (production.inline_local_stylize)."""
    return bool((db.setting("production", {}) or {}).get("inline_local_stylize"))


# ======================================================================== 08 Social
IG_CAROUSEL_MAX = 10      # Instagram Graph API: "Carousels are limited to 10 images, videos, or a mix of the two."
TIKTOK_SLIDES_MAX = 6     # TikTok allows up to 35 photos; a short swipe keeps people to the last slide (link in profile)
SIGNS_PER_CARD = 2        # 12 signs -> 6 cards + cover = 7 (review finding N05: cards[:10] dropped three signs)


def _short(text: str, limit: int) -> str:
    text = " ".join((text or "").replace("[TEST] ", "").split())
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def horoscope_carousel(v: dict) -> tuple[list[dict], list[tuple[str, dict, None]]]:
    """Cover + every sign, grouped so the whole horoscope fits one carousel; page numbers match the real count."""
    signs = list(((v["extra"] or {}).get("signs") or {}).items())
    names = {r["key"]: r["name_sr"] for r in db.all("select key, name_sr from zodiac_signs")}
    groups = [signs[i:i + SIGNS_PER_CARD] for i in range(0, len(signs), SIGNS_PER_CARD)]
    total = 1 + len(groups)
    if total > IG_CAROUSEL_MAX:
        raise ValueError(f"horoskop bi imao {total} kartica, Instagram dozvoljava {IG_CAROUSEL_MAX}")
    headline = v["headline"].replace("[TEST] ", "")
    slides = [{"title": headline, "text": "", "signs": []}]
    cards = [("horoscope_ig", {"kicker": "HOROSKOP", "title": headline, "palette": "noir", "page": 1, "total": total}, None)]
    tpl = db.one("select * from design_templates where key = 'horoscope_ig'")
    for n, g in enumerate(groups):
        title = " · ".join(names.get(k, k) for k, _ in g)
        for limit in range(220, 60, -20):  # shorten each sign's text (at a word, with …) until the card shows all of it
            body = "\n\n".join(f"{names.get(k, k).upper()}: {_short(s.get('general', ''), limit)}" for k, s in g)
            report: dict = {}
            if tpl:
                renderer.render(tpl, {"kicker": "HOROSKOP", "title": title, "body": body, "palette": "noir"}, None, report)
            if not report.get("overflow"):
                break
        slides.append({"title": title, "text": body, "signs": [k for k, _ in g]})
        cards.append(("horoscope_ig", {"kicker": "HOROSKOP", "title": title, "body": body, "palette": "noir",
                                       "page": n + 2, "total": total}, None))
    return slides, cards


def _fit(tpl: dict | None, content: dict, field: str, text: str, photo: bytes | None = None) -> str:
    """Shorten one text field (at a word, with …) until the card shows all of it."""
    for limit in range(max(len(text), 60), 39, -20):
        t = _short(text, limit)
        report: dict = {}
        if tpl:
            renderer.render(tpl, {**content, field: t}, photo, report)
        if not report.get("overflow"):
            return t
    return _short(text, 40)


def horoscope_weekly_carousel(v: dict, article_id: str, palette: str) -> tuple[list[dict], list[tuple[str, dict, bytes | None]]]:
    """Owner 2026-12-14, weekly humorous horoscope: a meme cover (caption above the cover image), a meme card for each sign
    with its own image, then every sign in short (2 per card). Never more than Instagram's 10 cards."""
    ex = v["extra"] or {}
    names = {r["key"]: r["name_sr"] for r in db.all("select key, name_sr from zodiac_signs")}
    meme = db.one("select * from design_templates where key = 'horoscope_meme'")
    text_tpl = db.one("select * from design_templates where key = 'horoscope_ig'")
    headline = v["headline"].replace("[TEST] ", "")
    vis = ex.get("visuals") or []
    cover_cap = next((x.get("caption") for x in vis if x.get("slot") == "cover" and x.get("caption")), headline)
    own = social_photo(article_id)   # only Cliché's own photo, with its recorded origin (control of PR 41, 2b)
    cover_photo = own[0] if own else None
    slides: list[dict] = []
    cards: list[tuple[str, dict, bytes | None]] = []

    def meme_card(kicker: str, caption: str, photo: bytes | None, signs: list[str]) -> None:
        c = {"kicker": kicker, "palette": palette}
        cap = _fit(meme, c, "title", caption, photo)
        slides.append({"title": cap, "text": "", "signs": signs})
        cards.append(("horoscope_meme", {**c, "title": cap}, photo))

    meme_card("NEDELJNI HOROSKOP", cover_cap, cover_photo, [])
    for x in vis:
        if x.get("slot") != "sign" or len(cards) >= 1 + MAX_SIGN_VISUALS:
            continue
        try:
            photo = storage.read(f"assets/{article_id}/sign-{x['sign']}.png")
        except FileNotFoundError:
            continue   # its image was not made: the sign still appears on the cards below
        meme_card(names.get(x["sign"], x["sign"]).upper(), x.get("caption") or "", photo, [x["sign"]])
    signs = list((ex.get("signs") or {}).items())
    for g in [signs[i:i + SIGNS_PER_CARD] for i in range(0, len(signs), SIGNS_PER_CARD)]:
        title = " · ".join(names.get(k, k) for k, _ in g)
        for limit in range(220, 60, -20):
            body = "\n\n".join(f"{names.get(k, k).upper()}: {_short(s.get('general', ''), limit)}" for k, s in g)
            report: dict = {}
            if text_tpl:
                renderer.render(text_tpl, {"kicker": "HOROSKOP", "title": title, "body": body, "palette": palette}, None, report)
            if not report.get("overflow"):
                break
        slides.append({"title": title, "text": body, "signs": [k for k, _ in g]})
        cards.append(("horoscope_ig", {"kicker": "HOROSKOP", "title": title, "body": body, "palette": palette}, None))
    if len(cards) > IG_CAROUSEL_MAX:
        raise ValueError(f"horoskop bi imao {len(cards)} kartica, Instagram dozvoljava {IG_CAROUSEL_MAX}")
    for i, (_, c, _) in enumerate(cards):
        c.update({"page": i + 1, "total": len(cards)})
    return slides, cards


def _social_run(task: dict, art: dict, *, trigger: str, user_id: str | None, execution_id: str | None):
    """Teodora's texts for the networks. control of PR 41 (round 2), point 1: the same input to the same agent version
    reuses its earlier result (no new paid call); a changed text, headline, category or agent version makes a new one."""
    import hashlib
    ver = db.one("""select av.id, av.provider, av.model from agents ag join agent_versions av on av.id = ag.active_version_id
                    where ag.key = 'social_media'""") or {}
    # round 3: the provider actually used is part of the key, so a mock (test mode) result is never reused once the
    # agent runs live, and the other way round
    used, simulated = resolve_provider(ver.get("provider") or "mock")
    ikey = "social:" + hashlib.sha256(json.dumps({"t": task, "v": str(ver.get("id")), "p": used, "s": simulated,
                                                  "m": ver.get("model")}, sort_keys=True, default=str).encode()).hexdigest()
    return run_agent("social_media", task=task, trigger=trigger, user_id=user_id,
                     task_kind="social", knowledge_query="društvene mreže ton",
                     mock_context={"article": art, **({"osvezavanje": task["osvezavanje"]} if "osvezavanje" in task else {})},
                     workflow_execution_id=execution_id, idempotency_key=ikey)


def _social_look(a: dict, v: dict, category_name: str | None) -> dict:
    """What the posts of one article share: title, category, colours and its photos (services/social_photos)."""
    spec = a["design_spec"] or {}
    headline = v["headline"].replace("[TEST] ", "")
    aid = str(a["id"])
    return {"article_id": aid, "kind": a["kind"], "is_test": a["is_test"], "version": v, "headline": headline,
            "subtitle": v.get("subtitle") or "", "intro": v.get("intro") or "",
            "weekly": _weekly_horoscope(a, v), "palette": spec.get("palette"),
            "kicker": category_name.upper() if category_name else "CLICHÉ",
            "category": category_name or ("Horoskop" if a["kind"] == "horoscope" else "Cliché"),
            # owner 2026-12-25 (PR 48): the visuals carry the article's full headline, never a shortened title
            "title": headline,
            "carousel_slides": spec.get("carousel_slides") or [],
            "photos": social_photos.of_article(aid), "refresh_id": None,
            "product_text": a["kind"] == "article" and _is_product_text(v)}


def _social_alternative(look: dict, art: dict, *, trigger: str, user_id: str | None, execution_id: str | None) -> list[dict]:
    """Owner 2026-12-25: when none of the text's own photos may go on some network, Nina offers an allowed one instead of
    an empty card: up to two photos of the free libraries, looked at once (one small call). It is never presented as the
    product or place of the text, and it gives way as soon as the real photo's permission is recorded. Returns what is
    saved ([{path, credit, page_url, image_url, stock, alt}]); nothing is looked for in test mode or without a library."""
    # her standing rule: a text about real products never gets a free-library stand-in, on the networks either
    stocks = _stocks() if _research_enabled() and not look["product_text"] else []
    query = (look["version"].get("extra") or {}).get("stock_query") or f"{look['category']} {look['title']}"
    if not stocks:
        return []
    by_id: dict[str, dict] = {}
    for q in dict.fromkeys([query[:90], look["category"]]):
        for name, key in stocks:
            try:
                found = images.stock_search(name, q, key)
            except Exception:  # noqa: BLE001  a library that does not answer is simply not offered
                continue
            for c in found:
                if len(by_id) < 8 and c["image_url"] not in {x["image_url"] for x in by_id.values()}:
                    try:
                        c["preview"] = images.fetch_preview(c["preview_url"])
                    except Exception:  # noqa: BLE001
                        continue
                    c["id"] = f"m{len(by_id) + 1}"
                    by_id[c["id"]] = c
        if len(by_id) >= 4:
            break
    if not by_id:
        return []
    want = ("Fotografija atmosfere teme za objavu na društvenim mrežama, jer originali još nemaju dozvolu za mreže. Bez "
            "prepoznatljivog proizvoda, pakovanja, automobila, brenda ili konkretnog mesta iz teksta: ne sme da izgleda kao "
            "da prikazuje ono o čemu tekst piše. Glavni motiv u sredini, mirna površina za naslov (uspravan kadar).")
    slots = [{"slot": s, "source": "stock", "where": w, "want": want} for s, w in (("mreze-1", "glavna slika objave"), ("mreze-2", "druga slika karusela"))]
    problems: list[str] = []
    picks = _pick(slots, by_id, {s["slot"]: list(by_id) for s in slots}, art, trigger=trigger, user_id=user_id,
                  execution_id=execution_id, problems=problems)
    out = []
    for s in slots:
        c = by_id.get(picks.get(s["slot"], ""))
        if not c:
            continue
        try:
            data, _, _ = _materialize(c)
        except Exception:  # noqa: BLE001
            continue
        out.append({"path": _src_path(look["article_id"], data), "credit": c["publisher"], "page_url": c["page_url"], "image_url": c["image_url"],
                    "stock": c["stock"], "alt": c.get("alt") or ""})
    return out


def _teodora_simulated() -> bool:
    prov = db.val("""select av.provider from agents ag join agent_versions av on av.id = ag.active_version_id where ag.key = 'social_media'""")
    return resolve_provider(prov or "mock")[1]


def _networks_without_photo(look: dict) -> list[str]:
    return [p for p in social_photos.PLATFORMS if not social_photos.split(look["photos"], p)[0]]


def _social_package(look: dict, o: dict, run_id: str | None, url: str, alt: list[dict] | None = None, *, skip: set[str] | None = None,
                    keep: dict[str, dict] | None = None) -> tuple[list[str], list[str]]:
    """The posts and their visuals from Teodora's texts. No agent is called here, so the same texts can get new pictures
    for free (rebuild_social). skip: channels that keep their post; keep: captions she already edited, per channel."""
    article_id, title, kicker, category, v = look["article_id"], look["title"], look["kicker"], look["category"], look["version"]
    skip, keep = skip or set(), keep or {}
    created: list[str] = []
    notes: list[str] = []
    pal = look["palette"] or "ivory"
    stand_in = [{**x, "canva_ok": True, "permission": None} for x in social_photos.alternatives(alt)]
    photos: dict[str, list[dict]] = {}
    flags: dict[str, dict] = {}
    for p in social_photos.PLATFORMS:
        ok, blocked = social_photos.split(look["photos"], p)
        photos[p] = ok or stand_in
        if not ok:
            why = social_photos.missing_note(look["photos"], [p]) if blocked else "tekst nema nijednu sačuvanu fotografiju"
            flags[p] = ({"photo_note": f"Koristi se fotografija atmosfere iz besplatne biblioteke, jer originali još ne smeju na ovu mrežu: {why}."}
                        if stand_in else {"photo_missing": True, "photo_note": f"Objava je bez fotografije: {why}."})

    def post(channel: str, caption: str, hashtags: list, slides: list, renders: list[tuple[str, dict, dict | bytes | None]],
             assets=None) -> None:
        if channel in skip:
            return
        if look.get("product_text"):
            renders = [(tk, {**cc, "product_safe": True}, ph) for tk, cc, ph in renders]
        mine = keep.get(channel) or {}
        caption, hashtags = mine.get("caption", caption), mine.get("hashtags", hashtags)
        platform = social_photos.platform_of(channel)
        used = [x for _, _, x in renders if isinstance(x, dict)] + ([x for x in assets[0]] if assets else [])
        credits = list(dict.fromkeys(x["credit"] for x in used if x["kind"] in ("third", "unknown") and x["credit"]))
        if caption and (missing := [c for c in credits if c not in caption]):   # somebody else's photo is always signed
            caption = f"{caption}\n\nFoto: {', '.join(missing)}"
        sp = db.one("""insert into social_posts(article_id, channel, caption, hashtags, slides, link_url, run_id, is_test, refresh_id)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                    [article_id, channel, caption, hashtags, _j(slides), url, run_id, look["is_test"], look["refresh_id"]])
        created.append(str(sp["id"]))   # noted first: a failure below must not leave an unknown half-made post
        fl = flags.get(platform)
        if assets:
            ids = [str(x["id"]) for x in assets[1](str(sp["id"]), fl)]
        else:
            ids = []
            for tk, c, ph in renders:
                raw = ph["data"] if isinstance(ph, dict) else ph
                src = social_photos.source_of(ph) if isinstance(ph, dict) else None
                ids.append(str(_render_asset(article_id, tk, c, raw, c.get("title", ""), social_post_id=str(sp["id"]), run_id=run_id,
                                             photo_source=src, flags=fl,
                                             photo_path=ph["path"] if isinstance(ph, dict) else _src_path(article_id, raw))["id"]))
        db.exec("update social_posts set asset_ids = %s::uuid[], state = 'awaiting_approval' where id = %s", [ids, sp["id"]])

    feed, car, tt = o["instagram_feed"], o.get("instagram_carousel") or {}, o.get("tiktok") or {}
    # Horoscopes now use the same approved masters and stored article photos;
    # legacy horoscope renderers remain available for historical cards.
    def nth(platform: str, i: int) -> dict | None:
        return photos[platform][i] if i < len(photos[platform]) else None
    ig = photos["instagram"]
    # owner's rules 2026-12-14: every Instagram image has the Cliché logo at the top and the category at the bottom;
    # a Story also has the title, cliche.rs and "Link u bio" (the bio link is the Lnk.Bio page)
    if look["kind"] != "horoscope":
        post("instagram_feed", feed["caption"], feed.get("hashtags", []), [],
             [("ig_post", {"category": category, "title": title, "palette": pal}, nth("instagram", 0))])
    slides = car.get("slides") or look["carousel_slides"]
    # owner 2026-12-24: 3 cards — photo + title, burgundy card with text, a second photo with text
    try:   # PR 50: the middle card is an excerpt from the article itself, never social copy
        excerpt = _carousel_excerpt(v)
    except ValueError as e:
        excerpt = ""
        if len(ig) > 1 and "instagram_carousel" not in skip:
            notes.append(f"Karusel nije napravljen: {e}")
    if len(ig) > 1 and excerpt:
        last = slides[-1] if len(slides) > 2 else {}
        cc = {"category": category, "title": title, "body_title": title, "body": excerpt, "product_safe": bool(look.get("product_text")),
              "title2": (look["subtitle"] or title) if look["kind"] == "horoscope" else (last.get("title") or last.get("text") or look["subtitle"] or title)}
        cslides = [{"title": title, "text": ""}, {"title": "", "text": cc["body"]},
                   {"title": cc["title2"], "text": "Više na cliche.rs"}]
        post("instagram_carousel", car.get("caption", ""), car.get("hashtags", []), cslides, [],
             assets=(ig[:2], lambda sp_id, fl: _carousel_assets(article_id, cc, {"IMAGE": ig[0], "IMAGE2": ig[1]},
                                                                social_post_id=sp_id, run_id=run_id, flags=fl)))
    elif len(ig) < 2 and slides and "instagram_carousel" not in skip:
        notes.append("Karusel nije napravljen: za tri kartice trebaju dve fotografije koje smeju na Instagram.")
    # One Story visual, always carrying the final article headline and the actual category.
    frames = [{"title": title, "text": ""}]
    post("instagram_story", "", [], frames,
         [("ig_story", {"category": category, "title": title, "palette": pal}, nth("instagram", 0))])
    # Facebook uses the feed template (PR 48); without a photo it is the plain CLICHÉ card and asks for her confirmation
    post("facebook", o["facebook"]["text"], [], [], [("ig_post", {"category": category, "title": title, "palette": pal}, nth("facebook", 0))])
    # an older agent version without a TikTok part: the carousel slides (or story frames) become the TikTok slides
    tslides = (tt.get("slides") or car.get("slides") or frames)[:TIKTOK_SLIDES_MAX]
    if tslides:
        tslides = [{**tslides[0], "title": tslides[0].get("title") or title, "post_title": _short(tt.get("title") or title, 90)}] + tslides[1:]
        if photos["tiktok"]:
            try:
                renders = [("tiktok_cover", cc, ph) for cc, ph in _tiktok_card_plan(
                    photos["tiktok"][:4], {"category": category, "title": title, "palette": pal}, v)]
                if look["kind"] == "horoscope":
                    tslides = [{"title": title if cc.get("tt_role") == "cover" else
                                master_look.TIKTOK_CTA if cc.get("tt_role") == "cta" else "",
                                "text": cc.get("excerpt", "")} for _, cc, _ in renders]
            except ValueError as e:
                renders = []
                notes.append(f"TikTok: {e}")
        elif look["kind"] != "horoscope" and _teodora_simulated():   # test mode keeps its text cards for regular articles
            renders = [("tiktok_photo", {"kicker": kicker if i == 0 else "", "title": sl.get("title", ""), "body": sl.get("text", ""),
                                         "palette": pal}, None) for i, sl in enumerate(tslides)]
        else:
            renders = []
            notes.append("TikTok nema dozvoljenu fotografiju, pa objava nema slike i ne može da se odobri dok je ne dobije.")
        post("tiktok", tt.get("caption") or feed["caption"], tt.get("hashtags") or feed.get("hashtags", []), tslides, renders)
    blocked = social_photos.missing_note(look["photos"], list(social_photos.PLATFORMS))
    if blocked:
        notes.append(f"Fotografije koje još ne smeju na mreže: {blocked}. Kada potvrdiš dozvolu (kartica „Fotografije za mreže“), "
                     "besplatno napravi slike ponovo.")
        if flags:
            notes.append("Do tada je na nekim objavama fotografija atmosfere iz besplatne biblioteke." if stand_in else
                         "Do tada su neke objave bez fotografije i traže tvoju posebnu potvrdu.")
    return created, notes


def _reel_cover(look: dict, previous: dict, alt: list[dict] | None) -> dict:
    """Cover for a Reel / short video: logo at the top, the article title at the bottom (made by hand from it). It goes on
    Instagram and TikTok, so its photo must be allowed on both."""
    tiktok = {x["sha"] for x in social_photos.split(look["photos"], "tiktok")[0]}
    ok = [x for x in social_photos.split(look["photos"], "instagram")[0] if x["sha"] in tiktok]
    ok = ok or [{**x, "canva_ok": True} for x in social_photos.alternatives(alt)]
    manual = next((x for x in ok if x["sha"] == previous.get("photo_hash")), None)
    photo = manual or (ok[0] if ok else None)
    raw, canva_ok = (photo["data"], photo["canva_ok"]) if photo else (None, True)
    content = {"category": look["category"], "title": look["title"], "palette": look["palette"] or "ivory",
               "product_safe": bool(look.get("product_text"))}
    canva_ok = canva_ok and not content["product_safe"] and not manual
    ih = _input_hash("ig_reel_cover", content, [raw], not canva_ok)
    rights = {"rights": [photo["sha"]]} if photo and photo["permission"] else {}
    if previous.get("input_hash") == ih and previous.get("path") and storage.resolve(previous["path"]):
        return {**previous, **rights, "reused": True}   # unchanged: no new Canva call (control of PR 41, 5c)
    _, png, origin = _render_png("ig_reel_cover", content, raw, canva_ok=canva_ok)
    path, _h = storage.save(f"assets/{look['article_id'] or 'misc'}/reel-cover-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.png", png)
    return {"path": path, "origin": origin, "input_hash": ih, **({"photo_hash": manual["sha"]} if manual else {}), **rights}


def refresh_reel_cover(article_id: str, photo_hash: str, *, user_id: str) -> dict:
    """Replace just the downloadable Reel cover, locally; never call an agent or edit the article/other posts."""
    a = db.one("select * from articles where id = %s", [article_id])
    if not a or not a["current_version_id"]:
        raise LookupError("Tekst nije pronađen.")
    if a["state"] in ("publishing", "rejected"):
        raise PermissionError("Naslovna za Reel sada se ne može menjati.")
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    cat = db.val("select name_sr from categories where id = %s", [a["category_id"]]) if a["category_id"] else None
    look = _social_look(a, v, cat)
    ig, _ = social_photos.split(look["photos"], "instagram")
    tt, _ = social_photos.split(look["photos"], "tiktok")
    chosen = next((x for x in ig if x["sha"] == photo_hash and any(y["sha"] == photo_hash for y in tt)), None)
    if not chosen:
        raise ValueError("Izaberi fotografiju dozvoljenu i za Instagram i za TikTok.")
    if not renderer._logo_file():
        raise ValueError("Originalni Cliché logo nije dostupan.")
    claim = "refresh-reel-cover"
    if not _claim(article_id, claim):
        raise PermissionError("Naslovna za Reel se već pravi.")
    path = None
    try:
        content = {"category": look["category"], "title": look["title"], "palette": look["palette"] or "ivory",
                   "product_safe": look["product_text"]}
        _, png, origin = _render_png("ig_reel_cover", content, chosen["data"], canva_ok=False)
        path, _ = storage.save(f"assets/{article_id}/reel-cover-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.png", png)
        with db.tx() as c:
            now = c.execute("select state::text, current_version_id, meta from articles where id = %s for update", [article_id]).fetchone()
            if not now or now["state"] != a["state"] or now["current_version_id"] != a["current_version_id"]:
                raise PermissionError("Tekst se u međuvremenu promenio.")
            if photo_hash not in {x["sha"] for x in social_photos.of_article(article_id)}:
                raise PermissionError("Fotografija više nije dostupna.")
            for platform in ("instagram", "tiktok"):
                if chosen["permission"] and not ((grant := social_photos.permission(photo_hash, platform, conn=c)) and grant["edit_allowed"]):
                    raise PermissionError("Dozvola je u međuvremenu povučena.")
            prev = (now["meta"] or {}).get("reel_cover") or {}
            if prev != ((a["meta"] or {}).get("reel_cover") or {}):
                raise PermissionError("Naslovna je u međuvremenu promenjena.")
            cover_meta = {"path": path, "origin": origin, "input_hash": _input_hash("ig_reel_cover", content, [chosen["data"]], True),
                          "photo_hash": photo_hash, **({"rights": [photo_hash]} if chosen["permission"] else {})}
            c.execute("update articles set meta = coalesce(meta, '{}'::jsonb) || %s where id = %s", [_j({"reel_cover": cover_meta}), article_id])
            db.audit("user", str(user_id), "reel.cover_refreshed", "article", article_id, {"photo": photo_hash}, conn=c)
        return {"ok": True, "origin": origin}
    except Exception:
        if path and (f := storage.resolve(path)):
            f.unlink()
        raise
    finally:
        _release(article_id, claim)


def prepare_social(article_id: str, *, trigger: str = "workflow", user_id: str | None = None, execution_id: str | None = None) -> dict:
    a = db.one("select * from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    cat = db.one("select name_sr from categories where id = %s", [a["category_id"]]) if a["category_id"] else None
    art = {"headline": v["headline"], "subtitle": v["subtitle"], "intro": v["intro"], "social_angle": v["social_angle"],
           "category": cat["name_sr"] if cat else "", "kind": a["kind"], "url": f"https://cliche.rs/{v['slug']}/"}
    if hw := _weekly_horoscope(a, v):   # owner 2026-12-14: the weekly horoscope is humorous, and so are its posts
        art.update({"ton": "šaljiv i duhovit, sa ukusom (nedeljni horoskop)", "tema": (hw.get("theme") or {}).get("title", "")})
    task = {"article": art, "body_excerpt": v["body_md"][:2500]}
    if rev := revision.active(a):
        # a revision she asked for makes new posts even when the text is the same (without this the earlier answer of the
        # same input would only be repeated); her remark counts when it is about the posts
        task["revision"] = {"id": rev["id"], "owner_comment": rev["comment"] if rev["scope"] in ("social", "full") else "",
                            "previous_posts": db.all("""select distinct on (channel) channel::text channel, caption from social_posts
                                                        where article_id = %s and created_at < %s::timestamptz
                                                        order by channel, created_at desc""", [article_id, rev["requested_at"]])}
    res = _social_run(task, art, trigger=trigger, user_id=user_id, execution_id=execution_id)
    look = _social_look(a, v, cat["name_sr"] if cat else None)
    social_notes = []
    if a["kind"] == "article" and not ((a["meta"] or {}).get("social_photo") or {}).get("replaced") \
            and not social_photo(article_id) and storage.resolve(f"assets/{article_id}/photo.png"):
        # a photo without a recorded origin (made before 2026-12-24) may be someone else's: never reposted
        social_notes.append("Fotografija bez zabeleženog porekla nije korišćena na mrežama; postavi je kao svoju "
                            "(„Postavi svoju fotografiju“ → Moja) ako jeste.")
    saved = (a["meta"] or {}).get("social_alternative") or {}
    alt = saved.get("photos") if saved.get("headline") == v["headline"] else None   # looked for once per headline
    if alt is None and a["kind"] == "article" and _networks_without_photo(look):
        alt = _social_alternative(look, art, trigger=trigger, user_id=user_id, execution_id=execution_id)
    db.exec("update social_posts set state = 'rejected' where article_id = %s and state in ('draft','awaiting_approval')", [article_id])
    o = res.output
    created, notes = _social_package(look, o, res.run_id, art["url"], alt)
    reel = {"reel_concept": o.get("reel_concept", ""), "tiktok_video_concept": (o.get("tiktok") or {}).get("video_concept", "")}
    if alt:
        reel["social_alternative"] = {"headline": v["headline"], "photos": alt}
    if a["kind"] != "horoscope":
        try:
            reel["reel_cover"] = _reel_cover(look, (a["meta"] or {}).get("reel_cover") or {}, alt)
        except Exception as e:  # noqa: BLE001  the cover is extra material: it never stops the package
            reel["reel_cover_error"] = str(e)[:200]
    if social_notes + notes:
        reel["social_note"] = " ".join(social_notes + notes)
    db.exec("""update articles set state = 'awaiting_approval', meta = (meta - 'reel_cover' - 'reel_cover_error' - 'social_note') || %s
               where id = %s""", [_j(reel), article_id])
    revision.finish(article_id)
    notify_when_all_ready()
    return {"run_id": res.run_id, "social_posts": created}


# ======================================================================== 09 Growth
def _metrics(start, end) -> tuple[dict, bool]:
    rows = db.all("""select source, metric, dimension, dimension_value, sum(value) value, bool_or(is_simulated) simulated
                     from analytics_metrics where date between %s and %s group by 1,2,3,4 order by 1,2""", [start, end])
    simulated = any(r["simulated"] for r in rows if r["source"] != "internal")
    return ({f"{r['source']}.{r['metric']}" + (f"[{r['dimension_value']}]" if r["dimension"] != "total" else ""):
             (float(r["value"]) if r["value"] is not None else None) for r in rows}, simulated)


def _production(start, end) -> dict:
    """What the newsroom produced in the period (from the Studio's own records, never simulated)."""
    one = lambda q: db.val(q, [start, end]) or 0
    return {
        "topics_found": one("select count(*) from topics where created_at::date between %s and %s"),
        "articles_written": one("select count(*) from articles where created_at::date between %s and %s"),
        "qc_reviews": one("select count(*) from quality_reviews where created_at::date between %s and %s"),
        "visuals": one("select count(*) from visual_assets where created_at::date between %s and %s"),
        "social_drafts": one("select count(*) from social_posts where created_at::date between %s and %s"),
        "approved": one("select count(*) from approvals where created_at::date between %s and %s and decision = 'approved'"),
        "rejected": one("select count(*) from approvals where created_at::date between %s and %s and decision = 'rejected'"),
        "revisions_requested": one("select count(*) from approvals where created_at::date between %s and %s and decision = 'revision_requested'"),
        "awaiting_approval_now": db.val("select count(*) from articles where state = 'awaiting_approval'") or 0,
        "by_category": db.all("""select c.name_sr category, count(*) n from articles a join categories c on c.id = a.category_id
                                 where a.created_at::date between %s and %s group by 1 order by 2 desc""", [start, end]),
    }


def growth_report(kind: str = "daily", *, trigger: str = "workflow", user_id: str | None = None, is_test: bool = False,
                  execution_id: str | None = None, end: date | None = None) -> dict:
    end = end or today_local() - timedelta(days=1)
    days = 1 if kind == "daily" else 7 if kind == "weekly" else 30
    start = end - timedelta(days=days - 1)
    metrics, simulated = _metrics(start, end)
    previous, _ = _metrics(start - timedelta(days=days), start - timedelta(days=1))
    production = _production(start, end)
    content = db.all("""select a.title, c.name_sr category, p.channel::text, p.mode, p.published_at from publications p
                        join articles a on a.id::text = p.content_key left join categories c on c.id = a.category_id
                        where p.published_at::date between %s and %s""", [start, end])
    costs = db.all("""select agent_key, sum(cost_eur) eur from cost_events where created_at::date between %s and %s and not is_test
                      group by agent_key""", [start, end])
    task = {"kind": kind, "period": f"{start} – {end}", "metrics": metrics, "previous_period_metrics": previous,
            "production": production, "published": content, "costs": costs, "data_is_simulated": simulated}
    res = run_agent("growth_analytics", task=task, trigger=trigger, user_id=user_id, is_test=is_test, task_kind="report",
                    mock_context={"metrics": metrics, "previous": previous, "production": production, "published": content,
                                  "costs": costs, "period": task["period"], "simulated": simulated},
                    workflow_execution_id=execution_id)
    if is_test:
        return {"run_id": res.run_id, "preview": res.output}
    o = res.output
    r = db.one("""insert into reports(kind, period_start, period_end, summary, highlights, recommendations, run_id, is_test)
                  values (%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
               [kind, start, end, o["summary"], _j(o.get("highlights", [])), _j(o.get("recommendations", [])), res.run_id, simulated or res.simulated])
    return {"run_id": res.run_id, "report_id": str(r["id"])}


# ======================================================================== 01 evening review
def daily_review(*, trigger: str = "workflow", user_id: str | None = None, execution_id: str | None = None) -> dict:
    """Evening check by the Editor-in-Chief: production status today (deterministic summary + notification)."""
    d = today_local()
    st = db.all("""select t.status, count(*) n from tasks t join editorial_plans p on p.id = t.plan_id
                   where p.plan_date = %s group by t.status""", [d])
    waiting = db.val("select count(*) from articles where state = 'awaiting_approval'")
    stuck = db.all("""select title, state::text from articles where state in ('failed','needs_human_decision')
                      or (state in ('writing','qc_review') and updated_at < now() - interval '3 hours')""")
    summary = {"tasks": {r["status"]: r["n"] for r in st}, "awaiting_approval": waiting, "stuck": stuck}
    notify.send("Večernji pregled redakcije",
                f"Zadaci: {summary['tasks']}. Čeka odobrenje: {waiting}. Zastoji: {len(stuck)}.", "info", "/")
    db.audit("agent", "editor_in_chief", "daily_review", None, None, summary)
    return summary
