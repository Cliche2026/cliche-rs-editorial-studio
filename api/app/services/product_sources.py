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

PR 33 (owner 2026-12-17): an opened page is read whole (services/page_images: lazy loading, srcset, data-* attributes,
picture/source, noscript, CSS backgrounds, structured data, photo addresses in the page's JSON; no script is run).
Up to 80 addresses are RANKED before anything is downloaded, by what the page says about each photo
(services/product_match: full / partial / unknown / wrong product; model codes, product type, EDP/EDT, shade numbers,
the product card around a generic file name). Photos naming another product never take a slot, and at most WEAK_SLOTS
photos the text says nothing about are downloaded per page. A category or campaign page leads to the product's own
page on the same site (FOLLOW_LINKS). Each downloaded photo is measured (services/photo_checks): a larger version of the
same photo is looked for (the page's own zoom/srcset, or an image service's size parameter, never a signed address);
relevant photos under images.MIN_WIDTH are kept as leads with limited resolution, never used; duplicates (same
fingerprint, colour and variant) keep the larger one; a standalone logo is dropped only on several signals. The page
stays the provenance of a photo served from another host (a CDN): both hosts and how the photo was found are kept.

Every request (robots.txt, sitemaps, pages, photos) goes through one Budget: requests, bytes and seconds, with each
request's timeout cut to the time left. robots.txt is honoured for pages and sitemaps; a site that refuses (403, 429,
a protection page) is reported, never retried or worked around.
"""
from __future__ import annotations

import base64
import re
import threading
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from . import images, page_images, photo_checks
from . import product_match as pm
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
PER_PAGE = 5             # photos downloaded from one page (after ranking every address the page offers)
WEAK_SLOTS = 2           # of those, at most this many whose text says nothing about the product
FOLLOW_LINKS = 2         # links to the product's own page followed from a category / campaign page (same site)
MAX_LISTED_SKIPS = 8     # photos not downloaded, listed one by one per page (the rest are counted)
IMG_ACCEPT = "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8"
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


def _names(url: str, ident: pm.Identity, text: str = "") -> int:
    """How well an address (and its link text) names the product: 2 fully, 1 partly, 0 not at all or another product.
    (PR 33: replaces the old count that only needed the first word of the name.)"""
    if ident.empty:
        return 0
    lv, _, wrong = pm.compare(ident, urlsplit(url).path + " " + text)
    return 0 if wrong else {"tacno": 2, "delimicno": 1}.get(lv, 0)


def evidence(c: dict) -> str:
    """How strongly the text around a photo says it shows this product: "fotografija" when the photo's own words, its
    product card or the product's structured data name it fully; "stranica" when only the product's own page does;
    "" otherwise. Text only, never a visual check."""
    m = c.get("match") or {}
    if m.get("level") == "tacno":
        return "fotografija"
    if m.get("level") == "delimicno" and m.get("scope") == "stranica":
        return "stranica"
    return ""


EVIDENCE_LABEL = {"fotografija": "naziv u opisu, imenu fajla, kartici ili podacima proizvoda", "stranica": "naziv samo u naslovu ili adresi stranice",
                  "": "bez potpunog naziva proizvoda"}
MATCH_NOTE = "Programska provera teksta oko slike; nije vizuelna potvrda proizvoda ni potvrda prava korišćenja."


def _gone(why: str) -> bool:
    return bool(re.search(r"\b(404|410)\b|ne postoji", why or ""))


# ------------------------------------------------------------------ the search
def _sitemap_pages(base: str, ident: pm.Identity, attempts: list[dict], budget: Budget) -> list[str]:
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
        scored = sorted(((s, len(u), u) for u in same if (s := _names(u, ident))), key=lambda x: (-x[0], x[1]))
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
    ident = pm.Identity(product)
    pages: list[tuple[str, str]] = []
    if product.get("url") and product.get("link_ok") is not False:
        pages.append((product["url"], "Miličin link za proizvod"))
    if product.get("url_removed") and not _gone(product.get("removed_why") or link_note(product, v)):
        pages.append((product["url_removed"], "Miličin uklonjeni link, ponovni pokušaj (sajt nije rekao da stranica ne postoji)"))
    for u, text, why in known_urls(v):
        if why and _gone(why):
            continue
        same = fold(text) and (fold(product.get("name") or "") in fold(text) or _names(u, ident, text))
        if why and same:
            pages.append((u, "Miličin uklonjeni link, ponovni pokušaj (sajt nije rekao da stranica ne postoji)"))
        elif not why and is_brand_host(_host(u), brand) and _names(u, ident, text):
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


# ------------------------------------------------------------------ one page: rank every photo before downloading
def _file_words(u: str) -> str:
    """The last parts of a photo's address as words: /m/xc90/1080x810-XC90-Bright-Dusk.jpg -> "xc90 1080x810 xc90 bright dusk jpg"."""
    parts = [x for x in urlsplit(u).path.split("/") if x][-2:]
    return re.sub(r"[-_.+%]+", " ", " ".join(parts))


