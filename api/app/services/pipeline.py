"""Moves content through the pipeline. n8n calls these entry points on schedule/events (see n8n/workflows);
`tick` advances everything one step and is also what the dashboard's "Pokreni proizvodnju" button runs."""
from datetime import date, timedelta

from .. import db
from ..agents import handlers as h
from ..agents import runtime
from ..agents.runtime import AgentUnavailable, NoCredits
import contextlib
import contextvars

from . import budget, photo_review, publishing, revision, social_refresh

_holding = contextvars.ContextVar("production_lock", default=False)


@contextlib.contextmanager
def production_lock():
    """Only one production run at a time: the dashboard button and n8n's schedule otherwise race on the same articles.
    Re-entrant within one run. Yields False when another run is busy (the caller then does nothing)."""
    if _holding.get():
        yield True
        return
    with db.pool().connection() as conn:
        conn.autocommit = True  # session-level lock without holding a transaction open for the whole run
        try:
            got = conn.execute("select pg_try_advisory_lock(777001) as ok").fetchone()["ok"]
            if not got:
                yield False
                return
            tok = _holding.set(True)
            try:
                yield True
            finally:
                _holding.reset(tok)
                conn.execute("select pg_advisory_unlock(777001)")
        finally:
            conn.autocommit = False


def _safe(label: str, fn, *a, **kw) -> dict:
    try:
        return {"step": label, "ok": True, "result": fn(*a, **kw)}
    except (AgentUnavailable, budget.BudgetBlocked) as e:
        # say it once a day, otherwise a limit looks like the Studio silently stopped
        title = "Agent čeka: " + str(e)[:80]
        if isinstance(e, NoCredits):   # runtime already sent its own clear notice (with the billing link)
            return {"step": label, "ok": False, "skipped": str(e)}
        if not db.val("select exists(select 1 from notifications where title = %s and created_at > date_trunc('day', now()))", [title]):
            db.notify(title, f"{label}: posao čeka dok se limit ne oslobodi (Podešavanja/Agenti ili sutra).", "warning")
        return {"step": label, "ok": False, "skipped": str(e)}
    except Exception as e:  # recorded; one failure never stops the rest of the tick
        db.notify("Greška u proizvodnji", f"{label}: {str(e)[:300]}", "error")
        return {"step": label, "ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"}


def recover_stale() -> None:
    """Work left half-done by a run that died (restart, deploy, timeout) never blocks the line."""
    db.exec("""update tasks set status = 'pending', last_error = coalesce(last_error, 'prekinuto, ponovo u redu')
               where status = 'in_progress' and updated_at < now() - interval '30 minutes'""")
    db.exec("""update agent_runs set status = 'failed', error = coalesce(error, 'prekinuto (server restart ili tajmaut)'), finished_at = now()
               where status = 'running' and started_at < now() - interval '30 minutes'""")
    db.exec("""update budget_reservations set status = 'released', settled_at = now()
               where status = 'held' and created_at < now() - interval '30 minutes'""")


