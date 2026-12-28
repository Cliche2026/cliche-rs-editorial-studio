"""„Traži izmene“ (owner 2026-12-25): one click starts a complete editorial revision of an existing unpublished text, or
only its text, photos or social posts. The comment is optional: without one the agents' permanent rules apply in full.

The request is kept in articles.meta.revision while it runs, and the pipeline reads it:
  full    Milica → links → Dušan → Nina (only what needs changing) → Teodora → back to the owner
  text    Milica → links → Dušan → back to the owner (photos and social posts stay)
  photos  Nina → back to the owner (text and social posts stay)
  inline  Nina, only the photos IN the text → back to the owner (cover, text and social posts stay; owner 2026-12-28)
  social  Teodora and Nina's social visuals → back to the owner (text and photos stay)
Dušan may send an owner's revision back to Milica at most `auto_rounds` times (setting "revision", default 1)."""
import uuid
from datetime import datetime, timezone

from psycopg.types.json import Jsonb

from .. import db

SCOPES = {"full": "Kompletna urednička revizija", "text": "Samo tekst", "photos": "Samo fotografije",
          "inline": "Samo fotografije u tekstu", "social": "Samo društvene mreže"}
OPEN = ("awaiting_approval", "needs_human_decision", "approved", "scheduled")
WORKING = ("qc_review", "revision", "visuals", "social_prep")   # she may also decide before the package is finished
DEFAULTS = {"auto_rounds": 1, "max_searches": 5, "round_searches": 2}
FULL_BRIEF = ("Kompletna urednička revizija postojećeg teksta po stalnim pravilima (odeljak „Revizija postojećeg teksta“): "
              "pročitaj tekst kao urednica, zadrži tačne činjenice i dobre delove, prepiši slabe.")


def cfg() -> dict:
    raw = db.setting("revision", {}) or {}
    return {k: raw[k] if isinstance(raw, dict) and isinstance(raw.get(k), int) and 0 <= raw[k] <= 20 else v
            for k, v in DEFAULTS.items()}


def active(article: dict | None) -> dict | None:
    """The revision that is running now, else None."""
    r = ((article or {}).get("meta") or {}).get("revision")
    return r if isinstance(r, dict) and r.get("status") == "running" else None


