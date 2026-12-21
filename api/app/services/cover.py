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
# Owner's review of PR 37 (2026-12-21, point 1): what the brand library records is the rights of a SOURCE (a site or a
# section of it), never a permission for one photo, for the portal or for a composition. So no part of a composition is
# ever shown as cleared from the library: each one stays "not confirmed" until the owner checks the real permission and
# confirms it at approval. The source's record is shown only as information, and only the source of the product's OWN
# brand counts (several brands can sit on one domain: a shop, a group site).
PART_STATE = "nepotvrdjeno"
PART_LABEL = "nije potvrđeno za ovu fotografiju, portal i kompoziciju"
SOURCE_TEXT = {"potvrdjeno": "izvor ima zabeležena prava", "uskoro_istice": "izvor ima zabeležena prava koja uskoro ističu",
               "u_proveri": "prava izvora su u proveri", "nepoznato": "prava izvora nisu upisana",
               "isteklo": "prava izvora su istekla", "odbijeno": "izvor je odbijen"}
BACKGROUND = "originalna pozadina fotografije, nepromenjena (ništa nije isečeno ni uklonjeno)"


def rows_for(n: int) -> list[int]:
    """How many parts in each row: 2 → [2], 3 → [3], 4 → [2, 2], 5 → [3, 2]."""
    return {2: [2], 3: [3], 4: [2, 2], 5: [3, 2]}[n]


def layout_label(n: int) -> str:
    return {2: "dve kolone", 3: "tri kolone", 4: "mreža 2 × 2", 5: "tri gore, dve dole"}[n]


def source_rights(page_url: str, brand: str = "", conn=None) -> dict:
    """A part's rights: ALWAYS not confirmed (see PART_STATE). Added as information: what the owner recorded for the
    source of this page in the brand library — the source of the product's own brand with the longest matching path on
    the page's host. A source of another brand on the same host is never used for this one."""
    out = {"state": PART_STATE, "label": PART_LABEL, "source_id": None, "source_state": "nepoznato",
           "source_label": "izvor ovog brenda nije u biblioteci", "edit_restrictions": "", "other_brands_on_host": 0,
           "note": ("Biblioteka beleži prava izvora, ne dozvolu za ovu fotografiju, portal i kompoziciju: "
                    "stvarnu dozvolu proverava vlasnica.")}
    host = brand_library.host_of(page_url)
    if not host:
        return out
    path = urlsplit(page_url or "").path or "/"
    q = """select s.id, s.path_prefix, s.rights_status, s.rights, b.norm_name, b.alias_norms from brand_sources s
           join brands b on b.id = s.brand_id where s.host = %s order by length(s.path_prefix) desc"""
    rows = conn.execute(q, [host]).fetchall() if conn is not None else db.all(q, [host])
    bn = brand_library.norm(brand) if brand else ""
    mine = [r for r in rows if bn and (r["norm_name"] == bn or bn in (r["alias_norms"] or []))]
    out["other_brands_on_host"] = len({r["norm_name"] for r in rows} - ({r["norm_name"] for r in mine}))
    row = next((r for r in mine if not r["path_prefix"] or path.startswith(r["path_prefix"])), None)
    if not row:
        return out
    r = row["rights"] or {}
    st = brand_library.rights_state(row["rights_status"], r)
    out.update({"source_id": str(row["id"]), "source_state": st, "source_label": SOURCE_TEXT.get(st, st),
                "edit_restrictions": str(r.get("edit_restrictions") or "").strip()[:300]})
    return out


def eligible(rights: dict) -> tuple[bool, str]:
    """May this photo go into a composition at all? Never from a source of its own brand that the owner refused or whose
    permission expired, nor from one whose recorded terms limit editing (a composition re-arranges the photo, and those
    terms are text Studio can't judge)."""
    if rights.get("source_state") in ("odbijeno", "isteklo"):
        return False, rights["source_label"]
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
    unconfirmed = [p["product"] for p in full]   # never cleared by the library (owner's review, point 1)
    return {"kind": "kompozicija", "trial": trial, "layout": layout_label(len(full)), "size": [SIZE, SIZE], "palette": palette,
            "parts": full, "rights_ok": not unconfirmed, "unconfirmed": unconfirmed,
            "card_note": ("U kartici naslovne kompozicija stoji u levom delu (oko 58 % širine) i seče se samo po rubu "
                          "pozadine; proizvodi su unutar margine."),
            "rights_note": (f"Dozvola nije potvrđena ni za jedan od {len(full)} delova (za konkretnu fotografiju, portal i "
                            "kompoziciju). Kompozicija nije odobrena za objavljivanje dok ne proveriš stvarne dozvole i to "
                            "ne potvrdiš pri odobravanju.")}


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
        lines.append(f"• {p['product']}: izvor {p['page_url']}; dozvola: {p['rights']['label']} "
                     f"(biblioteka: {p['rights']['source_label']}).")
    lines.append(desc["rights_note"] + " Navođenje izvora nije zamena za dozvolu.")
    return "\n".join(lines)
