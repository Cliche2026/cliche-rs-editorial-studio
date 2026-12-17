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
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

from PIL import Image

from .. import db
from . import images, storage
from .rss import UnsafeUrl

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
MAX_IMAGE_BYTES = 15_000_000   # one photo, as in production
_running: set[str] = set()
_lock = threading.Lock()


class _Budget:
    """Time and bytes for one test, shared by its workers."""

    def __init__(self) -> None:
        self.until = time.monotonic() + DEADLINE
        self.bytes = 0
        self._l = threading.Lock()

    def left(self) -> str | None:
        if time.monotonic() > self.until:
            return f"preskočeno: test je dostigao vremensko ograničenje od {DEADLINE} s"
        if self.bytes >= MAX_TEST_BYTES:
            return f"preskočeno: test je već preuzeo {MAX_TEST_BYTES // 1_000_000} MB"
        return None

    def add(self, n: int) -> None:
        with self._l:
            self.bytes += n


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


def _brand_site(host: str, brand: str) -> bool:
    b = images._norm(brand).replace(" ", "")
    h = (host or "").lower().replace("-", "")
    return bool(b) and len(b) >= 3 and b in h


LICENSE_KEYS = re.compile(r'"(license|copyrightNotice|copyrightHolder|creditText|acquireLicensePage)"\s*:\s*"([^"]{2,200})"')
META_COPYRIGHT = re.compile(r'<meta[^>]+name=["\'](?:copyright|dcterms\.rights|rights)["\'][^>]*content=["\']([^"\']{2,200})', re.I)


