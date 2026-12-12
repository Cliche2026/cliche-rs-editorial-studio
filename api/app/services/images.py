"""Photos for the body of an article (owner's request 2026-12-12: a featured image plus one to three images in the
text, like the older cliche.rs fashion pieces), including photos taken from a brand's own website or Instagram.

* Candidates are collected from the article's sources and links and from the brand's official pages that the
  Designer names. Only the Designer picks among them; nothing here invents a URL.
* Every download goes through the same public-internet check as RSS (no private network, pinned IP, limited size)
  and must be a real image of at least MIN_WIDTH pixels.
* A third-party photo always carries its source: caption "Foto: <brand/medij>", the page it came from, and the
  third_party flag the owner sees on the package before approving.
"""
from __future__ import annotations

import hashlib
import io
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image

from ..config import get_settings
from .rss import UnsafeUrl, _pinned, check_public_url

UA = "ClicheEditorialStudio/1.0 (+editorial image research; credits every source)"
MAX_PAGE_BYTES = 2_500_000
MAX_IMAGE_BYTES = 15_000_000
MIN_WIDTH = 800          # smaller photos look blurry in the article column
MAX_WIDTH = 2000         # larger ones are scaled down (WordPress makes its own sizes from this)
MAX_PIXELS = 60_000_000
MAX_PAGES = 6
MAX_CANDIDATES = 14
MAX_INLINE = 3
INSTAGRAM_POST = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(?:p|reel)/([A-Za-z0-9_-]{5,40})")
SKIP_IMG = re.compile(r"logo|icon|sprite|avatar|favicon|placeholder|blank|pixel|badge|banner-ad|/ads?/", re.I)


class ImageRejected(Exception):
    pass


def _get(url: str, accept: str, limit: int, max_redirects: int = 5) -> tuple[bytes, str, str]:
    """Public-internet GET with a size limit. Returns (body, content-type, final url)."""
    for _ in range(max_redirects + 1):
        target, host_header, ext = _pinned(url, check_public_url(url))
        with httpx.Client(timeout=get_settings().http_timeout / 2, follow_redirects=False, trust_env=False) as c:
            with c.stream("GET", target, extensions=ext, headers={"User-Agent": UA, "Accept": accept, **host_header}) as r:
                if r.is_redirect and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    raise ImageRejected(f"{urlsplit(url).hostname} je vratio {r.status_code}")
                buf = bytearray()
                for chunk in r.iter_bytes():
                    buf += chunk
                    if len(buf) > limit:
                        raise ImageRejected("datoteka je prevelika")
                return bytes(buf), r.headers.get("content-type", ""), url
    raise UnsafeUrl("previše preusmeravanja")


# ------------------------------------------------------------------ page parsing
class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.imgs: list[dict] = []
        self.links: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            k = (a.get("property") or a.get("name") or "").lower()
            if k in ("og:image", "og:image:secure_url", "twitter:image", "og:site_name", "og:title", "og:image:alt") and a.get("content"):
                self.meta.setdefault(k, a["content"].strip())
        elif tag == "img" and len(self.imgs) < 80:
            src = a.get("src") or a.get("data-src") or a.get("data-lazy-src") or ""
            best_w = int(a["width"]) if a.get("width", "").isdigit() else 0
            srcset = a.get("srcset") or a.get("data-srcset") or ""
            for part in srcset.split(","):
                bits = part.strip().split()
                if len(bits) == 2 and bits[1].endswith("w") and bits[1][:-1].isdigit() and int(bits[1][:-1]) >= best_w:
                    best_w, src = int(bits[1][:-1]), bits[0]
            if src and not src.startswith("data:"):
                self.imgs.append({"src": src, "width": best_w, "alt": a.get("alt", "")[:200]})
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and len(self.title) < 200:
            self.title += data.strip()


def page_candidates(page_url: str, *, brand: bool = False) -> list[dict]:
    """Images worth considering on one page: its share image (og:image, usually a campaign/press photo),
    large photos in the page, and Instagram post links (embedded, never downloaded)."""
    body, ctype, final = _get(page_url, "text/html,application/xhtml+xml", MAX_PAGE_BYTES)
    if "html" not in ctype.lower():
        return []
    p = _PageParser()
    p.feed(body.decode("utf-8", "replace"))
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

    for k in ("og:image:secure_url", "og:image", "twitter:image"):
        if p.meta.get(k):
            add("image", p.meta[k], p.meta.get("og:image:alt", ""))
            break
    for im in sorted(p.imgs, key=lambda x: -x["width"]):
        if im["width"] >= MIN_WIDTH and not SKIP_IMG.search(im["src"]):
            add("image", im["src"], im["alt"], im["width"])
        if len(out) >= 4:
            break
    for href in p.links:
        m = INSTAGRAM_POST.match(href)
        if m:
            add("instagram", f"https://www.instagram.com/p/{m.group(1)}/")
    return out


def gather_candidates(page_urls: list[str], brand_urls: list[str] = ()) -> tuple[list[dict], list[str]]:
    """(candidates with ids c1, c2…, problems). Never raises: a page that can't be read is just skipped."""
    cands: list[dict] = []
    problems: list[str] = []
    seen_pages: set[str] = set()
    todo = [(u, True) for u in brand_urls[:2]] + [(u, False) for u in page_urls]
    for url, brand in todo:
        if len(seen_pages) >= MAX_PAGES or len(cands) >= MAX_CANDIDATES:
            break
        if not url or url in seen_pages or "instagram.com" in url:
            continue
        seen_pages.add(url)
        try:
            cands += page_candidates(url, brand=brand)
        except Exception as e:  # noqa: BLE001 - research is best effort
            problems.append(f"{urlsplit(url).hostname}: {str(e)[:120]}")
    uniq, seen = [], set()
    for c in cands:
        if c["image_url"] not in seen:
            seen.add(c["image_url"])
            uniq.append(c)
    for i, c in enumerate(uniq[:MAX_CANDIDATES]):
        c["id"] = f"c{i + 1}"
    return uniq[:MAX_CANDIDATES], problems


def download_image(url: str) -> tuple[bytes, int, int]:
    """A checked, web-ready JPEG (bytes, width, height) or ImageRejected."""
    data, ctype, _ = _get(url, "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8", MAX_IMAGE_BYTES)
    return normalize(data)


def normalize(data: bytes) -> tuple[bytes, int, int]:
    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size  # header only: a decompression bomb is refused before decoding
        if w * h > MAX_PIXELS:
            raise ImageRejected(f"slika je prevelika ({w}x{h})")
        if w < MIN_WIDTH:
            raise ImageRejected(f"slika je premala ({w}x{h}); najmanje {MIN_WIDTH} px širine")
        img = img.convert("RGB")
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


# ------------------------------------------------------------------ placing images in the text
def _norm(s: str) -> str:
    return re.sub(r"[^\w]+", " ", (s or "").lower()).strip()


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
    for a in inline:
        key = _norm(a.get("placement") or "")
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
