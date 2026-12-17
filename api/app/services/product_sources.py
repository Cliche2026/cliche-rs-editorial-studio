"""Where a product's photo may come from, for every Cliché category (owner 2026-12-17).

Root cause found by the photo test: every page Milica cited as a source of a text was treated as a news site, so the
official sites of the brands she researched (volvocars.com, audi.rs, mercedes-benz.rs...) were refused as "media".
Now a page is classified on its own, for the brand of THIS product (not any brand of the text):

* "medij"      — media, agencies, platforms (images.MEDIA_HOSTS), and a page the text cites that belongs to no brand of
                 the text: never opened, never a source of photos;
* "press"      — press / media / newsroom pages on the product brand's presumed site;
* "brend"      — the product brand's PRESUMED official site: the host carries the brand's name (volvocars.com,
                 loreal-paris.rs, hotelmoskva.rs). A name match is not proof of who owns the domain, so it is always
                 shown as "pretpostavljeni" (presumed); confirming ownership needs a list kept by the owner (next phase);
* "prodavac"   — a shop: the address or the page itself shows a product for sale (product path, schema.org Product with
                 an offer, og:type product). Photos allowed, rights unconfirmed;
* "drugi_brend"— the presumed site of ANOTHER brand of the text: not a source for this product;
* "nepoznat"   — anything else: not confirmed as a shop nor as the brand's site. Its photos are not used.

The page is classified again at its final address after redirects; photos are taken only when that address is still
an allowed source (and, for brand pages, the same site).

When Milica's link does not work, Nina keeps the product's brand and name and tries other official pages, using only
what Studio already knows (no new search service, no paid call, no invented address):
1. Milica's product link;
2. a link Milica wrote that the link check removed, when the page was not "gone" (403 / no answer, not 404). For
   texts written before the link check kept removed addresses, the address is read from the writer's saved output;
3. other links of the text on the product brand's site whose address names the model;
4. the brand site's own map (robots.txt → sitemap.xml) on brand hosts the text links to: pages on that same site whose
   address names the model.
The search does not stop at photo ADDRESSES: each photo is downloaded and checked (a real image, at least
images.MIN_WIDTH wide, not too large) and only usable photos count. When no usable photo shows evidence of this
product (model in the photo's description or file name, or in the page's address or title), the fallbacks are tried
too, so the Designer gets candidates from several official pages to choose from — always within the limits below.

Every request (robots.txt, sitemaps, pages, photos) goes through one Budget: requests, bytes and seconds, with each
request's timeout cut to the time left. robots.txt is honoured for pages and sitemaps; a site that refuses (403, 429,
a protection page) is reported, never retried or worked around.
"""
from __future__ import annotations

import re
import threading
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from . import images
from .rss import UnsafeUrl

# words that say nothing about which brand a site belongs to
GENERIC = {"the", "and", "hotel", "hotels", "restoran", "restaurant", "resort", "spa", "beauty", "cosmetics", "store",
           "shop", "official", "group", "cars", "car", "auto", "paris", "london", "new", "york", "club", "cafe", "bar",
           "studio", "home", "fashion", "parfums", "parfum", "collection", "srbija", "serbia", "beograd", "belgrade",
           "company", "brand", "by", "de", "la", "le", "of", "for", "d", "s"}
# a brand label followed by one of these is still the brand's own site (volvocars, lorealparis, bmwgroup, hotelmoskva...)
CORP_SUFFIX = ("cars", "car", "auto", "group", "global", "official", "store", "shop", "paris", "beauty", "cosmetics",
               "mobile", "electronics", "hotels", "hotel", "resorts", "resort", "online", "world", "brand", "fashion",
               "home", "usa", "uk", "eu", "rs", "srbija", "serbia")
PRESS_LABELS = {"press", "presse", "media", "newsroom", "pressroom", "news", "mediacenter", "mediacentre"}
SHOP_PATH = re.compile(r"/(?:p|pd|pdp|product|products|proizvod|proizvodi|artikal|artikli|shop|kupi|buy|item|sku)(?:[/_-]|$)"
                       r"|[-_/]p\d{4,}|\d{6,}\.html?$", re.I)
SHOP_PAGE = re.compile(r'"@type"\s*:\s*"Product"[\s\S]{0,4000}?"offers"|property=["\']og:type["\']\s+content=["\']product'
                       r'|itemprop=["\']price["\']|property=["\']product:price', re.I)
