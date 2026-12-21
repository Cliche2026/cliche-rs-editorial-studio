"""Nina's photo test (owner 2026-12-17): "Testiraj pronalaženje fotografija" on one existing article.

It shows what Nina's search for original product photos finds for an article as it stands, using the text and the
product links Milica already checked, and it changes nothing:

* no text, photo, visual or social post is written or replaced; no other agent runs; nothing is published;
* no AI call at all (so no paid call and no AI image): photos are therefore UNVERIFIED candidates — only Nina's paid
  look at the previews (in production) can confirm the exact product; the test only says whether the product name
  appears in the photo's description, file name or page title;
* pages and photos are read exactly as in production (services/webget, public internet only, size limits); a site that
  refuses (403, a "checking your browser" page, a CAPTCHA) is reported, never retried or worked around.

The result is kept as a JSON file (tests/photo/<article>.json) so the owner can open the last test again; it holds
small previews (base64 JPEG) of the candidates.
"""
from __future__ import annotations

import base64
import io
import json
import re
import threading
import uuid
from datetime import datetime, timezone

from PIL import Image

from .. import db
from . import (brand_library, brand_store, cover, images, page_images, photo_checks, product_match, product_sources, renderer,
               storage)

MAX_PRODUCTS = 8
PER_PRODUCT = 5          # photos taken from one product page, as in production (product_candidates limit)
MAX_REJECTED = 16        # rejected photos listed per product
MAX_LIMITED = 4          # relevant photos under the size standard listed per product (leads, never used)
PREVIEW_PX = 480        # whole photo in the test report (shown uncropped, larger on click)
LABEL = "Nepotvrđen kandidat"
RELEVANCE_LABEL = {   # PR 34 review: technical soundness is never shown as editorial relevance
    "relevantan": "Relevantan kandidat: opis, ime fajla, kartica ili podaci proizvoda imenuju baš ovaj proizvod (nije vizuelna potvrda)",
    "potencijalni": "Potencijalni kandidat: na stranici proizvoda, ali sama fotografija nema sopstvenu identifikaciju",
    "tehnicki": "Tehnički ispravna fotografija; relevantnost za ovaj proizvod nije potvrđena",
    "pogresan": "Dokazano drugi proizvod ili varijanta"}   # no visual check in the test: never shown as a confirmed original
# limits that keep the test light on the 4 GB server (owner's check 2026-12-17)
WORKERS = 2              # products read at the same time
REQUEST_TIMEOUT = 15     # seconds per page or photo
DEADLINE = 120           # seconds for the whole test; what is left after it is reported as skipped
MAX_TEST_BYTES = 120_000_000   # downloaded in one test (pages + photos); then the remaining photos are skipped
_running: set[str] = set()
_lock = threading.Lock()


MAX_REQUESTS = 48       # network requests in one test: robots.txt, sitemaps, pages and photos together


def _Budget() -> product_sources.Budget:
    """Requests, bytes and time for one whole test, shared by its workers (product_sources.Budget)."""
    return product_sources.Budget(requests=MAX_REQUESTS, max_bytes=MAX_TEST_BYTES, seconds=DEADLINE,
                                  per_request=REQUEST_TIMEOUT)


class Busy(Exception):
    pass


def _path(article_id: str) -> str:
    return f"tests/photo/{article_id}.json"


def valid_id(article_id: str) -> bool:
    try:
        return str(uuid.UUID(article_id)) == article_id.lower()
    except (ValueError, AttributeError):
        return False


def last(article_id: str) -> dict | None:
    if not valid_id(article_id):   # the id becomes a file name: only a real UUID
        return None
    p = storage.resolve(_path(article_id))
    return json.loads(p.read_text()) if p else None


LICENSE_KEYS = re.compile(r'"(license|copyrightNotice|copyrightHolder|creditText|acquireLicensePage)"\s*:\s*"([^"]{2,200})"')
META_COPYRIGHT = re.compile(r'<meta[^>]+name=["\'](?:copyright|dcterms\.rights|rights)["\'][^>]*content=["\']([^"\']{2,200})', re.I)


RIGHTS_NOTE = ("Fotografija je pronađena na navedenom izvoru. Vlasnik autorskih prava i dozvola za ponovno objavljivanje "
               "nisu automatski potvrđeni. Potrebno je proveriti uslove korišćenja.")


