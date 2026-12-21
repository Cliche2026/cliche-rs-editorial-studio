"""Nina's cover from original product photos (owner 2026-12-21).

A text about products gets, as its featured photo, a magazine composition of 2–5 photos of its own products, each
taken from that product's page exactly as found. The rules the owner set:

* a real product is never generated or changed: every photo is only scaled DOWN and moved, never cropped, never
  enlarged, never retouched; its own background stays as it is (a white background is never taken for transparent and
  nothing is cut out);
* every part keeps where it came from and what was done to it, with the rights the owner recorded for its source in
  the brand library; unknown rights stay unknown and a composition without confirmed rights is never shown as cleared
  (approval asks for the owner's explicit confirmation, services/publishing.approve_article);
* no AI, no new service: Pillow only. The composition goes into the existing featured template (Canva or the internal
  renderer) as its one photo, so the template itself is unchanged.
"""
from __future__ import annotations

import io
from urllib.parse import urlsplit

from PIL import Image

from .. import db
from . import brand_library, images, photo_checks, renderer

MIN_PARTS, MAX_PARTS = 2, 5
SIZE = 1200                 # square, like the featured photo (the card shows it in its near-square panel)
MARGIN = 0.07               # palette mat around the parts: the card's panel crop (≈3 %) never reaches a product
GAP = 0.035
# rights states (brand_library.rights_state) under which a part may be used without the owner's extra confirmation
CLEARED = ("potvrdjeno", "uskoro_istice")
RIGHTS_TEXT = {"potvrdjeno": "potvrđena (zabeležila vlasnica)", "uskoro_istice": "potvrđena, uskoro ističu",
               "u_proveri": "u proveri", "nepoznato": "nepoznata", "isteklo": "istekla", "odbijeno": "odbijena"}
BACKGROUND = "originalna pozadina fotografije, nepromenjena (ništa nije isečeno ni uklonjeno)"


def rows_for(n: int) -> list[int]:
    """How many parts in each row: 2 → [2], 3 → [3], 4 → [2, 2], 5 → [3, 2]."""
    return {2: [2], 3: [3], 4: [2, 2], 5: [3, 2]}[n]


def layout_label(n: int) -> str:
    return {2: "dve kolone", 3: "tri kolone", 4: "mreža 2 × 2", 5: "tri gore, dve dole"}[n]


def source_rights(page_url: str, conn=None) -> dict:
    """The rights the owner recorded for the source of one page (brand library, PR 35): the source with the longest
    matching path on the page's host. Nothing found = nepoznato. Nina never writes these."""
    host = brand_library.host_of(page_url)
    path = urlsplit(page_url or "").path or "/"
    q = """select id, host, path_prefix, rights_status, rights from brand_sources where host = %s
           order by length(path_prefix) desc"""
    rows = (conn.execute(q, [host]).fetchall() if conn is not None else db.all(q, [host])) if host else []
    row = next((r for r in rows if not r["path_prefix"] or path.startswith(r["path_prefix"])), None)
    if not row:
        return {"state": "nepoznato", "label": RIGHTS_TEXT["nepoznato"], "source_id": None, "edit_restrictions": "",
                "note": "izvor nije u biblioteci brendova ili prava nisu upisana"}
    r = row["rights"] or {}
    state = brand_library.rights_state(row["rights_status"], r)
    return {"state": state, "label": RIGHTS_TEXT.get(state, state), "source_id": str(row["id"]),
            "edit_restrictions": str(r.get("edit_restrictions") or "").strip()[:300],
            "note": "prava zabeležena za ovaj izvor u biblioteci brendova"}


def eligible(rights: dict) -> tuple[bool, str]:
    """May this photo go into a composition at all? A refused source never; a source whose recorded terms limit
    editing never either (a composition re-arranges the photo, and the terms are text Studio can't judge)."""
    if rights["state"] in ("odbijeno", "isteklo"):
        return False, f"prava izvora: {rights['label']}"
    if rights.get("edit_restrictions"):
        return False, f"izvor ima zabeležena ograničenja izmene („{rights['edit_restrictions'][:80]}“)"
    return True, ""


def _fit(w: int, h: int, bw: int, bh: int) -> tuple[int, int, float]:
    """Whole photo inside the box, only ever made smaller (scale ≤ 1)."""
    s = min(bw / w, bh / h, 1.0)
    return max(1, int(w * s)), max(1, int(h * s)), s


