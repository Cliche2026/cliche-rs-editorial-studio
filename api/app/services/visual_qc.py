"""Nina's own check of an article's visuals before it goes to the owner (owner 2026-12-29).

Free: it reads the saved files and the database only (no AI call, no network). For every photo on the portal (the
cover and the photos in the text) it looks at:

* quality and resolution: size, format, sharpness (inline_art.quality);
* the catalogue look: a product alone on a white or plain background is never a finished editorial photo;
* the product: a photo of someone else whose identity Nina did not confirm (an owner's link she did not confirm);
* its place: a photo after a section that is no longer in the text;
* rights: someone else's photo, and a stylized one, wait for her confirmation at approval (that is a step of hers,
  listed apart, not a fault); Cliché's own AI pictures need none;
* duplicates: the same file, or the same picture in another size (a small perceptual hash).

The result keeps solved and unsolved places apart ("ok", "unresolved", "approval"), so a revision whose problem was not
solved is never shown as finished.
"""
from __future__ import annotations

import io
import json as _json
from datetime import datetime, timezone

from PIL import Image

from .. import db
from . import images, inline_art, photo_review, storage

DUP_BITS = 6          # perceptual hashes closer than this: the same picture


def _dhash(data: bytes) -> int | None:
    try:
        im = Image.open(io.BytesIO(data)).convert("L").resize((9, 8))
    except Exception:  # noqa: BLE001
        return None
    px = list(im.getdata())
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (px[y * 9 + x] > px[y * 9 + x + 1])
    return bits