def _rights(text: str, page_url: str, kind: str = "") -> dict:
    """What one candidate's own page says about rights. Nothing here grants a right or names an owner: the kind of
    site says where the photo was found, not who owns it."""
    found = [f"{k}: {v}" for k, v in LICENSE_KEYS.findall(text)][:3] + [f"copyright: {m}" for m in META_COPYRIGHT.findall(text)][:2]
    return {"kind": product_sources.KIND_LABEL.get(kind, kind or "izvor"), "page_url": page_url, "note": RIGHTS_NOTE,
            "page_says": found}


def _measure_and_preview(data: bytes) -> tuple[int, int, str]:
    """(width, height, preview) with the same checks as production (a real image, not too large, at least MIN_WIDTH),
    but without decoding the full photo: JPEGs are decoded at a reduced size (draft), so a 60 MP photo needs a few MB."""
    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size
    except Exception as e:  # noqa: BLE001
        raise images.ImageRejected(f"nije ispravna slika: {str(e)[:80]}") from e
    if w * h > images.MAX_PIXELS:
        raise images.ImageRejected(f"slika je prevelika ({w}x{h})")
    if w < images.MIN_WIDTH:
        raise images.ImageRejected(f"slika je premala ({w}x{h}); najmanje {images.MIN_WIDTH} px širine")
    try:
        img.draft("RGB", (PREVIEW_PX, PREVIEW_PX))
        img = img.convert("RGB")
        img.thumbnail((PREVIEW_PX, PREVIEW_PX * 2))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=70)
    except Exception as e:  # noqa: BLE001
        raise images.ImageRejected(f"nije ispravna slika: {str(e)[:80]}") from e
    return w, h, "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


def _scrub(x):
    """The report as it may be stored and shown: every address (values AND keys) with its secret parts masked — query
    parameters, path tokens, user/password — and bare tokens in messages (PR 35, third review, point 5)."""
    if isinstance(x, dict):
        return {(_scrub(k) if isinstance(k, str) else k): (v if k == "preview" else _scrub(v)) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_scrub(v) for v in x]
    if isinstance(x, str) and not x.startswith("data:"):
        return photo_checks.scrub_text(x)
    return x


def _limited(r: dict) -> dict:
    return {"image_url": r["image_url"], "page_url": r["page_url"], "reason": r["reason"], "width": r.get("width"),
            "height": r.get("height"), "match": r.get("match", ""), "match_label": product_match.LEVEL_LABEL.get(r.get("match", ""), ""),
            "match_reason": r.get("match_reason", ""), "found_via": r.get("found_via", ""), "image_host": r.get("image_host", ""),
            "source_host": r.get("source_host", ""), "formats": r.get("formats") or {}, "preview": r.get("preview"),
            "label": "Ograničena rezolucija"}


TRIAL_PX = 1000          # the copy of a candidate kept for the trial cover (never stored; scaled down, never up)


def _trial_copy(data: bytes) -> bytes | None:
    """A smaller JPEG of the whole photo for the trial cover, decoded at a reduced size like the preview."""
    try:
        img = Image.open(io.BytesIO(data))
        img.draft("RGB", (TRIAL_PX, TRIAL_PX))
        img = images.flatten(img)
        img.thumbnail((TRIAL_PX, TRIAL_PX))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=88)
        return out.getvalue()
    except Exception:  # noqa: BLE001 - the candidate stays; it just can't be part of the trial cover
        return None


def _prepare(c: dict, data: bytes) -> None:
    c["width"], c["height"], c["preview"] = _measure_and_preview(data)
    c["trial"] = _trial_copy(data)


def _rights_hook(rights: dict):
    def on_page(url: str, final: str, html: str, kind: str, ranked: list[dict]) -> None:
        rights[final] = _rights(html, final, kind)
    return on_page


