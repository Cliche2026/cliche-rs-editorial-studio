"""Editorial content: overview, topics, plans, calendar, articles, approvals, social posts, publishing jobs, visuals."""
import json
from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import db
from ..adapters import notify
from ..agents import handlers as h
from ..security import media_url, require
from ..services import budget, images, master_look, photo_checks, photo_review, photo_test, products, publishing, renderer, social_photos, social_refresh, storage
from ..services import brand_media
from ..services import revision as revision_service

router = APIRouter(prefix="/api", tags=["content"])


def _comparison_hosts() -> set[str]:
    from ..services import shops   # owner 2026-12-25: a price-comparison site is never a product link
    return shops.comparison_hosts()


def _assets(rows: list[dict]) -> list[dict]:
    return [{**r, "url": media_url(r["storage_path"]) if r.get("storage_path") else None} for r in rows]


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except publishing.NotFound as e:
        raise HTTPException(404, str(e))
    except publishing.ApprovalError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        msg = str(e).split("\n")[0]
        if "P0001" in repr(getattr(e, "sqlstate", "")) or type(e).__name__ == "RaiseException":
            raise HTTPException(409, msg)
        raise


# ------------------------------------------------------------------ overview
LABEL_SQL = """coalesce(tp.headline, r.input#>>'{task,article,headline}', r.input#>>'{task,label}',
                         r.input#>>'{task,topic,headline}', '')"""


@router.get("/activity")
def activity(user: dict = Depends(require("read"))):
    """Who is working on what right now, what is queued, and what just finished (for the live views)."""
    running = db.all(f"""select r.id, a.key agent_key, a.number, a.name_sr agent, {LABEL_SQL} about, r.started_at,
                               extract(epoch from now() - r.started_at)::int seconds, r.is_test
                          from agent_runs r join agents a on a.id = r.agent_id
                          left join tasks t on t.id = r.task_id left join topics tp on tp.id = t.topic_id
                         where r.status = 'running' and r.started_at > now() - interval '30 minutes'
                         order by r.started_at""")
    queue = db.all("""select t.id, t.kind, t.status, t.agent_key, ag.name_sr agent, t.due_at, t.last_error, t.attempts,
                             coalesce(tp.headline, case when t.kind like 'horoscope%%' then 'Horoskop ' || coalesce(t.brief->>'date', '') end, t.kind) headline,
                             c.name_sr category
                        from tasks t left join topics tp on tp.id = t.topic_id left join categories c on c.id = t.category_id
                        left join agents ag on ag.key = t.agent_key
                       where t.status in ('pending', 'in_progress', 'failed') and t.created_at > now() - interval '3 days'
                       order by case t.status when 'in_progress' then 0 when 'failed' then 1 else 2 end, t.priority, t.due_at""")
    # Inline photo requests are durable article revisions, not writer tasks.
    queue.extend(db.all("""select a.id, 'inline' kind,
                                  case when a.meta->'revision' ? 'design_started_at' then 'in_progress' else 'pending' end status,
                                  'designer' agent_key,
                                  ag.name_sr agent, a.updated_at due_at, a.meta->'revision'->>'waiting' last_error,
                                  0 attempts, a.title headline, c.name_sr category
                             from articles a left join categories c on c.id = a.category_id
                             left join agents ag on ag.key = 'designer'
                            where a.kind = 'article' and a.meta->'revision'->>'status' = 'running'
                              and a.state in ('visuals', 'social_prep') and a.meta->'revision'->>'scope' in ('inline', 'photos')
                            order by a.updated_at"""))
    recent = db.all(f"""select r.id, a.number, a.name_sr agent, {LABEL_SQL} about, r.status::text status, r.finished_at,
                              r.duration_ms, r.actual_cost_eur, left(r.error, 300) error, r.is_test
                         from agent_runs r join agents a on a.id = r.agent_id
                         left join tasks t on t.id = r.task_id left join topics tp on tp.id = t.topic_id
                        where r.status in ('succeeded', 'failed') and r.trigger not in ('test', 'compare')
                        order by r.finished_at desc nulls last limit 15""")
    return {"running": running, "queue": queue, "recent": recent}


@router.get("/overview")
def overview(user: dict = Depends(require("read"))):
    today = h.today_local()
    plan = db.one("select * from editorial_plans where period = 'day' and plan_date = %s order by created_at desc limit 1", [today])
    tasks = db.all("""select t.id, t.kind, t.status, t.last_error, t.priority, t.due_at, t.agent_key, tp.headline, c.name_sr category, t.article_id,
                             a.state::text article_state
                        from tasks t left join topics tp on tp.id = t.topic_id left join categories c on c.id = t.category_id
                        left join articles a on a.id = t.article_id
                       where (t.plan_id = %s) or (t.kind like 'horoscope%%' and t.created_at > now() - interval '2 days')
                       order by t.priority, t.due_at""", [plan["id"] if plan else None])
    topics = db.all("""select t.id, t.headline, c.name_sr category, t.relevance_score, t.trend_score, t.duplicate_score, t.is_test, t.created_at
                         from topics t left join categories c on c.id = t.category_id
                        where t.status = 'nominated' order by t.created_at desc, t.relevance_score desc nulls last limit 8""")
    waiting = db.all("""select a.id, a.title, a.kind, a.state::text, c.name_sr category, a.updated_at, a.is_test,
                               (select storage_path from visual_assets v where v.article_id = a.id and v.is_primary and v.active
                                  order by created_at desc limit 1) image
                          from articles a left join categories c on c.id = a.category_id
                         where a.state in ('awaiting_approval', 'needs_human_decision') order by a.updated_at desc limit 12""")
    for w in waiting:
        w["image_url"] = media_url(w["image"]) if w["image"] else None
    scheduled = db.all("""select j.id, j.channel::text, j.mode, j.scheduled_for, j.state::text, coalesce(a.title, s.caption) title
                            from publication_jobs j left join articles a on a.id = j.article_id and j.content_type = 'article'
                            left join social_posts s on s.id = j.social_post_id
                           where j.state in ('pending', 'unknown', 'claimed', 'submitted') order by j.scheduled_for limit 15""")
    social = db.all("""select s.id, s.channel::text, s.caption, s.state::text, s.asset_ids, coalesce(a.title, r.title) title
                         from social_posts s left join articles a on a.id = s.article_id left join social_refreshes r on r.id = s.refresh_id
                        where s.state = 'awaiting_approval' order by s.created_at desc limit 8""")
    for s in social:
        p = db.one("select storage_path from visual_assets where id = %s", [s["asset_ids"][0]]) if s["asset_ids"] else None
        s["image_url"] = media_url(p["storage_path"]) if p else None
    visuals = _assets(db.all("""select v.id, v.storage_path, v.format, v.origin, a.title from visual_assets v
                                 left join articles a on a.id = v.article_id where v.active and v.social_post_id is null
                                 order by v.created_at desc limit 6"""))
    analytics = db.all("""select source, metric, sum(value) value, bool_or(is_simulated) simulated from analytics_metrics
                          where date > current_date - 8 and dimension = 'total' and metric in ('sessions','pageviews','clicks','ig_reach','fb_reach')
                          group by source, metric""")
    agents = db.all("select key, number, name_sr, name_en, status::text from agents order by number")
    counts = db.one("""select (select count(*) from articles where state = 'awaiting_approval') awaiting,
                              (select count(*) from social_posts where state = 'awaiting_approval') social_awaiting,
                              (select count(*) from publication_jobs where state = 'pending') scheduled,
                              (select count(*) from publications where published_at > now() - interval '7 days') published_7d,
                              (select count(*) from articles where state in ('revision', 'needs_human_decision')) revisions,
                              (select count(*) from publication_jobs where state = 'unknown') unknown_jobs""")
    report = db.one("select * from reports order by created_at desc limit 1")
    modes = {r["key"]: r["mode"] for r in db.all("select key, mode::text from integrations")}
    return {"date": today.isoformat(), "plan": plan, "tasks": tasks, "topics": topics, "waiting": waiting, "scheduled": scheduled,
            "social": social, "visuals": visuals, "analytics": analytics, "agents": agents, "counts": counts,
            "budget": budget.status(), "report": report, "modes": modes,
            "publishing_paused": db.setting("publishing_paused", False)}


# ------------------------------------------------------------------ topics & plans
@router.get("/topics")
def topics(status: str | None = None, days: int = 7, user: dict = Depends(require("read"))):
    return db.all("""select t.*, c.name_sr category, p.name_sr category_parent, s.name_sr section from topics t
                     left join categories c on c.id = t.category_id left join categories p on p.id = c.parent_id
                     left join categories s on s.id = t.section_id
                     where (%s::text is null or t.status = %s) and t.created_at > now() - make_interval(days => %s)
                     order by t.created_at desc, t.relevance_score desc nulls last limit 300""", [status, status, days])


class TopicDecision(BaseModel):
    status: str
    note: str = ""
    priority: int = 2