def _file_name(u: str) -> str:
    return (urlsplit(u).path.rsplit("/", 1)[-1] or u)[:60]


def own_text(c: dict) -> str:
    return " ".join([c.get("alt") or "", c.get("img_title") or "", _file_words(c["image_url"])])


def card_text(c: dict) -> str:
    p = c.get("ld_product") or {}
    return " ".join([c.get("card") or "", p.get("name", ""), p.get("codes", ""), p.get("variant", "")]).strip()


def _variant(c: dict) -> str:
    """Variant words the page gives for a photo (description, card, structured data). File names are left out: their
    numbers are often only sizes (kaput-900.jpg / kaput-1800.jpg); a shade shown in colour is told apart by colour."""
    return pm.variant_key(" ".join([c.get("alt") or "", c.get("img_title") or "", card_text(c)]))


def _declared_ids(im: dict) -> dict:
    """Identifiers the page DECLARES for this photo: its element's data-sku/ean/gtin/mpn and the structured data of the
    product it belongs to (never a number read from a description)."""
    return {**(im.get("ids") or {}), **((im.get("ld_product") or {}).get("ids") or {})}


def proven_other(c: dict) -> bool:
    """The text around the photo proves it shows ANOTHER product or another variant of it (volume, shade, colour,
    size, concentration, identifier). Such a photo is never offered for this product, whatever a later look says."""
    m = c.get("match") or {}
    return m.get("level") == "pogresno" or (m.get("variant") or {}).get("status") == "druga"


HOW_BONUS = {"ld+json Product": 20, "og:image": 6, "data atribut (veća verzija)": 6, "srcset": 5, "data atribut": 5,
             "picture/source": 5, "noscript": 3, "ld+json": 3}


