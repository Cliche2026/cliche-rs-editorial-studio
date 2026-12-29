"""Photos for the body of an article (owner's request 2026-12-12: a featured image plus one to three images in the
text, like the older cliche.rs fashion pieces), including photos taken from a brand's own website or Instagram.

* Sources, in the owner's order (2026-12-12): the official pages of the brand / place the text is about (press and
  campaign photos), then a free library — Pixabay (or Pexels), downloaded to our server, author credited — then AI. Nothing is ever taken from media
  sites (their photos are usually agency photos: "Foto: Vogue" gives no right to use them).
* The Designer looks at small previews of the candidates before choosing; nothing here invents a URL.
* Every download goes through the same public-internet check as RSS (no private network, pinned IP, limited size)
  and must be a real image of at least MIN_WIDTH pixels.
* A third-party photo always carries its source: caption "Foto: <brand/medij>", the page it came from, and the
  third_party flag the owner sees on the package before approving.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
import tldextract
from PIL import Image

from ..config import get_settings
from . import webget
from .rss import UnsafeUrl

UA = "ClicheEditorialStudio/1.0 (+editorial image research; credits every source)"
MAX_PAGE_BYTES = 2_500_000
MAX_IMAGE_BYTES = 15_000_000
MIN_WIDTH = 800          # smaller photos look blurry in the article column
MAX_WIDTH = 2000         # larger ones are scaled down (WordPress makes its own sizes from this)
MAX_PIXELS = 60_000_000
MAX_PAGES = 6
MAX_CANDIDATES = 14
MAX_INLINE = 3
PER_PAGE = 6             # photos taken from one page (share image, structured data, the largest photos)
FOLLOW_PER_PAGE = 2      # press / lookbook / campaign pages followed from one brand page, same site only
INSTAGRAM_POST = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(?:p|reel)/([A-Za-z0-9_-]{5,40})")
SKIP_IMG = re.compile(r"logo|icon|sprite|avatar|favicon|placeholder|blank|pixel|badge|banner-ad|/ads?/|\.svg(?:$|\?)|\.gif(?:$|\?)", re.I)
# photo URLs inside a page's scripts (Next.js/Nuxt data, configurators): car and shop pages that draw the gallery with
# JavaScript keep the real photo addresses there
SCRIPT_IMG = re.compile(r"https?:(?://|\\/\\/)[^\s\"'<>()]{8,400}?\.(?:jpe?g|png|webp|avif)(?:\?[^\s\"'<>()]{0,200})?", re.I)
MAX_SCRIPT_IMGS = 3
# owner 2026-12-14: a brand's home page rarely carries its best photos; its press room, lookbook and campaign pages do
PRESS_PATH = re.compile(r"/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?(?:press|presse|media|newsroom|news-room|lookbook|look-book|"
                        r"campaigns?|kampanj\w*|kolekcij\w*|collections?|editorial|gallery|galerij\w*|stampa|štampa)(?:[/?#-]|$)",
                        re.I)
SKIP_LINK = re.compile(r"\.(?:pdf|zip|docx?|xlsx?|pptx?|mp4|mov)(?:$|\?)|mailto:|tel:|/login|/account|/cart|/checkout", re.I)


class ImageRejected(Exception):
    pass


def _get(url: str, accept: str, limit: int, timeout: float | None = None, *, check_redirect=None,
         stats: dict | None = None) -> tuple[bytes, str, str]:
    """Public-internet GET like a browser (services/webget), with a size limit. Returns (body, content-type, final url).
    An HTML page larger than the limit is read up to the limit (owner 2026-12-29: large shop and fashion pages keep
    their photos and structured data at the top; they were "unreadable" before)."""
    try:
        page = webget.get(url, accept, limit, timeout=timeout, check_redirect=check_redirect, stats=stats,
                          **({"partial": True} if accept.startswith("text/html") else {}))
    except webget.TooLarge as e:
        raise ImageRejected("datoteka je prevelika") from e
    except webget.Refused as e:
        raise ImageRejected(f"preusmerenje nije praćeno: {e}") from e
    except UnsafeUrl:
        raise
    except Exception as e:  # noqa: BLE001 - connection errors: short, readable for the owner
        raise ImageRejected(f"{urlsplit(url).hostname}: veza nije uspela ({type(e).__name__})") from e
    if page.status >= 400:
        why = " (sajt odbija automatsko preuzimanje)" if page.status in (401, 403, 429, 503) else ""
        wait = retry_after_seconds((stats or {}).get("retry_after"))
        if wait is not None:   # PR 35: the wait the site asked for, so the library pauses it exactly that long
            why += f" Retry-After: {wait} s"
        raise ImageRejected(f"{urlsplit(page.url).hostname} je vratio {page.status}{why}")
    return page.body, page.content_type, page.url


def retry_after_seconds(value, now=None) -> int | None:
    """Retry-After as seconds from now: a number of seconds, or an HTTP date (RFC 9110). None when absent or unreadable;
    a date in the past is 0."""
    from datetime import datetime, timezone
    from email.utils import parsedate_to_datetime
    v = str(value or "").strip()
    if not v:
        return None
    if v.isdigit():
        return int(v)
    try:
        when = parsedate_to_datetime(v)
    except (TypeError, ValueError, IndexError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int((when - (now or datetime.now(timezone.utc))).total_seconds()))


# ------------------------------------------------------------------ page parsing
def _largest(srcset: str, src: str = "", width: int = 0) -> tuple[str, int]:
    """The widest entry of a srcset ("a.jpg 800w, b.jpg 1600w"), or the plain src."""
    for part in (srcset or "").split(","):
        bits = part.strip().split()
        if len(bits) == 2 and bits[1].endswith("w") and bits[1][:-1].isdigit() and int(bits[1][:-1]) >= width:
            width, src = int(bits[1][:-1]), bits[0]
    return src, width


def _ld_images(node, out: list[str], depth: int = 0, is_image: bool = False) -> None:
    """Image URLs in schema.org structured data (Product, ImageObject, Article, CreativeWork…): shops and press rooms
    put their large product and campaign photos there, often when the visible page loads them with JavaScript.
    Logos (of the brand, publisher, author) are skipped."""
    if depth > 6 or len(out) >= 12:
        return
    if isinstance(node, str):
        if is_image and node.strip():
            out.append(node.strip())
    elif isinstance(node, list):
        for x in node:
            _ld_images(x, out, depth + 1, is_image)
    elif isinstance(node, dict):
        image_object = node.get("@type") == "ImageObject"
        for k, v in node.items():
            if k in ("image", "images", "contentUrl") or (k == "url" and (is_image or image_object)):
                _ld_images(v, out, depth + 1, True)
            elif isinstance(v, (dict, list)) and k not in ("logo", "brand", "author", "publisher", "review", "aggregateRating"):
                _ld_images(v, out, depth + 1)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.imgs: list[dict] = []
        self.links: list[str] = []
        self.ld_images: list[str] = []
        self.title = ""
        self._in_title = False
        self._in_ld = False
        self._ld = ""
        self._picture_sources = 0   # <source> tags seen in the open <picture> (its <img> is then only the small fallback)

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k in ("og:image", "og:image:secure_url", "twitter:image", "og:site_name", "og:title", "og:image:alt") and a.get("content"):
                self.meta.setdefault(k, a["content"].strip())
        elif tag == "link" and "image_src" in a.get("rel", "").lower() and a.get("href"):
            self.meta.setdefault("image_src", a["href"].strip())
        elif tag == "img" and len(self.imgs) < 80:
            src = (a.get("data-src") or a.get("data-lazy-src") or a.get("data-original") or a.get("data-lazy")
                   or a.get("src") or "")   # lazy-loading pages keep the real photo in data-*, src is a placeholder
            src, best_w = _largest(a.get("srcset") or a.get("data-srcset") or a.get("data-lazy-srcset") or "", src,
                                   int(a["width"]) if a.get("width", "").isdigit() else 0)
            if src and not src.startswith("data:") and not (best_w == 0 and self._picture_sources):
                self.imgs.append({"src": src, "width": best_w, "alt": a.get("alt", "")[:200]})
        elif tag == "source" and len(self.imgs) < 80 and not a.get("type", "image/").startswith(("video", "audio")):
            # <picture><source srcset="… 2000w"> carries the large versions on most fashion sites
            src, best_w = _largest(a.get("srcset") or a.get("data-srcset") or "")
            if src and not src.startswith("data:"):
                self.imgs.append({"src": src, "width": best_w, "alt": ""})
                self._picture_sources += 1
        elif tag == "picture":
            self._picture_sources = 0
        elif tag == "script" and "ld+json" in a.get("type", "").lower():
            self._in_ld, self._ld = True, ""
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "picture":
            self._picture_sources = 0
        elif tag == "title":
            self._in_title = False
        elif tag == "script" and self._in_ld:
            self._in_ld = False
            try:
                _ld_images(json.loads(self._ld), self.ld_images)
            except ValueError:
                pass

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 200:
            self.title += data.strip()
        if self._in_ld and len(self._ld) < 200_000:
            self._ld += data


# Owner 2026-12-17 (PR 33): which site an address belongs to is decided by the Public Suffix List, from the copy
# bundled with tldextract (never downloaded while Studio runs). "Last two labels" was wrong for co.uk, com.au, co.rs,
# org.rs...: it made every .co.uk host one site and, through an RSS source, one "media site".
_PSL = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None, include_psl_private_domains=True)


def _site(host: str) -> str:
    """The registrable domain: press.brend.com and www.brend.com -> brend.com; images.netdirector.co.uk ->
    netdirector.co.uk; d123.cloudfront.net stays its own site (a hosting platform's subdomains belong to different
    owners). A name the list does not know (a test or local name) follows the list's default rule: its last two labels.
    An IP address is its own site."""
    h = _base_host(host).rstrip(".")
    if not h or re.fullmatch(r"[\d.]+|\[?[0-9a-f:]+\]?", h):
        return h
    r = _PSL(h)
    if r.suffix and r.domain:
        return f"{r.domain}.{r.suffix}"
    if r.suffix:   # the host is itself a public suffix (co.uk)
        return h
    return ".".join(h.split(".")[-2:])


def press_links(links: list[str], page_url: str, limit: int = FOLLOW_PER_PAGE) -> list[str]:
    """Press room, lookbook, campaign and collection pages linked from a brand page, on the brand's own site only."""
    site = _site(urlsplit(page_url).hostname or "")
    out: list[str] = []
    for href in links:
        u = urljoin(page_url, href.strip()).split("#")[0]
        parts = urlsplit(u)
        if (parts.scheme not in ("http", "https") or _site(parts.hostname or "") != site or SKIP_LINK.search(u)
                or not PRESS_PATH.search(parts.path + ("?" + parts.query if parts.query else ""))
                or u.rstrip("/") == page_url.rstrip("/") or u in out):
            continue
        out.append(u)
        if len(out) >= limit:
            break
    return out


