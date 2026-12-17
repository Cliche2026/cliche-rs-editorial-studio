"""Where a product's photo may come from, for every Cliché category (owner 2026-12-17).

Root cause found by the photo test: every page Milica cited as a source of a text was treated as a news site, so the
official sites of the brands she researched (volvocars.com, audi.rs, mercedes-benz.rs...) were refused as "media".
Now a page is classified on its own:

* "medij"        — media, agencies, platforms (images.MEDIA_HOSTS), every RSS news source, and a page the text cites
                   that does not belong to any brand of the text: never a source of photos;
* "press"        — the brand's own press / media / newsroom pages;
* "brend"        — the brand's own site (the host is the brand's name: volvocars.com, loreal-paris.rs, zara.com,
                   samsung.com, hotelmoskva.rs, mercedes-benz.rs);
* "prodavac"     — any other site: a shop, distributor or importer (allowed for product photos, but the rights
                   belong to the brand: the owner checks them).

When Milica's link does not work, Nina keeps the product's brand and name and tries other official pages, using only
what the text already knows (no new search service, no paid call, no invented address):
1. Milica's product link;
2. a link Milica wrote that the link check removed, when the page was not "gone" (403 / no answer, not 404);
3. other links of the text on the brand's own site whose address names the model;
4. the brand site's own map (robots.txt → sitemap.xml) on brand hosts the text links to: the page whose address
   names the model.
Each attempt is reported (role, page, what happened), in production problems and in the photo test.
"""
from __future__ import annotations

import re
import unicodedata
from urllib.parse import urlsplit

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
KIND_LABEL = {"brend": "zvanični sajt brenda", "press": "press centar brenda", "prodavac": "prodavnica ili distributer",
              "medij": "medijski sajt (blokiran)"}
MAX_PAGES = 4            # product pages opened per product (primary + fallbacks)
MAX_SITEMAPS = 4         # sitemap files read per brand host
SITEMAP_BYTES = 3_000_000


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


def classify(url: str, brands: list[str], media: set[str]) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    if images.is_media(url, media):
        return "medij"
    if any(is_brand_host(host, b) for b in brands if b):
        labels = _labels(host)
        if (labels and labels[0] in PRESS_LABELS) or images.PRESS_PATH.search(urlsplit(url).path):
            return "press"
        return "brend"
    return "prodavac"


def shop_hint(url: str) -> str:
    return "prodavnica" if SHOP_PATH.search(urlsplit(url).path or "") else "distributer ili drugi sajt"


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


def _gone(why: str) -> bool:
    return bool(re.search(r"\b(404|410)\b|ne postoji", why or ""))


# ------------------------------------------------------------------ the search
def _sitemap_pages(base: str, words: list[str], attempts: list[dict], deadline_ok) -> list[str]:
    """Pages of the brand's own sitemap (base = scheme://host) whose address names the model (best first)."""
    host = _host(base)
    queue: list[str] = []
    try:
        body, ctype, _ = images._get(base + "/robots.txt", "text/plain,*/*", 200_000)
        queue = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", body.decode("utf-8", "replace"))[:3]
    except Exception:  # noqa: BLE001 - no robots.txt: try the usual address
        pass
    queue = queue or [base + "/sitemap.xml"]
    seen, hits = set(), []
    while queue and len(seen) < MAX_SITEMAPS and deadline_ok():
        sm = queue.pop(0)
        if sm in seen or images._site(_host(sm)) != images._site(host):   # the brand's own site only
            continue
        seen.add(sm)
        try:
            body, _, _ = images._get(sm, "application/xml,text/xml,*/*", SITEMAP_BYTES)
        except Exception as e:  # noqa: BLE001
            attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": False, "result": str(e)[:120]})
            continue
        locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body.decode("utf-8", "replace"))
        if "<sitemapindex" in body[:2000].decode("utf-8", "replace"):
            # child sitemaps: those that look like products/models first
            locs.sort(key=lambda u: 0 if re.search(r"product|model|pdp|car|vozil|proizvod|item|catalog", u, re.I) else 1)
            queue += [u for u in locs if u not in seen][:MAX_SITEMAPS]
            attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": True, "result": f"indeks sa {len(locs)} mapa"})
            continue
        scored = sorted(((s, len(u), u) for u in locs if (s := _score(u, words))), key=lambda x: (-x[0], x[1]))
        hits += [u for _, _, u in scored[:3]]
        attempts.append({"url": sm, "role": "mapa sajta brenda", "ok": True,
                         "result": f"{len(locs)} stranica, {len(scored)} sa nazivom modela" if locs else "prazna mapa"})
        if hits:
            break
    return hits