def rank_page(page: dict, final: str, ident: pm.Identity, media: set[str], tried: set[str], *,
              product_page: bool) -> tuple[list[dict], list[dict]]:
    """(candidates, best first; skipped photos with why). Every address the page offers (up to page_images.MAX_IMAGES)
    is judged on what the page says about it BEFORE anything is downloaded. Placeholders, media hosts and photos whose
    text names another product never take a slot."""
    host = _host(final)
    ranked, skipped = [], []
    aside = page.get("set_aside") or {}
    for u in (aside.get("placeholders") or [])[:5]:
        skipped.append({"image_url": u, "page_url": final, "stage": "čitanje stranice",
                        "reason": "privremena slika (prazan piksel, animacija, vektorska ikonica), nije fotografija"})
    if aside.get("icons") or aside.get("repeats"):
        skipped.append({"image_url": "", "page_url": final, "stage": "čitanje stranice",
                        "reason": f"izostavljeno pre rangiranja: {len(aside.get('icons') or [])} ikonica, "
                                  f"{aside.get('repeats', 0)} ponovljenih adresa (spojene sa istom fotografijom)"})
    for i, im in enumerate(page["images"]):
        u = im["url"]
        base = {"image_url": u, "page_url": final, "reason": ""}
        if im["how"] == "privremena slika" or page_images.is_safe_placeholder(u):
            skipped.append({**base, "reason": "privremena slika (prazan piksel, animacija ili ikonica), nije fotografija; "
                                              "prava adresa nije nađena u elementu", "stage": "čitanje stranice"})
            continue
        presumed = page_images.is_presumed_placeholder(u)
        if images.is_media(u, media):
            skipped.append({**base, "reason": "fotografija je na medijskom ili agencijskom serveru", "stage": "čitanje stranice"})
            continue
        if u in tried:
            continue
        c = {"kind": "image", "image_url": u, "page_url": final, "host": host, "publisher": (page.get("site_name") or host)[:80],
             "page_title": page.get("title") or "", "brand_page": True, "alt": im.get("alt") or "", "img_title": im.get("title") or "",
             "width": im.get("width") or 0, "found_via": im["how"], "larger": [x for x in im.get("larger") or [] if x != u],
             "card": im.get("card") or "", "ld_product": im.get("ld_product"), "attrs": im.get("attrs") or "",
             "image_host": _host(u), "source_host": host, "page_kind": page.get("kind") or "", "position": i + 1}
        c["match"] = pm.judge(ident, " ".join([c["alt"], c["img_title"]]), card_text(c),
                              (page.get("title") or "") + " " + urlsplit(final).path, product_page=product_page,
                              file_text=_file_words(u), ids=_declared_ids(im))
        if im.get("ld_conflict"):
            # the page's structured data ties this photo to different products: never a sure match
            names = ", ".join(dict.fromkeys(im["ld_conflict"]))[:120]
            if c["match"]["level"] in ("tacno", "delimicno"):
                c["match"] = {**c["match"], "level": "delimicno",
                              "reason": f"stranica ovu fotografiju vezuje za različite proizvode ({names}); {c['match']['reason']}"}
            elif c["match"]["level"] == "pogresno":
                c["match"] = {**c["match"], "level": "nepoznato", "wrong": [],
                              "reason": f"stranica ovu fotografiju vezuje za različite proizvode ({names})"}
        c["how_all"] = im.get("how_all") or [im["how"]]
        c["presumed_placeholder"] = presumed
        if presumed and not (c["match"]["level"] in ("tacno", "delimicno") and c["match"]["scope"] in
                             ("fotografija", "kartica", "fotografija i kartica") and (c["alt"] or c["card"] or c.get("ld_product"))):
            skipped.append({**base, "reason": "pretpostavljena privremena slika (ime fajla kaže lazyload/placeholder), a opis ni "
                                              "kartica ne imenuju proizvod: nije preuzeta", "stage": "čitanje stranice"})
            continue
        if c["match"]["level"] == "pogresno":
            skipped.append({**base, "reason": "pogrešan proizvod po tekstu: " + c["match"]["reason"], "stage": "rangiranje",
                            "match": c["match"]["level"]})
            continue
        lv = c["match"]
        score = {"tacno": 300, "delimicno": 200}.get(lv["level"], 100)
        score += {"fotografija": 30, "fotografija i kartica": 30, "kartica": 25}.get(lv["scope"], 0)
        score += HOW_BONUS.get(im["how"], 0) if (im["how"] != "og:image" or product_page) else 0
        if photo_checks.LOGO_WORD.search(own_text(c) + " " + c["attrs"]):
            score -= 60
        if presumed:
            score -= 50
        known_small = c["width"] and c["width"] < images.MIN_WIDTH
        if known_small and not c["larger"] and not photo_checks.larger_variant(u):
            score -= 40
        c["score"] = score - i * 0.01
        ranked.append(c)
    ranked.sort(key=lambda c: -c["score"])
    return ranked, skipped


def follow_links(page: dict, final: str, ident: pm.Identity, media: set[str], seen: set[str]) -> list[str]:
    """Links of a category, collection or campaign page that lead to THIS product's own page on the same site."""
    site = images._site(_host(final))
    out = []
    for href, text in page.get("links") or []:
        if len(out) >= FOLLOW_LINKS:
            break
        if href in seen or images._site(_host(href)) != site or images.is_media(href, media) or images.SKIP_LINK.search(href):
            continue
        if _names(href, ident, text) == 2:
            out.append(href)
            seen.add(href)
    return out