KIND_LABEL = {"brend": "pretpostavljeni zvanični sajt brenda", "press": "pretpostavljeni press centar brenda",
              "prodavac": "prodavnica", "medij": "medijski sajt (blokiran)",
              "drugi_brend": "sajt drugog brenda iz teksta", "nepoznat": "nepoznat, nepotvrđen izvor"}
USABLE_KINDS = {"brend", "press", "prodavac"}
PROTECTION = re.compile(r"(?i)captcha|checking your browser|just a moment\.\.\.|access denied|attention required|"
                        r"verify you are human|cf-challenge|px-captcha")   # only these give photos; "nepoznat" never automatically
UA_TOKEN = "ClicheEditorialStudio"
ENOUGH = 2               # usable photos of this product that end the search (when one of them names the product)
MAX_PAGES = 4            # product pages opened per product (primary + fallbacks)
MAX_SITEMAPS = 4         # sitemap files read per brand host
MAX_USABLE = 5           # usable photos kept per product
PER_PAGE = 5             # photos tried from one page
SITEMAP_BYTES = 3_000_000
ROBOTS_BYTES = 200_000


class Budget:
    """Network limits for one search (the photo test, or one article in production), shared by its threads. Every
    request reserves its slot, its bytes (the size limit it may read) and its time BEFORE it starts, under a lock; each
    redirect it follows takes one more slot. Bytes are counted as read (webget stats), failed and cut transfers too.

    Source rules (owner 2026-12-17): robots.txt is honoured for every request — pages, sitemaps, photos and every
    redirect target — following RFC 9309: no robots.txt (4xx) means no rules; a robots.txt that can't be read because
    of a server (5xx) or network error means "everything disallowed" for that site in this search. Refused requests
    are reported, never repeated."""

    def __init__(self, *, requests: int, max_bytes: int, seconds: int, per_request: float) -> None:
        self.max_requests, self.max_bytes, self.seconds, self.per_request = requests, max_bytes, seconds, per_request
        self.until = time.monotonic() + seconds
        self.requests = 0
        self.bytes = 0          # bytes read, plus bytes reserved by requests still running
        self._l = threading.Lock()
        self._robots: dict[str, tuple[RobotFileParser | None, str, str]] = {}

    def left(self) -> str | None:
        if time.monotonic() > self.until - 1:
            return f"preskočeno: dostignuto vremensko ograničenje od {self.seconds} s"
        if self.requests >= self.max_requests:
            return f"preskočeno: dostignuto ograničenje od {self.max_requests} zahteva"
        if self.bytes >= self.max_bytes:
            return f"preskočeno: dostignuto ograničenje od {self.max_bytes / 1_000_000:g} MB preuzetih podataka"
        return None

    def _slot(self) -> str | None:
        with self._l:
            if (stop := self.left()):
                return stop
            self.requests += 1
        return None

    def get(self, url: str, accept: str, limit: int, *, robots: bool = True) -> tuple[bytes, str, str]:
        if robots and (why := self.refused(url)):
            raise images.ImageRejected(why)
        with self._l:
            if (stop := self.left()):
                raise images.ImageRejected(stop)
            self.requests += 1
            reserve = min(limit, self.max_bytes - self.bytes)
            self.bytes += reserve
        timeout = max(1.0, min(self.per_request, self.until - time.monotonic()))
        stats: dict = {}

        def hop(target: str) -> str | None:   # each redirect: one more request, and the target's robots.txt
            return self._slot() or (self.refused(target) if robots else None)
        try:
            return images._get(url, accept, reserve, timeout=timeout, check_redirect=hop, stats=stats)
        except images.ImageRejected as e:
            if reserve < limit and "prevelika" in str(e):
                raise images.ImageRejected(f"preskočeno: ukupno ograničenje od {self.max_bytes / 1_000_000:g} MB preuzetih podataka") from e
            raise
        finally:
            with self._l:
                self.bytes += stats.get("bytes", 0) - reserve   # what was really read (a cut transfer too)

    def robots(self, base: str) -> tuple[RobotFileParser | None, str, str]:
        """(rules, raw text, refusal) for a site, read once per search. rules None = no rules; refusal = the site's
        robots.txt could not be read because of a server or network error (RFC 9309: then nothing is read there)."""
        if base in self._robots:
            return self._robots[base]
        parsed, raw, refusal = None, "", ""
        try:
            body, _, _ = self.get(base + "/robots.txt", "text/plain,*/*", ROBOTS_BYTES, robots=False)
            raw = body.decode("utf-8", "replace")
            parsed = RobotFileParser()
            parsed.parse(raw.splitlines())
        except UnsafeUrl:
            raise
        except images.ImageRejected as e:
            m = re.search(r"vratio (\d{3})", str(e))
            if m and 400 <= int(m.group(1)) < 500:
                pass   # "unavailable" (404, 403...): no rules apply
            elif str(e).startswith("preskočeno"):
                refusal = str(e)   # out of budget: nothing more is read anyway
            else:
                refusal = (f"robots.txt sajta {_host(base)} trenutno nije dostupan ({str(e)[:60]}); po pravilu RFC 9309 "
                           "sajt se tada ne čita")
        except Exception as e:  # noqa: BLE001
            refusal = f"robots.txt sajta {_host(base)} trenutno nije dostupan ({str(e)[:60]}); sajt se tada ne čita"
        self._robots[base] = (parsed, raw, refusal)
        return self._robots[base]

    def refused(self, url: str) -> str | None:
        """Why robots.txt does not let Studio read this address, or None."""
        p = urlsplit(url)
        rules, _, refusal = self.robots(f"{p.scheme}://{p.netloc}")
        if refusal:
            return refusal
        if rules is not None and not rules.can_fetch(UA_TOKEN, url):
            return f"robots.txt sajta {p.hostname} ne dozvoljava automatsko čitanje ove adrese"
        return None