def candidate_pages(product: dict, v: dict, media: set[str]) -> list[tuple[str, str]]:
    """(url, role) of the pages to try for one product, primary first. Only addresses the text already has, plus
    pages found in the brand's own sitemap later (see search)."""
    brand = product.get("brand") or ""
    words = model_words(product)
    pages: list[tuple[str, str]] = []
    if product.get("url") and product.get("link_ok") is not False:
        pages.append((product["url"], "Miličin link za proizvod"))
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
    """Addresses (scheme://host) of the brand's own site that the text links to, a removed or broken product link's too."""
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


def search(product: dict, v: dict, media: set[str], read_page, *, enough: int = 2, deadline_ok=lambda: True) -> tuple[list[dict], list[dict]]:
    """Product photos from the primary link, then the fallbacks. read_page(url, kind) -> (candidates, final_url, note)
    opens one page (it raises on failure). Returns (candidates, attempts); each candidate carries source_kind."""
    brands = text_brands(v) or [product.get("brand") or ""]
    attempts: list[dict] = []
    cands: list[dict] = []
    opened = 0

    def try_page(url: str, role: str) -> None:
        nonlocal opened
        kind = classify(url, brands, media)
        att = {"url": url, "role": role, "kind": kind, "kind_label": KIND_LABEL[kind]}
        attempts.append(att)
        if kind == "medij":
            att.update(ok=False, result="nije otvarano: medijski sajt, odatle se slike ne preuzimaju")
            return
        if kind == "prodavac":
            att["kind_label"] = f"{KIND_LABEL[kind]} ({shop_hint(url)})"
        if opened >= MAX_PAGES or not deadline_ok():
            att.update(ok=False, result="preskočeno: dostignuto ograničenje broja stranica ili vremena")
            return
        opened += 1
        try:
            found, final, note = read_page(url, kind)
        except (images.ImageRejected, UnsafeUrl) as e:
            att.update(ok=False, result=str(e)[:160])
            return
        except Exception as e:  # noqa: BLE001
            att.update(ok=False, result=f"greška: {str(e)[:120]}")
            return
        new = [c for c in found if c["image_url"] not in {x["image_url"] for x in cands}]
        for c in new:
            c["source_kind"], c["source_role"] = kind, role
        cands.extend(new)
        att.update(ok=True, final_url=final, found=len(new),
                   result=(note + "; " if note else "") + (f"{len(new)} fotografija" if new else "nema dovoljno velikih fotografija"))

    for url, role in candidate_pages(product, v, media):
        if len(cands) >= enough:
            break
        try_page(url, role)
    if len(cands) < enough:
        words = model_words(product)
        for base in brand_sites(product, v):
            if len(cands) >= enough or not words or not deadline_ok():
                break
            for url in _sitemap_pages(base, words, attempts, deadline_ok):
                if len(cands) >= enough or url in {a["url"] for a in attempts}:
                    continue
                try_page(url, "stranica modela iz mape sajta brenda")
        if not brand_sites(product, v) and len(cands) < enough:
            attempts.append({"url": "", "role": "rezervna pretraga", "ok": False, "kind": "", "kind_label": "",
                             "result": "tekst ne sadrži nijednu adresu zvaničnog sajta ovog brenda, pa nema gde da se traži "
                                       "dalje bez nove usluge pretrage"})
    return cands, attempts


def production_reader(media: set[str]):
    """read_page for production: the same page reading as before (images.candidates_from_html), photos only."""
    def read(url: str, kind: str):
        body, ctype, final = images._get(url, "text/html,application/xhtml+xml", images.MAX_PAGE_BYTES)
        if "html" not in (ctype or "").lower():
            return [], final, "nije HTML stranica"
        found = [c for c in images.candidates_from_html(body, final, brand=True)
                 if c["kind"] == "image" and not images.is_media(c["image_url"], media)]
        return found[:5], final, ""
    return read