def request(article_id: str, user: dict, comment: str = "", scope: str = "full") -> dict:
    from .publishing import ApprovalError, NotFound
    if scope not in SCOPES:
        raise ApprovalError("Izaberi vrstu revizije: kompletna, samo tekst, samo fotografije, samo fotografije u tekstu "
                            "ili samo društvene mreže.")
    comment = comment.strip()
    with db.tx() as c:
        a = c.execute("select *, state::text state from articles where id = %s for update", [article_id]).fetchone()
        if not a:
            raise NotFound("Tekst ne postoji.")
        if a["state"] in ("publishing", "published"):
            raise ApprovalError("Objavljen tekst se ne menja revizijom.")
        if active(a) and a["state"] in WORKING + ("writing",):   # a second click never starts (and pays for) another one
            raise ApprovalError("Revizija ovog teksta je već u toku. Sačekaj da se vrati na odobravanje.")
        if a["state"] not in OPEN and not (a["state"] in WORKING and scope in ("full", "text")):
            raise ApprovalError("Revizija nije pokrenuta: tekst je u izradi. Sačekaj da stigne na odobravanje.")
        # between two steps she may decide at any stage, but a step that is running would overtake her request with its own
        # result (independent review of PR 47, point 7); the lock also keeps the next step waiting until this is recorded
        if a["state"] in WORKING and not c.execute("select pg_try_advisory_xact_lock(777001) ok").fetchone()["ok"]:
            raise ApprovalError("Revizija nije pokrenuta: Studio upravo radi na paketu. Pokušaj ponovo za nekoliko minuta.")
        if a["state"] == "revision":   # Dušan's own round has not started yet: hers takes its place
            if c.execute("select 1 from tasks where article_id = %s and kind = 'revision' and status = 'in_progress' limit 1",
                         [article_id]).fetchone():
                raise ApprovalError("Milica upravo piše novu verziju. Sačekaj da završi.")
            c.execute("""update tasks set status = 'cancelled', last_error = 'zamenjeno revizijom vlasnice' where article_id = %s
                         and kind = 'revision' and status = 'pending'""", [article_id])
        if scope in ("photos", "inline") and a["kind"] == "horoscope":
            raise ApprovalError("Horoskop nema posebnu reviziju fotografija; zameni ih u pregledu ili traži kompletnu reviziju.")
        h = c.execute("select article_publish_hash(%s) h", [a["current_version_id"]]).fetchone()["h"]
        c.execute("""insert into approvals(content_type, article_id, article_version_id, channel, content_hash, decision, comment, approver_id)
                     values ('article', %s, %s, 'website', %s, 'revision_requested', %s, %s)""",
                  [article_id, a["current_version_id"], h, comment, user["id"]])
        if a["state"] in ("approved", "scheduled"):
            c.execute("update publication_jobs set state = 'cancelled' where article_id = %s and state = 'pending'", [article_id])
            c.execute("""update approvals set valid = false, invalidated_reason = 'revision_requested', invalidated_at = now()
                         where article_id = %s and valid""", [article_id])
            c.execute("update articles set state = 'awaiting_approval' where id = %s", [article_id])
        if scope in ("full", "social"):   # new posts are coming: an approved one about the earlier text must not go out
            for s in c.execute("""select id from social_posts where article_id = %s and state in ('approved', 'scheduled')""",
                               [article_id]).fetchall():
                c.execute("update publication_jobs set state = 'cancelled' where social_post_id = %s and state = 'pending'", [s["id"]])
                c.execute("""update approvals set valid = false, invalidated_reason = 'revision_requested', invalidated_at = now()
                             where social_post_id = %s and valid""", [s["id"]])
                c.execute("update social_posts set state = 'awaiting_approval' where id = %s", [s["id"]])
        rec = {"id": str(uuid.uuid4()), "status": "running", "scope": scope, "comment": comment, "rounds": 0,
               "from_version_id": str(a["current_version_id"]), "requested_at": datetime.now(timezone.utc).isoformat()}
        # remarks and failures of the earlier round say nothing about the new one
        c.execute("""update articles set state = %s, meta = (meta - 'qc_note' - 'qc_warning' - 'qc_link_note' - 'stuck_reason'
                     - 'step_failures' - 'revision_review') || %s where id = %s""",
                  [{"photos": "visuals", "inline": "visuals", "social": "social_prep"}.get(scope, "revision"), Jsonb({"revision": rec}),
                   article_id])
        if a["kind"] == "article" and scope in ("full", "text"):
            brief = f"Revizija po zahtevu vlasnika: {comment}" if comment else FULL_BRIEF
            c.execute("""insert into tasks(agent_key, kind, category_id, brief, priority, article_id, topic_id, assigned_by)
                         values ('content_writer', 'revision', %s, %s, 1, %s, %s, 'owner')""",
                      [a["category_id"], Jsonb({"brief": brief}), article_id, a["topic_id"]])
        db.audit("user", str(user["id"]), "article.revision_requested", "article", article_id,
                 {"comment": comment, "scope": scope}, c)
    return {"scope": scope, "label": SCOPES[scope]}


def finish(article_id: str, conn=None) -> None:
    """The package is back with the owner: the request is closed and stays as a record."""
    db.exec("""update articles set meta = jsonb_set(meta, '{revision}', (meta->'revision') || jsonb_build_object(
                      'status', 'done', 'finished_at', now()::text, 'to_version_id', current_version_id::text))
               where id = %s and meta->'revision'->>'status' = 'running'""", [article_id], conn)


def stop(c, a: dict) -> str:
    """Inside a transaction, on a locked article in state 'revision': the revision that has not started writing is
    dropped and nothing is paid. The text stays as it is; an unfinished package goes on to its visuals, a finished one
    returns to the owner. Returns the new state."""
    from .publishing import ApprovalError
    if c.execute("""select 1 from tasks where article_id = %s and kind = 'revision' and status = 'in_progress' limit 1""",
                 [a["id"]]).fetchone():
        raise ApprovalError("Milica upravo piše novu verziju. Sačekaj da završi; prethodna verzija ostaje u istoriji.")
    c.execute("""update tasks set status = 'cancelled', last_error = 'revizija zaustavljena' where article_id = %s
                 and kind = 'revision' and status = 'pending'""", [a["id"]])
    whole = c.execute("select 1 from social_posts where article_id = %s and state <> 'rejected' limit 1", [a["id"]]).fetchone()
    state = "awaiting_approval" if whole or active(a) else "visuals"
    c.execute("update articles set state = %s where id = %s", [state, a["id"]])
    finish(a["id"], c)
    return state


def cancel(article_id: str, user: dict) -> dict:
    from .publishing import ApprovalError, NotFound
    with db.tx() as c:
        a = c.execute("select *, state::text state from articles where id = %s for update", [article_id]).fetchone()
        if not a:
            raise NotFound("Tekst ne postoji.")
        if a["state"] != "revision":
            raise ApprovalError("Nijedna revizija ne čeka na početak.")
        state = stop(c, a)
        db.audit("user", str(user["id"]), "article.revision_cancelled", "article", article_id, {"state": state}, c)
    return {"state": state}


