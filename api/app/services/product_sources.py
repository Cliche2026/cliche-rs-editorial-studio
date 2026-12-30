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

PR 34 (owner 2026-12-18): all products of one text are searched together (search_many), in three rounds with fair
shares of the run's one budget — basic coverage for every product first, then products without a good candidate,
then more photos — products in parallel, and each address read once per run (Budget cache, memory only). Icons,
social and share buttons, tracking pixels, sprites, navigation and small thumbnails are left out before download and
never take the page's identity; the match weighs distinctive words above generic ones (product_match).

Every request (robots.txt, sitemaps, pages, photos) goes through one Budget: requests, bytes and seconds, with each
request's timeout cut to the time left. robots.txt is honoured for pages and sitemaps; a site that refuses (403, 429,
a protection page) is reported, never retried or worked around.
"""
from __future__ import annotations

import base64
import html as html_lib
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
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
GATE_STOP = "nije traženo: "   # PR 35: the brand library refused the address before any request (never cached)
PROTECTION = re.compile(r"(?i)captcha|checking your browser|just a moment\.\.\.|access denied|attention required|"
                        r"verify you are human|cf-challenge|px-captcha")   # only these give photos; "nepoznat" never automatically
UA_TOKEN = "ClicheEditorialStudio"
ENOUGH = 2               # usable photos of this product that end the search (when one of them names the product)
MAX_PAGES = 4            # product pages opened per product (primary + fallbacks)
PRIORITY_EXTRA = 2       # owner 2026-12-29 (V12): the product's own pages (its direct link, an official page naming it)
                         # may still be opened when weaker pages used the four
MAX_WEAK_PAGES = 2       # pages that name nothing of the product (category, home, unknown) never take more than two
MAX_SITEMAPS = 4         # sitemap files read per brand host
MAX_USABLE = 5           # usable photos kept per product
PER_PAGE = 5             # photos downloaded from one page (after ranking every address the page offers)
WEAK_SLOTS = 2           # of those, at most this many whose text says nothing about the product
FOLLOW_LINKS = 2         # links to the product's own page followed from a category / campaign page (same site)
MAX_LISTED_SKIPS = 8     # photos not downloaded, listed one by one per page (the rest are counted)
IMG_ACCEPT = "image/avif,image/webp,image/jpeg,image/png,image/*;q=0.8"
SITEMAP_BYTES = 3_000_000
ROBOTS_BYTES = 200_000


CACHE_BYTES = 40_000_000   # bodies kept in memory for one run (pages, robots, sitemaps, photos): never saved


class Lease:
    """A share of the run's Budget given to one product in one round (PR 34): at most this many requests, bytes and
    seconds. What it does not use stays in the common pool. stats = the product's running totals over all rounds."""

    def __init__(self, *, requests: int, max_bytes: int, seconds: float, stats: dict | None = None, label: str = "") -> None:
        self.max_requests, self.max_bytes, self.seconds = requests, max_bytes, seconds
        self.until = time.monotonic() + seconds
        self.requests = self.bytes = self.cache_hits = 0
        self.stats = stats if stats is not None else {}
        self.label = label

    def left(self) -> str | None:
        if time.monotonic() > self.until:
            return f"{LEASE_STOP}isteklo vreme dodeljeno ovom proizvodu ({self.label})"
        if self.requests >= self.max_requests:
            return f"{LEASE_STOP}iskorišćeno {self.max_requests} zahteva dodeljenih ovom proizvodu ({self.label})"
        if self.bytes >= self.max_bytes:
            return f"{LEASE_STOP}iskorišćeni podaci dodeljeni ovom proizvodu ({self.label})"
        return None

    def add(self, requests: int = 0, nbytes: int = 0, hits: int = 0) -> None:
        self.requests += requests
        self.bytes += nbytes
        self.cache_hits += hits
        for k, n in (("requests", requests), ("bytes", nbytes), ("cache_hits", hits)):
            self.stats[k] = self.stats.get(k, 0) + n


LEASE_STOP = "pauza: "   # a product's share of one round is used up (the rest of the run goes on)


class Budget:
    """Network limits for one search (the photo test, or one article in production), shared by its threads. Every
    request reserves its slot, its bytes (the size limit it may read) and its time BEFORE it starts, under a lock; each
    redirect it follows takes one more slot. Bytes are counted as read (webget stats), failed and cut transfers too.

    PR 34: one run keeps what it has already read in memory (CACHE_BYTES at most, never on disk, gone when the run
    ends): the same address — a page several products share, robots.txt, a sitemap, a photo, a redirect target — is
    requested once; a request already running for another product is waited for instead of repeated, and a refusal
    or a missing page is remembered too. A request may be charged to a product's Lease.

    Source rules (owner 2026-12-17): robots.txt is honoured for every request — pages, sitemaps, photos and every
    redirect target — following RFC 9309: no robots.txt (4xx) means no rules; a robots.txt that can't be read because
    of a server (5xx) or network error means "everything disallowed" for that site in this search. Refused requests
    are reported, never repeated."""

    def __init__(self, *, requests: int, max_bytes: int, seconds: int, per_request: float) -> None:
        self.max_requests, self.max_bytes, self.seconds, self.per_request = requests, max_bytes, seconds, per_request
        self.started = time.monotonic()
        self.until = self.started + seconds
        self.requests = 0
        self.bytes = 0          # bytes read, plus bytes reserved by requests still running
        self.cache_hits = 0
        self.cache_bytes_saved = 0
        self._l = threading.Lock()
        self._robots: dict[str, tuple[RobotFileParser | None, str, str]] = {}
        self._cache: dict[tuple[str, str], tuple] = {}
        self._cached_bytes = 0
        self._inflight: dict[tuple[str, str], threading.Event] = {}
        # PR 35, third review: a host that answered 429, or 503 with Retry-After, is not asked again in this run
        self._host_wait: dict[str, str] = {}

    def left(self, lease: Lease | None = None) -> str | None:
        if time.monotonic() > self.until - 1:
            return f"preskočeno: dostignuto vremensko ograničenje od {self.seconds} s"
        if self.requests >= self.max_requests:
            return f"preskočeno: dostignuto ograničenje od {self.max_requests} zahteva"
        if self.bytes >= self.max_bytes:
            return f"preskočeno: dostignuto ograničenje od {self.max_bytes / 1_000_000:g} MB preuzetih podataka"
        return lease.left() if lease else None

    def remaining(self) -> tuple[int, int, float]:
        with self._l:
            return (max(0, self.max_requests - self.requests), max(0, self.max_bytes - self.bytes),
                    max(0.0, self.until - 1 - time.monotonic()))

    def _slot(self, lease: Lease | None = None) -> str | None:
        with self._l:
            if (stop := self.left(lease)):
                return stop
            self.requests += 1
            if lease:
                lease.add(requests=1)
        return None

    @staticmethod
    def _key(url: str, accept: str) -> tuple[str, str]:
        return url.split("#", 1)[0], accept.split(",", 1)[0]

    def _from_cache(self, key: tuple[str, str], lease: Lease | None):
        hit = self._cache.get(key)
        if hit is None:
            return None
        self.cache_hits += 1
        if lease:
            lease.add(hits=1)
        if hit[0] == "ok":
            self.cache_bytes_saved += len(hit[1])
            return hit[1:4]
        raise hit[1](hit[2])

    def _cached_gate(self, key: tuple[str, str], gate) -> str | None:
        """PR 35, third review, point 2: a result another product put in the shared cache is checked against THIS
        product's gate — the final address and every redirect on the way — before it is given or counted."""
        hit = self._cache.get(key)
        if not gate or hit is None or hit[0] != "ok":
            return None
        for u in [*(hit[4] if len(hit) > 4 else ()), hit[3]]:
            if u and (why := gate(u)):
                return why
        return None

    def _remember(self, key: tuple[str, str], value: tuple) -> None:
        if value[0] == "ok":
            if self._cached_bytes + len(value[1]) > CACHE_BYTES:
                return
            self._cached_bytes += len(value[1])
        self._cache[key] = value

    def get(self, url: str, accept: str, limit: int, *, robots: bool = True, lease: Lease | None = None,
            gate=None) -> tuple[bytes, str, str]:
        key = self._key(url, accept)
        if gate and (why := gate(url)):     # before the cache, a request already running, or the network
            raise images.ImageRejected(why)
        while True:
            with self._l:
                cached = key in self._cache
                wait = None if cached else self._inflight.get(key)
                if not cached and wait is None:
                    self._inflight[key] = threading.Event()
            if cached:
                with self._l:
                    if (why := self._cached_gate(key, gate)):
                        raise images.ImageRejected(why)
                    return self._from_cache(key, lease)
            if wait is None:
                break
            # the same address is being read for another product right now: wait for it instead of asking again, but
            # never past this run's time nor past the time of this product's share of the round (PR 34 review)
            until = min(self.until - 1, lease.until) if lease else self.until - 1
            wait.wait(max(0.0, until - time.monotonic()))
            with self._l:
                if key not in self._cache:
                    if time.monotonic() >= self.until - 1:
                        raise images.ImageRejected(f"preskočeno: dostignuto vremensko ograničenje od {self.seconds} s")
                    if lease and time.monotonic() >= lease.until:
                        raise images.ImageRejected(f"{LEASE_STOP}isteklo vreme dodeljeno ovom proizvodu ({lease.label}) "
                                                   "dok je čekao isti zahtev drugog proizvoda")
                    continue
        try:
            body, ctype, final, chain = self._fetch(url, accept, limit, robots, lease, gate)
        except (images.ImageRejected, UnsafeUrl) as e:
            if not str(e).startswith(("preskočeno", LEASE_STOP, GATE_STOP)) and "prevelika" not in str(e) \
                    and GATE_STOP not in str(e):
                with self._l:
                    self._remember(key, ("err", type(e), str(e)))   # a refusal or a missing page: never asked again
            raise
        else:
            with self._l:
                self._remember(key, ("ok", body, ctype, final, tuple(chain)))
                fkey = self._key(final or url, accept)
                if fkey != key and fkey not in self._cache:
                    self._remember(fkey, ("ok", body, ctype, final, ()))   # the redirect's target, too
            return body, ctype, final
        finally:
            with self._l:
                ev = self._inflight.pop(key, None)
            if ev:
                ev.set()

    def _waiting(self, url: str) -> str | None:
        with self._l:
            return self._host_wait.get((urlsplit(url).hostname or "").lower())

    def _note_wait(self, e: Exception) -> None:
        """A 429, or a 503 that names its Retry-After: that host is not asked again in this run (the library pauses
        it for the time the site asked; later runs keep to that pause)."""
        m = re.search(r"(\S+) je vratio (429|503)\b", str(e))
        if m and (m.group(2) == "429" or "Retry-After" in str(e)):
            with self._l:
                self._host_wait.setdefault(m.group(1).lower(), f"preskočeno: {m.group(1)} je tražio da sačekamo "
                                                              f"({m.group(2)}), u ovoj pretrazi se ne pita ponovo")

    def _fetch(self, url: str, accept: str, limit: int, robots: bool, lease: Lease | None,
               gate=None) -> tuple[bytes, str, str, list]:
        # PR 35 review (second round, point 3): the brand library's gate (a source the owner rejected, a paused page,
        # section or domain) is asked BEFORE the first request and before every redirect, so no request is ever sent
        # to such an address; the refusal is not cached (another product may be allowed there)
        if gate and (why := gate(url)):
            raise images.ImageRejected(why)
        if (why := self._waiting(url)):
            raise images.ImageRejected(why)
        if robots and (why := self.refused(url, lease)):
            raise images.ImageRejected(why)
        with self._l:
            if (stop := self.left(lease)):
                raise images.ImageRejected(stop)
            self.requests += 1
            room = self.max_bytes - self.bytes
            if lease:
                lease.add(requests=1)
                room = min(room, lease.max_bytes - lease.bytes)
            reserve = max(0, min(limit, room))
            self.bytes += reserve
        until = min(self.until, lease.until) if lease else self.until
        timeout = max(1.0, min(self.per_request, until - time.monotonic()))
        stats: dict = {}

        def hop(target: str) -> str | None:   # each redirect: the library's gate, one more request, the target's robots.txt
            return ((gate(target) if gate else None) or self._waiting(target) or self._slot(lease)
                    or (self.refused(target, lease) if robots else None))
        try:
            body, ctype, final = images._get(url, accept, reserve, timeout=timeout, check_redirect=hop, stats=stats)
            return body, ctype, final, list(stats.get("chain") or [])
        except images.ImageRejected as e:
            self._note_wait(e)
            if reserve < limit and "prevelika" in str(e):
                if lease and lease.max_bytes - lease.bytes < self.max_bytes - self.bytes + reserve:
                    raise images.ImageRejected(f"{LEASE_STOP}podaci dodeljeni ovom proizvodu nisu dovoljni za ovu datoteku") from e
                raise images.ImageRejected(f"preskočeno: ukupno ograničenje od {self.max_bytes / 1_000_000:g} MB preuzetih podataka") from e
            raise
        finally:
            got = stats.get("bytes", 0)
            with self._l:
                self.bytes += got - reserve   # what was really read (a cut transfer too)
                if lease:
                    lease.add(nbytes=got)

    def robots(self, base: str, lease: Lease | None = None) -> tuple[RobotFileParser | None, str, str]:
        """(rules, raw text, refusal) for a site, read once per search. rules None = no rules; refusal = the site's
        robots.txt could not be read because of a server or network error (RFC 9309: then nothing is read there)."""
        with self._l:
            if base in self._robots:
                return self._robots[base]
        parsed, raw, refusal = None, "", ""
        try:
            body, _, _ = self.get(base + "/robots.txt", "text/plain,*/*", ROBOTS_BYTES, robots=False, lease=lease)
            raw = body.decode("utf-8", "replace")
            parsed = RobotFileParser()
            parsed.parse(raw.splitlines())
        except UnsafeUrl:
            raise
        except images.ImageRejected as e:
            m = re.search(r"vratio (\d{3})", str(e))
            if m and 400 <= int(m.group(1)) < 500 and m.group(1) != "429":
                pass   # "unavailable" (404, 403...): no rules apply (a 429 is a request to wait, not "no rules")
            elif str(e).startswith(("preskočeno", LEASE_STOP)):
                return None, "", str(e)   # out of budget: not remembered, another product may still read it
            else:
                ra = re.search(r"Retry-After: \d+ s", str(e))
                refusal = (f"robots.txt sajta {_host(base)} trenutno nije dostupan ({str(e)[:60]}); po pravilu RFC 9309 "
                           "sajt se tada ne čita" + (f" {ra.group(0)}" if ra else ""))
        except Exception as e:  # noqa: BLE001
            refusal = f"robots.txt sajta {_host(base)} trenutno nije dostupan ({str(e)[:60]}); sajt se tada ne čita"
        with self._l:
            self._robots[base] = (parsed, raw, refusal)
        return self._robots[base]

    def refused(self, url: str, lease: Lease | None = None) -> str | None:
        """Why robots.txt does not let Studio read this address, or None."""
        p = urlsplit(url)
        rules, _, refusal = self.robots(f"{p.scheme}://{p.netloc}", lease)
        if refusal:
            return refusal
        if rules is not None and not rules.can_fetch(UA_TOKEN, url):
            return f"robots.txt sajta {p.hostname} ne dozvoljava automatsko čitanje ove adrese"
        return None

    def view(self, lease: Lease | None) -> "BudgetView":
        return BudgetView(self, lease)