def run_tasks(limit: int = 6, execution_id: str | None = None, kinds: tuple[str, ...] | None = None) -> list[dict]:
    """Pending tasks due within 18 h. With `kinds`, an agent's own run: its pending tasks of those kinds, whatever the due time."""
    out = []
    # a task left "in progress" by a run that died (restart, timeout) goes back to the queue after 30 minutes
    recover_stale()
    if kinds:
        where, params = "status = 'pending' and kind = any(%s)", [list(kinds)]
    else:
        where, params = "status = 'pending' and (due_at is null or due_at <= now() + interval '18 hours')", []
    visited = []
    for _ in range(limit):
        # claim one task atomically: the dashboard button and n8n's schedule can run at the same moment,
        # and each task must be written exactly once
        t = db.one(f"""update tasks set status = 'in_progress' where id = (
                          select id from tasks where {where}
                          and not (id = any(%s::uuid[]))
                          and exists (select 1 from agents a where a.key = tasks.agent_key and a.status = 'enabled')
                          order by priority, due_at nulls last
                          for update skip locked limit 1) returning *""", [*params, visited])
        if not t:
            break
        tid = str(t["id"])
        visited.append(tid)  # skipped tasks stay pending, but cannot monopolize this batch
        if t["kind"] == "article" and t["assigned_by"] != "owner":
            # a text the owner never asked for (topic picked by an agent) is not written
            db.exec("""update tasks set status = 'cancelled', last_error = 'otkazano: temu nije izabrao vlasnik'
                       where id = %s""", [tid])
            continue
        if t["kind"] in ("article", "revision"):
            out.append(_safe(f"writer:{tid}", h.write_article, tid, execution_id=execution_id))
        elif t["kind"].startswith("horoscope_"):
            period = t["kind"].split("_", 1)[1]
            day = date.fromisoformat(t["brief"]["date"])
            r = _safe(f"horoscope:{period}:{day}", h.produce_horoscope, period, day, task_id=tid, execution_id=execution_id)
            if r.get("ok") and r["result"].get("skipped"):
                db.exec("update tasks set status = 'done' where id = %s", [tid])
            elif r.get("skipped"):  # a limit, not a failure
                db.exec("update tasks set status = 'pending', last_error = %s where id = %s", [r["skipped"], tid])
            elif not r.get("ok"):
                db.exec("""update tasks set attempts = attempts + 1, last_error = %s,
                           status = case when attempts + 1 >= 2 then 'failed' else 'pending' end where id = %s""",
                        [r.get("error") or r.get("skipped"), tid])
            out.append(r)
        else:
            db.exec("update tasks set status = 'pending' where id = %s", [tid])
    return out


MAX_STEP_FAILURES = 3


def _counted(article_id: str, step: str, r: dict, escalate: bool = True) -> dict:
    """A step that keeps failing (not a limit) must not loop forever: after 3 errors the text goes to the owner."""
    if r.get("ok") or r.get("skipped"):
        if r.get("ok"):
            db.exec("update articles set meta = meta #- %s where id = %s", [["step_failures", step], article_id])
        return r
    n = db.val("""update articles set meta = jsonb_set(meta, '{step_failures}', coalesce(meta->'step_failures', '{}'::jsonb)
                      || jsonb_build_object(%s::text, coalesce((meta->'step_failures'->>%s)::int, 0) + 1))
                  where id = %s returning (meta->'step_failures'->>%s)::int""", [step, step, article_id, step])
    if escalate and n and n >= MAX_STEP_FAILURES:
        # owner's rule: no decision mid-way — skip the broken step, finish the package, explain it in the package
        nxt = {"qc_review": "visuals", "visuals": "social_prep", "social_prep": "awaiting_approval", "revision": "visuals"}[step]
        what = {"qc_review": "Kontrola kvaliteta", "visuals": "Vizual", "social_prep": "Objave za mreže",
                "revision": "Dorada teksta (ostala je prethodna verzija)"}[step]
        db.exec("""update articles set state = %s, meta = meta || jsonb_build_object('stuck_reason', %s::text)
                   where id = %s and state::text = %s""",
                [nxt, f"{what} nije urađen ni posle {n} pokušaja ({r.get('error', '')[:160]}). Paket je završen bez toga.", article_id, step])
        if nxt == "awaiting_approval":
            revision.finish(article_id)
            h.notify_when_all_ready()
    return r


def _visual_ready(article_id: str) -> bool:
    """Owner 2026-12-25: a changed headline is no reason to make photos again, and an unchanged one no reason to keep
    those that no longer fit; the visuals themselves decide (services/photo_review). A run that found no cover photo is
    done too (control of PR 41, point 1): it is not repeated (and paid) every tick."""
    a = db.one("select * from articles where id = %s", [article_id])
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    return not photo_review.needs_work(a, v)


def _has_posts(article_id: str) -> bool:
    return bool(db.val("select exists(select 1 from social_posts where article_id = %s and state <> 'rejected')", [article_id]))