def production_budget() -> Budget:
    """Per article, for Nina's product search in production (pages, robots, sitemaps and the photos it checks)."""
    return Budget(requests=60, max_bytes=120_000_000, seconds=150, per_request=20)


def fold(s: str) -> str:
    """lowercase ASCII words: "L'Oréal Paris" -> "loreal paris", "Mercedes-Benz" -> "mercedes benz"."""
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"['’`]", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _labels(host: str) -> list[str]:
    host = (host or "").lower().removeprefix("www.")
    return [x for x in re.split(r"[.\-]", fold(host).replace(" ", "-")) if x] if host else []


def brand_keys(brand: str) -> list[str]:
    """What the brand's own host may be called: the whole name joined ("mercedesbenz", "loreal", "hotelmoskva") and
    its distinctive words ("moskva"); generic words alone never identify a brand."""
    words = fold(brand).split()
    keys = []
    if words:
        keys.append("".join(words))
        distinct = [w for w in words if w not in GENERIC and len(w) >= 3]
        if len(distinct) == 1 and distinct[0] not in keys:
            keys.append(distinct[0])
    return [k for k in keys if len(k) >= 2]


def is_brand_host(host: str, brand: str) -> bool:
    """The host carries the brand's name. A PRESUMPTION, not proof of ownership."""
    labels = _labels(host)
    if not labels or not brand:
        return False
    joins = set(labels) | {a + b for a, b in zip(labels, labels[1:])} | {"".join(labels[:-1])}
    for k in brand_keys(brand):
        if k in joins:
            return True
        for lab in labels:
            if lab.startswith(k) and lab[len(k):] in CORP_SUFFIX:
                return True
    return False