def page_candidates(page_url: str, *, brand: bool = False, follow: list[str] | None = None) -> list[dict]:
    """Images worth considering on one page: its share image (og:image, usually a campaign/press photo), the photos in its
    structured data, large photos in the page, and Instagram post links (embedded, never downloaded).
    follow (optional list) receives the brand's press/lookbook/campaign pages linked from this page."""
    body, ctype, final = _get(page_url, "text/html,application/xhtml+xml", MAX_PAGE_BYTES)
    if "html" not in ctype.lower():
        return []
    return candidates_from_html(body, final, brand=brand, follow=follow)


def candidates_from_html(body: bytes, final: str, *, brand: bool = False, follow: list[str] | None = None) -> list[dict]:
    """page_candidates() for a page already downloaded (final = its URL after redirects)."""
    p = _PageParser()
    text = body.decode("utf-8", "replace")
    p.feed(text)
    if follow is not None:
        follow += press_links(p.links, final)
    host = (urlsplit(final).hostname or "").removeprefix("www.")
    publisher = p.meta.get("og:site_name") or host
    base = {"page_url": final, "host": host, "publisher": publisher[:80], "page_title": (p.meta.get("og:title") or p.title)[:160],
            "brand_page": brand}
    out: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, url: str, alt: str = "", width: int = 0) -> None:
        url = urljoin(final, url.strip())
        if url in seen or not url.startswith(("https://", "http://")):
            return
        seen.add(url)
        out.append({**base, "kind": kind, "image_url": url, "alt": alt, "width": width})

    for k in ("og:image:secure_url", "og:image", "twitter:image", "image_src"):
        if p.meta.get(k):
            add("image", p.meta[k], p.meta.get("og:image:alt", ""))
            break
    for src in p.ld_images:   # width unknown here: download_image() still refuses anything under MIN_WIDTH
        if len(out) >= PER_PAGE // 2:
            break
        if not SKIP_IMG.search(src):
            add("image", src)
    # photos in the page, widest first; a photo without a known width is kept too (download_image() measures it and
    # refuses anything under MIN_WIDTH), but only a known small one is left out
    for im in sorted(p.imgs, key=lambda x: -x["width"]):
        if len(out) >= PER_PAGE:
            break
        if (im["width"] >= MIN_WIDTH or im["width"] == 0) and not SKIP_IMG.search(im["src"]):
            add("image", im["src"], im["alt"], im["width"])
    if sum(1 for c in out if c["kind"] == "image") < 2:   # a JavaScript gallery: look for photo addresses in its data
        n = 0
        for m in SCRIPT_IMG.finditer(text):
            if n >= MAX_SCRIPT_IMGS or len(out) >= PER_PAGE:
                break
            url = m.group(0).replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")
            if not SKIP_IMG.search(url) and url not in seen:
                add("image", url)
                n += 1
    for href in p.links:
        m = INSTAGRAM_POST.match(href)
        if m:
            add("instagram", f"https://www.instagram.com/p/{m.group(1)}/")
    return out


