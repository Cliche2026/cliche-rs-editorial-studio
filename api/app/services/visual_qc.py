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
from . import inline_art, photo_review, storage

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
    ok, unresolved, approval = [], list(status.get("unresolved") or []), []
    seen_hash: dict[str, str] = {}
    seen_d: list[tuple[int, str]] = []
    for a in rows:
        place = a["alt_text"] or a["placement"] or ("naslovna" if a["format"] == "web_featured" else "fotografija u tekstu")
        if a["format"] == "web_featured":
            place = "naslovna"
        if a["format"] == "web_embed":
            ok.append({"place": place, "how": "Instagram objava (ugrađena)"})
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
            unresolved.append({"place": place, "why": "; ".join(bad)})
            continue
        ok.append({"place": place, "how": ("Cliché AI" if a["origin"] == "ai_generated" else
                                           "stilizovana fotografija" if stylized else
                                           "tvoja fotografija" if photo_review.by_owner(a) else "fotografija izvora")})
        if a["third_party"]:
            approval.append({"place": place, "what": "potvrdi dozvolu za korišćenje" + (" i obradu" if stylized else "")})
    # one entry per place: a place this run left unresolved and the file check agree
    uniq, seen = [], set()
    for u in unresolved:
        k = (u.get("place"), u.get("why"))
        if k not in seen:
            seen.add(k)
            uniq.append(u)
    out = {"ok": ok, "unresolved": uniq, "approval": approval, "checked_at": datetime.now(timezone.utc).isoformat()}
    out["summary"] = (f"Ninina provera: {len(ok)} u redu" + (f", NEREŠENO {len(uniq)}: " + "; ".join(
        f"„{u['place']}“ ({u['why']})" for u in uniq[:4]) if uniq else ", ništa nerešeno")
        + (f"; {len(approval)} čeka tvoju potvrdu prava" if approval else "") + ".")
    return out


def save(article_id: str, qc: dict, conn=None) -> None:
    import json
    db.exec("update articles set meta = meta || jsonb_build_object('visual_qc', %s::jsonb) where id = %s",
            [json.dumps(qc, ensure_ascii=False, default=str), article_id], conn)
