"""Redakcija: the meeting table (reports from real activity) and tasks the owner gives agents there.
Approval rules are unchanged: nothing assigned here can publish without the owner's approval."""
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from .. import db
from ..agents.runtime import AgentUnavailable
from ..security import PERMISSIONS, require
from ..services import actions, budget, newsroom

router = APIRouter(prefix="/api/newsroom", tags=["newsroom"])


@router.get("/meeting")
def meeting(hours: int = 24, user: dict = Depends(require("read"))):
    return newsroom.meeting(hours)


@router.get("/personas")
def personas(user: dict = Depends(require("read"))):
    return newsroom.PERSONAS


class Assign(BaseModel):
    agent_key: str
    text: str = Field("", max_length=4000)
    run_now: bool = False
    category_id: str | None = None
    target_words: int | None = Field(None, ge=200, le=3000)


def _can(user: dict, perm: str) -> None:
    if perm not in PERMISSIONS[user["role"]]:
        raise HTTPException(403, "forbidden")


def _run(action: str, user: dict) -> dict:
    kw = {"trigger": "manual", "user_id": user["id"]} if action in ("trend_scan", "daily_plan", "report_daily") else {}
    try:
        return actions.ACTIONS[action](**kw)
    except (AgentUnavailable, budget.BudgetBlocked) as e:
        raise HTTPException(409, str(e))


@router.post("/assign")
def assign(body: Assign, user: dict = Depends(require("agents_run"))):
    cfg = newsroom.ASSIGN.get(body.agent_key)
    if not cfg:
        raise HTTPException(404, "agent_not_found")
    text = body.text.strip()
    if cfg["kind"] in ("article", "directive"):
        _can(user, "pick_topics" if cfg["kind"] == "article" else "edit_content")
        if len(text) < 5:
            raise HTTPException(400, "Napiši zadatak (bar nekoliko reči).")
    task_id = None
    with db.tx() as c:
        if cfg["kind"] == "article":
            t = c.execute("""insert into tasks(agent_key, kind, category_id, brief, priority, assigned_by, due_at)
                             values ('content_writer', 'article', %s, %s, 2, 'owner', now()) returning id""",
                          [body.category_id, Jsonb({"brief": f"Zadatak od vlasnika: {text}",
                                                    "target_words": body.target_words or 1000})]).fetchone()
            task_id = t["id"]
        req = c.execute("""insert into owner_requests(agent_key, kind, text, task_id, created_by)
                           values (%s, %s, %s, %s, %s) returning id""",
                        [body.agent_key, cfg["kind"], text, task_id, user["id"]]).fetchone()
    rid = str(req["id"])
    db.audit("user", str(user["id"]), "newsroom.assign", "agent", body.agent_key, {"kind": cfg["kind"], "request": rid})
    result = None
    if cfg["kind"] == "action" or body.run_now:
        try:
            result = _run(cfg["action"], user)
            if cfg["kind"] == "action":
                db.exec("update owner_requests set status = 'done', done_at = now(), result = %s where id = %s",
                        ["Urađeno", rid])
        except HTTPException as e:
            if cfg["kind"] == "action":
                db.exec("update owner_requests set status = 'failed', done_at = now(), result = %s where id = %s",
                        [str(e.detail)[:300], rid])
            raise
        except Exception as e:
            if cfg["kind"] == "action":
                db.exec("update owner_requests set status = 'failed', done_at = now(), result = %s where id = %s",
                        [f"{type(e).__name__}: {str(e)[:280]}", rid])
            raise HTTPException(500, f"{type(e).__name__}: {str(e)[:300]}")
    return {"ok": True, "request_id": rid, "task_id": str(task_id) if task_id else None, "ran": result is not None}


@router.post("/requests/{rid}/cancel")
def cancel(rid: str, user: dict = Depends(require("edit_content"))):
    r = db.one("select * from owner_requests where id = %s", [rid])
    if not r or r["status"] != "open":
        raise HTTPException(409, "request_not_open")
    if r["task_id"]:
        n = db.exec("update tasks set status = 'cancelled' where id = %s and status = 'pending'", [r["task_id"]])
        if not n:
            raise HTTPException(409, "task_already_started")
    db.exec("update owner_requests set status = 'cancelled', done_at = now() where id = %s", [rid])
    db.audit("user", str(user["id"]), "newsroom.cancel", "owner_request", rid)
    return {"ok": True}


# ------------------------------------------------------------------ the meeting
@router.get("/meetings/current")
def meeting_current(user: dict = Depends(require("read"))):
    return newsroom.current_meeting()


@router.post("/meetings")
def meeting_start(user: dict = Depends(require("pick_topics"))):
    return newsroom.start_meeting(str(user["id"]))


@router.post("/meetings/{mid}/scan")
def meeting_scan(mid: str, user: dict = Depends(require("agents_run"))):
    """The trend agent scans the sources now (one AI call, the same as "Skeniraj izvore")."""
    _run("trend_scan", user)
    return newsroom.current_meeting()


class OwnTopic(BaseModel):
    headline: str = Field("", max_length=300)
    note: str = Field("", max_length=1000)
    category_id: str | None = None


class AssignTopics(BaseModel):
    topic_ids: list[str] = []
    own: list[OwnTopic] = []
    note: str = Field("", max_length=1000)
    start_now: bool = True


@router.post("/meetings/{mid}/assign")
def meeting_assign(mid: str, body: AssignTopics, bg: BackgroundTasks, user: dict = Depends(require("pick_topics"))):
    try:
        tasks = newsroom.assign_topics(mid, body.topic_ids, [o.model_dump() for o in body.own], body.note.strip(), str(user["id"]))
    except ValueError as e:
        raise HTTPException(409 if "meeting" in str(e) else 400, str(e))
    if body.start_now and "agents_run" in PERMISSIONS[user["role"]]:
        bg.add_task(newsroom.work, mid)
    return {"ok": True, "tasks": tasks}


@router.post("/meetings/{mid}/work")
def meeting_work(mid: str, bg: BackgroundTasks, user: dict = Depends(require("agents_run"))):
    """Nudge: run production for this meeting now (if something stalled)."""
    bg.add_task(newsroom.work, mid)
    return {"ok": True}


@router.post("/meetings/{mid}/finish")
def meeting_finish(mid: str, cancel: bool = False, user: dict = Depends(require("edit_content"))):
    newsroom.finish_meeting(mid, "cancelled" if cancel else "done")
    return {"ok": True}


@router.get("/meetings/{mid}/presentation")
def meeting_presentation(mid: str, user: dict = Depends(require("read"))):
    try:
        return newsroom.presentation(mid)
    except ValueError as e:
        raise HTTPException(404, str(e))


class PlanEntry(BaseModel):
    kind: str
    id: str
    when: str


class ApproveAll(BaseModel):
    plan: list[PlanEntry]


@router.post("/meetings/{mid}/approve-all")
def meeting_approve_all(mid: str, body: ApproveAll, user: dict = Depends(require("approve"))):
    if "schedule" not in PERMISSIONS[user["role"]]:
        raise HTTPException(403, "forbidden")
    return newsroom.approve_all(mid, [p.model_dump() for p in body.plan], user)