def _rights(text: str, page_url: str, brand: str) -> dict:
    """What the page itself says about rights, and what the owner still has to check. Nothing here grants a right."""
    found = [f"{k}: {v}" for k, v in LICENSE_KEYS.findall(text)][:3] + [f"copyright: {m}" for m in META_COPYRIGHT.findall(text)][:2]
    host = (urlsplit(page_url).hostname or "").removeprefix("www.")
    if images.PRESS_PATH.search(urlsplit(page_url).path):
        kind, note = "press", "Press/medijska stranica brenda: obično dozvoljena urednička upotreba uz potpis, ali proveri uslove te stranice."
    elif _brand_site(host, brand):
        kind, note = "brend", "Zvanični sajt brenda: fotografija pripada brendu. Za objavu proveri uslove korišćenja ili press pravila brenda."
    else:
        kind, note = "treća strana", "Sajt prodavca ili treće strane: prava pripadaju brendu ili fotografu, potrebna je dodatna provera."
    return {"kind": kind, "note": note, "page_says": found}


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
def _check_product(prod: dict, heading: str | None, media: set[str], budget: _Budget | None = None) -> dict:
    budget = budget or _Budget()
    label = f"{prod.get('brand', '')} {prod.get('name', '')}".strip()
    out = {"product": label, "brand": prod.get("brand") or "", "name": prod.get("name") or "", "url": prod.get("url"),
           "heading": heading, "pages": [], "candidates": [], "rejected": [], "rights": None, "reason": ""}
    if not heading:
        out["placement_note"] = ("Nijedan podnaslov u tekstu ne pominje ovaj proizvod ni brend, pa Nina u produkciji "
                                 "za njega ne traži sliku.")
    url = prod.get("url")
    if not url:
        out["reason"] = ("Milicin link za proizvod nije radio pa je uklonjen" if prod.get("link_ok") is False
                         else "Milica nije dala link do stranice proizvoda")
        return out
    if images.is_media(url, media):
        out["reason"] = "link vodi na medijski sajt; odatle se slike ne preuzimaju"
        out["pages"].append({"url": url, "result": "nije otvarano (medijski sajt)"})
        return out
    if (stop := budget.left()):
        out["reason"] = stop
        return out
    try:
        body, ctype, final = images._get(url, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES, timeout=REQUEST_TIMEOUT)
        budget.add(len(body))
    except (images.ImageRejected, UnsafeUrl) as e:
        out["pages"].append({"url": url, "result": str(e)[:160], "ok": False})
        out["reason"] = f"stranica proizvoda se nije otvorila: {str(e)[:120]}"
        return out
    page = {"url": url, "final_url": final, "ok": True, "result": "otvorena"}
    out["pages"].append(page)
    if "html" not in (ctype or "").lower():
        page.update(ok=False, result=f"nije HTML stranica ({ctype[:40]})")
        out["reason"] = "link ne vodi na stranicu sa slikama"
        return out
    text = body.decode("utf-8", "replace")
    if re.search(r"(?i)captcha|checking your browser|just a moment\.\.\.|access denied|attention required", text[:20000]) \
            and len(text) < 60000:
        page["result"] = "otvorena, ali sajt je verovatno pokazao zaštitnu stranicu umesto proizvoda (Studio je ne zaobilazi)"
    out["rights"] = _rights(text, final, out["brand"])

    cands = images.candidates_from_html(body, final, brand=True)
    usable = [c for c in cands if c["kind"] == "image" and not images.is_media(c["image_url"], media)]
    taken = usable[:PER_PRODUCT]
    for c in usable[PER_PRODUCT:]:
        out["rejected"].append({"image_url": c["image_url"], "reason": f"preko ograničenja od {PER_PRODUCT} slika po stranici"})
    for c in cands:
        if c["kind"] == "image" and images.is_media(c["image_url"], media):
            out["rejected"].append({"image_url": c["image_url"], "reason": "slika je na medijskom sajtu"})

    # what the page held that never became a candidate, and why
    pp = images._PageParser()
    pp.feed(text)
    cand_urls = {c["image_url"] for c in cands}
    for im in pp.imgs:
        u = urljoin(final, im["src"].strip())
        why = _skip_reason(im["src"], im["width"])
        if why and _web(u) and u not in cand_urls and len(out["rejected"]) < MAX_REJECTED * 2:
            out["rejected"].append({"image_url": u, "reason": why})

    for c in taken:
        item = {"label": LABEL, "image_url": c["image_url"], "page_url": c["page_url"], "publisher": c.get("publisher"),
                "page_title": c.get("page_title"), "alt": c.get("alt") or ""}
        if (stop := budget.left()):
            out["rejected"].append({"image_url": c["image_url"], "reason": stop})
            continue
        try:
            data, _, _ = images._get(c["image_url"], "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8",
                                     MAX_IMAGE_BYTES, timeout=REQUEST_TIMEOUT)
            budget.add(len(data))
            w, h, preview = _measure_and_preview(data)
            del data
            item.update(width=w, height=h, preview=preview)
        except Exception as e:  # noqa: BLE001 - a photo that can't be used is listed with its reason
            out["rejected"].append({"image_url": c["image_url"], "reason": str(e)[:140]})
            continue
        item["name_match"], item["name_hits"] = _name_match(prod, c)
        out["candidates"].append(item)
    out["rejected"] = out["rejected"][:MAX_REJECTED]
    if not out["candidates"]:
        out["reason"] = ("na stranici nema nijedne fotografije od najmanje "
                         f"{images.MIN_WIDTH} px koja se može preuzeti") if not taken else "nijedna fotografija sa stranice nije mogla da se preuzme"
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
        slots = h._product_slots(v, headings)
        by_label = {s["alt_text"]: s["after_heading"] for s in slots}

        def heading_for(p: dict) -> str | None:
            """The production slot's heading; for a product production skips (no link), the heading that names it."""
            label = f"{p.get('brand', '')} {p.get('name', '')}".strip()
            if label in by_label:
                return by_label[label]
            name, brand = images._norm(p.get("name") or ""), images._norm(p.get("brand") or "")
            return next((hd for hd in headings if name and name in images._norm(hd)), None) or \
                next((hd for hd in headings if brand and brand in images._norm(hd)), None)
        media = images.media_hosts() | h._article_hosts(v)

        budget = _Budget()

        def one(p: dict) -> dict:
            label = f"{p.get('brand', '')} {p.get('name', '')}".strip()
            try:
                return _check_product(p, heading_for(p), media, budget)
            except Exception as e:  # noqa: BLE001 - one product never breaks the whole test
                return {"product": label, "url": p.get("url"), "pages": [], "candidates": [], "rejected": [],
                        "reason": f"greška u testu: {str(e)[:120]}"}
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            results = list(ex.map(one, products))
        package = _package(article_id, slots)
        summary = {"products": len(products), "with_candidates": sum(1 for r in results if r["candidates"]),
                   "candidates": sum(len(r["candidates"]) for r in results),
                   "name_match": sum(1 for r in results if any(c.get("name_match") == "da" for c in r["candidates"])),
                   "without": sum(1 for r in results if not r["candidates"]), "confirmed_in_test": 0,
                   "package_originals": package["originals"], "package_ai": package["ai"],
                   "package_empty": package["empty_product_slots"]}
        report = {"article_id": str(article_id), "downloaded_mb": round(budget.bytes / 1_000_000, 1), "headline": v["headline"], "version_no": v["version_no"],
                  "ran_at": datetime.now(timezone.utc).isoformat(), "by": (user or {}).get("name"),
                  "summary": summary, "package": package, "products": results,
                  "rules": ["Ništa u tekstu, slikama ni objavama nije promenjeno.", "Nijedan AI poziv: test je besplatan.",
                            "Kandidati nisu vizuelno provereni: to radi samo Nina u produkciji (plaćen pregled)."]}
        storage.save(_path(str(article_id)), json.dumps(report, ensure_ascii=False).encode())
        db.audit("user" if user else "system", str(user["id"]) if user and user.get("id") else None, "photo_test.run", "article", article_id,
                 {k: summary[k] for k in ("products", "with_candidates", "candidates")})
        return report
    finally:
        with _lock:
            _running.discard(article_id)