def product_candidates(page_url: str, *, exclude_hosts: set[str] | None = None, limit: int = 5) -> tuple[list[dict], list[str]]:
    """Photos of one product from its own page on the brand's site or shop (owner 2026-12-15: product texts show the real
    products, in top quality, taken from the brand's sites). Never raises."""
    hosts = media_hosts() | (exclude_hosts or set())
    if is_media(page_url, hosts):
        return [], [f"{urlsplit(page_url).hostname}: medijski sajt, slike proizvoda se odatle ne preuzimaju"]
    try:
        found = page_candidates(page_url, brand=True)
    except Exception as e:  # noqa: BLE001 - research is best effort
        return [], [f"{urlsplit(page_url).hostname}: {str(e)[:120]}"]
    return [c for c in found if c["kind"] == "image" and not is_media(c["image_url"], hosts)][:limit], []


# Media, agencies and platforms: never a source of photos (agency copyright), even when the Designer names them.
MEDIA_HOSTS = {
    "vogue.com", "elle.com", "harpersbazaar.com", "graziadaily.co.uk", "buro247.rs", "cosmopolitan.com", "glamour.com",
    "instyle.com", "whowhatwear.com", "refinery29.com", "nytimes.com", "theguardian.com", "dailymail.co.uk", "bbc.com",
    "cnn.com", "reuters.com", "apnews.com", "gettyimages.com", "shutterstock.com", "alamy.com", "istockphoto.com",
    "pinterest.com", "wikipedia.org", "wikimedia.org", "facebook.com", "tiktok.com", "x.com", "twitter.com",
    "youtube.com", "blic.rs", "kurir.rs", "telegraf.rs", "nova.rs", "b92.net", "rts.rs", "n1info.rs", "noizz.rs",
    "lepotaizdravlje.rs", "zena.blic.rs", "story.rs", "lepaisrecna.rs", "wannabemagazine.com", "elle.rs", "cliche.rs",
}