# ------------------------------------------------------------------ one product
def _check_product(prod: dict, slot: dict | None, v: dict, media: set[str], budget: product_sources.Budget | None = None,
                   search: "product_sources.ProductSearch | None" = None, rights: dict | None = None) -> dict:
    """The same search production makes (product_sources: Milica's link, then official fallbacks, every photo
    downloaded and checked), with every page, photo and refusal reported. search = this product's finished search
    (search_many); without it the product is searched alone with the whole budget."""
    label = f"{prod.get('brand', '')} {prod.get('name', '')}".strip()
    place = (slot or {}).get("after_heading") or ""
    out = {"product": label, "brand": prod.get("brand") or "", "name": prod.get("name") or "", "url": prod.get("url"),
           "heading": place[1:].strip() if place.startswith("¶") else place, "placement_kind": "pasus" if place.startswith("¶") else
           ("podnaslov" if place else ""), "pages": [], "candidates": [], "rejected": [], "reason": "",
           "link_note": product_sources.link_note(prod, v) if not prod.get("url") else ""}
    if not place:
        out["placement_note"] = ("Naziv proizvoda ni brenda nije nađen u tekstu, pa Nina raspoređuje njegovu fotografiju "
                                 "ravnomerno kroz tekst.")
    rights = rights if rights is not None else {}
    if search is None:
        budget = budget or _Budget()
        search = product_sources.search_many([product_match.product_fields(prod)], v, media, budget, _prepare, workers=1,
                                             on_page_for=lambda i: _rights_hook(rights), keep_limited_preview=True)[0]
    found, attempts, bad = search.finish()
    use = search.report()
    out["network"] = {"requests": use["requests"], "downloaded_mb": round(use["bytes"] / 1_000_000, 2),
                      "cache_hits": use["cache_hits"], "avoided": use["avoided"], "basic_search": use["basic_search"],
                      "status": use["status"], "status_code": use["status_code"], "rounds": [{k: r[k] for k in ("label", "requests", "cache_hits", "new_usable", "stop")}
                                                          for r in use["rounds"]]}
    if use.get("library"):
        out["library"] = _library_view(use["library"], attempts)
    out["limited"] = [_limited(r) for r in bad if r.get("limited")][:MAX_LIMITED]
    plain = [r for r in bad if not r.get("limited")]
    out["rejected"] = [{k: r.get(k) for k in ("image_url", "page_url", "reason", "stage", "match", "found_via", "image_host",
                                                 "source_host", "duplicate_of") if r.get(k)} for r in plain[:MAX_REJECTED]]
    out["rejected_more"] = max(0, len(plain) - MAX_REJECTED)
    out["pages"] = [{"url": x.get("final_url") or x["url"], "role": x["role"], "kind": x.get("kind_label") or "",
                     "page_kind": x.get("page_kind_label") or "", "ok": x.get("ok"), "result": x.get("result", "")} for x in attempts]
    out["counts"] = {"addresses": sum(x.get("addresses", 0) for x in attempts), "downloaded": sum(x.get("downloaded", 0) for x in attempts),
                     "usable": len(found), "relevant": use["relevant"], "potential": use["potential"], "technical": use["technical"],
                     "limited": len(out["limited"]), "avoided": use["avoided"]}
    for c in found[:PER_PRODUCT]:
        m = c.get("match") or {}
        item = {"label": LABEL, "image_url": c["image_url"], "page_url": c["page_url"], "publisher": c.get("publisher"),
                "page_title": c.get("page_title"), "alt": c.get("alt") or "", "source_role": c.get("source_role"),
                "source_kind": product_sources.KIND_LABEL.get(c.get("source_kind") or "", ""),
                "width": c["width"], "height": c["height"], "preview": c["preview"],
                "evidence": product_sources.EVIDENCE_LABEL.get(c.get("evidence") or "", ""),
                "match": m.get("level", ""), "match_label": product_match.LEVEL_LABEL.get(m.get("level", ""), ""),
                "match_reason": m.get("reason", ""), "score": round(c.get("score", 0)), "position": c.get("position"),
                "found_via": c.get("found_via", ""), "image_host": c.get("image_host", ""), "source_host": c.get("source_host", ""),
                "page_kind": page_images.PAGE_KIND_LABEL.get(c.get("page_kind") or "", ""),
                "larger_found": c.get("larger_found", ""), "larger_note": c.get("larger_note", ""), "smaller_url": c.get("smaller_url", ""),
                "requested_url": c.get("requested_url", ""), "listed_fallback": c.get("listed_fallback", ""),
                "variant": (m.get("variant") or {}).get("status", ""), "variant_note": (m.get("variant") or {}).get("note", ""),
                "trim": (m.get("trim") or "").upper(),
                "formats": c.get("formats") or {}, "match_note": product_sources.MATCH_NOTE,
                "rights": rights.get(c["page_url"]) or _rights("", c["page_url"], c.get("source_kind") or "")}
        # PR 34: a file that passes the technical checks is not, by that, a photo of this product
        item["relevance"] = product_sources.ProductSearch.relevance(c)
        item["relevant"] = item["relevance"] == "relevantan"
        item["relevance_label"] = RELEVANCE_LABEL[item["relevance"]]
        if c.get("trial"):
            out.setdefault("_trial", []).append((item, c, c["trial"]))
        item["name_match"], item["name_hits"] = {"tacno": ("da", m.get("hits", [])), "delimicno": ("delimično", m.get("hits", []))}.get(
            m.get("level", ""), ("ne", []))
        out["candidates"].append(item)
    if not out["candidates"]:
        failed = [f"{p['role']}: {p['result']}" for p in out["pages"] if p.get("ok") is False]
        if bad:
            out["reason"] = "nijedna pronađena fotografija nije upotrebljiva" + (f"; {failed[0]}" if failed else "")
        elif failed:
            out["reason"] = "; ".join(failed[:3])
        elif not out["pages"]:
            out["reason"] = "tekst nema nijednu stranicu ovog proizvoda ni zvaničnog sajta brenda"
        else:
            out["reason"] = f"na otvorenim stranicama nema fotografije od najmanje {images.MIN_WIDTH} px"
    return out