def classify(url: str, brand: str, media: set[str], *, other_brands: list[str] | None = None, page: str = "") -> str:
    """The kind of source a page is FOR THIS PRODUCT'S BRAND. page = the page's HTML, when it was opened."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if images.is_media(url, media):
        return "medij"
    if is_brand_host(host, brand):
        labels = _labels(host)
        if (labels and labels[0] in PRESS_LABELS) or images.PRESS_PATH.search(urlsplit(url).path):
            return "press"
        return "brend"
    if any(is_brand_host(host, b) for b in (other_brands or []) if b and fold(b) != fold(brand)):
        return "drugi_brend"
    if SHOP_PATH.search(urlsplit(url).path or "") or (page and SHOP_PAGE.search(page[:400_000])):
        return "prodavac"
    return "nepoznat"


def shop_hint(url: str) -> str:
    return "prodavnica" if SHOP_PATH.search(urlsplit(url).path or "") else "nepoznat"


# ------------------------------------------------------------------ what the text knows
def text_brands(v: dict) -> list[str]:
    return [p.get("brand") for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict) and p.get("brand")]


def _host(u: str) -> str:
    return (urlsplit(u or "").hostname or "").lower().removeprefix("www.")


def media_hosts_for(v: dict) -> set[str]:
    """Hosts never used for photos for this text: the general list plus the text's cited pages that belong to no
    brand of the text (the old rule blocked all cited pages, the brands' own sites too). A shop whose product page
    is a product link of the text stays allowed (its address looks like a product page, not an article)."""
    brands = text_brands(v)
    product_hosts = {_host(u) for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict)
                     for u in [p.get("url") or p.get("url_removed") or ""] if u and shop_hint(u) == "prodavnica"}
    cited = {_host(s.get("url")) for s in (v.get("sources") or []) if isinstance(s, dict) and s.get("url")}
    return images.media_hosts() | {h for h in cited if h and h not in product_hosts and not any(is_brand_host(h, b) for b in brands)}


REMOVED_LINK = re.compile(r"Uklonjen link „([^“]{1,80})“ \((https?://[^)\s]+)\): (.*)$")


def known_urls(v: dict) -> list[tuple[str, str, str]]:
    """(url, anchor text, why removed or "") for every outside link the text knows: body links, cited sources,
    verified links and links the link check removed (with its reason)."""
    ex = v.get("extra") or {}
    out = [(m.group(2), m.group(1), "") for m in re.finditer(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", v.get("body_md") or "")]
    out += [(s["url"], s.get("title") or "", "") for s in (v.get("sources") or []) if isinstance(s, dict) and s.get("url")]
    out += [(u, "", "") for u in (ex.get("verified_links") or []) if isinstance(u, str)]
    for n in ex.get("link_check") or []:
        m = REMOVED_LINK.match(n or "")
        if m:
            out.append((m.group(2), m.group(1), m.group(3)))
    return out


def link_note(product: dict, v: dict) -> str:
    """The link check's note about this product's own link ("… nema ispravan link: why"), if any."""
    label = fold(f"{product.get('brand', '')} {product.get('name', '')}")
    for n in (v.get("extra") or {}).get("link_check") or []:
        if label and label in fold(n) and "nema ispravan link" in (n or ""):
            return n
    return ""


def recorded_link(product: dict, v: dict) -> str:
    """For texts written before the link check kept removed addresses (owner 2026-12-17): the product's link as the
    writer first gave it, read from the writer's saved output of this article's versions. Never invented: "" when
    Studio has no record of it."""
    from .. import db   # lazy: the classification helpers above need no database

    if not v.get("article_id"):
        return ""
    key = fold(f"{product.get('brand', '')} {product.get('name', '')}")
    rows = db.all("""select r.output->'products' as products from article_versions av join agent_runs r on r.id = av.run_id
                     where av.article_id = %s and r.output ? 'products' order by av.version_no desc""", [v["article_id"]])
    for r in rows:
        for p in r["products"] or []:
            if isinstance(p, dict) and isinstance(p.get("url"), str) and p["url"].startswith(("https://", "http://")) \
                    and fold(f"{p.get('brand', '')} {p.get('name', '')}") == key:
                return p["url"]
    return ""


def with_old_link(product: dict, v: dict) -> tuple[dict, str]:
    """(product, note). A product whose link was removed before url_removed existed gets its recorded address back as
    url_removed; note says what happened (shown in the photo test)."""
    if product.get("url") or product.get("url_removed"):
        return product, ""
    why = link_note(product, v)
    if not why:
        return product, ""
    old = recorded_link(product, v)
    if old:
        return {**product, "url_removed": old, "removed_why": why}, "stari članak: uklonjeni link pročitan iz sačuvanog zapisa pisanja"
    return product, ("stari članak: Miličin uklonjeni link nije sačuvan ni u tekstu ni u zapisu pisanja, pa ne može "
                     "ponovo da se proba")


def model_words(product: dict) -> list[str]:
    """Words of the product name that identify it, without the brand's words: "XC90 Nordic Core" -> xc90, nordic, core."""
    bw = set(fold(product.get("brand") or "").split())
    return [w for w in fold(product.get("name") or "").split() if w not in bw and (len(w) >= 2 or w.isdigit())]


def _score(url: str, words: list[str], text: str = "") -> int:
    """How many model words the address (and link text) names; the first word (usually the model) must be there."""
    hay = " " + fold(urlsplit(url).path + " " + text) + " "
    hay_joined = hay.replace(" ", "")
    hits = [w for w in words if f" {w} " in hay or (len(w) >= 3 and any(ch.isdigit() for ch in w) and w in hay_joined)]
    return len(hits) if words and words[0] in hits else 0


def _ld_product_images(html: str, product: dict) -> set[str]:
    """Photo addresses that the page's own structured data gives for THIS product (schema.org Product whose name
    names the model)."""
    import json

    words = model_words(product)
    out: set[str] = set()

    def imgs(x) -> list[str]:
        if isinstance(x, str):
            return [x]
        if isinstance(x, list):
            return [u for y in x for u in imgs(y)]
        if isinstance(x, dict):
            return [u for k in ("url", "contentUrl") for u in imgs(x.get(k))]
        return []

    def walk(n, depth=0) -> None:
        if depth > 6:
            return
        if isinstance(n, list):
            for y in n:
                walk(y, depth + 1)
        elif isinstance(n, dict):
            t = n.get("@type")
            if (t == "Product" or (isinstance(t, list) and "Product" in t)) and words and \
                    _score("", words, str(n.get("name") or "") + " " + str(n.get("model") or "")):
                out.update(imgs(n.get("image")))
            for v in n.values():
                if isinstance(v, (dict, list)):
                    walk(v, depth + 1)
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html[:2_000_000], re.S | re.I):
        try:
            walk(json.loads(m.group(1)))
        except Exception:  # noqa: BLE001 - broken structured data proves nothing
            continue
    return out


