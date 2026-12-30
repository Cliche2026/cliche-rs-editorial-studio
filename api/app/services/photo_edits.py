"""Owner 2026-12-29 (Nina V12): the record and the credit control of Nina's editorial processing of product photos.

* Nina plans a processing (original found, product protectable by a mask, source allows processing): a row 'ceka'
  with the original, its source, the product's identity, her prompt, model and settings and the estimate. Nothing paid.
* The owner sees the estimate per photo and for the article and starts the processing of the photos she picks (or,
  once she turns it on, Nina does it herself within the per-article maximum): one paid call per photo and place (the
  text and the cover are two formats, so two calls when both use the same photo), never repeated automatically; a photo of a product that was processed before (any text) is reused, free.
* Costs are counted from the tokens OpenAI reports, separately for text input, image input and image output.

Settings (Podešavanja → photo_edit, changeable without a new release):
  {"model": "gpt-image-2.6-sunburst", "quality": "medium", "article_max_eur": 0.5, "auto": false}
"""
from __future__ import annotations

import hashlib

from .. import db
from . import budget, storage

MODELS = ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare", "gpt-image-2.5-sunburst", "gpt-image-2.5-flare")
QUALITIES = ("low", "medium", "high")
DEFAULTS = {"model": "gpt-image-2.6-sunburst", "quality": "medium", "article_max_eur": 0.5, "auto": False}
INPUT_IMAGE_TOKENS_EST = 1600     # an input photo plus mask, for the estimate (the real tokens are charged afterwards)
PROMPT_TOKENS_EST = 400
STATE_LABEL = {"ceka": "čeka tvoje odobrenje obrade", "u_obradi": "u obradi", "obradjeno": "uspešno obrađeno",
               "neuspelo": "obrada nije prošla Ninu proveru", "odbaceno": "odbačeno"}


def settings() -> dict:
    s = {**DEFAULTS, **(db.setting("photo_edit", {}) or {})}
    if s["model"] not in MODELS:
        s["model"] = DEFAULTS["model"]
    if s["quality"] not in QUALITIES:
        s["quality"] = DEFAULTS["quality"]
    try:
        s["article_max_eur"] = max(0.0, float(s["article_max_eur"]))
    except (TypeError, ValueError):
        s["article_max_eur"] = DEFAULTS["article_max_eur"]
    s["auto"] = s.get("auto") is True
    return s


def estimate_eur(model: str, quality: str) -> float | None:
    """Price of one processing before it runs: the model's price per image at this quality (Budžet → Cene modela) plus
    the input photo and the prompt at the token prices. None: no price entered, so no paid call."""
    q = budget.price_for("openai", f"{model}:{quality}")
    if not (q and q.get("per_image_usd")):
        return None
    t = budget.price_for("openai", model) or {}
    usd = float(q["per_image_usd"])
    usd += INPUT_IMAGE_TOKENS_EST * float(t.get("image_input_per_m_usd") or t.get("input_per_m_usd") or 0) / 1_000_000
    usd += PROMPT_TOKENS_EST * float(t.get("input_per_m_usd") or 0) / 1_000_000
    return round(budget.usd_to_eur(usd), 4)


def cost_eur(model: str, usage: dict, fallback: float) -> tuple[float, dict]:
    """The real cost from OpenAI's usage: text input, image input and image output tokens, each at its own price."""
    t = budget.price_for("openai", model) or {}
    det_in = usage.get("input_tokens_details") or {}
    det_out = usage.get("output_tokens_details") or {}
    text_in = int(det_in.get("text_tokens") or 0)
    image_in = int(det_in.get("image_tokens") or 0)
    if not (text_in or image_in):
        text_in = int(usage.get("input_tokens") or 0)
    out = int(det_out.get("image_tokens") or usage.get("output_tokens") or 0)
    parts = {"text_input_tokens": text_in, "image_input_tokens": image_in, "image_output_tokens": out}
    if not (t and (text_in or image_in or out)):
        return fallback, parts
    usd = (text_in * float(t.get("input_per_m_usd") or 0)
           + image_in * float(t.get("image_input_per_m_usd") or t.get("input_per_m_usd") or 0)
           + out * float(t.get("output_per_m_usd") or 0)) / 1_000_000
    parts["usd"] = round(usd, 6)
    return round(budget.usd_to_eur(usd), 4), parts


def spent_eur(article_id: str) -> float:
    return float(db.val("""select coalesce(sum(coalesce(cost_eur, est_eur)), 0) from photo_edits
                           where article_id = %s and state in ('u_obradi', 'obradjeno', 'neuspelo')""", [article_id]) or 0)


def done_for(product: str, source_hash: str | None = None) -> dict | None:
    """A successful processing of this product (this very photo when source_hash), in any text: reused for free."""
    if source_hash:
        return db.one("""select * from photo_edits where source_hash = %s and lower(product) = lower(%s) and state = 'obradjeno'
                         and result_path is not null order by done_at desc limit 1""", [source_hash, product])
    return db.one("""select * from photo_edits where lower(product) = lower(%s) and state = 'obradjeno' and result_path is not null
                     and target = 'u_tekstu' order by done_at desc limit 1""", [product])