def _library_view(lib: dict, attempts: list[dict]) -> dict:
    """PR 35 (owner, point 10): where each tried page came from and why in this order."""
    order = lib.get("order") or []
    return {"order": order,
            "from_library": sum(1 for o in order if o.get("library_source") or o.get("origin_key") == "biblioteka_uspesna"),
            "from_milica": sum(1 for o in order if o.get("origin_key") == "milicina_pretraga"),
            "previously_successful": sum(1 for o in order if o.get("origin_key") == "biblioteka_uspesna"),
            "paused": [o for o in order if o.get("skipped")] + [
                {"url": a.get("url"), "role": a.get("role"), "skipped": a.get("result")} for a in attempts
                if a.get("library_skip") and str(a.get("result", "")).startswith("nije otvarano")],
            "deferred": lib.get("deferred") or [], "alternates": lib.get("alternates") or []}


# ------------------------------------------------------------------ the package as it is now
def _photo_kind(r: dict) -> str:
    """Where a photo of the package came from (the featured card is a template render that carries a photo)."""
    lic = r.get("license") or ""
    if r["origin"] == "ai_generated":
        return "ai"
    if r["origin"] == "owner_upload":
        return "owner"
    if r["origin"] == "stock_photo" or "Pixabay" in lic or "Pexels" in lic:
        return "stock"
    if r["origin"] in ("source_image", "licensed", "instagram_embed") or r.get("third_party"):
        return "original"
    return "other"


def _package(article_id: str, slots: list[dict]) -> dict:
    rows = db.all("""select origin, format, placement, is_primary, license, third_party from visual_assets
                     where article_id = %s and active and social_post_id is null
                       and (is_primary or format in ('web_inline', 'web_embed'))""", [article_id])
    kinds = [_photo_kind(r) for r in rows]
    inline_heads = {images._norm(r["placement"]) for r in rows if r["format"] in ("web_inline", "web_embed")}
    empty = [s["alt_text"] for s in slots if images._norm(s["after_heading"]) not in inline_heads]
    return {"originals": kinds.count("original"), "ai": kinds.count("ai"), "stock": kinds.count("stock"),
            "owner_uploads": kinds.count("owner"), "photos": len(rows),
            "featured": next((_photo_kind(r) for r in rows if r["is_primary"]), None),
            "product_slots": len(slots), "empty_product_slots": len(empty), "empty_products": empty}


# ------------------------------------------------------------------ trial cover (owner 2026-12-21)
TRIAL_RELEVANCE = ("relevantan", "potencijalni")   # never a merely technical photo, never a proven other product