def search(product: dict, v: dict, media: set[str], budget: Budget, prepare, *, enough: int = ENOUGH,
           on_page=None, keep_limited_preview: bool = False) -> tuple[list[dict], list[dict], list[dict]]:
    """Usable photos of one product: from the primary link, then the fallbacks.

    prepare(c, data) checks one downloaded photo of at least images.MIN_WIDTH and stores what the caller needs on c
    (preview, size...); it raises images.ImageRejected when the photo can't be used. on_page(url, final, html, kind,
    ranked) lets the caller look at an opened page. Returns (usable candidates, attempts, rejected photos); each
    candidate carries source_kind, source_role, its own page, how it was found and its text match. Relevant photos
    smaller than MIN_WIDTH are returned among the rejected with limited=True (a lead, never used in production)."""
    product, old_note = with_old_link(product, v)
    brand = product.get("brand") or ""
    ident = pm.Identity(product)
    others = text_brands(v)
    attempts: list[dict] = []
    if old_note:
        attempts.append({"url": product.get("url_removed") or "", "role": "stari članak", "kind": "", "kind_label": "",
                         "ok": None, "result": old_note + (f" ({product['removed_why'][-80:]})" if product.get("removed_why") else "")})
    usable: list[dict] = []
    limited: list[dict] = []
    rejected: list[dict] = []
    tried_imgs: set[str] = set()
    seen_pages: set[str] = set()
    opened = 0

    def done() -> bool:
        # the page's title or address is not enough: at least one photo must name the product itself
        return len(usable) >= MAX_USABLE or (len(usable) >= enough and any(evidence(c) == "fotografija" for c in usable))

    def reject(c: dict, reason: str, stage: str, **kw) -> None:
        rejected.append({"image_url": c["image_url"], "page_url": c["page_url"], "reason": reason[:200], "stage": stage,
                         "match": (c.get("match") or {}).get("level", ""), "found_via": c.get("found_via", ""),
                         "image_host": c.get("image_host", ""), "source_host": c.get("source_host", ""), **kw})

    def download(url: str) -> tuple[bytes, dict, str]:
        """One photo through the budget (robots.txt and every redirect checked there). The FINAL address after
        redirects is what counts: it must not be a media/agency host or another brand's site of the text."""
        tried_imgs.add(url)
        data, _, final = budget.get(url, IMG_ACCEPT, images.MAX_IMAGE_BYTES)
        final = final or url
        tried_imgs.add(final)
        if final != url:
            if images.is_media(final, media):
                raise images.ImageRejected(f"preusmereno na medijski ili agencijski server ({_host(final)}), ne preuzima se")
            if any(is_brand_host(_host(final), b) for b in others if b and fold(b) != fold(brand)):
                raise images.ImageRejected(f"preusmereno na sajt drugog brenda iz teksta ({_host(final)})")
        return data, photo_checks.inspect(data), final

    def gone_or_broken(e: Exception) -> bool:
        """A listed address that simply isn't there or isn't an image (another listed version may be tried). A refusal
        (403, 429, robots.txt, a protection page) or a limit is never followed by more requests to that photo."""
        t = str(e)
        return bool(re.search(r"vratio (404|410)\b|nije ispravna slika", t)) and not t.startswith("preskočeno")

    def fetch(c: dict, fkind: str, role: str, stats: dict) -> None:
        listed = [u for u in c["larger"] if not page_images.is_placeholder(u) and not images.is_media(u, media)]
        try:
            try:
                data, info, final = download(c["image_url"])
            except images.ImageRejected as e:
                alt = next((u for u in listed if u not in tried_imgs), None)
                if not (gone_or_broken(e) and alt) or budget.left():
                    raise
                # the listed version is not there: the page names another version of the same photo
                c["listed_fallback"] = f"navedena verzija nije dostupna ({str(e)[:60]}); korišćena druga verzija koju stranica navodi"
                c["image_url"] = alt
                data, info, final = download(alt)
        except (images.ImageRejected, UnsafeUrl) as e:
            reject(c, str(e), "preuzimanje")
            return
        except Exception as e:  # noqa: BLE001
            reject(c, f"greška: {str(e)[:120]}", "preuzimanje")
            return
        stats["downloaded"] += 1
        if final != c["image_url"]:
            c["requested_url"], c["image_url"] = c["image_url"], final
        c["image_host"] = _host(c["image_url"])
        # a larger version of the SAME photo: first the versions the page itself names (another one when one is not
        # there), then the size parameter of a recognised image service (never a signed or unknown address). Kept only
        # when really larger and the same picture.
        if info["w"] < photo_checks.TARGET_WIDTH:
            alts = [u for u in listed if u not in tried_imgs][:2]
            service = photo_checks.larger_variant(c.get("requested_url") or c["image_url"])
            if service and service not in tried_imgs and not images.is_media(service, media):
                alts.append(service)
            for alt in alts:
                if budget.left() or alt in tried_imgs:
                    break
                try:
                    data2, info2, final2 = download(alt)
                except Exception as e:  # noqa: BLE001 - the smaller photo stays
                    c["larger_note"] = f"veća verzija nije dostupna ({str(e)[:80]})"
                    if isinstance(e, images.ImageRejected) and gone_or_broken(e):
                        continue   # try the next listed version
                    break
                stats["downloaded"] += 1
                if info2["w"] > info["w"] and photo_checks.same_material(info, info2):
                    c["larger_found"] = f"veća verzija iste fotografije: {info2['w']}×{info2['h']} (umesto {info['w']}×{info['h']})"
                    c["smaller_url"], c["image_url"], c["image_host"] = c["image_url"], final2, _host(final2)
                    c.pop("larger_note", None)
                    data, info = data2, info2
                    break
                c["larger_note"] = ("veća adresa ne daje veću sliku" if info2["w"] <= info["w"]
                                    else "veća adresa daje drugu fotografiju, ne koristi se")
        if info["transparent"] >= 0.97 or (info["w"] <= 64 and info["h"] <= 64 and info["colours"] <= 3):
            reject(c, "prazna (providna) ili sićušna grafika: privremena slika, nije fotografija", "provera slike")
            return
        c["width"], c["height"] = info["w"], info["h"]
        c["info"] = {k: info[k] for k in ("w", "h", "alpha", "transparent", "colours", "flat", "fg_colour", "dhash")}
        matched = c["match"]["level"] in ("tacno", "delimicno") and c["match"]["scope"] != "stranica"
        is_logo, signals = photo_checks.logo_check(info, own_text(c) + " " + c.get("attrs", ""), matched)
        if is_logo:
            reject(c, "samostalni logo ili grafika, ne fotografija proizvoda (" + ", ".join(signals) + ")", "provera slike")
            return
        c["formats"] = photo_checks.suitability(info["w"], info["h"])
        # the same picture twice (another size or address): the better one stays. Different shades, colours,
        # packaging or the back of a product are never duplicates.
        key = _variant(c)
        for other in usable + limited:
            if photo_checks.duplicate(info, other["info"]) and _variant(other) == key:
                if info["w"] * info["h"] > other["info"]["w"] * other["info"]["h"] and info["w"] >= images.MIN_WIDTH:
                    reject(other, f"duplikat fotografije {_file_name(c['image_url'])} (zadržana veća verzija)", "duplikat",
                           duplicate_of=c["image_url"])
                    (usable if other in usable else limited).remove(other)
                    break
                reject(c, f"duplikat fotografije {_file_name(other['image_url'])} (zadržana veća ili bolja verzija)", "duplikat",
                       duplicate_of=other["image_url"])
                return
        c["source_kind"], c["source_role"] = fkind, role
        c["evidence"] = evidence(c)
        if info["w"] < images.MIN_WIDTH:
            c["limited"] = True
            if keep_limited_preview:
                try:
                    c["preview"] = "data:image/jpeg;base64," + base64.b64encode(images.thumbnail(data, 240)).decode()
                except Exception:  # noqa: BLE001
                    pass
            limited.append(c)
            return
        try:
            prepare(c, data)
        except (images.ImageRejected, UnsafeUrl) as e:
            reject(c, str(e), "provera slike")
            return
        except Exception as e:  # noqa: BLE001
            reject(c, f"greška: {str(e)[:120]}", "provera slike")
            return
        usable.append(c)
        stats["usable"] += 1

    def try_page(url: str, role: str, *, may_follow: bool = True) -> list[str]:
        nonlocal opened
        seen_pages.add(url)
        kind = classify(url, brand, media, other_brands=others)
        att = {"url": url, "role": role, "kind": kind, "kind_label": KIND_LABEL[kind]}
        attempts.append(att)
        if kind == "medij":
            att.update(ok=False, result="nije otvarano: medijski sajt, odatle se slike ne preuzimaju")
            return []
        if kind == "drugi_brend":
            att.update(ok=False, result="nije otvarano: sajt drugog brenda iz teksta, nije izvor za ovaj proizvod")
            return []
        if opened >= MAX_PAGES or (stop := budget.left()):
            att.update(ok=False, result=stop if opened < MAX_PAGES else f"preskočeno: već je otvoreno {MAX_PAGES} stranice za ovaj proizvod")
            return []
        try:
            if (why := budget.refused(url)):
                att.update(ok=False, result="nije otvarano: " + why)
                return []
            opened += 1
            body, ctype, final = budget.get(url, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES)
        except (images.ImageRejected, UnsafeUrl) as e:
            att.update(ok=False, result=str(e)[:160])
            return []
        except Exception as e:  # noqa: BLE001
            att.update(ok=False, result=f"greška: {str(e)[:120]}")
            return []
        att["final_url"] = final
        seen_pages.add(final)
        if "html" not in (ctype or "").lower():
            att.update(ok=False, result=f"nije HTML stranica ({(ctype or '')[:40]})")
            return []
        html = body.decode("utf-8", "replace")
        # where the page really is, after redirects: the photos count only when that is still an allowed source
        fkind = classify(final, brand, media, other_brands=others, page=html)
        moved = images._site(_host(final)) != images._site(_host(url))
        if moved or fkind != kind:
            att.update(kind=fkind, kind_label=KIND_LABEL[fkind])
        if PROTECTION.search(html[:20000]) and len(html) < 60000:
            att.update(ok=False, result="sajt je pokazao zaštitnu stranicu (CAPTCHA ili provera pregledača) umesto proizvoda: "
                                        "stranica se ne obrađuje i ne pokušava ponovo")
            return []
        if fkind not in USABLE_KINDS or (moved and kind in ("brend", "press") and fkind not in ("brend", "press")):
            where = f"preusmereno na {_host(final)}: " if moved else ""
            att.update(ok=False, result=where + f"{KIND_LABEL[fkind]}, fotografije se ne uzimaju automatski")
            return []
        page = page_images.read(html, final)
        cards = {im["card"] for im in page["images"] if im.get("card")}
        page["kind"] = page_images.page_kind(final, page, len(cards))
        if page["kind"] == "unknown" and _names(final, ident, page.get("title") or "") == 2:
            page["kind"] = "product"     # the page's own title and address name exactly this product
        att.update(page_kind=page["kind"], page_kind_label=page_images.PAGE_KIND_LABEL[page["kind"]])
        ranked, skipped = rank_page(page, final, ident, media, tried_imgs, product_page=page["kind"] == "product")
        for s in skipped:
            rejected.append({"page_url": final, "image_host": _host(s["image_url"]), "source_host": _host(final), **s})
        if on_page:
            on_page(url, final, html, fkind, ranked)
        stats = {"addresses": len(page["images"]), "downloaded": 0, "usable": 0}
        weak = 0
        picked = []
        for c in ranked:
            if len(picked) >= PER_PAGE:
                break
            if c["match"]["level"] == "nepoznato":
                if weak >= WEAK_SLOTS:   # photos the text says nothing about never take every slot
                    continue
                weak += 1
            picked.append(c)
        for c in picked:
            if len(usable) >= MAX_USABLE:
                break
            fetch(c, fkind, role, stats)
        not_taken = [c for c in ranked if c not in picked]
        for n, c in enumerate(not_taken):
            if n >= MAX_LISTED_SKIPS:
                rejected.append({"image_url": "", "page_url": final, "stage": "rangiranje", "match": "",
                                 "reason": f"još {len(not_taken) - n} adresa sa ove stranice nije preuzeto (niže rangirane)"})
                break
            reject(c, f"nije preuzeta: niže rangirana ({pm.LEVEL_LABEL[c['match']['level']]}; mesto {ranked.index(c) + 1} od {len(ranked)})",
                   "rangiranje")
        page_limited = [c for c in limited if c["page_url"] == final]
        att.update(ok=True, found=stats["usable"], addresses=stats["addresses"], downloaded=stats["downloaded"],
                   usable=stats["usable"], limited=len(page_limited),
                   result=(f"{stats['usable']} upotrebljivih fotografija" if stats["usable"] else "nema upotrebljive fotografije")
                   + f" ({stats['addresses']} adresa pronađeno, {len(ranked)} rangirano, {stats['downloaded']} preuzeto"
                   + (f", {len(page_limited)} ograničene rezolucije" if page_limited else "") + ")")
        if not may_follow or page["kind"] == "product" or any(evidence(c) == "fotografija" for c in usable if c["page_url"] == final):
            return []
        return follow_links(page, final, ident, media, seen_pages)

    def visit(url: str, role: str) -> None:
        for link in try_page(url, role):
            if done():
                break
            try_page(link, f"stranica proizvoda sa stranice {_host(url)} (link sa nazivom proizvoda)", may_follow=False)

    for url, role in candidate_pages(product, v):
        if done():
            break
        visit(url, role)
    if not done():
        sites = brand_sites(product, v)
        for base in sites:
            if done() or ident.empty or budget.left():
                break
            try:
                pages = _sitemap_pages(base, ident, attempts, budget)
            except UnsafeUrl as e:
                attempts.append({"url": base, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
                continue
            for url in pages:
                if done() or url in seen_pages:
                    continue
                visit(url, "stranica modela iz mape sajta brenda")
        if not sites and not usable:
            attempts.append({"url": "", "role": "rezervna pretraga", "ok": False, "kind": "", "kind_label": "",
                             "result": "Studio ne zna nijednu adresu sajta ovog brenda (ni u tekstu ni u sačuvanim linkovima), "
                                       "pa nema gde da se traži dalje bez nove usluge pretrage"})
    for c in limited:   # relevant but small: a lead (and where a larger one was looked for), never used automatically
        rejected.append({"image_url": c["image_url"], "page_url": c["page_url"], "stage": "rezolucija", "limited": True,
                         "reason": f"ograničena rezolucija ({c['width']}×{c['height']}, standard je najmanje {images.MIN_WIDTH} px širine)"
                                   + (f"; {c['larger_note']}" if c.get("larger_note") else "; veća verzija nije pronađena"),
                         "match": c["match"]["level"], "match_reason": c["match"]["reason"], "found_via": c["found_via"],
                         "image_host": c["image_host"], "source_host": c["source_host"], "width": c["width"], "height": c["height"],
                         "formats": c.get("formats"), "preview": c.get("preview"), "page_kind": c.get("page_kind")})
    usable.sort(key=lambda c: -c["score"])
    return usable, attempts, rejected


def production_prepare(c: dict, data: bytes) -> None:
    """Production check of one photo: a web-ready JPEG (kept for later, no second download) and the Designer's preview."""
    c["data"], c["w"], c["h"] = images.normalize(data)
    # PR 33: formats from the size actually kept (normalize only shrinks to images.MAX_WIDTH): the featured slot then
    # never takes a photo that would have to be enlarged
    c["formats"] = photo_checks.suitability(c["w"], c["h"])
    c["preview"] = images.thumbnail(c["data"])