def _back_to_owner(article_id: str, state: str, note: str) -> dict:
    """The rest of the package is outside the revision she chose: it stays exactly as it was."""
    db.exec("""update articles set state = 'awaiting_approval', meta = meta || jsonb_build_object('social_note', %s::text)
               where id = %s and state::text = %s""", [note, article_id, state])
    revision.finish(article_id)
    h.notify_when_all_ready()
    return {"step": f"revision_done:{article_id}", "ok": True, "result": "ostatak paketa nije menjan"}


def _return_failed_revisions() -> None:
    """A revision that failed for good never leaves the article hanging: the earlier version returns to the owner."""
    for r in db.all("""select a.id from articles a where a.state = 'revision' and a.kind = 'article'
                       and exists (select 1 from tasks t where t.article_id = a.id and t.kind = 'revision' and t.status = 'failed')
                       and not exists (select 1 from tasks t where t.article_id = a.id and t.kind = 'revision'
                                       and t.status in ('pending', 'in_progress'))"""):
        with db.tx() as c:
            a = c.execute("select *, state::text state from articles where id = %s for update", [r["id"]]).fetchone()
            if a["state"] != "revision":
                continue
            why = c.execute("""select last_error from tasks where article_id = %s and kind = 'revision' and status = 'failed'
                               order by updated_at desc limit 1""", [a["id"]]).fetchone()
            revision.stop(c, a)
            c.execute("update articles set meta = meta || jsonb_build_object('stuck_reason', %s::text) where id = %s",
                      [f"Revizija teksta nije uspela ({(why['last_error'] or '')[:160]}). Ostala je prethodna verzija.", a["id"]])
        h.notify_when_all_ready()


TARGETED = ("inline", "photos")   # revisions that only Nina works on (owner 2026-12-30: they never wait for n8n)
_FAIL_SQL = """update articles set state = 'awaiting_approval',
               meta = jsonb_set(meta || jsonb_build_object('stuck_reason', %s::text), '{revision}',
                   (meta->'revision') || jsonb_build_object('status', 'failed', 'finished_at', now()::text))
               where id = %s and state in ('visuals', 'social_prep') and meta->'revision'->>'status' = 'running'"""


def _targeted_rows_sql(limit_sql: str) -> str:
    return f"""select id, state::text, kind, meta from articles a
               where kind = 'article' and meta->'revision'->>'status' = 'running'
                 and state in ('visuals', 'social_prep') and meta->'revision'->>'scope' in ('inline', 'photos')
                 and coalesce((meta->'revision'->>'retry_after')::timestamptz, '-infinity') <= now()
               order by updated_at {limit_sql}"""


WAIT = "30 minutes"   # a paused/limited Nina is asked again after this, not every minute (review PR 66/67)


def _wait(aid: str, label: str, reason: str) -> dict:
    """Nothing ran: the request keeps its place, says why it waits, and is looked at again in 30 minutes."""
    db.exec(f"""update articles set meta = jsonb_set(meta, '{{revision}}',
                    ((meta->'revision') - 'design_started_at') || jsonb_build_object('waiting', %s::text,
                                                             'retry_after', (now() + interval '{WAIT}')::text))
                where id = %s and meta->'revision'->>'status' = 'running'""", [reason[:240], aid])
    title = "Agent čeka: " + reason[:80]
    if not db.val("select exists(select 1 from notifications where title = %s and created_at > date_trunc('day', now()))", [title]):
        db.notify(title, f"{label}: posao čeka dok se limit ne oslobodi (Podešavanja/Agenti ili sutra).", "warning")
    return {"step": label, "ok": False, "skipped": reason}