def _base_host(h: str) -> str:
    h = (h or "").lower().removeprefix("www.")
    return h


def media_hosts() -> set[str]:
    """Static list + every host the Trend agent reads as news (RSS sources)."""
    from .. import db
    hosts = set(MEDIA_HOSTS)
    for r in db.all("select url from sources"):
        h = _base_host(urlsplit(r["url"]).hostname or "")
        if h:
            hosts.add(h)
            site = _site(h)
            if site and site != h:
                hosts.add(site)   # feeds.vogue.com -> vogue.com; never a public suffix such as co.uk
    return {x for x in hosts if x and _PSL(x).domain}   # a bare suffix never blocks a whole namespace


def is_media(url: str, extra: set[str] | None = None) -> bool:
    h = _base_host(urlsplit(url).hostname or "")
    hosts = extra if extra is not None else media_hosts()
    return any(h == m or h.endswith("." + m) for m in hosts)


def gather_candidates(brand_urls: list[str], *, exclude_hosts: set[str] | None = None) -> tuple[list[dict], list[str]]:
    """Photos from the official pages of the brand/place (ids b1, b2…) and problems. The pages the Designer named are read
    first, then the press/lookbook/campaign pages they link to on the same site (MAX_PAGES in all). Pages of media sites,
    agencies and platforms are refused, and so are photos hosted there. Never raises: a page that can't be read is skipped."""
    cands: list[dict] = []
    problems: list[str] = []
    seen_pages: set[str] = set()
    hosts = media_hosts() | (exclude_hosts or set())
    queue = [(u, True) for u in brand_urls[:4]]   # (url, named by the Designer); followed press pages are added after them
    while queue:
        url, named = queue.pop(0)
        if len(seen_pages) >= MAX_PAGES or len(cands) >= MAX_CANDIDATES:
            break
        if not isinstance(url, str) or not url.startswith(("https://", "http://")) or url in seen_pages:
            continue
        if "instagram.com" in url or is_media(url, hosts):
            if named:
                problems.append(f"{urlsplit(url).hostname}: medijski sajt ili platforma, slike se odatle ne preuzimaju")
            continue
        seen_pages.add(url)
        follow: list[str] | None = [] if named else None
        try:
            cands += [c for c in page_candidates(url, brand=True, follow=follow)
                      if c["kind"] == "instagram" or not is_media(c["image_url"], hosts)]
        except Exception as e:  # noqa: BLE001 - research is best effort
            problems.append(f"{urlsplit(url).hostname}: {str(e)[:120]}")
        queue += [(u, False) for u in (follow or []) if u not in seen_pages]
    uniq, seen = [], set()
    for c in cands:
        if c["image_url"] not in seen:
            seen.add(c["image_url"])
            uniq.append(c)
    for i, c in enumerate(uniq[:MAX_CANDIDATES]):
        c["id"] = f"b{i + 1}"
    return uniq[:MAX_CANDIDATES], problems


