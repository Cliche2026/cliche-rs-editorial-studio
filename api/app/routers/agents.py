"""Agent management: one page per agent (run, test, preview, instructions, model, compare, sources, schedule,
limits, budget, history, performance, feedback, versions, rollback, enable/disable/pause)."""
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import db
from ..agents.runtime import AgentUnavailable, run_agent
from ..security import require
from ..services import actions, budget, scheduler

router = APIRouter(prefix="/api/agents", tags=["agents"])

SAMPLE_INPUT: dict[str, dict] = {
    "content_writer": {"brief": {"brief": "Test: napiši tekst o trendu čokoladno braon manikira ove zime, sa lokalnim uglom.",
                                 "target_words": 900}, "category": "Lepota",
                       "topic": {"headline": "Čokoladni manikir je boja decembra", "angle": "Kako ga nose Beograđanke",
                                 "description": "Trend sa društvenih mreža"}},
    "quality_control": {"article": {"headline": "Test naslov", "body_md": "## Podnaslov\n\nKratak test tekst.", "seo_title": "Test",
                                    "meta_description": "Kratak opis", "slug": "test-naslov", "kind": "article"},
                        "automatic_checks": []},
    "designer": {"article": {"headline": "Novi talas vinskih barova na Dorćolu", "category": "The Belgrade Edit",
                             "subtitle": "Gde piti prirodna vina ove zime"}, "ai_image_allowed": False},
    "social_media": {"article": {"headline": "Novi talas vinskih barova na Dorćolu", "subtitle": "Gde piti prirodna vina ove zime",
                                 "category": "Lifestyle", "url": "https://cliche.rs/primer/"}},
}


def _agent(key: str) -> dict:
    a = db.one("select * from agents where key = %s", [key])
    if not a:
        raise HTTPException(404, "agent_not_found")
    return a


@router.get("")
def list_agents(user: dict = Depends(require("read"))):
    return db.all("""
      select a.key, a.number, a.name_sr, a.name_en, a.role_sr, a.status, a.is_commercial, a.monthly_budget_eur, a.daily_task_limit,
             v.version_no, v.provider, v.model,
             (select count(*) from agent_runs r where r.agent_id = a.id and r.created_at > now() - interval '30 days') runs_30d,
             (select count(*) filter (where status = 'failed') from agent_runs r where r.agent_id = a.id and r.created_at > now() - interval '30 days') failed_30d,
             (select max(created_at) from agent_runs r where r.agent_id = a.id) last_run_at,
             (select coalesce(sum(cost_eur),0) from cost_events c where c.agent_key = a.key and not c.is_test
                and c.created_at >= date_trunc('month', now())) month_cost_eur,
             (select count(*) from instruction_proposals p where p.agent_id = a.id and p.status = 'pending') pending_proposals
        from agents a left join agent_versions v on v.id = a.active_version_id order by a.number""")


@router.get("/{key}")
def get_agent(key: str, user: dict = Depends(require("read"))):
    a = _agent(key)
    v = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
    versions = db.all("""select v.id, v.version_no, v.provider, v.model, v.change_note, v.created_at, u.name created_by, v.restored_from
                         from agent_versions v left join app_users u on u.id = v.created_by where v.agent_id = %s order by version_no desc""",
                      [a["id"]])
    perf = db.all("""select date_trunc('day', created_at)::date as day, count(*) runs,
                            count(*) filter (where status = 'succeeded') ok, count(*) filter (where status = 'failed') failed,
                            avg(duration_ms)::int avg_ms, coalesce(sum(actual_cost_eur),0) cost, sum(input_tokens) in_tok, sum(output_tokens) out_tok
                       from agent_runs where agent_id = %s and created_at > now() - interval '30 days' group by 1 order by 1""", [a["id"]])
    by_version = db.all("""select v.version_no, count(r.*) runs, count(r.*) filter (where r.status = 'succeeded') ok,
                                  avg(f.rating) avg_rating, count(f.*) feedback
                             from agent_versions v left join agent_runs r on r.version_id = v.id
                             left join agent_feedback f on f.run_id = r.id
                            where v.agent_id = %s group by v.version_no order by v.version_no desc""", [a["id"]])
    feedback = db.all("""select f.*, u.name author from agent_feedback f left join app_users u on u.id = f.created_by
                         where f.agent_id = %s order by f.created_at desc limit 50""", [a["id"]])
    proposals = db.all("select * from instruction_proposals where agent_id = %s order by created_at desc limit 20", [a["id"]])
    schedule = [{**e, "next": scheduler.next_runs(e["cron"]) if e.get("cron") else []} for e in (v["schedule"] if v else [])]
    sources = db.all("select * from sources order by trust desc, name") if key == "trend_intelligence" else []
    return {"agent": a, "version": v, "versions": versions, "performance": perf, "by_version": by_version,
            "feedback": feedback, "proposals": proposals, "schedule": schedule, "sources": sources,
            "month_cost_eur": budget.agent_month_spend(key), "runs_today": budget.runs_today(a["id"]),
            "models": db.all("select provider, model, kind, tier, input_per_m_usd, output_per_m_usd, verified_at from model_prices where active and kind = 'text' order by provider, input_per_m_usd")}