def _advance_inline(a: dict, execution_id: str | None = None) -> dict:
    """One owner-requested photo revision (only in the text, or all photos), without advancing the rest of the package.
    Nina's run is marked before it starts: a run that died half-way (restart) is reported, never repeated by itself,
    because it may already have been paid for (owner 2026-12-30: no duplicated tasks, no needless AI calls)."""
    aid = str(a["id"])
    rev = revision.active(a) or {}
    scope = rev.get("scope")
    if a["state"] == "visuals":
        if rev.get("design_started_at"):
            reason = ("Nina je počela pripremu fotografija, ali rad je prekinut (npr. restart servera). Ne ponavlja se "
                      "sam, da se ne plati dvaput: pokreni reviziju ponovo ako želiš.")
            db.exec(_FAIL_SQL, ["Priprema fotografija nije završena: " + reason, aid])
            h.notify_when_all_ready()
            return {"step": f"design:{aid}", "ok": False, "error": reason}
        if rev.get("retry_after") and db.val("select %s::timestamptz > now()", [rev["retry_after"]]):
            return {"step": f"design:{aid}", "ok": False, "skipped": rev.get("waiting") or "čeka"}
        why = runtime.preflight("designer", "visuals")
        if why:   # checked before anything runs: no run record, no notice every minute, no half-done work
            return _wait(aid, f"design:{aid}", why)
        if not db.exec("""update articles set meta = jsonb_set(meta, '{revision,design_started_at}', to_jsonb(now()::text))
                          where id = %s and state = 'visuals' and meta->'revision'->>'status' = 'running'
                            and not (meta->'revision' ? 'design_started_at')""", [aid]):
            return {"step": f"design:{aid}", "ok": True, "result": "već preuzeto"}
        token = h.LIMIT_WAITS.set(True)
        try:
            result = _safe(f"design:{aid}", h.design, aid, execution_id=execution_id)
        finally:
            h.LIMIT_WAITS.reset(token)
        if result.get("skipped"):   # a budget/agent limit hit during the run is not an attempt: no photo was placed, it waits
            return _wait(aid, f"design:{aid}", result["skipped"])
        state = db.val("select state::text from articles where id = %s", [aid])
        if not result.get("ok") or state == "visuals":
            reason = result.get("error") or "Nina nije završila pripremu fotografija."
            # Do not silently repeat an unsuccessful (possibly paid) run.
            db.exec(_FAIL_SQL, ["Priprema fotografija nije uspela: " + reason[:240]
                                + " Ne ponavlja se sama; pokreni reviziju ponovo ako želiš.", aid])
            h.notify_when_all_ready()
            return {**result, "ok": False, "error": reason}
        if state != "social_prep":
            return result
    posts = _has_posts(aid)
    if scope == "inline":
        note = "Revizija je menjala samo fotografije u tekstu: naslovna, tekst i objave za mreže su ostali isti."
    elif posts:
        note = "Revizija je menjala samo fotografije u članku: objave za mreže su ostale iste."
    else:   # Teodora is not part of this revision: the text comes back to her without posts (review PR 66/67)
        note = "Revizija je menjala samo fotografije u članku. Objave za mreže još ne postoje."
    return _back_to_owner(aid, "social_prep", note + (" Ako želiš da prate nove fotografije, pokreni „Samo društvene mreže“."
                                                      if posts or scope == "inline" else
                                                      " Ako ih želiš, pokreni „Samo društvene mreže“."))


def advance_inline_revisions(limit: int = 2) -> list[dict]:
    """Recover/dispatch explicit photo requests (in the text, or all photos), even without the global n8n production
    cycle. The shared production lock prevents duplicate work by the regular pipeline and this worker."""
    with production_lock() as ok:
        if not ok:
            return []
        rows = db.all(_targeted_rows_sql("limit %s"), [limit])
        return [_advance_inline(a) for a in rows]


def advance_articles(limit: int = 10, execution_id: str | None = None) -> list[dict]:
    with production_lock() as ok:
        return _advance(limit, execution_id) if ok else []