# ------------------------------------------------------------------ Pexels (free licence, credit the photographer)
PEXELS_API = "https://api.pexels.com/v1/search"


def pexels_search(query: str, key: str, per_page: int = 4, orientation: str = "landscape") -> list[dict]:
    """Pexels photos for one query. Their licence allows free commercial use; we always credit
    "Foto: <photographer> / Pexels" with a link (help.pexels.com). The free key allows 200 requests/hour."""
    r = httpx.get(PEXELS_API, params={"query": query[:100], "per_page": per_page, "orientation": orientation, "size": "large"},
                  headers={"Authorization": key, "User-Agent": UA}, timeout=get_settings().http_timeout / 2)
    if r.status_code >= 400:
        raise ImageRejected(f"Pexels {r.status_code}")
    out = []
    for ph in r.json().get("photos", []):
        src = ph.get("src") or {}
        if not src.get("original") or (ph.get("width") or 0) < MIN_WIDTH:
            continue
        out.append({"kind": "image", "stock": "pexels", "image_url": src["original"] + "?auto=compress&cs=tinysrgb&w=2000",
                    "preview_url": src.get("medium") or src.get("small"), "page_url": ph.get("url"),
                    "host": "pexels.com", "publisher": f"{ph.get('photographer') or 'Pexels'} / Pexels",
                    "photographer_url": ph.get("photographer_url"), "page_title": "", "alt": (ph.get("alt") or "")[:200],
                    "width": ph.get("width"), "brand_page": False})
    return out


# ------------------------------------------------------------------ Pixabay (pixabay.com/api/docs, checked 2026-12-12)
# Free for commercial use. API terms: searches cached 24 h, no permanent hotlinking (we download the photo to our server
# and upload it to WordPress), show where the photo comes from (credit "Foto: <author> / Pixabay" with link), no
# systematic mass downloads (we search a few queries per text), 100 requests / 60 s per key.
PIXABAY_API = "https://pixabay.com/api/"
CACHE_HOURS = 24


