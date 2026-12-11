"""Operational budget: levels, reservations before every paid call, settlement with actual cost.

Levels (from settings.budget):
  normal   < economy_from_eur
  economy  economy_from .. critical_from     -> cheaper models / fewer AI images (agents read the level)
  critical critical_from .. monthly_limit   -> only essential work (priority 1, horoscope, publishing)
  blocked  >= monthly_limit                 -> no new paid calls at all
Spent = actual paid costs this month + fixed monthly infrastructure + reservations still held.
"""
from datetime import date
from decimal import Decimal

from .. import db


class BudgetBlocked(Exception):
    pass


ESSENTIAL_TASKS = {"horoscope_daily", "publish", "daily_plan"}


def _cfg(conn=None) -> dict:
    return db.setting("budget", {}, conn)


def status(conn=None) -> dict:
    cfg = _cfg(conn)
    month_start = date.today().replace(day=1)
    paid = db.val("select coalesce(sum(cost_eur),0) from cost_events where not is_test and created_at >= %s",
                  [month_start], conn) or Decimal(0)
    held = db.val("select coalesce(sum(amount_eur),0) from budget_reservations where status = 'held'", None, conn) or Decimal(0)
    fixed = sum(Decimal(str(f["eur"])) for f in cfg.get("fixed_monthly", []))
    limit = Decimal(str(cfg.get("monthly_limit_eur", 40)))
    committed = Decimal(paid) + Decimal(held) + fixed
    eco = Decimal(str(cfg.get("economy_from_eur", 28)))
    crit = Decimal(str(cfg.get("critical_from_eur", 36)))
    level = "normal" if committed < eco else "economy" if committed < crit else "critical" if committed < limit else "blocked"
    today = date.today()
    days_in_month = (date(today.year + (today.month == 12), today.month % 12 + 1, 1) - month_start).days
    day_no = today.day
    projection = fixed + (Decimal(paid) / day_no * days_in_month if day_no else Decimal(0))
    return {"limit_eur": float(limit), "paid_eur": float(paid), "held_eur": float(held), "fixed_eur": float(fixed),
            "committed_eur": float(committed), "remaining_eur": float(limit - committed), "level": level,
            "projection_eur": float(projection), "economy_from_eur": float(eco), "critical_from_eur": float(crit)}


def agent_month_spend(agent_key: str, conn=None) -> float:
    return float(db.val("""select coalesce(sum(cost_eur),0) from cost_events where agent_key = %s and not is_test
                           and created_at >= date_trunc('month', now())""", [agent_key], conn) or 0)


def agent_held(agent_key: str, conn=None) -> float:
    return float(db.val("select coalesce(sum(amount_eur),0) from budget_reservations where agent_key = %s and status = 'held'",
                        [agent_key], conn) or 0)


def runs_today(agent_id: str, conn=None) -> int:
    """Jobs done today: a task counts once however many attempts it took; discarded work does not count."""
    return db.val("""select count(distinct coalesce(task_id, id)) from agent_runs
                     where agent_id = %s and trigger not in ('test','compare') and created_at >= date_trunc('day', now())
                       and (status::text = 'running' or (status::text = 'succeeded'
                       and (task_id is null or not exists (select 1 from tasks t where t.id = task_id
                                                           -- revisions finish work already counted; they never use up the limit
                                                           and (t.status in ('failed', 'pending') or t.kind = 'revision')))))""",
                  [agent_id], conn)


def reserve(agent: dict, amount_eur: float, task_kind: str | None, priority: int, run_id: str | None) -> str | None:
    """Atomically check limits and hold the estimated cost. Returns reservation id (None for zero-cost calls)."""
    with db.tx() as c:
        c.execute("select pg_advisory_xact_lock(4040)")      # serialise reservations
        st = status(c)
        if amount_eur <= 0:
            return None
        if st["level"] == "blocked" or st["committed_eur"] + amount_eur > st["limit_eur"]:
            raise BudgetBlocked(f"Mesečni budžet je iskorišćen ({st['committed_eur']:.2f} / {st['limit_eur']:.2f} EUR)")
        if st["level"] == "critical" and task_kind not in ESSENTIAL_TASKS and priority > 1:
            raise BudgetBlocked("Budžet je na kritičnom nivou: rade se samo horoskop, prioritetne stavke plana i objave")
        cap = float(agent.get("monthly_budget_eur") or 0)
        # the agent's own reservations still held count against its cap, so parallel runs cannot overshoot it
        if cap > 0 and agent_month_spend(agent["key"], c) + agent_held(agent["key"], c) + amount_eur > cap:
            raise BudgetBlocked(f"Agent je dostigao svoj mesečni budžet ({cap:.2f} EUR)")
        r = c.execute("""insert into budget_reservations(run_id, agent_key, amount_eur) values (%s,%s,%s) returning id""",
                      [run_id, agent["key"], amount_eur]).fetchone()
        return str(r["id"])


def settle(reservation_id: str | None, conn=None) -> None:
    if reservation_id:
        db.exec("update budget_reservations set status = 'settled', settled_at = now() where id = %s and status = 'held'",
                [reservation_id], conn)


def release(reservation_id: str | None, conn=None) -> None:
    if reservation_id:
        db.exec("update budget_reservations set status = 'released', settled_at = now() where id = %s and status = 'held'",
                [reservation_id], conn)


def price_for(provider: str, model: str, conn=None) -> dict | None:
    return db.one("select * from model_prices where provider = %s and model = %s and active", [provider, model], conn)


def usd_to_eur(usd: float) -> float:
    return usd * float(_cfg().get("usd_eur", 0.86))


def estimate_text_cost(price: dict | None, in_tokens: int, out_tokens: int, batch: bool = False) -> float:
    if not price:
        return 0.0
    usd = (in_tokens * float(price["input_per_m_usd"]) + out_tokens * float(price["output_per_m_usd"])) / 1_000_000
    if batch:
        usd *= float(price["batch_discount"])
    return round(usd_to_eur(usd), 6)


def record_cost(*, run_id, agent_key, provider, model, kind, units, est, cost, is_test, note="", conn=None) -> None:
    db.exec("""insert into cost_events(run_id, agent_key, provider, model, kind, units, est_cost_eur, cost_eur, is_test, note)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            [run_id, agent_key, provider, model, kind, units, est, cost, is_test, note], conn)
