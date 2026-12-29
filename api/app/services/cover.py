"""Nina's cover from original photos (owner 2026-12-21, new look 2026-12-22).

A text about products gets, as its portal cover, a clean 1600 × 900 photographic visual with no title, category or
text on it (services/cover_art draws it): the topic's editorial photo when a good one exists, otherwise a composition
of up to 5 of its own product photos (P1 warm studio, P2 thematic, P3 mosaic), or one dominant product. The rules:

* a real product is never generated, enlarged, retouched, recoloured or reshaped; its logo, name and label stay;
* every part keeps where it came from, its rights and exactly what was done to it (cut from a plain background,
  shadow, reflection, an empty margin trimmed, an ambience cropped to fill);
* rights are never cleared here: the brand library's record of a SOURCE is only information, and the owner confirms
  the real permission for this photo, the portal and this processing at approval (services/publishing.approve_article);
* no AI, no new service: Pillow only; an unconfirmed composition is never sent to Canva (agents/handlers._render_asset).
"""
from __future__ import annotations

from urllib.parse import urlsplit


from .. import db
from . import brand_library, cover_art, images, photo_checks

MIN_PARTS, MAX_PARTS = 1, 5
# Owner's review of PR 37 (2026-12-21, point 1): what the brand library records is the rights of a SOURCE (a site or a
# section of it), never a permission for one photo, for the portal or for a composition. So no part of a composition is
# ever shown as cleared from the library: each one stays "not confirmed" until the owner checks the real permission and
# confirms it at approval. The source's record is shown only as information, and only the source of the product's OWN
# brand counts (several brands can sit on one domain: a shop, a group site).
PART_STATE = "nepotvrdjeno"
PART_LABEL = "nije potvrđeno za ovu fotografiju, portal i ovu obradu"
SOURCE_TEXT = {"potvrdjeno": "izvor ima zabeležena prava", "uskoro_istice": "izvor ima zabeležena prava koja uskoro ističu",
               "u_proveri": "prava izvora su u proveri", "nepoznato": "prava izvora nisu upisana",
               "isteklo": "prava izvora su istekla", "odbijeno": "izvor je odbijen"}


def refused_on_host(page_url: str) -> str:
    """PR 64 review: without a product (no brand to match) a photo from a host where ANY recorded source covering this
    path is refused or expired is not used either. Returns that state ("odbijeno"/"isteklo") or ""."""
    host = brand_library.host_of(page_url)
    if not host:
        return ""
    path = urlsplit(page_url or "").path or "/"
    for r in db.all("select path_prefix, rights_status, rights from brand_sources where host = %s", [host]):
        if not r["path_prefix"] or path.startswith(r["path_prefix"]):
            st = brand_library.rights_state(r["rights_status"], r["rights"] or {})
            if st in ("odbijeno", "isteklo"):
                return st
    return ""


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


def build(entries: list[tuple[bytes, dict]], *, theme: str = "", category: str = "", key: str = "",
          requested: str = "auto", editorial: tuple[bytes, dict] | None = None, trial: bool = False) -> tuple[bytes, dict]:
    """The cover (JPEG 1600 × 900) and its record, from (photo, part) pairs already checked with eligible(). The
    editorial photo, when given, wins in the automatic choice if it is good enough to fill the cover by itself."""
    return variants(entries, theme=theme, category=category, key=key, styles=(requested,), editorial=editorial, trial=trial)[0][1:]


def variants(entries: list[tuple[bytes, dict]], *, theme: str = "", category: str = "", key: str = "",
             styles: tuple[str, ...] = ("auto",), editorial: tuple[bytes, dict] | None = None,
             trial: bool = False) -> list[tuple[str, bytes, dict]]:
    """One cover per asked style (the photos are prepared once): [(asked, JPEG, record)]. An asked style that ends up
    the same as an earlier one (P1/P2 not possible → P3) is not repeated."""
    parts = [cover_art.prepare(d, p.get("product") or "") for d, p in entries]
    ed = cover_art.prepare(editorial[0], editorial[1].get("product") or "", cut=False) if editorial else None
    out, made = [], set()
    for st in styles:
        img, processing, info = cover_art.render(parts, theme=theme, category=category, key=key, requested=st, editorial=ed)
        if info["style"] in made:
            continue
        made.add(info["style"])
        used = [editorial[1]] if info["style"] == "foto" else [entries[i][1] for i in info["used"]]
        out.append((st, img, describe(used, processing, info, trial=trial)))
    return out


def describe(parts: list[dict], processing: list[dict], info: dict, *, trial: bool = False) -> dict:
    """The record kept with the cover (visual_assets.composition): every part with its source, rights and processing."""
    if len(parts) != len(processing) or any(pr.get("part_index", i) != i for i, pr in enumerate(processing)):
        raise ValueError("zapis obrade ne odgovara delovima naslovne")   # never a product with another one's record
    full = [{**p, "processing": pr} for p, pr in zip(parts, processing)]
    unconfirmed = [p["product"] for p in full]   # never cleared by the library (owner's review of PR 37, point 1)
    n = len(full)
    return {"kind": "naslovna", "trial": trial, "style": info["style"], "style_label": info["style_label"],
            "style_why": info.get("why", ""), "arrangement": info.get("arrangement", ""), "palette": info.get("palette", ""),
            "layout": info["style_label"] + (f", {n} {'proizvod' if n == 1 else 'proizvoda'}" if info["style"] != "foto" else ""),
            "size": [cover_art.W, cover_art.H], "clean": True, "parts": full, "rights_ok": not unconfirmed,
            "unconfirmed": unconfirmed, "processing_note": cover_art.processing_summary(processing),
            "card_note": "Naslovna za portal je čist vizual 1600 × 900, bez naslova, kategorije i teksta preko fotografije.",
            "rights_note": (f"Dozvola nije potvrđena ni za {'jednu fotografiju' if n == 1 else f'jedan od {n} delova'} (za "
                            "konkretnu fotografiju, portal i ovu obradu). Naslovna nije odobrena za objavljivanje dok ne "
                            "proveriš stvarne dozvole i to ne potvrdiš pri odobravanju.")}


def part_of(c: dict, product: str, rights: dict) -> dict:
    """What is kept about one part (addresses with secrets masked)."""
    return {"product": product, "image_url": photo_checks.safe_url(c.get("image_url")) or "",
            "page_url": photo_checks.safe_url(c.get("page_url")) or "", "host": c.get("host") or brand_library.host_of(c.get("page_url") or ""),
            "publisher": c.get("publisher") or "", "credit": images.credit_for(c), "rights": rights}


def credit(desc: dict) -> str:
    names = list(dict.fromkeys(p["publisher"] or p["host"] for p in desc["parts"] if p["publisher"] or p["host"]))
    return "Foto: " + ", ".join(names) + ("" if desc.get("style") == "foto" else "; kompozicija Cliché")


def license_text(desc: dict) -> str:
    n = len(desc["parts"])
    lines = [f"Naslovna Cliché ({desc['layout']}) od {n} {'tuđe fotografije' if n == 1 else 'tuđih fotografija'}. "
             + desc["processing_note"]]
    for p in desc["parts"]:
        lines.append(f"• {p['product']}: izvor {p['page_url']}; dozvola: {p['rights']['label']} "
                     f"(biblioteka: {p['rights']['source_label']}).")
    lines.append(desc["rights_note"] + " Navođenje izvora nije zamena za dozvolu.")
    return "\n".join(lines)
