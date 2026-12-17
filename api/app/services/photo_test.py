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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from PIL import Image

from .. import db
from . import images, product_sources, storage

MAX_PRODUCTS = 8
PER_PRODUCT = 5          # photos taken from one product page, as in production (product_candidates limit)
MAX_REJECTED = 12        # rejected photos listed per product
PREVIEW_PX = 320
LABEL = "Nepotvrđen kandidat"   # no visual check in the test: never shown as a confirmed original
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


# ------------------------------------------------------------------ small helpers
def _words(s: str) -> list[str]:
    """Words of a product name worth looking for: model numbers and words of 2+ letters (not the brand's filler)."""
    return [w for w in images._norm(s).split() if len(w) >= 2 or w.isdigit()]


def _name_match(product: dict, cand: dict) -> tuple[str, list[str]]:
    """'da' when every word of the product name is in the photo's own description (alt) or file name, 'delimično'
    when some are, 'ne' when none. The page title is left out: every photo of the page shares it. Text only: it does
    not prove what the photo shows."""
    words = _words(product.get("name") or "")
    if not words:
        return "ne", []
    path = urlsplit(cand.get("image_url") or "").path
    hay = " " + images._norm(" ".join([cand.get("alt") or "", re.sub(r"[-_/.]", " ", path)])) + " "
    hits = [w for w in words if f" {w} " in hay]
    return ("da" if len(hits) == len(words) else "delimično" if hits else "ne"), hits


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


def _skip_reason(src: str, width: int) -> str | None:
    if src.startswith("data:"):
        return None   # an inline placeholder, not a photo
    if images.SKIP_IMG.search(src):
        return "logo, ikonica ili animacija (preskače se)"
    if width and width < images.MIN_WIDTH:
        return f"premala na stranici ({width} px, najmanje {images.MIN_WIDTH} px)"
    return None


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


def _web(u: str) -> bool:
    return isinstance(u, str) and u.startswith(("https://", "http://"))


# ------------------------------------------------------------------ one product
def _check_product(prod: dict, slot: dict | None, v: dict, media: set[str], budget: product_sources.Budget | None = None) -> dict:
    """The same search production makes (product_sources.search: Milica's link, then official fallbacks, every photo
    downloaded and checked), with every page, photo and refusal reported. All requests share the test's budget."""
    budget = budget or _Budget()
    label = f"{prod.get('brand', '')} {prod.get('name', '')}".strip()
    place = (slot or {}).get("after_heading") or ""
    out = {"product": label, "brand": prod.get("brand") or "", "name": prod.get("name") or "", "url": prod.get("url"),
           "heading": place[1:].strip() if place.startswith("¶") else place, "placement_kind": "pasus" if place.startswith("¶") else
           ("podnaslov" if place else ""), "pages": [], "candidates": [], "rejected": [], "reason": "",
           "link_note": product_sources.link_note(prod, v) if not prod.get("url") else ""}
    if not place:
        out["placement_note"] = ("Naziv proizvoda ni brenda nije nađen u tekstu, pa Nina raspoređuje njegovu fotografiju "
                                 "ravnomerno kroz tekst.")
    rights: dict[str, dict] = {}

    def on_page(url: str, final: str, html: str, kind: str, found: list[dict]) -> None:
        rights[final] = _rights(html, final, kind)
        pp = images._PageParser()
        pp.feed(html)
        cands = images.candidates_from_html(html.encode(), final, brand=True)
        cand_urls = {c["image_url"] for c in cands}
        for c in cands:
            if c["kind"] == "image" and images.is_media(c["image_url"], media):
                out["rejected"].append({"image_url": c["image_url"], "reason": "slika je na medijskom sajtu"})
        for im in pp.imgs:   # what the page held that never became a candidate, and why
            u = urljoin(final, im["src"].strip())
            why = _skip_reason(im["src"], im["width"])
            if why and _web(u) and u not in cand_urls and len(out["rejected"]) < MAX_REJECTED * 2:
                out["rejected"].append({"image_url": u, "reason": why})

    def prepare(c: dict, data: bytes) -> None:
        c["width"], c["height"], c["preview"] = _measure_and_preview(data)

    found, attempts, bad = product_sources.search(prod, v, media, budget, prepare, on_page=on_page)
    out["rejected"] = (bad + out["rejected"])[:MAX_REJECTED]
    out["pages"] = [{"url": x.get("final_url") or x["url"], "role": x["role"], "kind": x.get("kind_label") or "",
                     "ok": x.get("ok"), "result": x.get("result", "")} for x in attempts]
    for c in found[:PER_PRODUCT]:
        item = {"label": LABEL, "image_url": c["image_url"], "page_url": c["page_url"], "publisher": c.get("publisher"),
                "page_title": c.get("page_title"), "alt": c.get("alt") or "", "source_role": c.get("source_role"),
                "source_kind": product_sources.KIND_LABEL.get(c.get("source_kind") or "", ""),
                "width": c["width"], "height": c["height"], "preview": c["preview"],
                "evidence": product_sources.EVIDENCE_LABEL.get(c.get("evidence") or "", ""),
                "rights": rights.get(c["page_url"]) or _rights("", c["page_url"], c.get("source_kind") or "")}
        item["name_match"], item["name_hits"] = _name_match(prod, c)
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

        def one(p: dict) -> dict:
            label = f"{p.get('brand', '')} {p.get('name', '')}".strip()
            try:
                return _check_product(p, by_label.get(label), v, media, budget)
            except Exception as e:  # noqa: BLE001 - one product never breaks the whole test
                return {"product": label, "url": p.get("url"), "pages": [], "candidates": [], "rejected": [],
                        "reason": f"greška u testu: {str(e)[:120]}"}
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(one, products))
        package = _package(article_id, h._product_slots(v, headings))   # what production would place
        summary = {"products": len(products), "with_candidates": sum(1 for r in results if r["candidates"]),
                   "candidates": sum(len(r["candidates"]) for r in results),
                   "name_match": sum(1 for r in results if any(c.get("name_match") == "da" for c in r["candidates"])),
                   "without": sum(1 for r in results if not r["candidates"]), "confirmed_in_test": 0,
                   "package_originals": package["originals"], "package_ai": package["ai"],
                   "package_empty": package["empty_product_slots"]}
        report = {"article_id": str(article_id), "downloaded_mb": round(budget.bytes / 1_000_000, 1), "requests": budget.requests, "headline": v["headline"], "version_no": v["version_no"],
                  "ran_at": datetime.now(timezone.utc).isoformat(), "by": (user or {}).get("name"),
                  "summary": summary, "package": package, "products": results,
                  "rules": ["Ništa u tekstu, slikama ni objavama nije promenjeno.", "Nijedan AI poziv: test je besplatan.",
                            "Kandidati nisu vizuelno provereni: to radi samo Nina u produkciji (plaćen pregled).",
                            f"Ograničenja testa: najviše {MAX_REQUESTS} zahteva, {MAX_TEST_BYTES // 1_000_000} MB i {DEADLINE} s; "
                            "poštuje se robots.txt sajtova."]}
        storage.save(_path(str(article_id)), json.dumps(report, ensure_ascii=False).encode())
        db.audit("user" if user else "system", str(user["id"]) if user and user.get("id") else None, "photo_test.run", "article", article_id,
                 {k: summary[k] for k in ("products", "with_candidates", "candidates")})
        return report
    finally:
        with _lock:
            _running.discard(article_id)