class AgentPatch(BaseModel):
    status: str | None = None
    monthly_budget_eur: float | None = None
    daily_task_limit: int | None = None


@router.patch("/{key}")
def patch_agent(key: str, body: AgentPatch, user: dict = Depends(require("agents"))):
    a = _agent(key)
    if body.status and body.status not in ("enabled", "paused", "disabled"):
        raise HTTPException(400, "bad_status")
    if body.status == "enabled" and a["is_commercial"] and not db.setting("commercial_agents_allowed", False):
        raise HTTPException(400, "commercial_agents_locked")
    if body.monthly_budget_eur is not None and user["role"] != "owner":
        raise HTTPException(403, "only_owner_sets_budgets")
    db.exec("""update agents set status = coalesce(%s::agent_status, status), monthly_budget_eur = coalesce(%s, monthly_budget_eur),
               daily_task_limit = coalesce(%s, daily_task_limit) where key = %s""",
            [body.status, body.monthly_budget_eur, body.daily_task_limit, key])
    db.audit("user", str(user["id"]), "agent.updated", "agent", key, body.model_dump(exclude_none=True))
    return {"ok": True}


class NewVersion(BaseModel):
    instructions: str | None = None
    provider: str | None = None
    model: str | None = None
    temperature: float | None = None
    max_output_tokens: int | None = None
    output_schema: dict | None = None
    data_sources: list | None = None
    schedule: list | None = None
    settings: dict | None = None
    change_note: str = ""
    activate: bool = True