def evidence(c: dict, product: dict, ld: set[str] | None = None) -> str:
    """How strongly the text around a photo says it shows this product (owner 2026-12-17): "fotografija" when the
    photo's own description, its file name or the page's structured data for this product names it; "stranica" when
    only the page's address or title does (every photo of the page shares that, so it proves little); "" otherwise.
    Text evidence only: the Designer's visual check still decides."""
    from urllib.parse import urljoin

    words = model_words(product)
    if not words:
        return "stranica"   # a place or a brand with no model name: its own pages are about it
    if _score(c.get("image_url") or "", words, c.get("alt") or ""):
        return "fotografija"
    if ld and any(urljoin(c.get("page_url") or "", u) == c.get("image_url") for u in ld):
        return "fotografija"
    if _score(c.get("page_url") or "", words, c.get("page_title") or ""):
        return "stranica"
    return ""


EVIDENCE_LABEL = {"fotografija": "naziv u opisu, imenu fajla ili podacima proizvoda", "stranica": "naziv samo u naslovu ili adresi stranice",
                  "": "bez naziva proizvoda"}


def _gone(why: str) -> bool:
    return bool(re.search(r"\b(404|410)\b|ne postoji", why or ""))


# ------------------------------------------------------------------ the search
def _sitemap_pages(base: str, words: list[str], attempts: list[dict], budget: Budget) -> list[str]:
    """Pages of the brand's own sitemap (base = scheme://host) whose address names the model (best first). Every file
    goes through the budget; only pages on the same site as base are returned."""
    site = images._site(_host(base))
    _, raw, _ = budget.robots(base)
    queue = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", raw)[:3] or [base + "/sitemap.xml"]
    seen, hits = set(), []
    while queue and len(seen) < MAX_SITEMAPS and not budget.left():
        sm = queue.pop(0)
        if sm in seen or images._site(_host(sm)) != site:   # the brand's own site only
            continue
        seen.add(sm)
        try:
            body, _, _ = budget.get(sm, "application/xml,text/xml,*/*", SITEMAP_BYTES)
        except UnsafeUrl as e:
            attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
            continue
        except Exception as e:  # noqa: BLE001
            attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
            continue
        text = body.decode("utf-8", "replace")
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", text)
        if "<sitemapindex" in text[:2000]:
            # child sitemaps: those that look like products/models first
            locs.sort(key=lambda u: 0 if re.search(r"product|model|pdp|car|vozil|proizvod|item|catalog", u, re.I) else 1)
            queue += [u for u in locs if u not in seen][:MAX_SITEMAPS]
            attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": True, "result": f"indeks sa {len(locs)} mapa"})
            continue
        same = [u for u in locs if images._site(_host(u)) == site]
        scored = sorted(((s, len(u), u) for u in same if (s := _score(u, words))), key=lambda x: (-x[0], x[1]))
        hits += [u for _, _, u in scored[:3]]
        foreign = len(locs) - len(same)
        attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": True,
                         "result": (f"{len(locs)} stranica, {len(scored)} sa nazivom modela" if locs else "prazna mapa")
                         + (f"; {foreign} adresa na drugom sajtu se ne otvara" if foreign else "")})
        if hits:
            break
    return hits