def _cached(name: str, params: dict, fetch) -> dict:
    import json
    import time

    from . import storage
    key = hashlib.sha256((name + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    rel = f"cache/{name}/{key}.json"
    p = storage.resolve(rel)
    if p and time.time() - p.stat().st_mtime < CACHE_HOURS * 3600:
        return json.loads(p.read_text())
    data = fetch()
    storage.save(rel, json.dumps(data).encode())
    return data


def pixabay_search(query: str, key: str, per_page: int = 4) -> list[dict]:
    params = {"q": query[:100], "image_type": "photo", "orientation": "horizontal", "safesearch": "true",
              "min_width": MIN_WIDTH, "per_page": max(3, per_page), "order": "popular"}

    def fetch() -> dict:
        r = httpx.get(PIXABAY_API, params={**params, "key": key}, headers={"User-Agent": UA},
                      timeout=get_settings().http_timeout / 2)
        if r.status_code >= 400:
            raise ImageRejected(f"Pixabay {r.status_code}")
        return r.json()
    out = []
    for hit in _cached("pixabay", params, fetch).get("hits", [])[:per_page]:
        big = hit.get("fullHDURL") or hit.get("largeImageURL")   # 1280 px; 1920 px once Pixabay approves full API access
        if not big or (hit.get("imageWidth") or 0) < MIN_WIDTH:
            continue
        author = hit.get("user") or "Pixabay"
        out.append({"kind": "image", "stock": "pixabay", "image_url": big, "preview_url": hit.get("webformatURL") or hit.get("previewURL"),
                    "page_url": hit.get("pageURL"), "host": "pixabay.com", "publisher": f"{author} / Pixabay",
                    "photographer_url": f"https://pixabay.com/users/{author}-{hit.get('user_id')}/" if hit.get("user_id") else None,
                    "page_title": "", "alt": (hit.get("tags") or "")[:200], "width": hit.get("imageWidth"), "brand_page": False})
    return out


def pixabay_again(page_url: str, key: str) -> str:
    """A fresh address of a Pixabay photo found earlier (their file addresses expire): by the number in its page address."""
    m = re.search(r"-(\d+)/?$", page_url or "")
    if not m:
        raise ImageRejected("adresa fotografije je istekla")
    r = httpx.get(PIXABAY_API, params={"id": m.group(1), "key": key}, headers={"User-Agent": UA}, timeout=get_settings().http_timeout / 2)
    hits = r.json().get("hits", []) if r.status_code < 400 else []
    if not hits or not (hits[0].get("fullHDURL") or hits[0].get("largeImageURL")):
        raise ImageRejected("fotografija više nije dostupna na Pixabay-u")
    return hits[0].get("fullHDURL") or hits[0]["largeImageURL"]


def stock_search(provider: str, query: str, key: str) -> list[dict]:
    return pixabay_search(query, key) if provider == "pixabay" else pexels_search(query, key)


def thumbnail(data: bytes, width: int = 384) -> bytes:
    """Small JPEG preview for the Designer to look at (cheap in tokens)."""
    img = Image.open(io.BytesIO(data))
    w, h = img.size
    if w * h > MAX_PIXELS:
        raise ImageRejected("slika je prevelika")
    img = img.convert("RGB")
    img.thumbnail((width, width * 2))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=70)
    return out.getvalue()


def fetch_preview(url: str) -> bytes:
    data, _, _ = _get(url, "image/jpeg,image/png,image/webp,image/*;q=0.8", MAX_IMAGE_BYTES)
    return thumbnail(data)


def download_image(url: str) -> tuple[bytes, int, int]:
    """A checked, web-ready JPEG (bytes, width, height) or ImageRejected."""
    data, ctype, _ = _get(url, "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8", MAX_IMAGE_BYTES)
    return normalize(data)


def flatten(img: Image.Image) -> Image.Image:
    """RGB for a JPEG. A photo with a REAL transparency channel (PNG/WebP packshot) gets white where it is transparent
    (owner 2026-12-21): before this the hidden colour of those pixels showed, often black. Only the alpha the file itself
    carries is used; a white background is never taken for transparent and nothing is cut out."""
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.getchannel("A"))
        return base
    return img.convert("RGB")


def normalize(data: bytes) -> tuple[bytes, int, int]:
    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size  # header only: a decompression bomb is refused before decoding
        if w * h > MAX_PIXELS:
            raise ImageRejected(f"slika je prevelika ({w}x{h})")
        from PIL import ImageOps
        img = ImageOps.exif_transpose(img)   # a phone photo stands the way it was taken (PR 42)
        w, h = img.size
        if w < MIN_WIDTH:
            raise ImageRejected(f"slika je premala ({w}x{h}); najmanje {MIN_WIDTH} px širine")
        img = flatten(img)
    except ImageRejected:
        raise
    except Exception as e:  # noqa: BLE001
        raise ImageRejected(f"nije ispravna slika: {str(e)[:80]}") from e
    if w > MAX_WIDTH:
        img = img.resize((MAX_WIDTH, round(h * MAX_WIDTH / w)), Image.LANCZOS)
    out = io.BytesIO()
    img.save(out, "JPEG", quality=88, optimize=True, progressive=True)
    return out.getvalue(), img.size[0], img.size[1]


def credit_for(c: dict) -> str:
    return f"Foto: {c.get('publisher') or c.get('host')}"