def _new_version(a: dict, base: dict, changes: dict, user_id: str, note: str, restored_from: str | None = None) -> dict:
    n = db.val("select coalesce(max(version_no),0)+1 from agent_versions where agent_id = %s", [a["id"]])
    f = {k: changes.get(k) if changes.get(k) is not None else base[k]
         for k in ("instructions", "provider", "model", "temperature", "max_output_tokens", "output_schema", "data_sources",
                   "schedule", "settings")}
    if f["provider"] not in ("mock", "none") and not budget.price_for(f["provider"], f["model"]):
        raise HTTPException(400, f"no_price_for_model:{f['provider']}/{f['model']}")
    for e in f["schedule"]:
        try:
            scheduler.cron_matches(e["cron"], __import__("datetime").datetime.now())
        except Exception:
            raise HTTPException(400, f"bad_cron:{e.get('cron')}")
    return db.one("""insert into agent_versions(agent_id, version_no, instructions, provider, model, temperature, max_output_tokens,
                     output_schema, data_sources, schedule, settings, change_note, created_by, restored_from)
                     values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                  [a["id"], n, f["instructions"], f["provider"], f["model"], f["temperature"], f["max_output_tokens"],
                   Jsonb(f["output_schema"]), Jsonb(f["data_sources"]), Jsonb(f["schedule"]), Jsonb(f["settings"]),
                   note, user_id, restored_from])


@router.post("/{key}/versions")
def create_version(key: str, body: NewVersion, user: dict = Depends(require("agents"))):
    a = _agent(key)
    base = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
    v = _new_version(a, base, body.model_dump(), user["id"], body.change_note or "Izmena")
    if body.activate:
        db.exec("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    db.audit("user", str(user["id"]), "agent.version_created", "agent", key, {"version_no": v["version_no"], "activated": body.activate})
    return v


@router.get("/{key}/versions/{vid}")
def get_version(key: str, vid: str, user: dict = Depends(require("read"))):
    return db.one("select * from agent_versions where id = %s and agent_id = %s", [vid, _agent(key)["id"]])


class Rollback(BaseModel):
    version_id: str


@router.post("/{key}/rollback")
def rollback(key: str, body: Rollback, user: dict = Depends(require("agents"))):
    a = _agent(key)
    old = db.one("select * from agent_versions where id = %s and agent_id = %s", [body.version_id, a["id"]])
    if not old:
        raise HTTPException(404)
    v = _new_version(a, old, {}, user["id"], f"Vraćena verzija {old['version_no']}", str(old["id"]))
    db.exec("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    db.audit("user", str(user["id"]), "agent.rollback", "agent", key, {"to": old["version_no"], "new": v["version_no"]})
    return v


@router.post("/{key}/activate/{vid}")
def activate(key: str, vid: str, user: dict = Depends(require("agents"))):
    a = _agent(key)
    if not db.one("select 1 from agent_versions where id = %s and agent_id = %s", [vid, a["id"]]):
        raise HTTPException(404)
    db.exec("update agents set active_version_id = %s where id = %s", [vid, a["id"]])
    db.audit("user", str(user["id"]), "agent.activated", "agent", key, {"version_id": vid})
    return {"ok": True}


class RunBody(BaseModel):
    input: dict[str, Any] | None = None
    version_id: str | None = None
    provider: str | None = None
    model: str | None = None


def _err(e: Exception):
    if isinstance(e, (AgentUnavailable, budget.BudgetBlocked)):
        raise HTTPException(409, str(e))
    raise HTTPException(500, f"{type(e).__name__}: {str(e)[:400]}")


@router.post("/{key}/run")
def run_now(key: str, user: dict = Depends(require("agents_run"))):
    _agent(key)
    action = actions.RUN_NOW.get(key)
    if not action:
        raise HTTPException(400, "agent_has_no_run_action")
    try:
        kw = {"trigger": "manual", "user_id": user["id"]} if action in ("trend_scan", "daily_plan", "report_daily") else {}
        res = actions.ACTIONS[action](**kw)
    except Exception as e:
        _err(e)
    db.audit("user", str(user["id"]), "agent.run_now", "agent", key, {"action": action})
    return {"action": action, "result": res}


@router.post("/{key}/test")
def test_agent(key: str, body: RunBody, user: dict = Depends(require("agents_run"))):
    """Runs the agent on sample or given input. Nothing is saved to the editorial pipeline (preview only)."""
    a = _agent(key)
    from ..agents import handlers as h
    try:
        if body.input is None and key == "trend_intelligence":
            return h.trend_scan(trigger="test", user_id=user["id"], is_test=True, fetch=False)
        if body.input is None and key == "editor_in_chief":
            return h.daily_plan(trigger="test", user_id=user["id"], is_test=True)
        if body.input is None and key == "horoscope":
            from datetime import timedelta
            return h.produce_horoscope("daily", h.today_local() + timedelta(days=1), trigger="test", user_id=user["id"], is_test=True)
        if body.input is None and key == "growth_analytics":
            return h.growth_report("daily", trigger="test", user_id=user["id"], is_test=True)
        if key == "web_publisher":
            raise HTTPException(400, "publisher_is_deterministic")
        inp = body.input or SAMPLE_INPUT.get(key, {})
        ctx = {"article": inp.get("article"), "brief": (inp.get("brief") or {}).get("brief", ""), "topic": inp.get("topic"),
               "category": inp.get("category"), "version": inp.get("article"), "checks": inp.get("automatic_checks", [])}
        r = run_agent(key, task=inp, trigger="test", user_id=user["id"], is_test=True, version_id=body.version_id,
                      provider_override=body.provider, model_override=body.model, mock_context=ctx,
                      knowledge_query=(inp.get("topic") or inp.get("article") or {}).get("headline", ""))
        return {"run_id": r.run_id, "preview": r.output, "simulated": r.simulated, "cost_eur": r.cost_eur, "model": r.model}
    except HTTPException:
        raise
    except Exception as e:
        _err(e)


class Compare(BaseModel):
    candidates: list[dict]       # [{provider, model}] or [{version_id}]
    input: dict[str, Any] | None = None


@router.post("/{key}/compare")
def compare(key: str, body: Compare, user: dict = Depends(require("agents_run"))):
    a = _agent(key)
    if len(body.candidates) > 4:
        raise HTTPException(400, "max_4_candidates")
    group = str(uuid.uuid4())
    inp = body.input or SAMPLE_INPUT.get(key, {})
    ctx = {"article": inp.get("article"), "brief": (inp.get("brief") or {}).get("brief", ""), "topic": inp.get("topic"),
           "category": inp.get("category")}
    out = []
    for c in body.candidates:
        try:
            r = run_agent(key, task=inp, trigger="compare", user_id=user["id"], is_test=True, version_id=c.get("version_id"),
                          provider_override=c.get("provider"), model_override=c.get("model"), mock_context=ctx, compare_group=group)
            run = db.one("select duration_ms, input_tokens, output_tokens from agent_runs where id = %s", [r.run_id])
            out.append({"candidate": c, "run_id": r.run_id, "output": r.output, "cost_eur": r.cost_eur, "simulated": r.simulated, **run})
        except Exception as e:
            out.append({"candidate": c, "error": str(e)[:300]})
    return {"compare_group": group, "results": out}


@router.get("/{key}/runs")
def runs(key: str, limit: int = 50, user: dict = Depends(require("read"))):
    a = _agent(key)
    return db.all("""select r.id, r.trigger, r.is_test, r.status, r.provider, r.model, r.input_tokens, r.output_tokens,
                            r.est_cost_eur, r.actual_cost_eur, r.duration_ms, r.error, r.created_at, v.version_no
                       from agent_runs r left join agent_versions v on v.id = r.version_id
                      where r.agent_id = %s order by r.created_at desc limit %s""", [a["id"], min(limit, 200)])


runs_router = APIRouter(prefix="/api/runs", tags=["agents"])


@runs_router.get("/{run_id}")
def get_run(run_id: str, user: dict = Depends(require("read"))):
    r = db.one("""select r.*, a.key agent_key, a.name_sr, v.version_no from agent_runs r join agents a on a.id = r.agent_id
                  left join agent_versions v on v.id = r.version_id where r.id = %s""", [run_id])
    if not r:
        raise HTTPException(404)
    return r


class Feedback(BaseModel):
    run_id: str | None = None
    article_id: str | None = None
    rating: int | None = None
    comment: str = ""


@router.post("/{key}/feedback")
def feedback(key: str, body: Feedback, user: dict = Depends(require("feedback"))):
    a = _agent(key)
    r = db.one("""insert into agent_feedback(agent_id, run_id, article_id, rating, comment, created_by) values (%s,%s,%s,%s,%s,%s)
                  returning id""", [a["id"], body.run_id, body.article_id, body.rating, body.comment, user["id"]])
    return {"id": str(r["id"])}


class Decision(BaseModel):
    accept: bool
    instructions: str | None = None


@router.post("/{key}/proposals/{pid}")
def decide_proposal(key: str, pid: str, body: Decision, user: dict = Depends(require("agents"))):
    a = _agent(key)
    p = db.one("select * from instruction_proposals where id = %s and agent_id = %s and status = 'pending'", [pid, a["id"]])
    if not p:
        raise HTTPException(404)
    v = None
    if body.accept:
        base = db.one("select * from agent_versions where id = %s", [a["active_version_id"]])
        v = _new_version(a, base, {"instructions": body.instructions or p["proposed_instructions"]}, user["id"],
                         "Prihvaćen predlog poboljšanja")
        db.exec("update agents set active_version_id = %s where id = %s", [v["id"], a["id"]])
    db.exec("update instruction_proposals set status = %s, decided_by = %s, decided_at = now() where id = %s",
            ["accepted" if body.accept else "rejected", user["id"], pid])
    return {"ok": True, "version": v}