@router.post("/tasks/{task_id}/retry")
def retry_task(task_id: str, user: dict = Depends(require("agents_run"))):
    """A failed task goes back to the queue; the next production run (button or n8n) picks it up."""
    n = db.exec("update tasks set status = 'pending', attempts = 0 where id = %s and status = 'failed'", [task_id])
    if not n:
        raise HTTPException(409, "task is not failed")
    db.audit("user", str(user["id"]), "task.retry", "task", task_id)
    return {"ok": True}


@router.post("/topics/{tid}/decision")
def topic_decision(tid: str, body: TopicDecision, user: dict = Depends(require("pick_topics"))):
    if body.status not in ("selected", "rejected", "deferred", "nominated"):
        raise HTTPException(400)
    t = db.one("update topics set status = %s, decided_by_kind = 'user', decided_by = %s, decision_note = %s where id = %s returning *",
               [body.status, user["id"], body.note, tid])
    if not t:
        raise HTTPException(404, "topic_not_found")
    task = None
    if body.status == "selected":
        category_id = h.topic_category_id(t)
        if category_id != t["category_id"]:
            db.exec("update topics set category_id = %s where id = %s", [category_id, tid])
            t["category_id"] = category_id
        task = db.one(
            """insert into tasks(topic_id, agent_key, kind, category_id, brief, priority, assigned_by, due_at)
               values (%s, 'content_writer', 'article', %s, %s, %s, 'owner', now()) returning id""",
            [tid, t["category_id"], Jsonb({"brief": f"Tema koju je izabrao vlasnik: {t['headline']}. Ugao: {t['angle']}. {body.note}",
                                           "target_words": 475, "section_id": str(t["section_id"]) if t["section_id"] else None}),
             body.priority])
    db.audit("user", str(user["id"]), "topic.decision", "topic", tid, {"status": body.status})
    return {"ok": True, "task_id": str(task["id"]) if task else None}


@router.get("/plans")
def plans(days: int = 14, user: dict = Depends(require("read"))):
    ps = db.all("select * from editorial_plans where plan_date > current_date - %s order by plan_date desc, created_at desc", [days])
    for p in ps:
        p["tasks"] = db.all("""select t.id, t.kind, t.status, t.priority, t.due_at, tp.headline, c.name_sr category, t.article_id
                               from tasks t left join topics tp on tp.id = t.topic_id left join categories c on c.id = t.category_id
                               where t.plan_id = %s order by t.priority""", [p["id"]])
    return ps


@router.get("/calendar")
def calendar(start: date, end: date, user: dict = Depends(require("read"))):
    """Owner 2026-12-12: the calendar shows only what he approved (scheduled, being published, published),
    at its publishing time. Topics, work in progress and packages awaiting a decision stay out (Teme, Odobravanje)."""
    items = db.all("""
      select 'article' type, a.id, a.title, a.kind, a.state::text status, coalesce(p.published_at, a.scheduled_for) at,
             c.name_sr category, 'website' channel
        from articles a left join categories c on c.id = a.category_id
        left join lateral (select max(published_at) published_at from publications
                            where content_key = a.id::text and channel = 'website') p on true
       where a.state in ('approved', 'scheduled', 'publishing', 'published')
         and coalesce(p.published_at, a.scheduled_for)::date between %(s)s and %(e)s
      union all
      select 'social', s.id, coalesce(nullif(left(s.caption, 80), ''), a.title), a.kind, s.state::text,
             coalesce(pp.published_at, s.scheduled_for), c.name_sr, s.channel::text
        from social_posts s left join articles a on a.id = s.article_id left join categories c on c.id = a.category_id
        left join lateral (select max(published_at) published_at from publications
                            where content_key = s.id::text and content_type = 'social_post') pp on true
       where s.state in ('approved', 'scheduled', 'publishing', 'published')
         and coalesce(pp.published_at, s.scheduled_for)::date between %(s)s and %(e)s
      order by at""", {"s": start, "e": end})
    return items


# ------------------------------------------------------------------ articles
@router.get("/articles")
def list_articles(state: str | None = None, kind: str | None = None, q: str | None = None, limit: int = 200,
                  user: dict = Depends(require("read"))):
    return db.all("""select a.id, a.title, a.kind, a.state::text, a.revision_count, a.scheduled_for, a.created_at, a.updated_at, a.is_test,
                            c.name_sr category, p.name_sr category_parent, s.name_sr section, v.version_no,
                            (select recommendation from quality_reviews q where q.article_version_id = a.current_version_id order by created_at desc limit 1) qc
                       from articles a left join categories c on c.id = a.category_id left join categories p on p.id = c.parent_id
                       left join categories s on s.id = a.section_id left join article_versions v on v.id = a.current_version_id
                      where (%(st)s::text is null or a.state::text = any(string_to_array(%(st)s, ',')))
                        and (%(k)s::text is null or a.kind = %(k)s) and (%(q)s::text is null or a.title ilike '%%' || %(q)s || '%%')
                      order by a.updated_at desc limit %(l)s""", {"st": state, "k": kind, "q": q, "l": min(limit, 500)})


@router.get("/articles/{aid}")
def get_article(aid: str, user: dict = Depends(require("read"))):
    a = db.one("""select a.*, a.state::text state, c.name_sr category, p.name_sr category_parent, s.name_sr section from articles a
                  left join categories c on c.id = a.category_id left join categories p on p.id = c.parent_id
                  left join categories s on s.id = a.section_id where a.id = %s""", [aid])
    if not a:
        raise HTTPException(404)
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    versions = db.all("""select v.id, v.version_no, v.author_kind, v.author_agent_key, u.name author_name, v.change_note, v.created_at, v.content_hash
                         from article_versions v left join app_users u on u.id = v.author_user_id where article_id = %s order by version_no desc""", [aid])
    reviews = db.all("""select q.*, v.version_no from quality_reviews q join article_versions v on v.id = q.article_version_id
                        where v.article_id = %s order by q.created_at desc""", [aid])
    assets = _assets(db.all("select * from visual_assets where article_id = %s and social_post_id is null order by active desc, created_at desc", [aid]))
    social = db.all(f"""select s.*, s.channel::text as channel_t, s.state::text as state_t, {STORY_LINK} published_link
                        from social_posts s where s.article_id = %s and s.state <> 'rejected' order by s.created_at""", [aid])
    for s in social:
        s["assets"] = _assets(db.all("""select a.* from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id
                                        order by u.ord""", [s["asset_ids"]]))
    approvals = db.all("""select ap.*, u.name approver from approvals ap join app_users u on u.id = ap.approver_id
                          where ap.article_id = %s order by ap.created_at desc""", [aid])
    jobs = db.all("select * from publication_jobs where article_id = %s order by created_at desc", [aid])
    pubs = db.all("select * from publications where content_key = %s or content_key in (select id::text from social_posts where article_id = %s)", [aid, aid])
    runs = db.all("""select r.id, ag.key, ag.name_sr, r.status, r.provider, r.model, r.actual_cost_eur, r.created_at
                     from agent_runs r join agents ag on ag.id = r.agent_id
                     where r.id in (select run_id from article_versions where article_id = %(a)s union select q.run_id from quality_reviews q
                                    join article_versions v on v.id = q.article_version_id where v.article_id = %(a)s
                                    union select run_id from visual_assets where article_id = %(a)s union select run_id from social_posts where article_id = %(a)s)
                     order by r.created_at""", {"a": aid})
    cost = sum(float(r["actual_cost_eur"] or 0) for r in runs)
    current_hash = db.val("select article_publish_hash(%s)", [a["current_version_id"]]) if a["current_version_id"] else None
    topic = db.one("select * from topics where id = %s", [a["topic_id"]]) if a["topic_id"] else None
    return {"article": a, "version": v, "versions": versions, "reviews": reviews, "assets": assets, "social": social,
            "body_parts": body_parts(v["body_md"] if v else "", assets),
            "approvals": approvals, "jobs": jobs, "publications": pubs, "runs": runs, "cost_eur": cost,
            "current_hash": current_hash, "topic": topic, "origin": article_origin(a),
            "unsafe_links": publishing.unsafe_links_of(v) if a["kind"] == "article" else [],
            "photo_candidates": [{**x, "preview_url": media_url(x["preview_path"]) if x["preview_path"] else None, "preview_path": None, "full_path": None}
                                 for x in photo_review.listed(aid)],
            "photo_rights": publishing.photos_needing_rights(aid),
            "instagram_media": [_media_row(x) for x in brand_media.listed(article_id=aid)] if a["kind"] == "article" else [],
            "video_review": publishing.videos_needing_review(aid),
            "reel_cover_url": media_url(rc["path"]) if (rc := (a.get("meta") or {}).get("reel_cover")) else None,
            "videos": {k: media_url(x["path"]) for k in ("reels_video", "tiktok_video")
                       if isinstance(x := (a.get("meta") or {}).get(k), dict) and x.get("path")}}