def check(article_id: str, version: dict, status: dict | None = None, art: str = "") -> dict:
    """{"ok": [...], "unresolved": [...], "approval": [...], "summary": str}. status: what this run did per place
    ({"ok": [{"place", "how"}], "unresolved": [{"place", "why"}]}), merged with what the files show."""
    status = status or {}
    rows = db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                     and format in ('web_featured', 'web_inline', 'web_embed') order by is_primary desc, sort, created_at""",
                  [article_id])
    heads = photo_review.headings(version.get("body_md"))
    products = photo_review.product_labels(version)
    ok, unresolved, approval = [], list(status.get("unresolved") or []), []
    seen_hash: dict[str, str] = {}
    seen_d: list[tuple[int, str]] = []
    for a in rows:
        place = a["alt_text"] or a["placement"] or ("naslovna" if a["format"] == "web_featured" else "fotografija u tekstu")
        if a["format"] == "web_featured":
            place = "naslovna"
        if a["format"] == "web_embed":
            ok.append({"place": place, "how": "Instagram objava (ugrađena)", "kind": "proizvod",
                       "product": photo_review._shows(f"{a['alt_text']} {a['caption'] or ''} {a['placement'] or ''}", products)})
            continue
        bad = []
        try:
            data = storage.read(a["storage_path"])
        except Exception:  # noqa: BLE001
            unresolved.append({"place": place, "why": "datoteka fotografije ne postoji"})
            continue
        stylized = bool(a.get("composition"))
        if a["format"] == "web_inline" and not photo_review.by_owner(a):
            good, why = inline_art.quality(data, stylized=True)
            if not good:
                bad += why
            if photo_review.catalogue(a, art):
                bad.append("kataloški izgled (proizvod na beloj ili jednobojnoj pozadini)")
        if (a.get("render_report") or {}).get("identity") == "nepotvrdjen":
            bad.append("nije potvrđeno da fotografija prikazuje baš taj proizvod")
        if a["format"] == "web_inline" and a["placement"] and photo_review._section_gone(a["placement"], heads):
            bad.append(f"odeljak „{a['placement']}“ više nije u tekstu")
        if a["content_hash"] in seen_hash:
            bad.append(f"duplikat fotografije „{seen_hash[a['content_hash']]}“")
        else:
            seen_hash[a["content_hash"]] = place
            d = _dhash(data)
            if d is not None:
                twin = next((p for x, p in seen_d if bin(x ^ d).count("1") < DUP_BITS), None)
                if twin:
                    bad.append(f"ista slika kao „{twin}“")
                seen_d.append((d, place))
        if bad:
            unresolved.append({"place": place, "kind": "problem", "why": "; ".join(bad)})
            continue
        ai = a["origin"] in ("ai_generated", "placeholder")
        kind = ("naslovna" if a["format"] == "web_featured" else "atmosfera" if ai else "obrada" if stylized else
                "tvoja" if photo_review.by_owner(a) else "proizvod")
        ok.append({"place": place, "kind": kind, "how": {"atmosfera": "AI ilustracija atmosfere (ne prikazuje proizvod)",
                                                       "obrada": "uspešno stilizovan proizvod (editorial obrada)",
                                                       "tvoja": "tvoja fotografija", "proizvod": "originalna editorial fotografija proizvoda",
                                                       "naslovna": "naslovna"}[kind],
                   "section": a["placement"] or "",
                   "product": "" if ai else photo_review._shows(f"{a['alt_text']} {a['caption'] or ''}", products)})
        if a["third_party"]:
            approval.append({"place": place, "what": "potvrdi dozvolu za korišćenje" + (" i obradu" if stylized else "")})
    # owner 2026-12-29 (V12): an AI illustration is never a solved photo of a product. Every product that has its own
    # section in the text needs a real photo of it (as it is, processed, the brand's post, or hers); else it is unresolved
    # owner 2026-12-29 (V12): Nina's processings that wait for the owner or did not pass her comparison are their own kinds
    for e in db.all("""select id, product, state, qc, est_eur, target from photo_edits where article_id = %s
                       and state in ('ceka', 'neuspelo', 'u_obradi') order by sort""", [article_id]):
        if e["state"] == "neuspelo" and db.val("""select 1 from photo_edits where article_id = %s and lower(product) = lower(%s)
                                                 and state = 'obradjeno'""", [article_id, e["product"]]):
            continue
        place = "naslovna" if e["target"] == "naslovna" else e["product"]
        if e["state"] == "neuspelo":
            unresolved.append({"place": place, "product": e["product"], "kind": "neuspela_obrada", "edit_id": str(e["id"]),
                               "why": "editorial obrada nije prošla Ninu proveru (" + "; ".join((e["qc"] or {}).get("why") or [])[:160]
                                      + "); ne prikazuje se i ne ponavlja automatski"})
        elif e["state"] == "u_obradi":
            unresolved.append({"place": place, "product": e["product"], "kind": "ceka_obradu", "edit_id": str(e["id"]),
                               "why": "editorial obrada je upravo u toku"})
        else:
            unresolved.append({"place": place, "product": e["product"], "kind": "ceka_obradu", "edit_id": str(e["id"]),
                               "why": f"originalna fotografija čeka editorial obradu (procena {float(e['est_eur'] or 0):.2f} €; pokrećeš ti)"})
    shown = {o["product"] for o in ok if o.get("product") and o["kind"] in ("proizvod", "obrada", "tvoja")}
    for label, name in products:
        own_section = any(name and name in images._fold(hd) for hd in heads)
        if own_section and label not in shown and not any(u.get("product") == label for u in unresolved):
            atm = any(o["kind"] == "atmosfera" and name in images._fold(o.get("section") or "") for o in ok)
            unresolved.append({"place": label, "product": label, "kind": "nema_fotografije",
                               "why": "nije pronađena odgovarajuća fotografija stvarnog proizvoda (preskočeno, bez troška)"
                                      + (" (stoji samo AI ilustracija atmosfere)" if atm else "")})
    # one entry per place: a place this run left unresolved and the file check agree; a product whose processing waits or
    # failed is reported as that, not also as "not found"
    special = {u.get("product") for u in unresolved if u.get("kind") in ("ceka_obradu", "neuspela_obrada") and u.get("product")}
    unresolved = [u for u in unresolved if not (u.get("product") in special and u.get("kind") not in ("ceka_obradu", "neuspela_obrada"))]
    uniq, seen = [], set()
    for u in unresolved:
        k = (u.get("place"), u.get("kind") if u.get("kind") in ("ceka_obradu", "neuspela_obrada") else u.get("why"))
        if k not in seen:
            seen.add(k)
            uniq.append(u)
    out = {"ok": ok, "unresolved": uniq, "approval": approval, "checked_at": datetime.now(timezone.utc).isoformat()}
    n = {k: sum(1 for o in ok if o["kind"] == k) for k in ("proizvod", "obrada", "tvoja", "atmosfera")}
    kinds = {k: sum(1 for u in uniq if u.get("kind") == k) for k in ("ceka_obradu", "neuspela_obrada", "nema_fotografije")}
    out["counts"] = {**n, "nereseno": len(uniq), **kinds, "ceka_prava": len(approval)}
    out["all_solved"] = not uniq and not approval
    parts = [f"originalni editorial {n['proizvod'] + n['tvoja']}", f"uspešno stilizovano {n['obrada']}"]
    if n["atmosfera"]:
        parts.append(f"atmosfera (AI, nije proizvod) {n['atmosfera']}")
    if approval:
        parts.append(f"čeka potvrdu prava {len(approval)}")
    if kinds["ceka_obradu"]:
        parts.append(f"čeka obradu {kinds['ceka_obradu']}")
    if kinds["neuspela_obrada"]:
        parts.append(f"neuspela obrada {kinds['neuspela_obrada']}")
    if kinds["nema_fotografije"]:
        parts.append(f"bez pronađene fotografije {kinds['nema_fotografije']}")
    out["summary"] = ("Ninina provera: " + ", ".join(parts)
                      + (f"; NEREŠENO {len(uniq)}: " + "; ".join(f"„{u['place']}“ ({u['why']})" for u in uniq[:4]) if uniq
                         else ("; sve rešeno" if not approval else "; rešeno, čeka tvoju potvrdu prava"))
                      + ".")
    return out


def save(article_id: str, qc: dict, conn=None) -> None:
    import json
    db.exec("update articles set meta = meta || jsonb_build_object('visual_qc', %s::jsonb) where id = %s",
            [json.dumps(qc, ensure_ascii=False, default=str), article_id], conn)