class BudgetView:
    """The Budget as one product sees it in one round: every request is also charged to its Lease."""

    def __init__(self, budget: Budget, lease: Lease | None) -> None:
        self.budget, self.lease = budget, lease
        self.gate = None        # PR 35: the product's brand-library gate (set by ProductSearch.run_round)

    def get(self, url: str, accept: str, limit: int, *, robots: bool = True) -> tuple[bytes, str, str]:
        return self.budget.get(url, accept, limit, robots=robots, lease=self.lease, gate=self.gate)

    def left(self) -> str | None:
        return self.budget.left(self.lease)

    def robots(self, base: str):
        return self.budget.robots(base, self.lease)

    def refused(self, url: str) -> str | None:
        return self.budget.refused(url, self.lease)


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


# Official venue sites whose domain is not a literal transliteration of the venue name.
VENUE_SITES = (
    ("cinestar", "cinestarcinemas.rs", ("https://cinestarcinemas.rs/info-o-bioskopu", "https://cinestarcinemas.rs/sedista")),
    ("kulturni centar beograda", "kcb.org.rs", ("https://www.kcb.org.rs/premises/dvorana-kulturnog-centra/",)),
    ("mts dvorana", "mtsdvorana.rs", ("https://mtsdvorana.rs/strana/konferencije",)),
)


def _venue_pages(brand: str, name: str = "") -> list[str]:
    label = fold(f"{brand} {name}")
    return [url for key, _, urls in VENUE_SITES if key in label for url in urls]


def is_brand_host(host: str, brand: str) -> bool:
    """The host carries the brand's name. A PRESUMPTION, not proof of ownership."""
    if any(key in fold(brand or "") and host.lower().removeprefix("www.") == domain for key, domain, _ in VENUE_SITES):
        return True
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
    trusted = shop_hosts()
    return images.media_hosts() | {h for h in cited if h and h not in product_hosts and h not in trusted
                                   and not any(is_brand_host(h, b) for b in brands)}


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
def _sitemap_pages(base: str, ident: pm.Identity, attempts: list[dict], budget: Budget,
                   images_out: dict | None = None) -> list[str]:
    """Pages of the brand's own sitemap (base = scheme://host) whose address names the model (best first). Every file
    goes through the budget; only pages on the same site as base are returned. images_out (owner 2026-12-29) receives
    the photos the sitemap itself lists for those pages (image:loc, Google's image sitemap): when a product page can't
    be read, its published photos still can."""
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
        scored = [(s, len(u), u) for u in same if (s := _names(u, ident))]
        if images_out is not None and scored:
            want = {u for _, _, u in scored}
            for block in re.finditer(r"<url>(.*?)</url>", text, re.S):
                loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", block.group(1))
                if not loc or loc.group(1) not in want:
                    continue
                pics = [html_lib.unescape(x) for x in re.findall(r"<image:loc>\s*([^<\s]+)\s*</image:loc>", block.group(1))[:8]]
                title = re.search(r"<image:title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</image:title>", block.group(1), re.S)
                if pics:
                    images_out[loc.group(1)] = {"images": pics, "title": html_lib.unescape(title.group(1) if title else "")[:200]}
        hits += scored
        full = sum(1 for x in scored if x[0] == 2)
        foreign = len(locs) - len(same)
        attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": True,
                         "result": (f"{len(locs)} stranica: {full} sa punim nazivom modela, {len(scored) - full} delimično"
                                    if locs else "prazna mapa")
                         + (f"; {foreign} adresa na drugom sajtu se ne otvara" if foreign else "")})
        if full:
            break   # PR 34: a partial name (one word of it) does not end the search of the other map files
    return [u for _, _, u in sorted(hits, key=lambda x: (-x[0], x[1]))[:3]]


def candidate_pages(product: dict, v: dict) -> list[tuple[str, str]]:
    """(url, role) of the pages to try for one product, primary first. Only addresses Studio already has; pages of the
    brand's own sitemap come later (see search)."""
    brand = product.get("brand") or ""
    ident = pm.Identity(product)
    pages: list[tuple[str, str]] = [(u, "zvanična stranica sa fotografijama prostora") for u in _venue_pages(brand, product.get("name") or "")]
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
    # owner 2026-12-29: after the brand's own pages, a trusted shop's page of exactly this product that the text's
    # research already found (its name in the address or the link's words); never a search of its own
    shops_ = shop_hosts()
    for u, text, why in known_urls(v):
        if not why and _host(u) in shops_ and _names(u, ident, text) == 2:
            pages.append((u, "pouzdana prodavnica sa fotografijom tačnog proizvoda (izvor iz istraživanja teksta)"))
    out, seen = [], set()
    for u, role in pages:
        if u not in seen:
            seen.add(u)
            out.append((u, role))
    return out