def candidate_pages(product: dict, v: dict) -> list[tuple[str, str]]:
    """(url, role) of the pages to try for one product, primary first. Only addresses Studio already has; pages of the
    brand's own sitemap come later (see search)."""
    brand = product.get("brand") or ""
    words = model_words(product)
    pages: list[tuple[str, str]] = []
    if product.get("url") and product.get("link_ok") is not False:
        pages.append((product["url"], "Miličin link za proizvod"))
    if product.get("url_removed") and not _gone(product.get("removed_why") or link_note(product, v)):
        pages.append((product["url_removed"], "Miličin uklonjeni link, ponovni pokušaj (sajt nije rekao da stranica ne postoji)"))
    for u, text, why in known_urls(v):
        if why and _gone(why):
            continue
        same = fold(text) and (fold(product.get("name") or "") in fold(text) or _score(u, words, text))
        if why and same:
            pages.append((u, "Miličin uklonjeni link, ponovni pokušaj (sajt nije rekao da stranica ne postoji)"))
        elif not why and is_brand_host(_host(u), brand) and _score(u, words, text):
            pages.append((u, "drugi link iz teksta na sajtu brenda"))
    out, seen = [], set()
    for u, role in pages:
        if u not in seen:
            seen.add(u)
            out.append((u, role))
    return out


def brand_sites(product: dict, v: dict) -> list[str]:
    """Addresses (scheme://host) of the product brand's presumed site that Studio knows: the product's own links
    (removed ones too) and the text's links."""
    brand = product.get("brand") or ""
    urls = [product.get("url") or "", product.get("url_removed") or ""] + [u for u, _, _ in known_urls(v)]
    out, hosts = [], set()
    for u in urls:
        h = _host(u)
        if h and h not in hosts and is_brand_host(h, brand):
            hosts.add(h)
            parts = urlsplit(u)
            out.append(f"{parts.scheme}://{parts.netloc}")
    return out[:2]