def license_for(c: dict) -> str:
    if c.get("stock") == "pixabay":
        return (f"Pixabay licenca (besplatno, i za komercijalnu upotrebu), {c.get('page_url')}. "
                f"Slika je preuzeta na naš server (Pixabay ne dozvoljava trajno linkovanje); autor se potpisuje uz sliku.")
    if c.get("stock") == "pexels":
        return (f"Pexels licenca (besplatno, i za komercijalnu upotrebu), {c.get('page_url')}. "
                f"Potpis fotografa se objavljuje uz sliku.")
    from .product_sources import KIND_LABEL   # lazy: product_sources imports this module
    where = KIND_LABEL.get(c.get("source_kind") or "", "stranica brenda ili mesta")
    from .photo_checks import safe_url   # lazy: photo_checks imports this module
    found = ""
    if c.get("image_host") and c.get("found_via"):   # PR 33: the page is the source; the photo server is only where the file is
        found = f" Fajl fotografije: {c['image_host']} (pronađen na stranici kao: {c['found_via']})."
    return (f"Tuđa fotografija — izvor: {where}, {safe_url(c.get('page_url') or '')}.{found} Fotografija je pronađena na navedenom izvoru. Vlasnik autorskih prava "
            f"i dozvola za ponovno objavljivanje nisu automatski potvrđeni. Potrebno je proveriti uslove korišćenja. "
            f"Navođenje izvora nije zamena za dozvolu.")


# ------------------------------------------------------------------ AI photos: Cliché house style (owner 2026-12-14)
# The Designer writes what is in the picture; the look is fixed here, so every AI photo on cliche.rs reads as one
# magazine whatever model wrote the prompt. Palettes match services/renderer.PALETTES.
PALETTE_LOOK = {
    "ivory": "soft diffused daylight, warm ivory, cream and off-white tones, gentle shadows, airy and calm",
    "noir": "low-key light, deep blacks and rich shadows, one warm highlight, cinematic contrast, night-time elegance",
    "champagne": "golden-hour warmth, champagne, sand and soft gold tones, a subtle glow",
    "blush": "soft rosy light, blush pink, nude and dusty-rose tones, delicate and romantic",
    "sage": "fresh natural light, sage green, linen and stone tones, organic textures, botanical calm",
}
STYLE_LOOK = {
    "editorial_photo": ("high-end fashion and lifestyle magazine editorial photograph, medium-format camera, 85mm lens, "
                        "shallow depth of field, natural skin texture, refined styling, considered composition"),
    "still_life": ("luxury still-life photograph on a styled set, sculpted soft light, precise reflections, "
                   "tactile materials, clean background with depth"),
    "illustration": "refined editorial illustration for a fashion magazine, restrained palette, gouache and fine line",
    "graphic": "minimal editorial graphic composition, geometric shapes, paper and fabric textures, generous negative space",
    # weekly horoscope (owner 2026-12-14): humorous, deadpan and stylish, never silly-cheap
    "humor_animals": ("witty fashion-editorial photograph of an animal posing like a model in a styled outfit with one or two "
                      "telling props, seamless pastel studio backdrop or chic interior, soft daylight, deadpan expression, "
                      "crisp fur and fabric detail, playful but elegant"),
    "humor_illustration": ("witty editorial fashion illustration, confident ink lines and gouache texture, playful exaggerated "
                           "poses, expressive faces, refined palette, magazine humour column"),
    "humor_people": ("candid, funny lifestyle editorial photograph of fictional models in a comic everyday situation, "
                     "expressive faces, stylish outfits, warm on-camera flash, slightly chaotic yet chic"),
}
HOROSCOPE_STYLE = {"zivotinje": "humor_animals", "ilustracija": "humor_illustration", "ljudi": "humor_people"}
HOUSE_RULES = ("Professional magazine-quality image for Cliché, a Belgrade fashion and lifestyle magazine; subtle film grain, "
               "true-to-life colour grading, nothing cluttered or kitsch. Absolutely no text, letters, numbers, captions, "
               "watermarks, logos or brand marks anywhere in the image. Any people are fictional models, never a recognisable "
               "real person or celebrity; no recognisable branded products. Natural anatomy and hands.")
ROLE_LOOK = {   # featured: the web card shows it in a near-square panel and social cards crop it again
    "featured": "Square composition, main subject centred and well clear of the edges.",
    "inline": "Landscape composition for an article column, one clear subject, calm background.",
}


def ai_prompt(prompt: str, *, palette: str | None = None, style: str | None = None, role: str = "inline") -> str:
    """The Designer's scene description plus the Cliché look for its palette and style."""
    scene = re.sub(r"\s+", " ", (prompt or "").strip()).rstrip(".")[:1200] or "A quiet, elegant lifestyle scene"
    look = [STYLE_LOOK.get(style or "", STYLE_LOOK["editorial_photo"]), PALETTE_LOOK.get(palette or "", PALETTE_LOOK["ivory"])]
    return f"{scene}. Look: {'; '.join(look)}. {ROLE_LOOK.get(role, ROLE_LOOK['inline'])} {HOUSE_RULES}"


# ------------------------------------------------------------------ placing images in the text
def _norm(s: str) -> str:
    return re.sub(r"[^\w]+", " ", (s or "").lower()).strip()