def shop_hosts() -> set[str]:
    """The owner's trusted shops and distributors (Podešavanja, shops.domestic_shops): their product pages may give
    photos of the exact product. Trust as a shop says nothing about photo rights."""
    try:
        from . import shops
        return {r["host"].lower().removeprefix("www.") for r in shops.domestic_shops() if r.get("host")}
    except Exception:  # noqa: BLE001 - without the setting nothing is added
        return set()


COUNTRY_SEG = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.I)
OTHER_COUNTRIES = (("en",), ("us",), ("gb",))
OTHER_COUNTRY_LANG = (("ie", "en"), ("gb", "en"))


COUNTRY_ROLE = "ista stranica proizvoda u drugoj zemlji sajta brenda"


def country_variants(url: str) -> list[str]:
    """The same page in another country version of the brand's own site (owner 2026-12-29: one country's page that
    can't be read, or sends to a country chooser, is not the end): /rs/… -> /en/…, /us/…; /rs/sr/… -> /ie/en/….
    At most two, only when the address has a country segment."""
    parts = urlsplit(url)
    segs = [x for x in parts.path.split("/")]
    body = [x for x in segs if x]
    if not body or not COUNTRY_SEG.match(body[0]):
        return []
    two = len(body) > 2 and COUNTRY_SEG.match(body[1]) and len(body[1]) == 2
    pick = OTHER_COUNTRY_LANG if two else OTHER_COUNTRIES
    rest = body[2:] if two else body[1:]
    out = []
    for alt in pick:
        if list(alt) == body[:len(alt)]:
            continue
        path = "/" + "/".join(list(alt) + rest) + ("/" if parts.path.endswith("/") else "")
        out.append(f"{parts.scheme}://{parts.netloc}{path}" + (f"?{parts.query}" if parts.query else ""))
    return out[:2]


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
ZONE_LABEL = "navigacija, zaglavlje ili podnožje stranice"


def _relevant_own(m: dict) -> bool:
    """The photo's OWN words, its product card or the product's structured data name the product (not the page)."""
    return m.get("level") in ("tacno", "delimicno") and m.get("scope") in ("fotografija", "kartica", "fotografija i kartica")