def search(product: dict, v: dict, media: set[str], budget: Budget, prepare, *, enough: int = ENOUGH,
           on_page=None) -> tuple[list[dict], list[dict], list[dict]]:
    """Usable photos of one product: from the primary link, then the fallbacks.

    prepare(c, data) checks one downloaded photo and stores what the caller needs on c (preview, size...); it raises
    images.ImageRejected when the photo can't be used. on_page(url, final, html, kind, found) lets the caller look at
    an opened page (the photo test lists what it skipped). Returns (usable candidates, attempts, rejected photos);
    each candidate carries source_kind, source_role and its own page."""
    product, old_note = with_old_link(product, v)
    brand = product.get("brand") or ""
    others = text_brands(v)
    attempts: list[dict] = []
    if old_note:
        attempts.append({"url": product.get("url_removed") or "", "role": "stari članak", "kind": "", "kind_label": "",
                         "ok": None, "result": old_note + (f" ({product['removed_why'][-80:]})" if product.get("removed_why") else "")})
    usable: list[dict] = []
    rejected: list[dict] = []
    tried_imgs: set[str] = set()
    opened = 0

    def done() -> bool:
        # the page's title or address is not enough: at least one photo must name the product itself
        return len(usable) >= MAX_USABLE or (len(usable) >= enough and any(c.get("evidence") == "fotografija" for c in usable))

    def try_page(url: str, role: str) -> None:
        nonlocal opened
        kind = classify(url, brand, media, other_brands=others)
        att = {"url": url, "role": role, "kind": kind, "kind_label": KIND_LABEL[kind]}
        attempts.append(att)
        if kind == "medij":
            att.update(ok=False, result="nije otvarano: medijski sajt, odatle se slike ne preuzimaju")
            return
        if kind == "drugi_brend":
            att.update(ok=False, result="nije otvarano: sajt drugog brenda iz teksta, nije izvor za ovaj proizvod")
            return
        if opened >= MAX_PAGES or (stop := budget.left()):
            att.update(ok=False, result=stop if opened < MAX_PAGES else f"preskočeno: već je otvoreno {MAX_PAGES} stranice za ovaj proizvod")
            return
        try:
            if (why := budget.refused(url)):
                att.update(ok=False, result="nije otvarano: " + why)
                return
            opened += 1
            body, ctype, final = budget.get(url, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES)
        except (images.ImageRejected, UnsafeUrl) as e:
            att.update(ok=False, result=str(e)[:160])
            return
        except Exception as e:  # noqa: BLE001
            att.update(ok=False, result=f"greška: {str(e)[:120]}")
            return
        att["final_url"] = final
        if "html" not in (ctype or "").lower():
            att.update(ok=False, result=f"nije HTML stranica ({(ctype or '')[:40]})")
            return
        html = body.decode("utf-8", "replace")
        # where the page really is, after redirects: the photos count only when that is still an allowed source
        fkind = classify(final, brand, media, other_brands=others, page=html)
        moved = images._site(_host(final)) != images._site(_host(url))
        if moved or fkind != kind:
            att.update(kind=fkind, kind_label=KIND_LABEL[fkind])
        if PROTECTION.search(html[:20000]) and len(html) < 60000:
            att.update(ok=False, result="sajt je pokazao zaštitnu stranicu (CAPTCHA ili provera pregledača) umesto proizvoda: "
                                        "stranica se ne obrađuje i ne pokušava ponovo")
            return
        if fkind not in USABLE_KINDS or (moved and kind in ("brend", "press") and fkind not in ("brend", "press")):
            where = f"preusmereno na {_host(final)}: " if moved else ""
            att.update(ok=False, result=where + f"{KIND_LABEL[fkind]}, fotografije se ne uzimaju automatski")
            return
        found = [c for c in images.candidates_from_html(body, final, brand=True)
                 if c["kind"] == "image" and not images.is_media(c["image_url"], media) and c["image_url"] not in tried_imgs]
        ld = _ld_product_images(html, product)
        for c in found:
            c["evidence"] = evidence(c, product, ld)
        # photos that name the product themselves first (description, file name, the product's structured data)
        found.sort(key=lambda c: {"fotografija": 0, "stranica": 1}.get(c["evidence"], 2))
        if on_page:
            on_page(url, final, html, fkind, found)
        got = 0
        for c in found[:PER_PAGE]:   # up to PER_PAGE candidates of an opened page are checked (owner 2026-12-17)
            if len(usable) >= MAX_USABLE:
                break
            tried_imgs.add(c["image_url"])
            try:
                data, _, _ = budget.get(c["image_url"], "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8",
                                        images.MAX_IMAGE_BYTES)
                prepare(c, data)
            except (images.ImageRejected, UnsafeUrl) as e:
                rejected.append({"image_url": c["image_url"], "page_url": final, "reason": str(e)[:140]})
                continue
            except Exception as e:  # noqa: BLE001
                rejected.append({"image_url": c["image_url"], "page_url": final, "reason": f"greška: {str(e)[:120]}"})
                continue
            c["source_kind"], c["source_role"] = fkind, role
            usable.append(c)
            got += 1
        for c in found[PER_PAGE:]:
            rejected.append({"image_url": c["image_url"], "page_url": final, "reason": f"preko ograničenja od {PER_PAGE} slika po stranici"})
        bad = len([r for r in rejected if r.get("page_url") == final])
        att.update(ok=True, found=got, result=(f"{got} upotrebljivih fotografija" if got else "nema upotrebljive fotografije")
                   + (f" ({len(found)} pronađeno, {bad} odbačeno)" if found and bad else ""))

    for url, role in candidate_pages(product, v):
        if done():
            break
        try_page(url, role)
    if not done():
        words = model_words(product)
        sites = brand_sites(product, v)
        for base in sites:
            if done() or not words or budget.left():
                break
            try:
                pages = _sitemap_pages(base, words, attempts, budget)
            except UnsafeUrl as e:
                attempts.append({"url": base, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
                continue
            for url in pages:
                if done() or url in {a["url"] for a in attempts}:
                    continue
                try_page(url, "stranica modela iz mape sajta brenda")
        if not sites and not usable:
            attempts.append({"url": "", "role": "rezervna pretraga", "ok": False, "kind": "", "kind_label": "",
                             "result": "Studio ne zna nijednu adresu sajta ovog brenda (ni u tekstu ni u sačuvanim linkovima), "
                                       "pa nema gde da se traži dalje bez nove usluge pretrage"})
    return usable, attempts, rejected


def production_prepare(c: dict, data: bytes) -> None:
    """Production check of one photo: a web-ready JPEG (kept for later, no second download) and the Designer's preview."""
    c["data"], c["w"], c["h"] = images.normalize(data)
    c["preview"] = images.thumbnail(c["data"])