def _advance(limit: int, execution_id: str | None) -> list[dict]:
    out = []
    _return_failed_revisions()
    for a in db.all("select id, state::text, kind, meta from articles where state in ('qc_review','visuals','social_prep') order by updated_at limit %s", [limit]):
        aid = str(a["id"])
        scope = (revision.active(a) or {}).get("scope")
        if scope in TARGETED and a["state"] in ("visuals", "social_prep"):
            out.append(_advance_inline(a, execution_id))
        elif a["state"] == "qc_review":
            out.append(_counted(aid, "qc_review", _safe(f"qc:{aid}", h.review, aid, execution_id=execution_id)))
        elif a["state"] == "visuals":
            if scope == "text" and _has_posts(aid):   # owner 2026-12-25: „Samo tekst“
                gone = photo_review.no_longer_shown(aid)
                out.append(_back_to_owner(aid, "visuals", "Revizija je menjala samo tekst: fotografije i objave za mreže su ostale iste."
                                          + (f" Pažnja: {gone} Pokreni „Samo fotografije“ ili ih ukloni." if gone else "")))
            elif _visual_ready(aid):  # made in parallel with QC/revision and still matches the headline
                db.exec("update articles set state = 'social_prep' where id = %s and state = 'visuals'", [aid])
                out.append({"step": f"design:{aid}", "ok": True, "result": "vizual već napravljen"})
            else:
                out.append(_counted(aid, "visuals", _safe(f"design:{aid}", h.design, aid, execution_id=execution_id)))
        elif a["state"] == "social_prep":
            out.append(_counted(aid, "social_prep", _safe(f"social:{aid}", h.prepare_social, aid, execution_id=execution_id)))
    # owner's rule: once the first draft exists, the designer works in parallel with QC and revisions
    for a in db.all("""select a.id from articles a join article_versions v on v.id = a.current_version_id
                        where a.kind = 'article' and a.state in ('qc_review', 'revision')
                        and coalesce((a.meta->'step_failures'->>'parallel_visual')::int, 0) < 3
                        and not exists (select 1 from visual_assets va where va.article_id = a.id and va.social_post_id is null
                                        and va.active and va.is_primary)
                        and not (coalesce(a.design_spec->>'cover_missing', '') = 'true'
                                 and a.design_spec->>'made_for_headline' = v.headline)
                        order by a.updated_at limit 3"""):
        out.append(_counted(str(a["id"]), "parallel_visual",
                            _safe(f"design_parallel:{a['id']}", h.design, str(a["id"]), execution_id=execution_id, move_state=False),
                            escalate=False))
    for a in db.all("select id from articles where state = 'revision' and kind = 'horoscope' limit 3"):
        out.append(_counted(str(a["id"]), "revision", _safe(f"horoscope_revision:{a['id']}", h.revise_horoscope, str(a["id"]))))
    return out


def tick(rounds: int = 4, execution_id: str | None = None) -> dict:
    """Run pending tasks, then advance articles several steps (QC -> visuals -> social), then due publications."""
    with production_lock() as ok:
        if not ok:
            return {"busy": "proizvodnja već radi"}
        return _tick(rounds, execution_id)


def _tick(rounds: int, execution_id: str | None) -> dict:
    log = {"tasks": run_tasks(execution_id=execution_id), "advance": []}
    for _ in range(rounds):
        step = advance_articles(execution_id=execution_id)
        log["advance"].extend(step)
        log["tasks"].extend(run_tasks(execution_id=execution_id))
        if not step:
            break
    log["social_refresh"] = social_refresh.run_pending(execution_id)
    log["publish"] = publishing.process_due()
    return log


def scheduled_horoscopes(today: date) -> list:
    """Daily at 14:00: tomorrow's daily; Thursday: next week's; 25th: next month's."""
    made = [h.ensure_horoscope_task(today + timedelta(days=1), "daily")]
    if today.weekday() == 3:
        made.append(h.ensure_horoscope_task(today + timedelta(days=(7 - today.weekday())), "weekly"))
    if today.day == 25:
        nm = (today.replace(day=1) + timedelta(days=32)).replace(day=1)
        made.append(h.ensure_horoscope_task(nm, "monthly"))
    return [m for m in made if m]