ASSIGNERS = {"owner": "vlasnik", "agent": "agent (Vesna, automatski izbor)", "quality_control": "kontrola kvaliteta (revizija)"}


def _when(x) -> str:
    return x.astimezone(h.TZ).strftime("%d.%m. u %H:%M") if x else "?"


def article_origin(a: dict) -> dict:
    """Who started this package: shown next to the approval buttons, so nothing reaches review without a visible reason."""
    if a["kind"] == "horoscope":
        return {"by": "schedule", "label": "Horoskop po rasporedu (dnevni, nedeljni, mesečni), bez izbora teme"}
    k = db.one("select assigned_by, created_at, plan_id from tasks where id = %s", [a["task_id"]]) if a["task_id"] else None
    t = db.one("""select t.decided_by_kind, t.created_at, t.decision_note, u.name, u.role::text role from topics t
                  left join app_users u on u.id = t.decided_by where t.id = %s""", [a["topic_id"]]) if a["topic_id"] else None
    if t and t["decided_by_kind"] == "user":
        who = t["name"] or "korisnik"
        role = {"owner": "vlasnik", "editor": "urednik", "admin": "administrator"}.get(t["role"], t["role"])
        return {"by": "user" if t["role"] == "owner" else "other", "label": f"Temu izabrao: {who} ({role}), {_when(k['created_at'] if k else None)}",
                "note": t["decision_note"]}
    if k and k["assigned_by"] == "owner":
        return {"by": "user", "label": f"Zadatak dao vlasnik, {_when(k['created_at'])}"}
    if (t and t["decided_by_kind"] == "agent") or (k and k["assigned_by"] == "agent"):
        at = k["created_at"] if k else None
        return {"by": "agent", "label": f"Temu izabrao agent, ne vlasnik ({_when(at)})"}
    return {"by": "unknown", "label": "Poreklo nepoznato: " + ASSIGNERS.get((k or {}).get("assigned_by"), "nema zadatka")}


@router.get("/articles/{aid}/versions/{vid}")
def get_version(aid: str, vid: str, user: dict = Depends(require("read"))):
    # round 4: the original stays in the immutable history; no answer shows a dangerous address in full, to any role
    # (main.redact_secrets masks every content answer)
    return db.one("select * from article_versions where id = %s and article_id = %s", [vid, aid])


class ArticleEdit(BaseModel):
    headline: str | None = None
    subtitle: str | None = None
    intro: str | None = None
    body_md: str | None = None
    tags: list[str] | None = None
    seo_title: str | None = None
    meta_description: str | None = None
    slug: str | None = None
    category_id: str | None = None
    note: str = ""


@router.patch("/articles/{aid}")
def edit_article(aid: str, body: ArticleEdit, user: dict = Depends(require("edit_content"))):
    changes = body.model_dump(exclude_none=True, exclude={"note"})
    return _guard(publishing.edit_article, aid, user, changes, body.note)


class ApproveBody(BaseModel):
    comment: str = ""
    scheduled_for: datetime | None = None
    publish_now: bool = False
    confirm_link_review: bool = False    # owner 2026-12-19: her look at links that MAY hold a secret (dangerous ones: never)
    confirm_photo_ids: list[str] = []    # owner 2026-12-21: the others' photos whose real permission she checked (by id)
    confirm_video_ids: list[str] = []    # owner 2026-12-25: videos marked for manual review that she watched (by id)


@router.post("/articles/{aid}/approve")
def approve(aid: str, body: ApproveBody, user: dict = Depends(require("approve"))):
    when = datetime.now(timezone.utc) if body.publish_now else body.scheduled_for
    return _guard(publishing.approve_article, aid, user, body.comment, when, body.confirm_link_review,
                  body.confirm_photo_ids, body.confirm_video_ids)


class ScheduleBody(BaseModel):
    when: datetime


@router.post("/articles/{aid}/schedule")
def schedule(aid: str, body: ScheduleBody, user: dict = Depends(require("schedule"))):
    return _guard(publishing.schedule_article, aid, user, body.when)


@router.post("/articles/{aid}/unschedule")
def unschedule(aid: str, user: dict = Depends(require("schedule"))):
    _guard(publishing.unschedule_article, aid, user)
    return {"ok": True}


class CommentBody(BaseModel):
    comment: str = ""


@router.post("/articles/{aid}/reject")
def reject(aid: str, body: CommentBody, user: dict = Depends(require("approve"))):
    _guard(publishing.reject_article, aid, user, body.comment)
    return {"ok": True}


class RevisionBody(BaseModel):
    comment: str = ""      # optional (owner 2026-12-25): without it the agents' permanent rules apply in full
    scope: str = "full"    # full | text | photos | social


@router.post("/articles/{aid}/revision")
def revision(aid: str, body: RevisionBody, user: dict = Depends(require("approve"))):
    return {"ok": True, **_guard(publishing.request_revision, aid, user, body.comment, body.scope)}


@router.get("/articles/{aid}/revision-estimate")
def revision_estimate(aid: str, user: dict = Depends(require("approve"))):
    """What each kind of revision usually costs and the upper figure. Free: nothing is started."""
    return _guard(revision_service.estimate, aid)


@router.post("/articles/{aid}/revision/cancel")
def cancel_revision(aid: str, user: dict = Depends(require("approve"))):
    return {"ok": True, **_guard(revision_service.cancel, aid, user)}


@router.post("/articles/{aid}/versions/{vid}/restore")
def restore_version(aid: str, vid: str, user: dict = Depends(require("edit_content"))):
    """„Vrati ovu verziju“: a new version copied from an earlier one. Free, no agent; the history keeps everything."""
    return {"ok": True, **_guard(publishing.restore_version, aid, user, vid)}