def _data_uri(img: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(img).decode()


def _cover_trial(article_id: str, v: dict, results: list[dict]) -> dict:
    """What Nina's cover composition would look like for this text, made from the test's own candidates: per product
    the best candidate that names it (relevant first, then potential), 2–5 products. Nothing is saved to the article:
    the composition and the featured card (drawn by the internal renderer, as when Canva is off) live only in this
    report — and the report itself is kept (the last test of the article, tests/photo/<id>.json, replaced by the next
    one). The candidates are UNCONFIRMED (no paid look at them): in production Nina's own picks are used."""
    parts, photos, left_out = [], [], []
    for r in results:
        trial = r.pop("_trial", [])
        if len(parts) >= cover.MAX_PARTS:
            continue
        best = None
        for want in TRIAL_RELEVANCE:
            best = next(((it, c, d) for it, c, d in trial if it.get("relevance") == want), None)
            if best:
                break
        if not best:
            continue
        item, c, data = best
        rights = cover.source_rights(c.get("page_url") or "", r.get("brand") or "")
        ok, why = cover.eligible(rights)
        part = {**cover.part_of(c, r.get("product") or "", rights), "relevance": item["relevance"],
                "relevance_label": item["relevance_label"], "preview": item.get("preview")}
        if not ok:
            left_out.append(f"{part['product']}: {why}")
            continue
        parts.append(part)
        photos.append(data)
    out = {"made": False, "parts": parts, "left_out": left_out, "candidates_note": (
        "Probni kolaž je od nepotvrđenih kandidata iz ovog testa (bez plaćenog pregleda). U produkciji Nina koristi "
        "fotografije koje je sama pregledala i izabrala za tekst."),
        "saved_note": ("Članak se ne menja: tekst, slike, naslovna i objave ostaju isti. Poslednji probni izveštaj, zajedno "
                       "sa ovim kolažem i karticom, čuva se na serveru da bi mogao ponovo da se otvori; sledeći test ga zamenjuje."),
        "card_note": ("Kartica je nacrtana internim crtačem sa postojećom šablonom „Sajt — naslovna slika članka“ (fotografija levo, "
                      "kategorija i naslov desno). Sa Canvom izgleda isto, uz sitne razlike u slovima."),
        "clean_note": ("Na portal danas ide cela kartica, sa naslovom (WordPress „featured image“). Čist vizual bez naslova "
                       "postoji samo kao sam kolaž iznad; postojeće šablone nemaju verziju bez teksta za portal.")}
    if len(parts) < cover.MIN_PARTS:
        out["reason"] = (f"za kolaž trebaju bar {cover.MIN_PARTS} proizvoda sa odgovarajućim kandidatom; "
                         f"ima ih {len(parts)}") + ("; Nina bi koristila jednu fotografiju." if parts else "; naslovna bi nedostajala.")
        return out
    art = db.one("select design_spec, category_id, section_id from articles where id = %s", [article_id]) or {}
    palette = (art.get("design_spec") or {}).get("palette") or "ivory"
    try:
        img, processing = cover.compose(photos, palette)
        desc = cover.describe(parts, processing, palette, trial=True)
        cid = art.get("section_id") or art.get("category_id")
        cat = db.val("select name_sr from categories where id = %s", [cid]) if cid else None
        tpl = db.one("select * from design_templates where key = 'web_featured'")
        card = renderer.render(tpl, {"kicker": cat or "Cliché", "title": (v.get("headline") or "").replace("[TEST] ", ""),
                                     "palette": palette}, img)
        buf = io.BytesIO()
        Image.open(io.BytesIO(card)).convert("RGB").save(buf, "JPEG", quality=85)
    except Exception as e:  # noqa: BLE001 - the test report is never lost because of the trial cover
        out["reason"] = f"kolaž nije napravljen: {str(e)[:120]}"
        return out
    return {**out, **{k: desc[k] for k in ("layout", "palette", "rights_ok", "unconfirmed", "rights_note")}, "parts": desc["parts"],
            "made": True, "composition": _data_uri(img), "card": _data_uri(buf.getvalue())}


# ------------------------------------------------------------------ the test
def run(article_id: str, user: dict | None = None) -> dict:
    from ..agents import handlers as h   # read-only helpers (which heading belongs to which product)

    with _lock:
        if _running:   # one test at a time on the whole server: it stays light next to the production work
            raise Busy()
        _running.add(article_id)
    try:
        a = db.one("select id, kind, title, current_version_id from articles where id = %s", [article_id])
        if not a:
            raise LookupError("article_not_found")
        v = db.one("select * from article_versions where id = %s", [a["current_version_id"]])
        products = [p for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict)][:MAX_PRODUCTS]
        headings = [m.group(2).strip() for m in re.finditer(r"^(#{2,4})\s+(.*)$", v["body_md"] or "", re.M)]
        slots = h._product_slots(v, headings, limit=MAX_PRODUCTS)
        by_label = {s["alt_text"]: s for s in slots}

        media = product_sources.media_hosts_for(v)

        budget = _Budget()
        rights: list[dict] = [{} for _ in products]
        # PR 34: every product gets its basic search first, then the ones without a good candidate, then more photos;
        # products in parallel (WORKERS), shared pages read once
        fields = [product_match.product_fields(p) for p in products]
        # PR 35: the test reads the brand library like production, but writes only its own rows (mode "test"): it never
        # pauses a source, never changes a counter and never changes what production decides
        # review 18.12., point 7: never without the owner's rejections (load() falls back to them, else the test stops)
        memory = brand_store.load(v, "test")
        searches = product_sources.search_many(fields, v, media, budget, _prepare, workers=WORKERS,
                                               on_page_for=lambda i: _rights_hook(rights[i]), keep_limited_preview=True,
                                               memory=memory)
        library_written = brand_store.record(memory, searches, v) if memory is not None else {}
        results = []
        for i, p in enumerate(products):
            label = f"{p.get('brand', '')} {p.get('name', '')}".strip()
            try:
                results.append(_check_product(p, by_label.get(label), v, media, budget, search=searches[i], rights=rights[i]))
            except Exception as e:  # noqa: BLE001 - one product never breaks the whole test
                results.append({"product": label, "url": p.get("url"), "pages": [], "candidates": [], "rejected": [],
                                "reason": f"greška u testu: {str(e)[:120]}"})
        cover_trial = _cover_trial(article_id, v, results)
        package = _package(article_id, h._product_slots(v, headings))   # what production would place
        summary = {"products": len(products), "with_candidates": sum(1 for r in results if r["candidates"]),
                   "with_relevant": sum(1 for r in results if any(c.get("relevant") for c in r["candidates"])),
                   # every product that has a known allowed source got its basic search
                   "basic_search_all": all((r.get("network") or {}).get("basic_search")
                                           or (r.get("network") or {}).get("status_code") == "nema_izvora" for r in results),
                   "no_source": sum(1 for r in results if (r.get("network") or {}).get("status_code") == "nema_izvora"),
                   "interrupted": sum(1 for r in results if (r.get("network") or {}).get("status_code") == "prekinuta"),
                   "not_started": sum(1 for r in results if (r.get("network") or {}).get("status_code") == "nije_zapoceta"),
                   "candidates": sum(len(r["candidates"]) for r in results),
                   "name_match": sum(1 for r in results if any(c.get("name_match") == "da" for c in r["candidates"])),
                   "without": sum(1 for r in results if not r["candidates"]), "confirmed_in_test": 0,
                   "package_originals": package["originals"], "package_ai": package["ai"],
                   "package_empty": package["empty_product_slots"]}
        report = {"article_id": str(article_id), "library": {"used": memory is not None, "test_rows": library_written.get("checks", 0),   # None = saved, count unknown
                                                             # third review, point 3: a rolled-back save says so (0 rows)
                                                             # fifth review: three states, never squashed to yes/no —
                                                             # "sacuvano", "nije_sacuvano" (certain), "nepoznato"
                                                             "saved": library_written.get("saved"),
                                                             "save_state": {True: "sacuvano", False: "nije_sacuvano"}.get(
                                                                 library_written.get("saved"), "nepoznato" if memory is not None else ""),
                                                             "error": library_written.get("error", ""),
                                                             "degraded": memory.degraded if memory is not None else "",
                                                             "note": "Probni test čita biblioteku brendova, a upisuje samo "
                                                                     "probne zapise: ne pauzira izvore i ne menja produkciju."}, "downloaded_mb": round(budget.bytes / 1_000_000, 1), "requests": budget.requests,
                  "cache_hits": budget.cache_hits, "cache_mb_saved": round(budget.cache_bytes_saved / 1_000_000, 1),
                  "limits": {"requests": MAX_REQUESTS, "mb": MAX_TEST_BYTES // 1_000_000, "seconds": DEADLINE},
                  "stopped_by_limit": budget.left() or "", "headline": v["headline"], "version_no": v["version_no"],
                  "ran_at": datetime.now(timezone.utc).isoformat(), "by": (user or {}).get("name"),
                  "summary": summary, "package": package, "products": results, "cover_trial": cover_trial,
                  "rules": ["Ništa u tekstu, slikama ni objavama nije promenjeno.", "Nijedan AI poziv: test je besplatan.",
                            "Kandidati nisu vizuelno provereni: to radi samo Nina u produkciji (plaćen pregled).",
                            f"Ograničenja testa: najviše {MAX_REQUESTS} zahteva, {MAX_TEST_BYTES // 1_000_000} MB i {DEADLINE} s; "
                            "poštuje se robots.txt sajtova."]}
        report = _scrub(report)   # no signature, token or key from any address goes into the file or the screen
        storage.save(_path(str(article_id)), json.dumps(report, ensure_ascii=False).encode())
        db.audit("user" if user else "system", str(user["id"]) if user and user.get("id") else None, "photo_test.run", "article", article_id,
                 {k: summary[k] for k in ("products", "with_candidates", "candidates")})
        return report
    finally:
        with _lock:
            _running.discard(article_id)