def rank_page(page: dict, final: str, ident: pm.Identity, media: set[str], tried: set[str], *,
              product_page: bool) -> tuple[list[dict], list[dict]]:
    """(candidates, best first; skipped photos with why). Every address the page offers (up to page_images.MAX_IMAGES)
    is judged on what the page says about it BEFORE anything is downloaded. Placeholders, media hosts and photos whose
    text names another product never take a slot.

    PR 34: icons, social and share buttons, tracking pixels and CSS sprites are set aside by the page reader; photos of
    the page's navigation, header or footer, stylesheet graphics and small thumbnails without a larger version are
    not downloaded unless their own words name the product, and they never take the page's identity (a photo is "on
    this product's page" only when it is in the page's content and may be a real photo)."""
    host = _host(final)
    ranked, skipped = [], []
    aside = page.get("set_aside") or {}
    for u in (aside.get("placeholders") or [])[:5]:
        skipped.append({"image_url": u, "page_url": final, "stage": "čitanje stranice", "avoided": True,
                        "reason": "privremena slika ili piksel za praćenje, nije fotografija: nije preuzeta"})
    for x in (aside.get("icons") or [])[:5]:
        skipped.append({"image_url": x["url"], "page_url": final, "stage": "čitanje stranice", "avoided": True,
                        "reason": f"{x['why']}: nije preuzeta"})
    more_icons = max(0, aside.get("icon_count", len(aside.get("icons") or [])) - 5)
    if more_icons or aside.get("repeats"):
        skipped.append({"image_url": "", "page_url": final, "stage": "čitanje stranice",
                        "reason": f"izostavljeno pre rangiranja: još {more_icons} ikonica ili grafika, "
                                  f"{aside.get('repeats', 0)} ponovljenih adresa (spojene sa istom fotografijom)"})
    for i, im in enumerate(page["images"]):
        u = im["url"]
        base = {"image_url": u, "page_url": final, "reason": ""}
        if im["how"] == "privremena slika" or page_images.is_safe_placeholder(u):
            skipped.append({**base, "reason": "privremena slika (prazan piksel, animacija ili ikonica), nije fotografija; "
                                              "prava adresa nije nađena u elementu", "stage": "čitanje stranice", "avoided": True})
            continue
        presumed = page_images.is_presumed_placeholder(u)
        if images.is_media(u, media):
            skipped.append({**base, "reason": "fotografija je na medijskom ili agencijskom serveru", "stage": "čitanje stranice"})
            continue
        if u in tried:
            continue
        dw, dh = im.get("dw") or 0, im.get("dh") or 0
        zone = im.get("zone") or ""
        has_larger = bool([x for x in im.get("larger") or [] if x != u]) or bool(photo_checks.larger_variant(u))
        small = bool(dw) and dw < images.MIN_WIDTH and not has_larger
        css_sheet = im["how"] == page_images.STYLESHEET_HOW
        # the page's identity is inherited only by a photo of its content that may be a real photo (PR 34)
        inherits = product_page and not zone and not small and not css_sheet
        c = {"kind": "image", "image_url": u, "page_url": final, "host": host, "publisher": (page.get("site_name") or host)[:80],
             "page_title": page.get("title") or "", "brand_page": True, "alt": im.get("alt") or "", "img_title": im.get("title") or "",
             "width": im.get("width") or 0, "found_via": im["how"], "larger": [x for x in im.get("larger") or [] if x != u],
             "card": im.get("card") or "", "ld_product": im.get("ld_product"), "attrs": im.get("attrs") or "",
             "image_host": _host(u), "source_host": host, "page_kind": page.get("kind") or "", "position": i + 1,
             "zone": zone, "declared": [dw, dh]}
        c["match"] = pm.judge(ident, " ".join([c["alt"], c["img_title"]]), card_text(c),
                              (page.get("title") or "") + " " + urlsplit(final).path, product_page=inherits,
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
        own = _relevant_own(c["match"])
        if presumed and not (own and (c["alt"] or c["card"] or c.get("ld_product"))):
            skipped.append({**base, "reason": "pretpostavljena privremena slika (ime fajla kaže lazyload/placeholder), a opis ni "
                                              "kartica ne imenuju proizvod: nije preuzeta", "stage": "čitanje stranice", "avoided": True})
            continue
        if c["match"]["level"] == "pogresno":
            skipped.append({**base, "reason": "pogrešan proizvod po tekstu: " + c["match"]["reason"], "stage": "rangiranje",
                            "match": c["match"]["level"], "avoided": True})
            continue
        if zone and not own:
            skipped.append({**base, "reason": f"{ZONE_LABEL} ({zone}), a sama fotografija ne imenuje proizvod: nije preuzeta",
                            "stage": "čitanje stranice", "avoided": True})
            continue
        if css_sheet and not own:
            skipped.append({**base, "reason": "grafika iz stilova stranice (CSS), nije vezana ni za jedan element ni za proizvod: "
                                              "nije preuzeta", "stage": "čitanje stranice", "avoided": True})
            continue
        if small and not own:
            skipped.append({**base, "reason": f"mala sličica ({dw}×{dh or '?'}) bez veće verzije, a ne imenuje proizvod: nije preuzeta",
                            "stage": "čitanje stranice", "avoided": True})
            continue
        lv = c["match"]
        score = {"tacno": 300, "delimicno": 200}.get(lv["level"], 100)
        score += {"fotografija": 30, "fotografija i kartica": 30, "kartica": 25}.get(lv["scope"], 0)
        score += min(60, lv.get("strength") or 0)          # more of the name (and the type, the line in order) first
        score += HOW_BONUS.get(im["how"], 0) if (im["how"] != "og:image" or product_page) else 0
        if photo_checks.LOGO_WORD.search(own_text(c) + " " + c["attrs"]):
            score -= 60
        if presumed:
            score -= 50
        if zone:
            score -= 40                                     # named, but in the menu or footer: a thumbnail at best
        if css_sheet:
            score -= 20
        if small or (dw and dw < images.MIN_WIDTH):
            score -= 40 if small else 10
        if dw and dh and dw / dh >= BANNER_RATIO and lv["scope"] not in ("fotografija", "fotografija i kartica"):
            score -= 15                                     # a wide banner the photo's own words don't tie to the product
        c["score"] = score - i * 0.01
        ranked.append(c)
    ranked.sort(key=lambda c: -c["score"])
    return ranked, skipped


BANNER_RATIO = 2.3      # wider than this: a page banner or a strip, rarely a photo of one product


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


def headline_types(v: dict) -> str:
    """The product type the article gives ALL its products ("5 seruma za hidrataciju…" -> "serum"), when its headline
    names exactly one type. Used only to tell another type apart (PR 34), never to confirm a photo."""
    t = pm.types_in(set(pm.words(v.get("headline") or "")))
    return next(iter(t)) if len(t) == 1 else ""


STATUS_LABEL = {"zavrsena_relevantni": "pretraga završena, ima relevantnih kandidata",
                "zavrsena_bez_relevantnih": "pretraga završena bez relevantnog kandidata",
                "prekinuta": "pretraga prekinuta zbog ograničenja",
                "nije_zapoceta": "pretraga nije započeta",
                "nema_izvora": "nema poznatog dozvoljenog izvora"}
ROUND_LABEL = {1: "1. krug: osnovna pretraga", 2: "2. krug: proizvodi bez dobrog kandidata", 3: "3. krug: dodatne fotografije"}


class ProductSearch:
    """The search for one product's photos, in steps that can be given a share of the run's budget (PR 34):

    * round 1 — basic coverage: the product's own pages until ONE relevant usable photo (its words or its product
      card name the product, or it is the main photo of the product's own page);
    * round 2 — a product still without a good candidate: the other pages, links of a category page to the product's
      own page and the brand's sitemap;
    * round 3 — more photos (other angles, campaign photos, larger versions) for every product, up to its limit.

    Everything a round has opened stays: photos ranked on a page but not downloaded yet wait for a later round, so a
    page is never opened twice."""

    def __init__(self, product: dict, v: dict, media: set[str], prepare, *, enough: int = ENOUGH, on_page=None,
                 keep_limited_preview: bool = False, memory=None) -> None:
        product, old_note = with_old_link(product, v)
        if not product.get("context_type") and (ht := headline_types(v)):
            product = {**product, "context_type": ht}
        elif not product.get("context_type") and set(pm.words(v.get("headline") or "")) & pm.CAR_WORDS:
            # owner 2026-12-18: "5 porodičnih automobila": the products are cars (only for their equipment packages)
            product = {**product, "context_type": "automobil"}
        self.product, self.v, self.media, self.prepare = product, v, media, prepare
        self.enough, self.on_page, self.keep_limited_preview = enough, on_page, keep_limited_preview
        self.brand = product.get("brand") or ""
        self.ident = pm.Identity(product)
        self.others = text_brands(v)
        self.attempts: list[dict] = []
        if old_note:
            self.attempts.append({"url": product.get("url_removed") or "", "role": "stari članak", "kind": "", "kind_label": "",
                                  "ok": None, "result": old_note + (f" ({product['removed_why'][-80:]})" if product.get("removed_why") else "")})
        self.usable: list[dict] = []
        self.limited: list[dict] = []
        self.rejected: list[dict] = []
        self.tried_imgs: set[str] = set()
        self.seen_pages: set[str] = set()
        self.opened = 0
        self.weak_opened = 0
        # PR 35: with the brand library (memory), the pages are ranked (pages that worked before, Milica's link and her
        # already-paid search results, trust, past success, region, rights) and paused or rejected sources are left out
        self.memory = memory
        self.order_log: list[dict] = []
        self.deferred: list[str] = []
        self.host_opened: dict[str, int] = {}
        self.alternates: list[str] = []
        self.alt_early = False                  # a confirmed other domain was already tried before the limit (review 18.12.)
        if memory is not None:
            from . import brand_library
            self.queue, self.order_log = brand_library.rank_queue(memory, product, v, candidate_pages(product, v))
        else:
            self.queue: list[tuple[str, str, bool]] = [(u, r, True) for u, r in candidate_pages(product, v)]
        self.sitemaps_read = False
        self.sitemap_images: dict[str, dict] = {}   # owner 2026-12-29: photos the brand's sitemap lists per page
        self.failed_pages: set[str] = set()          # pages that could not be read (or gave no photo of the product)
        self.country_tried = False
        self.shops = shop_hosts()
        self.pending: list[dict] = []           # ranked, not downloaded yet: {"c", "fkind", "role", "page"}
        self.per_page: dict[str, dict] = {}     # page -> {"att", "downloaded", "weak", "usable", "ranked", "addresses"}
        self.stats: dict = {"requests": 0, "bytes": 0, "cache_hits": 0}
        self.rounds: list[dict] = []
        self.stopped = ""                       # the run's own limit stopped this product's search
        self.net: BudgetView | None = None
        self._result: tuple | None = None
        self.starved = ""
        self._paused = ""                       # this round's share ran out before a request (it waits for the next)
        self.round = 1
        self.tried = False                      # a page, map or photo of this product was really asked for (or read from memory)
        self.no_source = not self.queue and not (not self.ident.empty and self._sites())
        self._final: dict | None = None

    # ------------------------------------------------------------ state
    @staticmethod
    def relevance(c: dict) -> str:
        """PR 34 review: what a candidate is for THIS product.
        * "relevantan"  — the photo's own words (alt, title, file name), its product card or the structured data of
                          the product it belongs to name the product;
        * "potencijalni"— it is on the product's own page, but nothing of its own names the product (page title or
                          address only): kept for the visual check, never counted as relevant;
        * "tehnicki"    — a technically sound photo the text does not tie to the product;
        * "pogresan"    — the text proves another product or variant (never offered)."""
        m = c.get("match") or {}
        if proven_other(c):
            return "pogresan"
        if _relevant_own(m):
            return "relevantan"
        if m.get("level") == "delimicno" and m.get("scope") == "stranica":
            return "potencijalni"
        return "tehnicki"

    @classmethod
    def relevant(cls, c: dict) -> bool:
        return cls.relevance(c) == "relevantan"

    def good(self) -> bool:
        """At least one usable photo that is a relevant candidate (its own identification, not the page's)."""
        return any(self.relevant(c) for c in self.usable)

    def done(self) -> bool:
        """Enough photos AND at least one relevant one: five weak or page-only photos never end the search."""
        u = self.usable
        if not self.good():
            return False
        return len(u) >= MAX_USABLE or (len(u) >= self.enough and any(evidence(c) == "fotografija" for c in u))

    def reached(self) -> bool:
        """The product's search was really tried: a page, map or photo was asked for or read from the run's memory
        (a share of the budget alone is not a search; a request refused by a limit counts, it was tried)."""
        return self.tried

    def has_work(self) -> bool:
        """Search work left: photos waiting, pages to open or the brand's sitemap not yet read."""
        return bool(self.pending or self.queue or (not self.sitemaps_read and not self.ident.empty and self._sites()))

    def can_enlarge(self) -> bool:
        """A larger version of a kept photo is still waiting to be checked (round 3; owner 2026-12-18: this alone is
        enough for round 3, also when nothing else is left to search or the list is already full)."""
        return any(self._wants_larger(c) for c in self.usable + self.limited)

    @staticmethod
    def _wants_larger(c: dict) -> bool:
        """A larger version is waiting AND would help: the photo is under the standard or can't fill the featured
        format (1600×900) yet. A photo that already fills it is not downloaded again."""
        if not c.get("_alts"):
            return False
        w, h = c.get("width") or 0, c.get("height") or 0
        return w < images.MIN_WIDTH or not photo_checks.suitability(w, h).get("featured", {}).get("ok", False)

    # ------------------------------------------------------------ one round
    def run_round(self, n: int, net: BudgetView) -> None:
        self.net = net
        if self.memory is not None:
            net.gate = self._gate
        before = dict(self.stats)
        start_usable = len(self.usable)
        # round 3: more photos of the pages already opened up to MAX_USABLE; new pages only while not done()
        # (owner 2026-12-18: a full list still checks the larger versions waiting for round 3)
        goal = {1: self.good, 2: self.good, 3: lambda: len(self.usable) >= MAX_USABLE and self.good() and not self.can_enlarge()}[n]
        stop = ""
        self._paused = ""
        self.round = n
        while not goal():
            if (stop := net.left() or self._paused):
                break
            if n == 3 and self._enlarge_next():
                continue
            if self._download_next(n):
                continue
            if not (n == 3 and self.done()) and self._open_next(n):
                continue
            stop = ""
            break
        if stop and not stop.startswith(LEASE_STOP):
            self.stopped = stop
        lease = net.lease
        self.rounds.append({"round": n, "label": ROUND_LABEL[n],
                            "requests": self.stats.get("requests", 0) - before.get("requests", 0),
                            "bytes": self.stats.get("bytes", 0) - before.get("bytes", 0),
                            "cache_hits": self.stats.get("cache_hits", 0) - before.get("cache_hits", 0),
                            "share": lease.max_requests if lease else None,
                            "new_usable": len(self.usable) - start_usable, "stop": stop})

    def _download_next(self, n: int) -> bool:
        """Download the best photo waiting, when the round allows it: rounds 1-2 take photos the text ties to the
        product (round 2 also up to WEAK_SLOTS unknown ones per page), round 3 the rest within each page's limits."""
        full = len(self.usable) >= MAX_USABLE
        for item in sorted(self.pending, key=lambda x: -x["c"]["score"]):
            c, pg = item["c"], self.per_page[item["page"]]
            if pg["downloaded"] >= PER_PAGE:
                continue
            if full and not self.relevant(c):
                continue            # the list is full: only a photo that names the product itself may still replace one
            weak = c["match"]["level"] == "nepoznato"
            if weak and (n == 1 and any(x["c"]["match"]["level"] != "nepoznato" for x in self.pending) or pg["weak"] >= WEAK_SLOTS):
                continue
            if n == 1 and weak and pg["downloaded"] >= 1:
                continue            # basic coverage: one unknown photo of a page at most
            self.pending.remove(item)
            if self._fetch(c, item["fkind"], item["role"]) is None:
                self.pending.append(item)    # this product's share is used up: the photo waits for a later round
                return True
            pg["downloaded"] += 1
            pg["weak"] += weak
            return True
        return False

    def _read_sitemap(self, base: str, alt_why: str) -> None:
        """The pages of one brand site's sitemap that name this product, queued (alt_why: a confirmed other domain)."""
        self.tried = True
        if alt_why and base not in self.alternates:
            self.alternates.append(base)
            self.attempts.append({"url": base, "role": "zamenski domen brenda (biblioteka)", "ok": None, "kind": "",
                                  "kind_label": "", "library_skip": True,
                                  "result": f"isti proizvod se traži u mapi sajta drugog domena brenda: {alt_why}"})
        try:
            pages = _sitemap_pages(base, self.ident, self.attempts, self.net, self.sitemap_images)
        except UnsafeUrl as e:
            self.attempts.append({"url": base, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
            return
        for u in list(self.sitemap_images):   # a page that already failed: the photos its sitemap entry lists
            if u in self.failed_pages:
                self._from_sitemap(u)
        role = (f"stranica modela sa zamenskog domena {_host(base)} ({alt_why})" if alt_why
                else "stranica modela iz mape sajta brenda")
        self.queue += [(u, role, True) for u in pages if u not in self.seen_pages]

    def _alternate_before_limit(self) -> None:
        """Review 18.12., point 6: when the next page is on a host that already failed twice (or refused access) and the
        library knows another CONFIRMED domain of this brand, that domain's sitemap is read now, while pages of the four
        are still left — not only after the failing host used them all. Once per product, within the same budget."""
        if self.memory is None or self.alt_early or not self.queue or self.opened >= MAX_PAGES or self.ident.empty:
            return
        nxt = self.queue[self._pick()][0]
        h = _host(nxt)
        good = any(self.relevant(c) and _host(c["page_url"]) == h for c in self.usable)
        if good or not (self.host_opened.get(h, 0) >= 2 or self._refused_here(nxt)):
            return
        have = [u for u, _r, _f in self.queue] + [a.get("final_url") or a.get("url") or "" for a in self.attempts]
        alts = self.memory.alternate_sites(self.product, [x for x in have if x])
        if not alts or self.net.left():
            return
        self.alt_early = True
        before = len(self.queue)
        self._read_sitemap(*alts[0])
        if len(self.queue) > before:   # the other domain's pages come first, the failing host's pages wait
            self.queue = self.queue[before:] + self.queue[:before]

    def _open_next(self, n: int) -> bool:
        """Open the next page: the product's own pages first, then (from round 2, or in round 1 when nothing else is
        left) the brand's sitemap."""
        self._alternate_before_limit()
        while self.queue:
            url, role, may_follow = self.queue.pop(self._pick())
            if url in self.seen_pages:
                continue
            self._open(url, role, may_follow=may_follow)
            return True
        if not self.sitemaps_read and not self.ident.empty and (n >= 2 or not any(self.relevant(c) for c in self.usable)):
            self.sitemaps_read = True
            sites = self._sites()
            if not sites and not self.usable:
                self.attempts.append({"url": "", "role": "rezervna pretraga", "ok": False, "kind": "", "kind_label": "",
                                      "result": "Studio ne zna nijednu adresu sajta ovog brenda (ni u tekstu ni u sačuvanim linkovima), "
                                                "pa nema gde da se traži dalje bez nove usluge pretrage"})
            for base, alt_why in sites:
                if self.net.left():
                    self.sitemaps_read = False   # not read: a later round may still read it
                    break
                if alt_why and base in self.alternates:
                    continue   # already read before the limit
                self._read_sitemap(base, alt_why)
            paused = [a for a in self.attempts if a.get("role") == "mapa sajta brenda" and str(a.get("result", "")).startswith(LEASE_STOP)]
            if paused:   # this product's share ran out while reading the map: it is read again in a later round
                for a in paused:
                    self.attempts.remove(a)
                self.sitemaps_read = False
                self._paused = paused[0]["result"]
            return bool(self.queue) or bool(sites)
        return False

    # ------------------------------------------------------------ the library (PR 35)
    def _gate(self, url: str) -> str | None:
        """Why no request may go to this address for this product (checked before the request and before every
        redirect): a source the owner rejected for this brand, or an active pause of the address, its section or domain.
        A photo address is checked against its own photo pause too."""
        if self.memory is None:
            return None
        if self.memory.kind_override(url, self.brand) == "odbijen":
            return f"{GATE_STOP}{_host(url)} je izvor koji je vlasnica odbila"
        p = self.memory.paused(url) or self.memory.paused(url, photo=True)
        if p:
            return f"{GATE_STOP}{_host(url)} je privremeno nedostupan do {p['until']:%d.%m.%Y.} (pauza nivoa: {p.get('level')})"
        return None

    def _sites(self) -> list[tuple[str, str]]:
        """(base, why) of the brand sites whose sitemap may be read: the text's own brand sites, then (with the library)
        other owner-confirmed sites of the brand when a site of the text is paused, rejected or refused in this search.
        Never more than two, as before; never an address nobody gave."""
        base = brand_sites(self.product, self.v)
        if self.memory is None:
            return [(b, "") for b in base]
        keep = [b for b in base if not self.memory.paused(b) and self.memory.kind_override(b, self.brand) != "odbijen"]
        # one refused page does not close a site (owner): the site stays, and a confirmed alternative takes the free slot
        keep.sort(key=lambda b: self._refused_here(b))
        alts = [] if len(keep) >= 2 else self.memory.alternate_sites(self.product, base)
        return ([(b, "") for b in keep] + alts)[:2]

    def _refused_here(self, base: str) -> bool:
        """This search was refused on that host (403, 429, a protection page): its sitemap comes after the others."""
        h = _host(base)
        return any(_host(a.get("final_url") or a.get("url") or "") == h and a.get("ok") is False
                   and re.search(r"vratio (401|403|429)\b|zaštitnu stranicu", str(a.get("result") or "")) for a in self.attempts)

    def priority(self, url: str, role: str) -> int:
        """Owner 2026-12-29 (V12): 0 = the product's own page (Milica's direct link, a page that worked before, an
        official page whose address names the product), 1 = another page of the brand's own site or press centre,
        2 = a trusted shop's page of the exact product, 3 = anything else (a category, a page naming nothing)."""
        h = _host(url)
        names = _names(url, self.ident, "")
        if "Miličin link" in role or "ranije uspešna" in role:
            return 0
        brand_site = is_brand_host(h, self.brand) or classify(url, self.brand, self.media, other_brands=self.others) in ("brend", "press")
        if brand_site:
            return 0 if names == 2 else 1
        if h in self.shops and names == 2:
            return 2
        return 3

    def _weak(self, url: str, role: str) -> bool:
        return self.priority(url, role) == 3 or (self.priority(url, role) == 1 and _names(url, self.ident, "") == 0)

    def _pick(self) -> int:
        """Owner 2026-12-18 (PR 35): the four pages of a product are not all spent on one weak site. With the library, a
        page on a host that already gave two opened pages without a relevant photo waits while a page on another host
        is waiting; with no alternative it is opened (an adaptive rule, not a ban).
        Owner 2026-12-29 (V12): the product's own pages (direct link, official page naming it) always come first."""
        if len(self.queue) >= 2:
            best = min(range(len(self.queue)), key=lambda i: (self.priority(self.queue[i][0], self.queue[i][1]), i))
            if self.priority(self.queue[best][0], self.queue[best][1]) < self.priority(self.queue[0][0], self.queue[0][1]):
                return best
        if self.memory is None or len(self.queue) < 2:
            return 0
        good = {_host(c["page_url"]) for c in self.usable if self.relevant(c)}

        def weak(i: int) -> bool:
            h = _host(self.queue[i][0])
            return self.host_opened.get(h, 0) >= 2 and h not in good
        for i in range(len(self.queue)):
            if not weak(i):
                for j in range(i):
                    note = f"odložena stranica sa {_host(self.queue[j][0])}: već 2 otvorene stranice tog sajta bez relevantne fotografije"
                    if note not in self.deferred:
                        self.deferred.append(note)
                return i
        return 0

    # ------------------------------------------------------------ network steps
    def _reject(self, c: dict, reason: str, stage: str, **kw) -> None:
        self.rejected.append({"image_url": c["image_url"], "page_url": c["page_url"], "reason": reason[:200], "stage": stage,
                              "match": (c.get("match") or {}).get("level", ""), "found_via": c.get("found_via", ""),
                              "image_host": c.get("image_host", ""), "source_host": c.get("source_host", ""), **kw})

    def _download(self, url: str) -> tuple[bytes, dict, str]:
        """One photo through the budget (robots.txt and every redirect checked there). The FINAL address after
        redirects is what counts: it must not be a media/agency host or another brand's site of the text."""
        self.tried_imgs.add(url)
        self.tried = True
        data, _, final = self.net.get(url, IMG_ACCEPT, images.MAX_IMAGE_BYTES)
        final = final or url
        self.tried_imgs.add(final)
        if final != url:
            if images.is_media(final, self.media):
                raise images.ImageRejected(f"preusmereno na medijski ili agencijski server ({_host(final)}), ne preuzima se")
            if any(is_brand_host(_host(final), b) for b in self.others if b and fold(b) != fold(self.brand)):
                raise images.ImageRejected(f"preusmereno na sajt drugog brenda iz teksta ({_host(final)})")
        return data, photo_checks.inspect(data), final

    @staticmethod
    def _gone_or_broken(e: Exception) -> bool:
        """A listed address that simply isn't there or isn't an image (another listed version may be tried). A refusal
        (403, 429, robots.txt, a protection page) or a limit is never followed by more requests to that photo."""
        t = str(e)
        return bool(re.search(r"vratio (404|410)\b|nije ispravna slika", t)) and not t.startswith(("preskočeno", LEASE_STOP))

    def _fetch(self, c: dict, fkind: str, role: str) -> int | None:
        """Download and check one ranked photo; 1 when it became a usable candidate, None when this product's share of
        the round ran out before the photo was asked for (it waits for a later round)."""
        media, net = self.media, self.net
        if self.memory is not None and (p := self.memory.paused(c["image_url"], photo=True)):
            self._reject(c, f"nije preuzeto: adresa fotografije je privremeno pauzirana do {p['until']:%d.%m.%Y.} "
                            f"({(p.get('note') or p.get('outcome') or '')[:80]})", "pauza")
            return 0
        listed = [u for u in c["larger"] if not page_images.is_placeholder(u) and not images.is_media(u, media)]
        try:
            try:
                data, info, final = self._download(c["image_url"])
            except images.ImageRejected as e:
                alt = next((u for u in listed if u not in self.tried_imgs), None)
                if not (self._gone_or_broken(e) and alt) or net.left():
                    raise
                # the listed version is not there: the page names another version of the same photo
                c["listed_fallback"] = f"navedena verzija nije dostupna ({str(e)[:60]}); korišćena druga verzija koju stranica navodi"
                c["image_url"] = alt
                data, info, final = self._download(alt)
        except (images.ImageRejected, UnsafeUrl) as e:
            if str(e).startswith(LEASE_STOP):
                self.tried_imgs.discard(c["image_url"])
                self._paused = str(e)
                return None
            self._reject(c, str(e), "preuzimanje")
            return 0
        except Exception as e:  # noqa: BLE001
            self._reject(c, f"greška: {str(e)[:120]}", "preuzimanje")
            return 0
        self.per_page[c["page_url"]]["fetched"] = self.per_page[c["page_url"]].get("fetched", 0) + 1
        if final != c["image_url"]:
            c["requested_url"], c["image_url"] = c["image_url"], final
        c["image_host"] = _host(c["image_url"])
        # a larger version of the SAME photo (PR 34 review: by round). Under the MIN_WIDTH standard it is looked for at
        # once (the photo can't be used without it); a photo that is already usable is kept as it is in rounds 1-2 and
        # its optional larger version waits for round 3, when every product has had its chance.
        c["_alts"] = self._larger_alts(c, listed)
        if info["w"] < images.MIN_WIDTH or (self.round >= 3 and info["w"] < photo_checks.TARGET_WIDTH):
            data, info = self._larger(c, data, info)
        elif info["w"] < photo_checks.TARGET_WIDTH and c["_alts"]:
            c["larger_note"] = "veća verzija se traži u 3. krugu, kad svi proizvodi dobiju kandidata"
        if info["transparent"] >= 0.97 or (info["w"] <= 64 and info["h"] <= 64 and info["colours"] <= 3):
            self._reject(c, "prazna (providna) ili sićušna grafika: privremena slika, nije fotografija", "provera slike")
            return 0
        c["width"], c["height"] = info["w"], info["h"]
        c["info"] = {k: info[k] for k in ("w", "h", "alpha", "transparent", "colours", "flat", "fg_colour", "dhash")}
        matched = _relevant_own(c["match"])
        is_logo, signals = photo_checks.logo_check(info, own_text(c) + " " + c.get("attrs", ""), matched)
        if is_logo:
            self._reject(c, "samostalni logo ili grafika, ne fotografija proizvoda (" + ", ".join(signals) + ")", "provera slike")
            return 0
        if not matched and info["w"] <= 160 and info["h"] <= 160:
            # PR 34: a small square graphic (an icon the page did not declare) never takes the page's identity
            self._reject(c, f"mala grafika ({info['w']}×{info['h']}), ne fotografija proizvoda", "provera slike")
            return 0
        c["formats"] = photo_checks.suitability(info["w"], info["h"])
        if info["w"] / max(1, info["h"]) >= BANNER_RATIO and c["match"]["scope"] not in ("fotografija", "fotografija i kartica"):
            c["score"] -= 15
            c["banner"] = True
        # the same picture twice (another size or address): the better one stays. Different shades, colours,
        # packaging or the back of a product are never duplicates.
        key = _variant(c)
        for other in self.usable + self.limited:
            if photo_checks.duplicate(info, other["info"]) and _variant(other) == key:
                if info["w"] * info["h"] > other["info"]["w"] * other["info"]["h"] and info["w"] >= images.MIN_WIDTH:
                    self._reject(other, f"duplikat fotografije {_file_name(c['image_url'])} (zadržana veća verzija)", "duplikat",
                                 duplicate_of=c["image_url"])
                    (self.usable if other in self.usable else self.limited).remove(other)
                    break
                self._reject(c, f"duplikat fotografije {_file_name(other['image_url'])} (zadržana veća ili bolja verzija)", "duplikat",
                             duplicate_of=other["image_url"])
                return 0
        c["source_kind"], c["source_role"] = fkind, role
        c["evidence"] = evidence(c)
        if info["w"] < images.MIN_WIDTH:
            c["limited"] = True
            if self.keep_limited_preview:
                try:
                    c["preview"] = "data:image/jpeg;base64," + base64.b64encode(images.thumbnail(data, 240)).decode()
                except Exception:  # noqa: BLE001
                    pass
            self.limited.append(c)
            return 0
        try:
            self.prepare(c, data)
        except (images.ImageRejected, UnsafeUrl) as e:
            self._reject(c, str(e), "provera slike")
            return 0
        except Exception as e:  # noqa: BLE001
            self._reject(c, f"greška: {str(e)[:120]}", "provera slike")
            return 0
        self.usable.append(c)
        if len(self.usable) > MAX_USABLE:
            # a relevant photo came in over a full list: the weakest photo that is not relevant makes room
            weakest = min((x for x in self.usable if not self.relevant(x)), key=lambda x: x["score"], default=None)
            if weakest is not None:
                self.usable.remove(weakest)
                self._reject(weakest, "zamenjena fotografijom koja sama imenuje proizvod (najviše "
                                      f"{MAX_USABLE} kandidata po proizvodu)", "rangiranje")
        return 1

    def _larger_alts(self, c: dict, listed: list[str]) -> list[str]:
        """Larger versions of the SAME photo that may be asked for: the versions the page itself names, then the size
        parameter of a recognised image service (never a signed or unknown address)."""
        alts = [u for u in listed if u not in self.tried_imgs and u != c["image_url"]][:2]
        service = photo_checks.larger_variant(c.get("requested_url") or c["image_url"])
        if service and service not in self.tried_imgs and service not in alts and not images.is_media(service, self.media):
            alts.append(service)
        return alts

    def _larger(self, c: dict, data: bytes, info: dict) -> tuple[bytes, dict]:
        """Try c's larger versions; kept only when really larger and the same picture. (data, info) of the photo kept."""
        alts, c["_alts"] = c.get("_alts") or [], []
        for alt in alts:
            if self.net.left() or alt in self.tried_imgs:
                break
            try:
                data2, info2, final2 = self._download(alt)
            except Exception as e:  # noqa: BLE001 - the smaller photo stays
                if str(e).startswith(LEASE_STOP):
                    self.tried_imgs.discard(alt)
                    c["_alts"] = [alt] + [x for x in alts if x != alt and x not in self.tried_imgs]   # a later turn
                    self._paused = str(e)
                    break
                c["larger_note"] = f"veća verzija nije dostupna ({str(e)[:80]})"
                if isinstance(e, images.ImageRejected) and self._gone_or_broken(e):
                    continue   # try the next listed version
                break
            self.per_page[c["page_url"]]["fetched"] += 1
            if info2["w"] > info["w"] and photo_checks.same_material(info, info2):
                c["larger_found"] = f"veća verzija iste fotografije: {info2['w']}×{info2['h']} (umesto {info['w']}×{info['h']})"
                c["smaller_url"], c["image_url"], c["image_host"] = c["image_url"], final2, _host(final2)
                c.pop("larger_note", None)
                return data2, info2
            c["larger_note"] = ("veća adresa ne daje veću sliku" if info2["w"] <= info["w"]
                                else "veća adresa daje drugu fotografiju, ne koristi se")
        return data, info

    def _enlarge_next(self) -> bool:
        """Round 3: the optional larger version of one usable photo, relevant ones first and those that do not yet fill
        the featured format (1600×900) before the others. The photo is checked again as in production."""
        waiting = [c for c in self.usable + self.limited if self._wants_larger(c)]
        if not waiting:
            return False
        c = max(waiting, key=lambda x: (self.relevant(x), not (x.get("formats") or {}).get("featured", {}).get("ok", True), x["score"]))
        old, old_formats = dict(c["info"]), c.get("formats")
        data, info = self._larger(c, b"", old)
        if not data:
            return True        # nothing larger: the photo stays as it was
        if c in self.limited and info["w"] < images.MIN_WIDTH:
            return True        # larger, but still under the standard: stays a lead
        c["formats"] = photo_checks.suitability(info["w"], info["h"])
        try:
            self.prepare(c, data)
        except Exception as e:  # noqa: BLE001 - the larger file can't be used: the checked smaller one stays
            c["larger_note"] = f"veća verzija nije prošla proveru ({str(e)[:80]})"
            c["image_url"] = c.pop("smaller_url", c["image_url"])
            c["formats"] = old_formats
            c.pop("larger_found", None)
            return True
        c["width"], c["height"] = info["w"], info["h"]
        c["info"] = {k: info[k] for k in ("w", "h", "alpha", "transparent", "colours", "flat", "fg_colour", "dhash")}
        if c in self.limited:   # now meets the standard: a usable candidate
            self.limited.remove(c)
            c.pop("limited", None)
            self.usable.append(c)
        return True

    def _open(self, url: str, role: str, *, may_follow: bool = True) -> None:
        brand, media, net = self.brand, self.media, self.net
        self.seen_pages.add(url)
        kind = classify(url, brand, media, other_brands=self.others)
        if kind == "nepoznat" and _host(url) in self.shops:
            kind = "prodavac"   # owner 2026-12-29: a shop she trusts (Podešavanja)
        override = self.memory.kind_override(url, brand) if self.memory is not None else None
        if override and override != "odbijen" and kind not in ("medij", "drugi_brend"):
            kind = override
        att = {"url": url, "role": role, "kind": kind, "kind_label": KIND_LABEL[kind]}
        self.attempts.append(att)
        if override == "odbijen":
            att.update(ok=False, library_skip=True, result="nije otvarano: vlasnica je odbila ovaj izvor u biblioteci brendova")
            return
        if self.memory is not None and kind not in ("medij", "drugi_brend") and (p := self.memory.paused(url)):
            att.update(ok=False, library_skip=True,
                       result=f"nije otvarano: izvor je privremeno nedostupan do {p['until']:%d.%m.%Y.} "
                              f"({(p.get('note') or p.get('outcome') or '')[:100]}); pauza nivoa: {p.get('level')}")
            return
        if kind == "medij":
            att.update(ok=False, result="nije otvarano: medijski sajt, odatle se slike ne preuzimaju")
            return
        if kind == "drugi_brend":
            att.update(ok=False, result="nije otvarano: sajt drugog brenda iz teksta, nije izvor za ovaj proizvod")
            return
        prio = self.priority(url, role)
        limit = MAX_PAGES + (PRIORITY_EXTRA if prio == 0 else 0)
        if self.opened >= limit:
            att.update(ok=False, result=f"preskočeno: već je otvoreno {self.opened} stranica za ovaj proizvod")
            return
        if self._weak(url, role) and self.weak_opened >= MAX_WEAK_PAGES:
            att.update(ok=False, result=f"preskočeno: stranica ne imenuje proizvod, a već su otvorene {MAX_WEAK_PAGES} takve")
            return
        try:
            self.tried = True
            if (why := net.refused(url)):
                if why.startswith(("preskočeno", LEASE_STOP)):
                    raise images.ImageRejected(why)
                att.update(ok=False, result="nije otvarano: " + why)
                return
            body, ctype, final = net.get(url, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES)
            self.opened += 1
            self.weak_opened += self._weak(url, role)
            self.host_opened[_host(url)] = self.host_opened.get(_host(url), 0) + 1
        except (images.ImageRejected, UnsafeUrl) as e:
            if str(e).startswith(LEASE_STOP):
                # this product's share of the round is used up: the page waits for a later round
                self.attempts.remove(att)
                self.seen_pages.discard(url)
                self.queue.insert(0, (url, role, may_follow))
                self._paused = str(e)
                return
            if not str(e).startswith("preskočeno"):
                self.opened += 1     # the page was asked for (and refused or missing)
                self.host_opened[_host(url)] = self.host_opened.get(_host(url), 0) + 1
            att.update(ok=False, result=str(e)[:160])
            if not str(e).startswith(("preskočeno", GATE_STOP)):
                self._after_failure(url, kind, str(e))
            return
        except Exception as e:  # noqa: BLE001
            self.opened += 1
            att.update(ok=False, result=f"greška: {str(e)[:120]}")
            self._after_failure(url, kind, str(e))
            return
        att["final_url"] = final
        self.seen_pages.add(final)
        if "html" not in (ctype or "").lower():
            att.update(ok=False, result=f"nije HTML stranica ({(ctype or '')[:40]})")
            return
        html = body.decode("utf-8", "replace")
        # where the page really is, after redirects: the photos count only when that is still an allowed source
        fkind = classify(final, brand, media, other_brands=self.others, page=html)
        if fkind == "nepoznat" and _host(final) in self.shops:
            fkind = "prodavac"
        if self.memory is not None and fkind not in ("medij", "drugi_brend"):
            fo = self.memory.kind_override(final, brand)
            if fo == "odbijen":   # a redirect never brings back a source the owner rejected (review 18.12., point 7)
                att.update(ok=False, result=f"preusmereno na {_host(final)}: vlasnica je odbila ovaj izvor, stranica se ne obrađuje")
                return
            if final != url and (p := self.memory.paused(final)):
                att.update(ok=False, result=f"preusmereno na {_host(final)}: izvor je privremeno nedostupan do "
                                            f"{p['until']:%d.%m.%Y.} (pauza nivoa: {p.get('level')})")
                return
            fkind = fo or fkind
            self.memory.observe_page(final, html, brand)
        moved = images._site(_host(final)) != images._site(_host(url))
        if moved or fkind != kind:
            att.update(kind=fkind, kind_label=KIND_LABEL[fkind])
        if PROTECTION.search(html[:20000]) and len(html) < 60000:
            att.update(ok=False, result="sajt je pokazao zaštitnu stranicu (CAPTCHA ili provera pregledača) umesto proizvoda: "
                                        "stranica se ne obrađuje i ne pokušava ponovo")
            self._after_failure(url, kind, "zaštitna stranica")
            return
        if fkind not in USABLE_KINDS or (moved and kind in ("brend", "press") and fkind not in ("brend", "press")):
            where = f"preusmereno na {_host(final)}: " if moved else ""
            att.update(ok=False, result=where + f"{KIND_LABEL[fkind]}, fotografije se ne uzimaju automatski")
            return
        page = page_images.read(html, final)
        cards = {im["card"] for im in page["images"] if im.get("card")}
        page["kind"] = page_images.page_kind(final, page, len(cards))
        if page["kind"] == "unknown" and _names(final, self.ident, page.get("title") or "") == 2:
            page["kind"] = "product"     # the page's own title and address name exactly this product
        att.update(page_kind=page["kind"], page_kind_label=page_images.PAGE_KIND_LABEL[page["kind"]])
        ranked, skipped = rank_page(page, final, self.ident, media, self.tried_imgs, product_page=page["kind"] == "product")
        for s_ in skipped:
            self.rejected.append({"page_url": final, "image_host": _host(s_["image_url"]), "source_host": _host(final), **s_})
        if self.on_page:
            self.on_page(url, final, html, fkind, ranked)
        self.per_page[final] = {"att": att, "downloaded": 0, "weak": 0, "usable": 0, "fetched": 0, "ranked": len(ranked),
                                "addresses": len(page["images"]), "avoided": sum(1 for x in skipped if x.get("avoided"))}
        queued = {x["c"]["image_url"] for x in self.pending}
        self.pending += [{"c": c, "fkind": fkind, "role": role, "page": final} for c in ranked if c["image_url"] not in queued]
        att.update(ok=True)
        if len(body) >= images.MAX_PAGE_BYTES:
            att["partial"] = True
            att["note"] = f"velika stranica: pročitano prvih {images.MAX_PAGE_BYTES // 1_000_000:g} MB"
        if not ranked or (not any(_relevant_own(c["match"]) for c in ranked) and page["kind"] != "product"):
            self._after_failure(url, fkind, "na stranici nema fotografije koja imenuje proizvod", opened=True)
        if may_follow and page["kind"] != "product" and not any(_relevant_own(c["match"]) for c in ranked):
            # a category, collection or campaign page without a photo that names the product: its links to the
            # product's own page are tried next
            for link in follow_links(page, final, self.ident, media, set(self.seen_pages) | {u for u, _, _ in self.queue}):
                self.queue.insert(0, (link, f"stranica proizvoda sa stranice {_host(url)} (link sa nazivom proizvoda)", False))

    # ------------------------------------------------------------ owner 2026-12-29: one source that fails is not the end
    def _after_failure(self, url: str, kind: str, why: str, *, opened: bool = False) -> None:
        """A page that could not be read (or showed no photo of the product): the photos the brand's sitemap lists for
        it, and — once per product, never after a refusal (401/403/429, a protection page), which is respected — the
        same page in another country version of the brand's own site."""
        self.failed_pages.add(url)
        if url in self.sitemap_images:
            self._from_sitemap(url)
        refused = bool(re.search(r"vratio (401|403|429|503)\b|odbija automatsko|zaštitn|robots", why))
        if refused:
            # PR 64 review: a refusal is respected on the whole brand site, also for a country variant already queued
            self.queue = [q for q in self.queue if not (q[1] == COUNTRY_ROLE and _host(q[0]) == _host(url))]
            return
        if self.country_tried or kind not in ("brend", "press") or self.ident.empty:
            return
        alts = [x for x in country_variants(url) if x not in self.seen_pages][:1]   # one international version, once
        if alts:
            self.country_tried = True
            self.queue.insert(0, (alts[0], COUNTRY_ROLE, False))

    def _from_sitemap(self, page_url: str) -> None:
        """Candidates from the photos the brand's own sitemap lists for one product page (image:loc), ranked like a
        page's photos; the page itself is not opened again."""
        info = self.sitemap_images.pop(page_url, None)
        if not info or page_url in self.per_page:
            return
        recs = []
        for u in info["images"]:
            rec = {"url": u, "how": "mapa sajta (image:loc)", "alt": info.get("title") or "", "title": "", "width": 0,
                   "larger": [], "noscript": False, "placeholder_of": "", "card": "", "card_id": 0, "attrs": "", "zone": ""}
            rec["dw"], rec["dh"] = page_images.declared_size(u)
            recs.append(rec)
        page = {"images": recs, "title": info.get("title") or "", "site_name": _host(page_url), "kind": "product"}
        product_page = _names(page_url, self.ident, info.get("title") or "") == 2
        ranked, _ = rank_page(page, page_url, self.ident, self.media, self.tried_imgs, product_page=product_page)
        fkind = classify(page_url, self.brand, self.media, other_brands=self.others)
        if fkind == "nepoznat" and _host(page_url) in self.shops:
            fkind = "prodavac"
        if fkind not in USABLE_KINDS:
            return
        att = {"url": page_url, "role": "fotografije iz mape sajta brenda (stranica nije pročitana)", "kind": fkind,
               "kind_label": KIND_LABEL[fkind], "ok": True, "page_kind": "product" if product_page else "unknown"}
        self.attempts.append(att)
        self.per_page[page_url] = {"att": att, "downloaded": 0, "weak": 0, "usable": 0, "fetched": 0, "ranked": len(ranked),
                                   "addresses": len(recs), "avoided": 0}
        queued = {x["c"]["image_url"] for x in self.pending}
        self.pending += [{"c": c, "fkind": fkind, "role": att["role"], "page": page_url} for c in ranked
                         if c["image_url"] not in queued]

    # ------------------------------------------------------------ result
    def finish(self) -> tuple[list[dict], list[dict], list[dict]]:
        """(usable candidates best first, attempts, rejected photos), as search() returned them since PR 32."""
        if self._result is not None:
            return self._result
        final = self._snapshot()          # the real state, before the waiting pages and photos are cleared
        for url, role, _ in self.queue:
            if final["status"] in ("zavrsena_relevantni",) or (not self.stopped and not self.starved and self.done()):
                # the search reached its goal: a fallback page not opened is not a missing budget
                self.attempts.append({"url": url, "role": role, "kind": "", "kind_label": "", "ok": None,
                                      "result": "nije otvarano: nije bilo potrebno, Nina je već našla dovoljno relevantnih fotografija"})
                continue
            self.attempts.append({"url": url, "role": role, "kind": "", "kind_label": "", "ok": False,
                                  "result": (self.starved if self.starved and not self.reached() else self.stopped)
                                  or "preskočeno: mrežni budžet nije bio dovoljan za ovu stranicu"})
        self.queue = []
        for final, pg in self.per_page.items():
            waiting = [x["c"] for x in self.pending if x["page"] == final]
            for n, c in enumerate(sorted(waiting, key=lambda c: -c["score"])):
                if n >= MAX_LISTED_SKIPS:
                    self.rejected.append({"image_url": "", "page_url": final, "stage": "rangiranje", "match": "",
                                          "reason": f"još {len(waiting) - n} adresa sa ove stranice nije preuzeto (niže rangirane)"})
                    break
                why = f"pretraga je prekinuta ({self.stopped})" if self.stopped else "niže rangirana"
                self._reject(c, f"nije preuzeta: {why} ({pm.LEVEL_LABEL[c['match']['level']]}; mesto {c['position']} na stranici)",
                             "rangiranje")
            page_limited = [c for c in self.limited if c["page_url"] == final]
            usable = sum(1 for c in self.usable if c["page_url"] == final)
            pg["att"].update(found=usable, addresses=pg["addresses"], downloaded=pg["fetched"], usable=usable,
                             limited=len(page_limited), avoided=pg["avoided"],
                             result=(f"{usable} upotrebljivih fotografija" if usable else "nema upotrebljive fotografije")
                             + f" ({pg['addresses']} adresa pronađeno, {pg['ranked']} rangirano, {pg['fetched']} preuzeto"
                             + (f", {pg['avoided']} izbegnuto bez preuzimanja" if pg["avoided"] else "")
                             + (f", {len(page_limited)} ograničene rezolucije" if page_limited else "") + ")")
        self.pending = []
        for c in self.limited:   # relevant but small: a lead (and where a larger one was looked for), never used automatically
            self.rejected.append({"image_url": c["image_url"], "page_url": c["page_url"], "stage": "rezolucija", "limited": True,
                                  "reason": f"ograničena rezolucija ({c['width']}×{c['height']}, standard je najmanje {images.MIN_WIDTH} px širine)"
                                            + (f"; {c['larger_note']}" if c.get("larger_note") else "; veća verzija nije pronađena"),
                                  "match": c["match"]["level"], "match_reason": c["match"]["reason"], "found_via": c["found_via"],
                                  "image_host": c["image_host"], "source_host": c["source_host"], "width": c["width"], "height": c["height"],
                                  "formats": c.get("formats"), "preview": c.get("preview"), "page_kind": c.get("page_kind")})
        self.usable.sort(key=lambda c: -c["score"])
        self._result = (self.usable, self.attempts, self.rejected)
        return self._result

    def _snapshot(self) -> dict:
        """How the search ended, read from its real state (PR 34 review: taken BEFORE finish() clears the pages and
        photos still waiting, so an interrupted search is never shown as finished)."""
        if self._final is not None:
            return self._final
        work_left = self.has_work()
        allowed = [a for a in self.attempts if a.get("kind") not in ("medij", "drugi_brend") and a.get("role") != "stari članak"]
        if not self.tried:
            if self.starved:
                code, why = "nije_zapoceta", self.starved
            elif self.no_source or not allowed:
                code, why = "nema_izvora", "Studio ne zna nijednu dozvoljenu stranicu ni sajt brenda za ovaj proizvod"
            else:
                code, why = "nije_zapoceta", self.stopped or "nije dobio deo mrežnog budžeta"
        elif self.stopped and work_left and not self.done():
            code, why = "prekinuta", self.stopped
        elif self.good():
            code, why = "zavrsena_relevantni", ""
        else:
            code, why = "zavrsena_bez_relevantnih", ""
        self._final = {"status": code, "why": why, "work_left": work_left}
        return self._final

    def report(self) -> dict:
        """What this product's search used and how it ended (shown in the photo test, PR 34)."""
        final = self._snapshot()
        kinds = [self.relevance(c) for c in self.usable]
        return {"requests": self.stats.get("requests", 0), "bytes": self.stats.get("bytes", 0),
                "cache_hits": self.stats.get("cache_hits", 0),
                "avoided": sum(1 for r in self.rejected if r.get("avoided")),
                "basic_search": self.reached(), "status_code": final["status"],
                "status": STATUS_LABEL[final["status"]] + (f": {final['why']}" if final["why"] else ""),
                "rounds": self.rounds, "relevant": kinds.count("relevantan"), "potential": kinds.count("potencijalni"),
                "technical": kinds.count("tehnicki"), "usable": len(self.usable),
                "library": {"order": self.order_log, "deferred": self.deferred, "alternates": self.alternates}
                if self.memory is not None else None}


def search(product: dict, v: dict, media: set[str], budget: Budget, prepare, *, enough: int = ENOUGH,
           on_page=None, keep_limited_preview: bool = False, memory=None) -> tuple[list[dict], list[dict], list[dict]]:
    """Usable photos of ONE product: from the primary link, then the fallbacks (the three rounds of ProductSearch, with
    the whole budget). Several products of one text go through search_many, which shares the budget fairly.

    prepare(c, data) checks one downloaded photo of at least images.MIN_WIDTH and stores what the caller needs on c
    (preview, size...); it raises images.ImageRejected when the photo can't be used. on_page(url, final, html, kind,
    ranked) lets the caller look at an opened page. Returns (usable candidates, attempts, rejected photos); each
    candidate carries source_kind, source_role, its own page, how it was found and its text match. Relevant photos
    smaller than MIN_WIDTH are returned among the rejected with limited=True (a lead, never used in production)."""
    s = ProductSearch(product, v, media, prepare, enough=enough, on_page=on_page, keep_limited_preview=keep_limited_preview,
                      memory=memory)
    lease = Lease(requests=budget.max_requests, max_bytes=budget.max_bytes, seconds=budget.seconds, stats=s.stats, label="ceo budžet")
    for n in (1, 2, 3):
        s.run_round(n, budget.view(lease))
    return s.finish()


MIN_SHARE = 3            # requests that make a basic search possible (robots.txt, the page, one photo)
ROUND1_MAX = 12          # requests a product may use in round 1 (basic coverage) at most
ROUND_TIME = {1: 0.55, 2: 0.65, 3: 1.0}   # share of the time still left that a round may use


def search_many(products: list[dict], v: dict, media: set[str], budget: Budget, prepare, *, workers: int = 2,
                on_page_for=None, keep_limited_preview: bool = False, memory=None) -> list[ProductSearch]:
    """The photos of all products of one text, with the run's budget shared fairly (owner 2026-12-18, PR 34):

    1. every product gets its basic search first, with an equal share of what is left reserved for each product not yet
       searched (at most ROUND1_MAX requests), so the last product is never left without one;
    2. products still without a good candidate share what is left equally (the other pages, category links, sitemap);
    3. every product with fewer than MAX_USABLE photos shares the rest for more photos (new pages only while it has
       fewer than ENOUGH), and every product with a larger version of a kept photo waiting (also with a full list or
       nothing else to search) checks it, relevant photos and those that can't fill the featured format first; a
       share a product does not use returns to the pool.

    Products are searched in parallel (workers); pages, robots.txt, sitemaps and photos they share are read once
    (Budget cache). The run's total limits are not changed. on_page_for(i) gives product i's on_page callback."""
    searches = [ProductSearch(p, v, media, prepare, on_page=on_page_for(i) if on_page_for else None,
                              keep_limited_preview=keep_limited_preview, memory=memory) for i, p in enumerate(products)]
    if not searches:
        return []
    workers = max(1, min(workers, len(searches)))

    def run(n: int, group: list[ProductSearch], cap: int | None = None) -> None:
        if not group:
            return
        reqs, nbytes, secs = budget.remaining()
        if reqs // len(group) < MIN_SHARE:
            # too little for everyone: whole shares for as many products as it allows, in the text's order; the others
            # are told that the run's limit did not reach them (never a silent 0)
            for s in group[max(1, reqs // MIN_SHARE):]:
                s.starved = f"preskočeno: ukupno ograničenje od {budget.max_requests} zahteva nije dovoljno za sve proizvode"
            group = group[:max(1, reqs // MIN_SHARE)]
        share_r = reqs // len(group)
        if cap:
            share_r = min(share_r, cap)
        share_b = nbytes // len(group)
        share_t = max(1.0, secs * ROUND_TIME[n] * workers / len(group))
        share_t = min(share_t, secs)

        def one(s: ProductSearch) -> None:
            lease = Lease(requests=max(0, share_r), max_bytes=max(0, share_b), seconds=share_t, stats=s.stats,
                          label=f"{n}. krug, {share_r} zahteva")
            try:
                s.run_round(n, budget.view(lease))
            except Exception as e:  # noqa: BLE001 - one product never stops the others
                s.attempts.append({"url": "", "role": ROUND_LABEL[n], "ok": False, "kind": "", "kind_label": "",
                                   "result": f"greška u pretrazi: {str(e)[:120]}"})
        if workers == 1:
            for s in group:
                one(s)
        else:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                list(ex.map(one, group))

    run(1, searches, ROUND1_MAX)
    run(2, [s for s in searches if not s.good() and s.has_work()])
    for _ in range(2):   # round 3, then once more with whatever the others left unused
        # owner 2026-12-18: also a product whose only work left is a larger version of a kept photo (a full list too)
        group = [s for s in searches if (len(s.usable) < MAX_USABLE and s.has_work()) or s.can_enlarge()]
        if not group or budget.left():
            break
        run(3, group)
    final = budget.left()
    for s in searches:   # the run's own limit ended the search of a product that still had pages or photos waiting
        if final and not s.done() and s.has_work() and not s.stopped:
            s.stopped = final
    return searches


def production_prepare(c: dict, data: bytes) -> None:
    """Production check of one photo: a web-ready JPEG (kept for later, no second download) and the Designer's preview."""
    c["data"], c["w"], c["h"] = images.normalize(data)
    # PR 33: formats from the size actually kept (normalize only shrinks to images.MAX_WIDTH): the featured slot then
    # never takes a photo that would have to be enlarged
    c["formats"] = photo_checks.suitability(c["w"], c["h"])
    c["preview"] = images.thumbnail(c["data"])