@router.post("/articles/{aid}/regenerate-visuals")
def regenerate_visuals(aid: str, user: dict = Depends(require("edit_content"))):
    a = db.one("select state::text from articles where id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["state"] not in ("awaiting_approval", "needs_human_decision", "qc_review", "revision", "social_prep"):
        raise HTTPException(409, "article_not_in_review")
    if a["state"] in ("qc_review", "revision"):  # text still being checked: new visual only, the text keeps its place
        try:
            h.design(aid, trigger="manual", user_id=user["id"], move_state=False)
        except Exception as e:
            raise HTTPException(500, str(e)[:300])
        return {"ok": True}
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    try:
        h.design(aid, trigger="manual", user_id=user["id"])
        h.prepare_social(aid, trigger="manual", user_id=user["id"])
    except Exception as e:
        raise HTTPException(500, str(e)[:300])
    return {"ok": True}


class RegenerateBody(BaseModel):
    title: str | None = None


@router.post("/visual-assets/{asset_id}/regenerate")
def regenerate_visual(asset_id: str, body: RegenerateBody | None = None, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-24: one social visual made again (optionally with a new title), without the whole package: no agent,
    no AI text. The post then needs approval again."""
    try:
        return {"ok": True, **h.regenerate_asset(asset_id, title=(body.title if body else None), user_id=user["id"])}
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


class RefreshVisualsBody(BaseModel):
    tiktok_mode: str = "carousel"
    replace_photos: bool = False
    previous: bool = False
    photo_hash: str | None = None
    local_only: bool = False


@router.post("/social/{post_id}/refresh-visuals")
def refresh_social_visuals(post_id: str, body: RefreshVisualsBody | None = None, user: dict = Depends(require("edit_content"))):
    """Replace only pending social visuals; do not edit captions or publish."""
    try:
        return {"ok": True, **h.refresh_social_visuals(post_id, user_id=user["id"], tiktok_mode=body.tiktok_mode if body else "carousel",
                                                      replace_photos=body.replace_photos if body else False,
                                                      previous=body.previous if body else False,
                                                      photo_hash=body.photo_hash if body else None,
                                                       local_only=body.local_only if body else False)}
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


class ReelCoverBody(BaseModel):
    photo_hash: str


@router.post("/articles/{aid}/reel-cover")
def refresh_reel_cover(aid: str, body: ReelCoverBody, user: dict = Depends(require("edit_content"))):
    try:
        return h.refresh_reel_cover(aid, body.photo_hash, user_id=str(user["id"]))
    except LookupError as e:
        raise HTTPException(404, str(e)) from e
    except PermissionError as e:
        raise HTTPException(409, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


MAX_VIDEO_BYTES = 200 * 1024 * 1024


@router.post("/articles/{aid}/clean-video")
def clean_video(aid: str, target: str = Form("reels_video"), rights_confirmed: bool = Form(False),
                file: UploadFile = File(...), user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-24: Reels/TikTok video from the CLICHÉ master. She uploads a CLEAN clip (no text in the picture);
    Canva puts it into a new copy of the master with the article's title, category and logo, and exports MP4 for review.
    Only with Canva live: the Studio makes no video itself, so nothing is simulated. A plain (not async) route: FastAPI
    runs it in a worker thread, so the Studio keeps answering while Canva works (control of PR 41, point 4).
    Round 2: she confirms her right to use the clip; the claim holds until the record is written; the article's
    state and version are checked again just before writing; the text's readability is checked on frames."""
    from ..adapters.base import is_live
    from ..services import canva_masters
    if target not in ("reels_video", "tiktok_video"):
        raise HTTPException(400, "target: reels_video ili tiktok_video")
    if not rights_confirmed:
        raise HTTPException(400, "Potvrdi da Cliché ima pravo da koristi ovaj snimak (sopstveni ili licenciran).")
    a = db.one("select a.*, c.name_sr category from articles a left join categories c on c.id = a.category_id where a.id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["state"] in ("publishing", "published"):
        raise HTTPException(409, "Objavljen tekst se ne menja.")
    if not is_live("canva"):
        raise HTTPException(409, "Video pravi Canva, a Canva nije uključena (Integracije → Canva → Uživo).")
    data = file.file.read(MAX_VIDEO_BYTES + 1)
    if len(data) > MAX_VIDEO_BYTES:
        raise HTTPException(400, "Video je veći od 200 MB.")
    if data[4:8] != b"ftyp":
        raise HTTPException(400, "Pošalji MP4 ili MOV snimak (bez teksta u slici).")
    m = canva_masters.master_for(target)
    if not canva_masters.text_in_safe_zone(m):
        raise HTTPException(409, "Tekst u masteru je u zoni koju pokrivaju kontrole aplikacije; popravi master.")
    from ..services import video_check
    clip_check = video_check.check_clip(data, m)   # bounded in time; no AI, no credits
    version = a["current_version_id"]
    v = db.one("select headline from article_versions where id = %s", [version])
    spec = a["design_spec"] or {}
    content = {"title": spec.get("overlay_title") or v["headline"].replace("[TEST] ", ""), "category": a["category"] or ""}
    texts = canva_masters.fields(target, content)
    if not h._claim(aid, "video"):
        raise HTTPException(409, "Video za ovaj tekst se već pravi; sačekaj da se završi.")
    path = None
    try:
        if not canva_masters.reserve(target, m["design_id"]):   # atomic: the attempt counts, even if Canva fails
            raise HTTPException(429, "Dnevni limit za Canvu je dostignut (Podešavanja → canva_limits).")
        try:
            files, new_id = h.canva_ad.fill_master(m["design_id"], texts, {"IMAGE": (data, "video", f"{target}.mp4")},
                                                   content["title"], export="mp4", width=1080, height=1920, agent="designer",
                                                   required_texts=m["texts"])
        except Exception as e:  # noqa: BLE001
            raise HTTPException(502, f"Canva nije napravila video: {str(e)[:200]}")
        export_check = video_check.check_export(files[0], m, clip_check.get("duration_s"))
        note = video_check.summary(clip_check, export_check)
        look = {"clip": clip_check, "export": export_check, "manual_review": note is not None}
        tpl = db.one("select * from design_templates where key = %s", [target])
        path, hsh = storage.save(f"assets/{aid}/{target}-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.mp4", files[0])
        with db.tx() as c:
            now = c.execute("select state::text, current_version_id from articles where id = %s for update", [aid]).fetchone()
            if now["state"] in ("publishing", "published", "rejected") or now["current_version_id"] != version:
                raise HTTPException(409, "Tekst se u međuvremenu promenio (nova verzija ili objava); video nije sačuvan.")
            c.execute("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
                         and format = %s""", [aid, target])
            row = c.execute("""insert into visual_assets(article_id, template_id, format, width, height, storage_path, mime, origin,
                               license, credit, alt_text, content_hash, render_report)
                               values (%s,%s,%s,1080,1920,%s,'video/mp4','canva',
                                       'snimak Cliché — pravo korišćenja potvrdila vlasnica','Cliché',%s,%s,%s)
                               returning id""",
                            [aid, tpl["id"] if tpl else None, target, path, content["title"], hsh,
                             Jsonb({"master": m["design_id"], "canva_design": new_id, "texts": sorted(texts),
                                    "rights_confirmed_by": str(user["id"]), "readability": look,
                                    "manual_review": look["manual_review"], "for_version": str(version)})]).fetchone()
            c.execute("update articles set meta = meta || %s where id = %s",
                      [Jsonb({target: {"path": path, "asset_id": str(row["id"]), "readability_note": note}}), aid])
            db.audit("user", str(user["id"]), "video.made_from_master", "article", aid,
                     {"target": target, "rights_confirmed": True}, conn=c)
    except Exception:
        if path and (f := storage.resolve(path)):
            f.unlink()
        raise
    finally:
        h._release(aid, "video")
    return {"ok": True, "asset_id": str(row["id"]), "url": media_url(path), "readability": look}


class NewCoverBody(BaseModel):
    style: str = "auto"


@router.post("/articles/{aid}/new-cover")
def new_cover(aid: str, body: NewCoverBody, user: dict = Depends(require("edit_content"))):
    """„Napravi novu naslovnu“ (owner 2026-12-22): only the cover is made again, from the photos already kept with the
    text; free (no agent, no AI, nothing downloaded), the text and its photos stay."""
    try:
        return {"ok": True, **h.new_cover(aid, body.style, user_id=user["id"])}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404 if str(e) == "article_not_found" else 409, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))


@router.post("/articles/{aid}/ready-cover")
async def ready_cover(aid: str, file: UploadFile = File(...), parts: str = Form(...), processing: str = Form(...),
                      user: dict = Depends(require("edit_content"))):
    """„Postavi gotovu naslovnu“ (owner 2026-12-22): a finished clean cover she chose, with every product's source page;
    free, never on the social cards, never to Canva, rights stay unconfirmed until she confirms them at approval."""
    data = await file.read()
    if len(data) > 15_000_000 or not (file.content_type or "").startswith("image/"):
        raise HTTPException(400, "bad_image")
    try:
        rows = json.loads(parts)
        assert isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
    except Exception:
        raise HTTPException(400, "parts: lista proizvoda nije ispravna")
    try:
        return {"ok": True, **h.ready_cover(aid, data, rows, processing, user_id=user["id"])}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))


@router.post("/articles/{aid}/photo-test")
def run_photo_test(aid: str, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-17: Nina's photo search on this article as a test. Reads the product pages and photos; changes
    nothing, makes no AI call, publishes nothing (services/photo_test)."""
    if not photo_test.valid_id(aid):
        raise HTTPException(404, "article_not_found")
    a = db.one("select kind from articles where id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["kind"] != "article":
        raise HTTPException(409, "only_articles")
    try:
        return photo_test.run(aid, user)
    except photo_test.Busy:
        raise HTTPException(409, "Test fotografija je već u toku (jedan po jedan na serveru). Pokušaj ponovo za minut-dva.")


_link_check_busy = __import__("threading").Lock()


@router.post("/articles/{aid}/link-check")
def link_check(aid: str, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-18: "Proveri linkove ponovo". Opens the product links of the current version again, with the
    same protections and limits as when the text was written. Free: no AI call. The text and its version never change
    (versions are immutable); only the statuses are refreshed, kept in articles.meta.link_recheck."""
    a = db.one("select id, kind, current_version_id from articles where id = %s", [aid]) if photo_test.valid_id(aid) else None
    if not a or not a["current_version_id"]:
        raise HTTPException(404, "article_not_found")
    if a["kind"] != "article":
        raise HTTPException(409, "only_articles")
    v = db.one("select id, body_md, sources, extra, run_id from article_versions where id = %s", [a["current_version_id"]])
    extra = v["extra"] or {}
    found = set(db.val("select output#>'{_web,sources}' from agent_runs where id = %s", [v["run_id"]]) or []) if v["run_id"] else set()
    keep = {s_.get("url") for s_ in v["sources"] or [] if isinstance(s_, dict) and s_.get("url")}
    prods = [p for p in extra.get("products") or [] if isinstance(p, dict)]
    live = [p for p in prods if p.get("url")]
    if not _link_check_busy.acquire(blocking=False):
        raise HTTPException(409, "Provera linkova je već u toku. Pokušaj ponovo za minut.")
    try:
        report: dict = {}
        _, checked, _, notes = products.verify(v["body_md"], live, keep=keep, found=found, media=images.media_hosts(),
                                               report=report, comparison=_comparison_hosts())
    finally:
        _link_check_busy.release()
    by_key = {(p.get("brand"), p.get("name")): p for p in checked}
    out = []
    for p in prods:   # a link removed when the text was written is not in the text: its earlier status stays
        out.append(by_key.get((p.get("brand"), p.get("name")), p) if p.get("url") else p)
    # records of citations taken out of the visible text when it was written stay on the list (owner 2026-12-25)
    cites = products.citations(v["body_md"], report.get("links")) + [
        c for c in extra.get("citations") or [] if isinstance(c, dict)
        and (c.get("removed_repeat") or c.get("removed_display") or c.get("field") in ("intro", "subtitle"))]
    res = {"version_id": str(v["id"]), "checked_at": datetime.now(timezone.utc).isoformat(), "products": out,
           "citations": cites, "summary": products.summary(out, cites), "network": report.get("network"),
           "notes": [n.replace("Uklonjen link", "Link ne prolazi proveru", 1) for n in notes]}
    db.exec("update articles set meta = meta || %s where id = %s", [Jsonb({"link_recheck": res}), aid])
    db.audit("user", str(user["id"]), "article.link_check", "article", aid, res["summary"])
    return res


@router.get("/articles/{aid}/photo-test")
def last_photo_test(aid: str, user: dict = Depends(require("edit_content"))):
    return photo_test.last(aid) or {}


MAX_UPLOAD_PIXELS = 40_000_000


def _pexels_photo(page: str) -> tuple[bytes, str]:
    """Public Pexels photo page only. Download the corresponding stock image from its fixed CDN.
    No arbitrary URL, no browser scraping, no AI and no Canva reservation."""
    import re
    from urllib.parse import urlsplit
    p = urlsplit(page.strip())
    match = re.fullmatch(r"/photo/(?:[a-zA-Z0-9-]+-)?([0-9]{1,12})/?", p.path)
    if p.scheme != "https" or p.netloc not in ("www.pexels.com", "pexels.com") or not match or p.fragment:
        raise HTTPException(400, "Upiši javni Pexels link do konkretne fotografije (pexels.com/photo/…).")
    photo_id = match.group(1)
    source = f"https://www.pexels.com{p.path}"
    url = f"https://images.pexels.com/photos/{photo_id}/pexels-photo-{photo_id}.jpeg?auto=compress&cs=tinysrgb&w=2400"
    try:
        data, _, _ = images.download_image(url)
    except (images.ImageRejected, ValueError) as e:
        raise HTTPException(502, f"Pexels fotografija nije preuzeta: {str(e)[:200]}") from e
    return data, source


@router.post("/articles/{aid}/assets")
def upload_asset(aid: str, file: UploadFile | None = File(None), alt: str = "", credit: str = "", ownership: str = "own",
                 source_page: str = "", pexels: str = Form(""), canva: str = Form(""), canva_page: int = Form(1),
                 user: dict = Depends(require("edit_content"))):
    """„Postavi svoju fotografiju“: the photo becomes the portal cover AS IT IS — cropped to a clean 1600×900, no panel,
    title or logo (owner 2026-12-22/24). ownership: "own" (Cliché's photo: may also go on the social cards) or
    "third_party" (someone else's: its source page is required, the owner confirms the permission at approval, and it
    never reaches the social cards)."""
    if ownership not in ("own", "third_party"):
        raise HTTPException(400, "ownership: own ili third_party")
    page = (pexels.strip() or source_page.strip()) if ownership == "third_party" else ""   # own photo: no source page is kept
    if ownership == "third_party" and (why := photo_checks.source_page_error(page)):
        raise HTTPException(400, f"Za tuđu fotografiju upiši adresu stranice sa koje je (izvor): {why}.")
    if sum((bool(file), bool(canva.strip()), bool(pexels.strip()))) != 1:
        raise HTTPException(400, "Izaberi jednu fotografiju: računar, Canva ili Pexels.")
    a = db.one("select * from articles where id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["state"] in ("publishing", "published"):
        raise HTTPException(409, "Objavljen tekst se ne menja.")
    if pexels.strip():
        if ownership != "third_party" or not credit.strip():
            raise HTTPException(400, "Za Pexels fotografiju navedi autora i izaberi tuđu fotografiju.")
        data, page = _pexels_photo(pexels)
    elif canva.strip():
        data, _ = _canva_photo(canva, canva_page, a["title"] or "Cliché")
    else:
        data = file.file.read(15_000_001)
        if len(data) > 15_000_000 or not (file.content_type or "").startswith("image/"):
            raise HTTPException(400, "bad_image")
    from PIL import Image
    import io
    try:
        img = Image.open(io.BytesIO(data))
        w, h_ = img.size  # read from the header, before decoding: a huge image must not fill the VPS memory
        if w * h_ > MAX_UPLOAD_PIXELS or max(w, h_) > 12_000:
            raise HTTPException(400, f"image_too_large: {w}x{h_} (najviše {MAX_UPLOAD_PIXELS // 1_000_000} MP)")
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img).convert("RGB")
    except HTTPException:
        raise
    except Image.DecompressionBombError:
        raise HTTPException(400, "image_too_large")
    except Exception:
        raise HTTPException(400, "bad_image")
    if a["state"] in ("publishing", "published"):
        raise HTTPException(409, "Objavljen tekst se ne menja.")
    tpl = db.one("select * from design_templates where key = 'web_featured'")
    W, H = tpl["width"], tpl["height"]
    if img.width * H < img.height * W and img.width < W or img.width * H >= img.height * W and img.height < H:
        raise HTTPException(400, f"Fotografija je premala ({img.width}×{img.height}); za naslovnu treba najmanje {W}×{H} "
                                 "posle kropa 16:9, a fotografija se ne uvećava.")
    clean = master_look.clean_cover(_to_png(img), W, H)
    third = ownership == "third_party"
    if not credit.strip():
        from urllib.parse import urlsplit
        credit = f"Foto: {(urlsplit(page).hostname or '').removeprefix('www.')}" if third else "Cliché"
    stamp = datetime.now().strftime('%Y%m%d%H%M%S%f')
    path, hsh = storage.save(f"assets/{aid}/owner-{stamp}.jpg", clean)
    full_path = None
    if pexels.strip() or canva.strip():
        img.thumbnail((2400, 3600))
        full_path, _ = storage.save(f"assets/{aid}/cover-source-{stamp}.png", _to_png(img))
    withdrawn = 0
    try:
        with db.tx() as c:   # the old cover goes off in the same transaction that records the new one
            if c.execute("select state::text from articles where id = %s for update", [aid]).fetchone()["state"] in ("publishing", "published"):
                raise HTTPException(409, "Objavljen tekst se ne menja.")
            c.execute("""update visual_assets set active = false where article_id = %s and social_post_id is null and active
                         and format = 'web_featured'""", [aid])
            c.execute("""insert into visual_assets(article_id, template_id, format, width, height, storage_path, mime, origin,
                         license, credit, alt_text, content_hash, is_primary, third_party, source_page_url, render_report)
                         values (%s,%s,'web_featured',%s,%s,%s,'image/jpeg',%s,%s,%s,%s,%s,true,%s,%s,%s)""",
                      [aid, tpl["id"], W, H, path, "stock_photo" if pexels.strip() else "owner_upload",
                       "Pexels licenca" if pexels.strip() else "tuđa fotografija — dozvolu potvrđuje vlasnik" if third else "vlasnik",
                       credit, alt, hsh, third, photo_checks.safe_url(page) or None,
                       Jsonb({"input": {"photos": {"IMAGE": full_path}}} if full_path else {})])
            if third:   # control of PR 41, 2c: posts already made from her earlier "own" photo are withdrawn
                withdrawn = _withdraw_photo_posts(c, aid)
            db.audit("user", str(user["id"]), "cover.owner_upload", "article", aid, {"third_party": third}, conn=c)
    except Exception:
        for saved_path in (path, full_path):
            if saved_path and (f := storage.resolve(saved_path)):
                f.unlink()
        raise
    # social cards take only Cliché's own photo (with its recorded origin): someone else's is never copied there
    if third:
        h.drop_social_photo(aid)
    else:
        img.thumbnail((2400, 2400))   # enough for every social format (at most 1080 × 1920)
        h.save_social_photo(aid, _to_png(img), "owner_upload")
    return {"ok": True, "third_party": third, **({"withdrawn_posts": withdrawn} if third else {})}


def _withdraw_photo_posts(c, aid: str) -> int:
    """Social posts of the article that carry a photo (not yet published) are rejected, their approvals and pending
    jobs cancelled: the photo they were made from is no longer known to be Cliché's own."""
    # a visual proven to carry no photo (recorded input without photos) stays; one with a photo, or with no record of
    # what it was made from (made before PR 41), is withdrawn (control of PR 41, 2c)
    ids = [r["id"] for r in c.execute(
        """select distinct sp.id from social_posts sp join visual_assets va on va.id = any(sp.asset_ids)
           where sp.article_id = %s and sp.state not in ('published', 'publishing', 'rejected')
             and (va.render_report->'input'->'photos' is null
                  or va.render_report->'input'->'photos' <> '{}'::jsonb)""", [aid]).fetchall()]
    c.execute("update articles set meta = meta - 'reel_cover' where id = %s", [aid])   # the Reel cover was made from it too
    if ids:
        c.execute("update publication_jobs set state = 'cancelled' where social_post_id = any(%s) and state = 'pending'", [ids])
        c.execute("""update approvals set valid = false, invalidated_reason = 'photo_not_own', invalidated_at = now()
                     where social_post_id = any(%s) and valid""", [ids])
        c.execute("update social_posts set state = 'rejected' where id = any(%s)", [ids])
        c.execute("update articles set meta = meta || %s where id = %s",
                  [Jsonb({"social_note": f"{len(ids)} objava sa fotografijom je povučeno jer fotografija više nije označena "
                                         "kao Cliché; napravi objave ponovo („Nove vizuale“)."}), aid])
    return len(ids)


@router.post("/articles/{aid}/assets/{asset_id}/remove")
def remove_inline_asset(aid: str, asset_id: str, user: dict = Depends(require("edit_content"))):
    """Takes a photo out of the text (e.g. a third-party photo the owner does not want). The featured image is
    replaced by uploading a new one, never removed. A change to the photos invalidates any approval (trigger)."""
    a = db.one("select state::text state from articles where id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["state"] in ("publishing", "published"):
        raise HTTPException(409, "Objavljen tekst se ne menja.")
    with db.tx() as c:
        r = c.execute("""update visual_assets set active = false where id = %s and article_id = %s and social_post_id is null
                         and format in ('web_inline', 'web_embed') and active returning id, storage_path""",
                      [asset_id, aid]).fetchone()
        if not r:
            raise HTTPException(404, "asset_not_found")
        withdrawn = _withdraw_posts_with_photo(c, aid, r["storage_path"]) if r["storage_path"] else 0
        db.audit("user", str(user["id"]), "asset.removed", "visual_asset", asset_id, {"article_id": aid}, conn=c)
    return {"ok": True, "withdrawn_posts": withdrawn}


class CandidateUse(BaseModel):
    place: str = "u_tekstu"           # u_tekstu | naslovna
    identity_checked: bool = False    # she looked at the source: it really is that product or place


def _candidate(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.post("/articles/{aid}/photo-candidates/{cid}/use")
def use_candidate(aid: str, cid: str, body: CandidateUse, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-25: a photo Nina found but was not sure about goes into the text or on the cover. Free. Its real
    permission is still confirmed at approval, like for every photo that is not Cliché's."""
    return {"ok": True, **_candidate(photo_review.use, aid, cid, user, place=body.place, identity_checked=body.identity_checked)}


@router.post("/articles/{aid}/photo-candidates/{cid}/dismiss")
def dismiss_candidate(aid: str, cid: str, user: dict = Depends(require("edit_content"))):
    _candidate(photo_review.dismiss, aid, cid, user)
    return {"ok": True}


def _media_row(r: dict) -> dict:
    """A post of the Instagram library for the owner: the saved video only through a signed Studio address."""
    return {**{k: v for k, v in r.items() if k != "storage_path"}, "video_url": media_url(r["storage_path"]) if r.get("storage_path") else None}


@router.get("/media-library")
def media_library(product: str | None = None, article_id: str | None = None, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-28: Instagram posts and Reels of products from the brands' official accounts. Free (reads the library)."""
    return [_media_row(x) for x in brand_media.listed(article_id=article_id, product=product)]


class MediaRights(BaseModel):
    status: str                        # nepoznato | u_proveri | dozvoljeno | odbijeno
    note: str = ""                     # for dozvoljeno: where the permission comes from


@router.post("/media-library/{mid}/rights")
def media_rights(mid: str, body: MediaRights, user: dict = Depends(require("approve"))):
    """Only the owner (approver) records the rights of one post; an allowed video is then saved for Reels/TikTok."""
    return {"ok": True, "item": _media_row(_candidate(brand_media.set_rights, mid, body.status, body.note, user))}


@router.get("/media-library/status")
def media_library_status(user: dict = Depends(require("approve"))):
    """Owner 2026-12-29: does the Instagram library really work on this server? One free Graph API call with the
    Studio's own connection; the answer names exactly what is missing (mode, account, token, permission)."""
    return brand_media.connection_status()


class PhotoEditRun(BaseModel):
    ids: list[str] | None = None        # the photos to process (None = every one waiting)
    confirm_eur: float                  # the estimate she saw and confirms


def _edit_items(info: dict) -> dict:
    for i in info["items"]:
        i["original_url"] = media_url(i.pop("original_path")) if i.get("original_path") else None
        i["result_url"] = media_url(i.pop("result_path")) if i.get("result_path") else None
    return info


@router.get("/articles/{aid}/photo-edits")
def photo_edits_list(aid: str, user: dict = Depends(require("approve"))):
    """Owner 2026-12-29 (V12): Nina's planned and done editorial processings of the text, with the estimate (free)."""
    return _edit_items(h.estimate_photo_edits(aid))


@router.post("/articles/{aid}/photo-edits/run")
def photo_edits_run(aid: str, body: PhotoEditRun, user: dict = Depends(require("approve"))):
    """Only after she saw the estimate: each chosen photo gets ONE paid OpenAI Image Edits call, within the article's
    maximum (Podešavanja → photo_edit). A failed processing is reported and never retried automatically."""
    try:
        return h.run_photo_edits(aid, body.ids, confirm_eur=body.confirm_eur, user_id=str(user["id"]))
    except h.EditRunError as e:
        raise HTTPException(e.status, str(e)) from e


@router.post("/articles/{aid}/photo-edits/{eid}/dismiss")
def photo_edits_dismiss(aid: str, eid: str, user: dict = Depends(require("approve"))):
    import uuid
    try:
        uuid.UUID(eid)
    except ValueError:
        raise HTTPException(404, "Nema te obrade.") from None
    if not h.dismiss_photo_edit(aid, eid):   # also refreshes Nina's report
        raise HTTPException(409, "Ta fotografija više ne čeka obradu.")
    return {"ok": True}


class PhotoFromUrl(BaseModel):
    image_url: str                     # the direct address of the photo
    page_url: str = ""                 # the page it is on (best: the product's page) — the source that is recorded
    product: str = ""                  # which product of the text it shows (brand and name)
    placement: str = ""                # the section; empty = the product's section
    replace_id: str = ""               # the photo of the text it replaces
    confirm_identity: bool = False     # she confirms it is exactly that product (when the words don't say it)


@router.post("/articles/{aid}/inline-photos/from-url")
def inline_photo_from_url(aid: str, body: PhotoFromUrl, user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-29: she sends a photo's direct address; Nina downloads it, records the source, checks the product and
    the look (a packshot is stylized when allowed, never placed as it is) and puts it in the product's section. Free."""
    import uuid
    try:
        _ = uuid.UUID(body.replace_id) if body.replace_id else None
    except ValueError:
        raise HTTPException(404, "Fotografija koju menjaš nije (više) u tekstu.") from None
    old_path = db.val("select storage_path from visual_assets where id = %s and article_id = %s",
                      [body.replace_id, aid]) if body.replace_id else None
    try:
        out = h.place_from_url(aid, body.image_url, page_url=body.page_url, product=body.product, placement=body.placement,
                               replace_id=body.replace_id, confirm_identity=body.confirm_identity, user_id=str(user["id"]))
    except h.PhotoLinkError as e:
        raise HTTPException(e.status, str(e)) from e
    if not old_path and out.get("replaced_id"):   # Nina's photo in that section was replaced by hers
        old_path = db.val("select storage_path from visual_assets where id = %s", [out["replaced_id"]])
    if old_path:   # like the other replacement (PR 42): social posts made with the old photo are withdrawn
        with db.tx() as c:
            out["withdrawn_posts"] = _withdraw_posts_with_photo(c, aid, old_path)
    return out


CANVA_DESIGN_RE = r"(?:/design/|^)(D[A-Za-z0-9_-]{10})(?:[/?#]|$)"
CANVA_IMAGE_RE = r"^(M[A-Za-z0-9_-]{10})$"


def _canva_photo(ref: str, page: int, title: str) -> tuple[bytes, str]:
    """A photo the owner has in Canva: a design link/ID (that page exported as JPG) or the ID of an uploaded image
    (put alone into a new design, then exported). Export only: no AI, no credits. Returns (bytes, design id)."""
    import re as _re
    from ..adapters.base import is_live
    from ..services import canva_masters
    ref = (ref or "").strip()
    if "canva.link/" in ref:
        raise HTTPException(400, "Kratki canva.link se ne može otvoriti iz Studija: otvori ga i kopiraj pun link "
                                 "(canva.com/design/D…), ili ID slike (M…).")
    dm, im = _re.search(CANVA_DESIGN_RE, ref), _re.match(CANVA_IMAGE_RE, ref)
    if not (dm or im):
        raise HTTPException(400, "Upiši link Canva dizajna (canva.com/design/D…) ili ID Canva slike (M…).")
    if not is_live("canva"):
        raise HTTPException(409, "Canva nije uključena (Integracije → Canva → Uživo); pošalji fotografiju sa računara.")
    if not canva_masters.reserve("web_inline", dm.group(1) if dm else im.group(1)):
        raise HTTPException(429, "Dnevni limit za Canvu je dostignut (Podešavanja → canva_limits).")
    try:
        did = dm.group(1) if dm else h.canva_ad.design_from_image(im.group(1), title, agent="designer")
        files = h.canva_ad.export_design(did, "jpg", agent="designer", page=max(1, page))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Canva nije izvezla fotografiju: {str(e)[:200]}")
    if not files:
        raise HTTPException(502, "Canva nije vratila fotografiju.")
    return files[0], did


@router.post("/articles/{aid}/inline-photos")
def add_inline_photo(aid: str, file: UploadFile | None = File(None), canva: str = Form(""), canva_page: int = Form(1),
                           ownership: str = Form("own"), source_page: str = Form(""), credit: str = Form(""), pexels: str = Form(""),
                           alt: str = Form(""), caption: str = Form(""), placement: str = Form(""),
                           replace_id: str = Form(""), user: dict = Depends(require("edit_content"))):
    """Owner 2026-12-25: adds one photo to the text, or replaces one (replace_id: it takes that photo's place),
    from her computer or straight from Canva, for every article. The photo goes in as it is (no text, logo or AI;
    only scaled down, never up). Without a placement it is spread evenly between the sections; a heading puts it at
    the end of that section. Cover, text and SEO stay untouched; the change sends an approved text back to approval.
    Someone else's photo needs its source page, and its permission is confirmed by the owner at approval."""
    if ownership not in ("own", "third_party"):
        raise HTTPException(400, "ownership: own ili third_party")
    third = ownership == "third_party"
    page = (pexels.strip() or source_page.strip()) if third else ""   # own photo: no source page is kept (control of PR 44, 3)
    if third and (why := photo_checks.source_page_error(page)):
        raise HTTPException(400, f"Za tuđu fotografiju upiši adresu stranice sa koje je (izvor): {why}.")
    if sum((bool(file), bool(canva.strip()), bool(pexels.strip()))) != 1:
        raise HTTPException(400, "Izaberi jednu fotografiju: računar, Canva ili Pexels.")
    if pexels.strip() and (not third or not credit.strip()):
        raise HTTPException(400, "Za Pexels fotografiju navedi autora i izaberi tuđu fotografiju.")
    a = db.one("select a.*, v.headline from articles a left join article_versions v on v.id = a.current_version_id "
               "where a.id = %s", [aid])
    if not a:
        raise HTTPException(404, "article_not_found")
    if a["state"] in ("publishing", "published"):
        raise HTTPException(409, "Objavljen tekst se ne menja.")
    old = None
    if replace_id:
        old = db.one("""select * from visual_assets where id = %s and article_id = %s and social_post_id is null and active
                        and format in ('web_inline', 'web_embed')""", [replace_id, aid])
        if not old:
            raise HTTPException(404, "Fotografija koju menjaš nije (više) u tekstu.")
    canva_design = None
    if not old and placement.strip() and db.val("""select 1 from visual_assets where article_id = %s and active
            and social_post_id is null and format in ('web_inline', 'web_embed') and placement = %s""", [aid, placement.strip()]):
        raise HTTPException(409, f"Na kraju odeljka „{placement.strip()}“ već je fotografija: izaberi drugi odeljak, "
                                 "ravnomeran raspored ili „Zameni sliku“.")
    if file:   # a plain (not async) route: FastAPI runs it in a worker thread, so Canva never stops the Studio (PR 42)
        data = file.file.read(15_000_001)
        if len(data) > 15_000_000 or not (file.content_type or "").startswith("image/"):
            raise HTTPException(400, "bad_image")
    elif pexels.strip():
        data, page = _pexels_photo(pexels)
    else:
        data, canva_design = _canva_photo(canva, canva_page, a["headline"] or a["title"] or "")
    try:
        jpg, w, hh = images.normalize(data)      # header checked before decoding; at most 2000 px wide, never enlarged
    except images.ImageRejected as e:
        raise HTTPException(400, f"Fotografija: {e}")
    if not credit.strip():
        from urllib.parse import urlsplit
        credit = f"Foto: {(urlsplit(page).hostname or '').removeprefix('www.')}" if third else "Cliché"
    origin = "stock_photo" if pexels.strip() else "canva" if canva_design else "owner_upload"
    path, hsh = storage.save(f"assets/{aid}/inline-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.jpg", jpg)
    try:
        with db.tx() as c:
            st = c.execute("select state::text from articles where id = %s for update", [aid]).fetchone()["state"]
            if st in ("publishing", "published"):
                raise HTTPException(409, "Objavljen tekst se ne menja.")
            withdrawn = 0
            if old:
                if not c.execute("""update visual_assets set active = false where id = %s and active returning id""",
                                 [old["id"]]).fetchone():
                    raise HTTPException(409, "Fotografija koju menjaš je u međuvremenu promenjena.")
                where, sort = old["placement"], old["sort"]
                withdrawn = _withdraw_posts_with_photo(c, aid, old["storage_path"])
            else:
                where = placement.strip()
                sort = (c.execute("""select coalesce(max(sort), 0) + 1 n from visual_assets where article_id = %s and active
                                     and social_post_id is null and format in ('web_inline', 'web_embed')""",
                                  [aid]).fetchone()["n"])
            row = c.execute("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin, license,
                               credit, alt_text, caption, content_hash, placement, sort, third_party, source_page_url,
                               render_report)
                               values (%s,'web_inline',%s,%s,%s,'image/jpeg',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id""",
                            [aid, w, hh, path, origin, "Pexels licenca" if pexels.strip() else "tuđa fotografija — dozvolu potvrđuje vlasnik" if third else "vlasnik",
                             credit.strip(), alt.strip() or (a["headline"] or ""), caption.strip(), hsh, where, sort, third,
                             photo_checks.safe_url(page) or None,
                             Jsonb({"input": {"from": "pexels" if pexels.strip() else "canva" if canva_design else "računar",
                                              **({"canva_design": canva_design} if canva_design else {}),
                                              **({"replaces": str(old["id"])} if old else {})}})]).fetchone()
            back = st in ("approved", "scheduled")   # the DB trigger sends it back to approval and stops its jobs
            db.audit("user", str(user["id"]), "inline_photo.replaced" if old else "inline_photo.added", "article", aid,
                     {"asset_id": str(row["id"]), "third_party": third, "from": origin,
                      **({"replaced": str(old["id"])} if old else {})}, conn=c)
    except Exception:
        if f := storage.resolve(path):
            f.unlink()
        raise
    return {"ok": True, "asset_id": str(row["id"]), "width": w, "height": hh, "back_to_approval": back,
            "withdrawn_posts": withdrawn}


def _withdraw_posts_with_photo(c, aid: str, path: str) -> int:
    """Social posts (not yet published) made with this photo of the text — card 3 of the carousel takes Cliché's own
    photo from the text — are withdrawn when the photo is replaced or removed (PR 42)."""
    ids = [r["id"] for r in c.execute(
        """select distinct sp.id from social_posts sp join visual_assets va on va.id = any(sp.asset_ids)
           where sp.article_id = %s and sp.state not in ('published', 'publishing', 'rejected')
             and exists (select 1 from jsonb_each_text(coalesce(va.render_report->'input'->'photos', '{}'::jsonb)) p
                         where p.value = %s)""", [aid, path]).fetchall()]
    if ids:
        c.execute("update publication_jobs set state = 'cancelled' where social_post_id = any(%s) and state = 'pending'", [ids])
        c.execute("""update approvals set valid = false, invalidated_reason = 'photo_replaced', invalidated_at = now()
                     where social_post_id = any(%s) and valid""", [ids])
        c.execute("update social_posts set state = 'rejected' where id = any(%s)", [ids])
        c.execute("update articles set meta = meta || %s where id = %s",
                  [Jsonb({"social_note": f"{len(ids)} objava sa fotografijom iz teksta je povučeno jer je ta fotografija "
                                         "zamenjena ili uklonjena; napravi objave ponovo („Nove vizuale“)."}), aid])
    return len(ids)


def body_parts(body_md: str, assets: list[dict]) -> list[dict]:
    """The text as it will appear on the site: markdown pieces with the photos between them."""
    from ..services.images import compose
    inline = [x for x in assets if x.get("active", True) and x.get("format") in ("web_inline", "web_embed")]
    return compose(body_md or "", inline)


def _to_png(img) -> bytes:
    import io
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


# ------------------------------------------------------------------ social
# owner 2026-12-25 (PR 52): the address a Story's Link sticker may point to: the text's real, live cliche.rs address
# (not the planned slug, not a simulation); an older cliche.rs text (refresh, no Studio article) already has its real one
STORY_LINK = """case when s.article_id is null then s.link_url else
    (select p.external_url from publications p where p.content_type = 'article' and p.channel = 'website'
        and p.content_key = s.article_id::text and p.mode = 'live' and p.external_url is not null
      order by p.published_at desc limit 1) end"""

@router.get("/social")
def list_social(state: str | None = None, user: dict = Depends(require("read"))):
    # an older cliche.rs text has no article in the Studio, only the refresh its posts were made by
    rows = db.all(f"""select s.*, s.channel::text, s.state::text, coalesce(a.title, r.title) article_title, r.topicality,
                            {STORY_LINK} published_link
                     from social_posts s left join articles a on a.id = s.article_id left join social_refreshes r on r.id = s.refresh_id
                     where (%s::text is null or s.state::text = %s) and s.state <> 'rejected'
                     order by coalesce(s.scheduled_for, s.created_at) desc limit 200""", [state, state])
    for s in rows:
        s["assets"] = _assets(db.all("""select a.* from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id
                                        order by u.ord""", [s["asset_ids"]]))
    return rows


class SocialApprove(BaseModel):
    scheduled_for: datetime | None = None
    publish_now: bool = False
    comment: str = ""
    confirm_no_photo: bool = False   # she looked at a post that stayed without a photo and wants it so


@router.post("/social/{sid}/approve")
def social_approve(sid: str, body: SocialApprove, user: dict = Depends(require("approve"))):
    when = datetime.now(timezone.utc) if body.publish_now else body.scheduled_for
    return _guard(publishing.approve_social, sid, user, when, body.comment, body.confirm_no_photo)


@router.post("/social/{sid}/schedule")
def social_schedule(sid: str, body: ScheduleBody, user: dict = Depends(require("schedule"))):
    return _guard(publishing.schedule_social, sid, user, body.when)


@router.post("/social/{sid}/reject")
def social_reject(sid: str, body: CommentBody, user: dict = Depends(require("approve"))):
    _guard(publishing.reject_social, sid, user, body.comment)
    return {"ok": True}


@router.post("/social/{sid}/story-handoff")
def social_story_handoff(sid: str, user: dict = Depends(require("approve"))):
    _guard(publishing.handoff_story, sid, user)
    return {"ok": True}


class SocialEdit(BaseModel):
    caption: str | None = None
    hashtags: list[str] | None = None


@router.patch("/social/{sid}")
def social_edit(sid: str, body: SocialEdit, user: dict = Depends(require("edit_content"))):
    _guard(publishing.edit_social, sid, user, body.caption, body.hashtags)
    return {"ok": True}


# ------------------------------------------------------------------ photos for the networks, „Osveži društvene mreže“
class Subject(BaseModel):
    """One text: an article of the Studio, an older cliche.rs post, or a refresh already made."""
    article_id: str | None = None
    wp_post_id: int | None = None
    refresh_id: str | None = None


def _one_of(*values) -> None:
    if sum(v is not None for v in values) != 1:
        raise HTTPException(400, "Izaberi tačno jedan tekst.")


@router.get("/social-photos")
def social_photo_list(article_id: str | None = None, refresh_id: str | None = None, user: dict = Depends(require("read"))):
    """Every photo of the text and whether it may go on each network. Free."""
    _one_of(article_id, refresh_id)
    return social_photos.report(_guard(social_refresh.photos_of, article_id, refresh_id), media_url)


class PermissionBody(Subject):
    photo: str                       # hash of the exact file
    platforms: list[str]
    evidence: str                    # who gave it and how
    edit_allowed: bool = False
    canva_allowed: bool = False
    valid_until: date | None = None


@router.post("/social-photos/permission")
def social_photo_permission(body: PermissionBody, user: dict = Depends(require("approve"))):
    _one_of(body.article_id, body.refresh_id)
    items = _guard(social_refresh.photos_of, body.article_id, body.refresh_id)
    n = _guard(social_photos.allow, items, body.photo, body.platforms, user, evidence=body.evidence, edit_allowed=body.edit_allowed,
               canva_allowed=body.canva_allowed, valid_until=body.valid_until, article_id=body.article_id)
    return {"ok": True, "recorded": n}


@router.post("/social-photos/permission/{pid}/revoke")
def social_photo_revoke(pid: str, user: dict = Depends(require("approve"))):
    return {"ok": True, "withdrawn_posts": _guard(social_photos.revoke, pid, user)}


@router.post("/social-photos/rebuild")
def social_photo_rebuild(body: Subject, user: dict = Depends(require("edit_content"))):
    """The pictures of the waiting posts again, with the photos allowed now. Free: no agent."""
    _one_of(body.article_id, body.refresh_id)
    return _guard(social_refresh.rebuild, user, body.article_id, body.refresh_id)


class RefreshBody(Subject):
    comment: str = ""


@router.get("/social-refresh")
def refreshes(user: dict = Depends(require("read"))):
    return social_refresh.recent()


@router.get("/social-refresh/archive")
def refresh_archive(q: str = "", user: dict = Depends(require("read"))):
    return social_refresh.archive(q)


@router.get("/social-refresh/estimate")
def refresh_estimate(article_id: str | None = None, wp_post_id: int | None = None, user: dict = Depends(require("approve"))):
    _one_of(article_id, wp_post_id)
    return _guard(social_refresh.estimate, article_id, wp_post_id)


@router.post("/social-refresh")
def refresh_start(body: RefreshBody, user: dict = Depends(require("approve"))):
    """New posts for a published text. The text, its address and date on WordPress stay exactly as they are."""
    _one_of(body.article_id, body.wp_post_id)
    return {"ok": True, **_guard(social_refresh.request, user, body.article_id, body.wp_post_id, body.comment)}


# ------------------------------------------------------------------ publishing jobs
@router.get("/publishing/jobs")
def jobs(user: dict = Depends(require("read"))):
    return db.all("""select j.*, j.state::text, j.channel::text, coalesce(a.title, s.caption) title, p.external_url
                     from publication_jobs j left join articles a on a.id = j.article_id
                     left join social_posts s on s.id = j.social_post_id left join publications p on p.job_id = j.id
                     order by j.created_at desc limit 200""")


@router.post("/publishing/jobs/{jid}/reconcile")
def reconcile(jid: str, user: dict = Depends(require("publish_control"))):
    return _guard(publishing.reconcile_job, jid, user)


@router.post("/publishing/jobs/{jid}/retry")
def retry(jid: str, user: dict = Depends(require("publish_control"))):
    _guard(publishing.retry_job, jid, user)
    return {"ok": True}


@router.post("/publishing/run")
def run_publishing(user: dict = Depends(require("publish_control"))):
    return publishing.process_due(worker=f"user:{user['id']}")


# ------------------------------------------------------------------ visuals & templates
@router.get("/visuals")
def visuals(limit: int = 60, user: dict = Depends(require("read"))):
    return _assets(db.all("""select v.*, a.title article_title, s.channel::text channel from visual_assets v
                             left join articles a on a.id = v.article_id left join social_posts s on s.id = v.social_post_id
                             where v.active order by v.created_at desc limit %s""", [min(limit, 300)]))


@router.get("/templates")
def templates(user: dict = Depends(require("read"))):
    """Templates with the owner's Canva master each social format is made from (services/canva_masters; IDs can be
    changed in Podešavanja → canva_masters without touching Nina's logic)."""
    from ..services import canva_masters
    out = []
    for t in db.all("select * from design_templates order by key"):
        m = canva_masters.master_for(t["key"])
        out.append({**t, "canva_master": {"design_id": m["design_id"], "name": m["name"]} if m else None})
    return out


class TemplatePatch(BaseModel):
    layout: dict | None = None
    engine: str | None = None
    canva_brand_template_id: str | None = None
    active: bool | None = None
    name: str | None = None


@router.patch("/templates/{key}")
def patch_template(key: str, body: TemplatePatch, user: dict = Depends(require("agents"))):
    t = db.one("select * from design_templates where key = %s", [key])
    if not t:
        raise HTTPException(404)
    db.exec("""update design_templates set layout = coalesce(%s, layout), engine = coalesce(%s, engine),
               canva_brand_template_id = coalesce(%s, canva_brand_template_id), active = coalesce(%s, active),
               name = coalesce(%s, name), version = version + 1 where key = %s""",
            [Jsonb(body.layout) if body.layout is not None else None, body.engine, body.canva_brand_template_id, body.active, body.name, key])
    return {"ok": True}


class Preview(BaseModel):
    kicker: str = "MODA"
    title: str = "Tihi luksuz ustupa mesto ekspresivnom minimalizmu"
    body: str = ""
    palette: str = "ivory"
    sign: str | None = None


@router.post("/templates/{key}/preview")
def preview_template(key: str, body: Preview, user: dict = Depends(require("read"))):
    t = db.one("select * from design_templates where key = %s", [key])
    if not t:
        raise HTTPException(404)
    from ..services import canva_masters, master_look
    if canva_masters.master_for(key):   # the owner's master layout, as the Studio draws it (no Canva call)
        png = master_look.render_local(key, canva_masters.fields(key, {**body.model_dump(), "category": body.kicker}), {})[0]
    else:
        png = renderer.render(t, body.model_dump())
    path, _ = storage.save(f"previews/{key}.png", png)
    return {"url": media_url(path)}


@router.get("/notifications")
def notifications(user: dict = Depends(require("read"))):
    return db.all("select * from notifications order by created_at desc limit 60")


@router.post("/notifications/read")
def read_notifications(user: dict = Depends(require("read"))):
    db.exec("update notifications set read_at = now() where read_at is null")
    return {"ok": True}