def compose(photos: list[bytes], palette: str = "ivory", size: int = SIZE) -> tuple[bytes, list[dict]]:
    """The composition (JPEG) and, per photo in order, what was done to it. 2–5 photos."""
    n = len(photos)
    if not MIN_PARTS <= n <= MAX_PARTS:
        raise ValueError(f"kompozicija ima {MIN_PARTS}–{MAX_PARTS} delova, ne {n}")
    pal = renderer.PALETTES.get(palette or "ivory", renderer.PALETTES["ivory"])
    canvas = Image.new("RGB", (size, size), renderer._hex(pal["bg"]))
    m, g = int(size * MARGIN), int(size * GAP)
    rows = rows_for(n)
    row_h = (size - 2 * m - g * (len(rows) - 1)) // len(rows)
    opened = []
    for d in photos:
        im = Image.open(io.BytesIO(d))
        im.load()
        opened.append(im)
    # one height for every part (the lowest any of them may have in its place), so the parts read as one set; a part is
    # never enlarged to reach it, and one wide photo never shrinks the others below about half a row
    cells, k = [], 0
    for cols in rows:
        cell_w = (size - 2 * m - g * (cols - 1)) // cols
        cells += [cell_w] * cols
    common = max(min(_fit(*im.size, cw, row_h)[1] for im, cw in zip(opened, cells)), int(row_h * 0.55))
    placed, k = [], 0          # per row: (image, original size, placed size, scale)
    for cols in rows:
        row = []
        for img in opened[k:k + cols]:
            ow, oh = img.size
            s = min(common / oh, _fit(ow, oh, cells[k], row_h)[2])
            row.append((img, ow, oh, max(1, round(ow * s)), max(1, round(oh * s)), s))
            k += 1
        placed.append(row)
    # the set sits in the middle: rows centred across, the block of rows centred top to bottom, equal gaps
    heights = [max(p[4] for p in row) for row in placed]
    y = (size - sum(heights) - g * (len(rows) - 1)) // 2
    out = []
    for row, rh in zip(placed, heights):
        x = (size - sum(p[3] for p in row) - g * (len(row) - 1)) // 2
        for img, ow, oh, w, h, s in row:
            if img.mode != "RGB":
                img = images.flatten(img)
            if (w, h) != (ow, oh):
                img = img.resize((w, h), Image.LANCZOS)
            py = y + (rh - h) // 2
            canvas.paste(img, (x, py))
            out.append({"original_size": [ow, oh], "placed_size": [w, h], "position": [x, py], "scale": round(s, 3),
                        "cropped": False, "enlarged": False, "background": BACKGROUND, "retouched": False})
            x += w + g
        y += rh + g
    buf = io.BytesIO()
    canvas.save(buf, "JPEG", quality=90)
    return buf.getvalue(), out


def describe(parts: list[dict], processing: list[dict], palette: str, *, trial: bool = False) -> dict:
    """The record kept with the cover (visual_assets.composition): every part with its source, rights and processing."""
    full = [{**p, "processing": pr} for p, pr in zip(parts, processing)]
    unconfirmed = [p["product"] for p in full if p["rights"]["state"] not in CLEARED]
    return {"kind": "kompozicija", "trial": trial, "layout": layout_label(len(full)), "size": [SIZE, SIZE], "palette": palette,
            "parts": full, "rights_ok": not unconfirmed, "unconfirmed": unconfirmed,
            "card_note": ("U kartici naslovne kompozicija stoji u levom delu (oko 58 % širine) i seče se samo po rubu "
                          "pozadine; proizvodi su unutar margine."),
            "rights_note": ("Prava su potvrđena za sve delove." if not unconfirmed else
                            f"Prava nisu potvrđena za {len(unconfirmed)} od {len(full)} delova: {', '.join(unconfirmed)}. "
                            "Kompozicija nije odobrena za objavljivanje dok to ne potvrdiš pri odobravanju.")}


def part_of(c: dict, product: str, rights: dict) -> dict:
    """What is kept about one part (addresses with secrets masked)."""
    return {"product": product, "image_url": photo_checks.safe_url(c.get("image_url")) or "",
            "page_url": photo_checks.safe_url(c.get("page_url")) or "", "host": c.get("host") or brand_library.host_of(c.get("page_url") or ""),
            "publisher": c.get("publisher") or "", "credit": images.credit_for(c), "rights": rights}


def credit(desc: dict) -> str:
    names = list(dict.fromkeys(p["publisher"] or p["host"] for p in desc["parts"] if p["publisher"] or p["host"]))
    return "Foto: " + ", ".join(names) + "; kompozicija Cliché"


def license_text(desc: dict) -> str:
    lines = [f"Kompozicija Cliché od {len(desc['parts'])} tuđih fotografija ({desc['layout']}). Svaka fotografija je samo "
             "smanjena i postavljena na pozadinu Cliché palete: bez isecanja, uvećanja, retuša, AI-ja i uklanjanja pozadine."]
    for p in desc["parts"]:
        lines.append(f"• {p['product']}: izvor {p['page_url']}; prava: {p['rights']['label']}.")
    lines.append(desc["rights_note"] + " Navođenje izvora nije zamena za dozvolu.")
    return "\n".join(lines)