# ------------------------------------------------------------------ price before the click
def _run_estimate(agent_key: str, calls: int, searches: int = 0, spare: int = 0) -> dict:
    """What `calls` runs of an agent usually cost (average of its last paid runs) and the most one is reserved for;
    `spare` more runs count only in the upper figure. The same limits as in runtime.run_agent (budget reservation)."""
    from ..agents.providers import max_billable_output, resolve_provider
    from ..agents.runtime import web_search_usd
    from . import budget
    ver = db.one("""select v.provider, v.model, v.max_output_tokens, length(v.instructions) chars, a.id agent_id from agents a
                    join agent_versions v on v.id = a.active_version_id where a.key = %s""", [agent_key])
    provider, simulated = resolve_provider(ver["provider"])
    if simulated:
        return {"usual": 0.0, "max": 0.0, "known": True}
    price = budget.price_for(ver["provider"], ver["model"])
    past = db.one("""select avg(actual_cost_eur) eur, max(input_tokens) tok from (
                       select actual_cost_eur, input_tokens from agent_runs where agent_id = %s and status = 'succeeded' and not is_test
                       order by created_at desc limit 10) x""", [ver["agent_id"]])
    in_tok = max(int(past["tok"] or 0), int(ver["chars"] or 0) // 3 + 8000)
    one = budget.estimate_text_cost(price, in_tok, max_billable_output(provider, ver["model"], ver["max_output_tokens"])) \
        + budget.usd_to_eur(web_search_usd(searches))
    usual = float(past["eur"]) if past["eur"] is not None else one / 2
    return {"usual": usual * calls, "max": max(one, usual) * (calls + spare), "known": price is not None}


def _images_estimate(article: dict, version: dict) -> float:
    """The most AI pictures one design run may make. A text about concrete products gets none."""
    from ..agents import handlers as h
    from . import budget, images
    level = budget.status()["level"]
    weekly = h._weekly_horoscope(article, version)
    if (article["kind"] != "article" and not weekly) or (article["kind"] == "article" and h._is_product_text(version)) \
            or not h._ai_ok(level) or h.resolve_provider("openai")[1]:
        return 0.0
    eur = 0.0
    for role, n in (("featured", 1), ("inline", h.MAX_SIGN_VISUALS if weekly else images.MAX_INLINE)):
        p = budget.price_for("openai", f"{h._ai_model(role)}:{h._ai_quality(role, level)}")
        eur += n * budget.usd_to_eur(float((p or {}).get("per_image_usd") or 0))
    return eur


def estimate(article_id: str) -> dict:
    """Per scope: what each agent usually costs and the upper figure, before anything is started. Free: reads records only."""
    from . import budget
    from .publishing import NotFound
    a = db.one("select * from articles where id = %s", [article_id])
    if not a:
        raise NotFound("Tekst ne postoji.")
    v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
    s = cfg()
    writer = "horoscope" if a["kind"] == "horoscope" else "content_writer"
    parts = {"text": {"label": "Tekst", **_run_estimate(writer, 1, s["max_searches"] if a["kind"] == "article" else 0, s["auto_rounds"])},
             "control": {"label": "Kontrola", **_run_estimate("quality_control", 1, 0, s["auto_rounds"])},
             "photos": {"label": "Fotografije", **_run_estimate("designer", 2)},
             "social": {"label": "Društvene mreže", **_run_estimate("social_media", 1)}}
    parts["photos"]["max"] += _images_estimate(a, v)
    uses = {"full": ("text", "control", "photos", "social"), "text": ("text", "control"), "photos": ("photos",),
            "inline": ("photos",), "social": ("social",)}
    out = []
    for key, label in SCOPES.items():
        if key in ("photos", "inline") and a["kind"] == "horoscope":
            continue
        rows = [{"key": k, "label": parts[k]["label"], "usual_eur": round(parts[k]["usual"], 3), "max_eur": round(parts[k]["max"], 3)}
                for k in uses[key]]
        out.append({"scope": key, "label": label, "parts": rows, "usual_eur": round(sum(r["usual_eur"] for r in rows), 2),
                    "max_eur": round(sum(r["max_eur"] for r in rows), 2), "price_known": all(parts[k]["known"] for k in uses[key])})
    st = budget.status()
    return {"scopes": out, "remaining_eur": round(st["remaining_eur"], 2), "auto_rounds": s["auto_rounds"]}