def _fold(s: str) -> str:
    """lowercase ASCII words, markdown links reduced to their text: for finding a product's name in a paragraph."""
    import unicodedata
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s or "")
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’`]", "", s)).strip()


def compose(body_md: str, inline: list[dict]) -> list[dict]:
    """Split the body into parts [{"md": …}, {"asset": …}, …]. An image goes at the END of the section whose
    heading it names (as in the older cliche.rs pieces: the photo closes the section it illustrates). Images with
    an unknown heading are spread evenly over the sections; without headings, over the paragraphs."""
    lines = (body_md or "").split("\n")
    heads = [(i, len(m.group(1)), _norm(m.group(2))) for i, ln in enumerate(lines)
             if (m := re.match(r"^(#{2,4})\s+(.*)$", ln.strip()))]
    inline = sorted(inline, key=lambda a: a.get("sort", 0))
    at: dict[int, list[dict]] = {}   # insert before line index (len(lines) = end)

    def section_end(h_idx: int) -> int:
        i, lvl, _ = heads[h_idx]
        for j, l2, _ in heads[h_idx + 1:]:
            if l2 <= lvl:
                return j
        return len(lines)

    unplaced = []
    used: set[int] = set()
    # paragraphs (a run of text lines, a whole list counts as one) for photos placed after the paragraph that names a
    # product: placement "¶ <words>" (owner 2026-12-17: products are often named in a paragraph or list, not a heading)
    blocks: list[tuple[int, int, str]] = []
    i = 0
    while i < len(lines):
        if lines[i].strip() and not re.match(r"^#{1,6}\s", lines[i].strip()):
            j = i
            while j + 1 < len(lines) and lines[j + 1].strip() and not re.match(r"^#{1,6}\s", lines[j + 1].strip()):
                j += 1
            while j + 2 < len(lines) and not lines[j + 1].strip() and re.match(r"^\s*(?:[-*+]|\d+[.)])\s", lines[j + 2]) \
                    and re.match(r"^\s*(?:[-*+]|\d+[.)])\s", lines[j]):   # a loose list stays one block
                j += 2
                while j + 1 < len(lines) and lines[j + 1].strip() and not re.match(r"^#{1,6}\s", lines[j + 1].strip()):
                    j += 1
            blocks.append((i, j, " " + _fold("\n".join(lines[i:j + 1])) + " "))
            i = j + 1
        else:
            i += 1
    for a in inline:
        pl = a.get("placement") or ""
        if pl.startswith("¶"):
            needle = " " + _fold(pl[1:]) + " "
            hit = next((b for b in blocks if needle.strip() and needle in b[2]), None)
            if hit:
                at.setdefault(hit[1] + 1, []).append(a)
            else:
                unplaced.append(a)
            continue
        key = _norm(pl)
        hit = next((n for n, (_, _, t) in enumerate(heads) if key and t == key and n not in used), None)
        if hit is None:
            hit = next((n for n, (_, _, t) in enumerate(heads) if key and (key in t or t in key) and t and n not in used), None)
        if hit is None:
            unplaced.append(a)
            continue
        used.add(hit)
        at.setdefault(section_end(hit), []).append(a)
    if unplaced:
        if heads:
            free = [n for n in range(len(heads)) if n not in used] or list(range(len(heads)))
            for k, a in enumerate(unplaced):
                n = free[min(len(free) - 1, ((2 * k + 1) * len(free)) // (2 * len(unplaced)))]
                at.setdefault(section_end(n), []).append(a)
        else:
            paras = [i for i, ln in enumerate(lines) if ln.strip() and (i + 1 == len(lines) or not lines[i + 1].strip())]
            for k, a in enumerate(unplaced):
                if paras:
                    p = paras[min(len(paras) - 1, ((k + 1) * len(paras)) // (len(unplaced) + 1))]
                    at.setdefault(p + 1, []).append(a)
                else:
                    at.setdefault(len(lines), []).append(a)
    parts: list[dict] = []
    start = 0
    for cut in sorted(at):
        chunk = "\n".join(lines[start:cut]).strip("\n")
        if chunk.strip():
            parts.append({"md": chunk})
        parts += [{"asset": a} for a in at[cut]]
        start = cut
    rest = "\n".join(lines[start:]).strip("\n")
    if rest.strip():
        parts.append({"md": rest})
    return parts


def embed_hash(url: str) -> str:
    return hashlib.sha256(("embed|" + url).encode()).hexdigest()