def queue(article_id: str, *, product: str, placement: str, sort: int, data: bytes, plan: dict, source: dict,
          identity: str, rights: dict, target: str = "u_tekstu", replaces: str | None = None) -> dict:
    """The planned processing of one photo (free). Returns {"row", "state": "ceka" | "obradjeno" (reuse) | "neuspelo"}:
    a photo of a product processed before is never paid again, one whose processing failed is not tried again."""
    h = hashlib.sha256(data).hexdigest()
    # reviewer 2026-12-29: one paid try per PHOTO (and place: text or cover), whatever the product is called
    old = db.one("""select * from photo_edits where source_hash = %s and target = %s
                    and state in ('obradjeno', 'neuspelo', 'u_obradi') order by created_at desc limit 1""", [h, target])
    if old:
        return {"row": old, "state": old["state"]}
    wait = db.one("""select * from photo_edits where article_id = %s and source_hash = %s and target = %s and state = 'ceka'
                     order by created_at limit 1""", [article_id, h, target])
    s = settings()
    est = estimate_eur(s["model"], s["quality"])
    if wait:
        db.exec("""update photo_edits set placement = %s, sort = %s, prompt = %s, scene = %s, family = %s, model = %s,
                   quality = %s, size = %s, est_eur = %s, replaces_asset_id = coalesce(%s, replaces_asset_id), qc = %s,
                   updated_at = now() where id = %s""", [placement, sort, plan["prompt"], plan["scene"], plan["family"], s["model"],
                                                         s["quality"], plan["size"], est or 0, replaces, db.Jsonb({"plan": plan}), wait["id"]])
        return {"row": db.one("select * from photo_edits where id = %s", [wait["id"]]), "state": "ceka"}
    path, _ = storage.save(f"assets/{article_id}/edit-src-{h[:24]}.jpg", data)
    row = db.one("""insert into photo_edits(article_id, product, target, placement, replaces_asset_id, sort, source_hash,
                    original_path, image_url, page_url, publisher, identity, rights, family, scene, prompt, model, quality,
                    size, est_eur, qc) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning *""",
                 [article_id, product, target, placement, replaces, sort, h, path, source.get("image_url") or "",
                  source.get("page_url") or "", source.get("publisher") or "", identity, db.Jsonb(rights or {}),
                  plan["family"], plan["scene"], plan["prompt"], s["model"], s["quality"], plan["size"], est or 0,
                  db.Jsonb({"plan": plan})])
    return {"row": row, "state": "ceka"}


STALE_MINUTES = 20


def recover_stale() -> int:
    """A processing left 'u_obradi' (server restart, crash after the call): marked failed with its estimate as cost,
    booked in the monthly budget at the estimate, never put back to wait (it may well have been paid) and never tried
    again by itself (reviewer 2026-12-29)."""
    rows = db.all("""with s as (select id, cost_eur as old_cost from photo_edits
                               where state = 'u_obradi' and updated_at < now() - make_interval(mins => %s) for update)
                     update photo_edits p set state = 'neuspelo', cost_eur = coalesce(p.cost_eur, p.est_eur), done_at = now(),
                     updated_at = now(), qc = coalesce(p.qc, '{}'::jsonb) || jsonb_build_object('why', jsonb_build_array(
                       'obrada je prekinuta (restart servera ili greška posle poziva); da li je plaćena nije poznato, '
                       || 'računa se po proceni i ne ponavlja se automatski'))
                     from s where p.id = s.id
                     returning p.id, p.model, p.quality, p.size, p.est_eur, s.old_cost""", [STALE_MINUTES])
    for r in rows:
        if r["old_cost"] is not None:   # its cost was already booked right after the call
            continue
        try:
            budget.record_cost(run_id=None, agent_key="designer", provider="openai", model=f"{r['model']}:{r['quality']}",
                               kind="image", units={"images": 1, "size": r["size"], "edit": True,
                                                      "billed_unknown": True, "recovered": str(r["id"])},
                               est=r["est_eur"], cost=r["est_eur"], is_test=False)
        except Exception:  # noqa: BLE001
            pass
    return len(rows)


def waiting(article_id: str, product: str = "", target: str | None = None) -> list[dict]:
    q = "select * from photo_edits where article_id = %s and state = 'ceka'"
    args: list = [article_id]
    if product:
        q += " and lower(product) = lower(%s)"
        args.append(product)
    if target:
        q += " and target = %s"
        args.append(target)
    return db.all(q + " order by target desc, sort, created_at", args)


def listed(article_id: str) -> dict:
    """What the Studio shows: every planned or done processing of the text, the estimate and the article's limit."""
    s = settings()
    recover_stale()
    rows = db.all("select * from photo_edits where article_id = %s and state <> 'odbaceno' order by target desc, sort, created_at",
                  [article_id])
    est_now = estimate_eur(s["model"], s["quality"])
    items = [{"id": str(r["id"]), "product": r["product"], "target": r["target"], "placement": r["placement"],
              "state": r["state"], "state_label": STATE_LABEL[r["state"]], "page_url": r["page_url"],
              "publisher": r["publisher"], "identity": r["identity"], "scene": r["scene"], "family": r["family"],
              "model": r["model"], "quality": r["quality"],
              "est_eur": float(est_now if r["state"] == "ceka" and est_now is not None else r["est_eur"] or 0),
              "cost_eur": float(r["cost_eur"]) if r["cost_eur"] is not None else None,
              "qc": r["qc"], "rights": (r["rights"] or {}).get("source_state") or "", "original_path": r["original_path"],
              "result_path": r["result_path"]} for r in rows]
    spent = spent_eur(article_id)
    return {"items": items, "settings": s, "estimate_one_eur": est_now, "spent_eur": round(spent, 4),
            "left_eur": round(max(0.0, s["article_max_eur"] - spent), 4),
            "waiting_eur": round(sum(i["est_eur"] for i in items if i["state"] == "ceka"), 4)}
