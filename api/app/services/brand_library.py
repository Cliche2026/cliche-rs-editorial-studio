"""Cliché Brand & Media Library (PR 35, owner 2026-12-18): Nina's lasting memory of brands and their photo sources.

What it remembers (migration 026): brands (one profile per brand, whatever the spelling), their sources (official,
regional, press, shops...), product pages that worked, and every check of a source with the pause it earned. It is
filled from what the Studio ALREADY has — Milica's products, links, removed links, cited sources and the up to 200
addresses of her web search (agent_runs.output._web.sources), and the photos Nina used — without opening any of those
addresses and without any AI call. Nina adds to it while she searches.

Rules the owner set (point 4 and 8), enforced here:
* a source has separate dimensions: trust (otkriven / verovatan / potvrdjen / odbijen), availability (pauses that
  always end), success (counts, last success) and rights (nepoznato until the owner records otherwise);
* a host that carries the brand's name, or a photo downloaded from it, makes a source at most "verovatan" (probable),
  never "potvrdjen"; a plain redirect proves nothing. The only automatic confirmation: a site the OWNER confirmed lists
  the other site as its own country version (hreflang), with that evidence kept;
* a rejected source never comes back by itself; an owner's confirmation, rejection or edit is never overwritten by a
  re-fill or by Nina;
* the photo test reads the library but writes only its own rows (mode "test"): it never pauses a source, never changes
  a counter and never changes what production decides.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, urlunsplit

from . import images, photo_checks
from . import product_match as pm
from . import product_sources as ps

PILOT = ["Volvo", "Audi", "BMW", "Mercedes-Benz", "Lexus", "Vichy", "La Roche-Posay", "Lancôme", "Estée Lauder", "Clarins"]
# other names Studio may meet for the same brand (spelling differences are handled by norm() without a list); a brand
# of the same company is NEVER an alias (L'Oréal Paris, Lancôme, Vichy and La Roche-Posay stay separate)
KNOWN_ALIASES: dict[str, list[str]] = {
    "mercedesbenz": ["Mercedes", "Mercedes Benz"],
    "larocheposay": ["La Roche Posay", "LRP"],
    "esteelauder": ["Estee Lauder"],
    "lancome": ["Lancome"],
    "bmw": ["B.M.W."],
}
TRUST_ORDER = {"odbijen": -1, "otkriven": 0, "verovatan": 1, "potvrdjen": 2}
TRUST_LABEL = {"otkriven": "otkriven", "verovatan": "verovatan", "potvrdjen": "potvrđen", "odbijen": "odbijen"}
KIND_LABEL = {"zvanicni": "zvanični sajt", "regionalni": "regionalni sajt", "medjunarodni": "međunarodni sajt",
              "press": "press centar", "media_biblioteka": "media / asset biblioteka", "prodavac": "prodavac",
              "distributer": "distributer", "nepoznat": "nepoznat"}
FROM_LABEL = {"milicina_pretraga": "Miličino istraživanje (već plaćeno)", "link_proizvoda": "Miličin link proizvoda",
              "uklonjen_link": "Miličin uklonjeni link", "izvor_teksta": "izvor teksta", "link_teksta": "link u tekstu",
              "vizual": "ranije upotrebljena fotografija", "nina": "Nina tokom pretrage", "vlasnica": "dodala vlasnica",
              "izbor_zemalja": "hreflang potvrđenog sajta (jak dokaz)", "urednistvo": "dodalo uredništvo (ne vlasnica)", "biblioteka_uspesna": "biblioteka: ranije uspešna stranica",
              "biblioteka": "biblioteka: stranica istog naziva, identitet nepotvrđen",
              "tekst": "tekst članka"}
NOT_COUNTRY = {"eu", "io", "co", "ai", "tv", "me", "fm", "ly", "to", "cc", "ws", "gg", "sh", "is", "it"}  # "it" handled below
COUNTRY_WORDS = {"usa": "us", "us": "us", "uk": "gb", "gb": "gb", "srbija": "rs", "serbia": "rs", "rs": "rs"}


# ------------------------------------------------------------------ names
PLUS = re.compile(r"(?<=[A-Za-z0-9])\+")


def norm(name: str) -> str:
    """One brand, whatever the spelling: lowercase ASCII without spaces, apostrophes or signs.
    "Lancôme" = "LANCOME" = "lancome"; "L’Oréal" = "L'Oreal" = "loreal"; "Mercedes-Benz" = "Mercedes Benz".
    A "+" after a letter or digit is a word ("S25+" = "S25 Plus", never "S25"), as product_match reads it."""
    return ps.fold(PLUS.sub(" plus ", name or "")).replace(" ", "")


def product_norm(brand: str, name: str) -> str:
    return norm(f"{brand} {name}")


# ------------------------------------------------------------------ one product's variant (review 18.12., point 1)
def volume_of(product: dict) -> str:
    """The product's volume(s) in one comparable form ("30ml", "50ml,100ml"), from its name and its volume field."""
    return ",".join(sorted(pm.volumes_in(f"{product.get('name') or ''} {product.get('volume') or ''}")))


def variant_of(product: dict) -> tuple[str, str, str]:
    """(label shown, key, volume) of a product's variant: shade, colour, size and the volume, kept apart so that two
    variants of one product on one page never share a library row."""
    parts = [str(product.get(k)) for k in pm.VARIANT_KEYS if product.get(k)]
    vol = volume_of(product)
    label = " ".join(parts + ([str(product.get("volume"))] if product.get("volume") and str(product.get("volume")) not in parts else []))
    key = norm(" ".join(parts)) + ("|" + vol if vol else "")
    return label.strip(), key, vol


def ids_of(product: dict) -> dict:
    return {k: v for k in pm.ID_KEYS if (v := pm.norm_id(k, product.get(k)))}


# Review 18.12. (second round, point 2): only identifiers that are reliably comparable between sites are compared —
# the GTIN family (EAN-8/13, UPC-12, GTIN-14 normalised by product_match to 14 digits, so an EAN and a GTIN-13 of the
# same product are equal) and the manufacturer's part number (MPN). A shop's own SKU is never compared: two shops give
# the same product different SKUs.
GTIN_KEYS = ("ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14")


def comparable_ids(identifiers: dict) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for k, v in (identifiers or {}).items():
        group = "gtin" if k in GTIN_KEYS else "mpn" if k == "mpn" else None
        if group and (n := pm.norm_id(k, v)):
            out.setdefault(group, set()).add(n)
    return out


def ids_conflict(a: dict[str, set[str]], b: dict[str, set[str]]) -> str:
    """The kind of identifier on which two records contradict each other ("" = none): both declare it, no value shared."""
    return next((k for k in ("gtin", "mpn") if a.get(k) and b.get(k) and not (a[k] & b[k])), "")


def ids_shared(a: dict[str, set[str]], b: dict[str, set[str]]) -> bool:
    """At least one identifier of the same kind with the same value (a positive proof, not just "no conflict")."""
    return any(a.get(k) and b.get(k) and (a[k] & b[k]) for k in ("gtin", "mpn"))


def same_identity(a: dict[str, set[str]], b: dict[str, set[str]]) -> bool:
    """Third review: may two records with this product name and variant be ONE row? Only when neither declares a
    comparable identifier, or when they share one and contradict on none. A GTIN-only and an MPN-only record are NOT
    merged: no conflict is not proof of the same variant."""
    if not a and not b:
        return True
    return ids_shared(a, b) and not ids_conflict(a, b)


def id_key(identifiers: dict) -> str:
    """The identity a library row was made for ("gtin:00012345678905|mpn:ab12"); "" without comparable identifiers."""
    c = comparable_ids(identifiers)
    return "|".join(f"{k}:{','.join(sorted(c[k]))}" for k in ("gtin", "mpn") if c.get(k))


def page_fits(page: dict, product: dict, brand_name: str = "") -> tuple[bool, str]:
    """Whether a remembered product page may be tried again for THIS product: the same product name (S25 is not
    S25+), no known identifier, volume or variant that contradicts it. A fit page is only a place to look: the photo
    on it is checked again like any other (never a confirmation)."""
    names = {product_norm(brand_name or product.get("brand") or "", product.get("name") or ""),
             product_norm(product.get("brand") or "", product.get("name") or "")}
    if page.get("product_norm") not in names:
        return False, "drugi proizvod"
    clash = ids_conflict(comparable_ids(product), comparable_ids(page.get("identifiers") or {}))
    if clash:
        return False, f"drugi identifikator ({clash.upper()})"
    mine_ids, page_ids = comparable_ids(product), comparable_ids(page.get("identifiers") or {})
    unproven = bool(mine_ids and page_ids and not ids_shared(mine_ids, page_ids))
    _label, key, vol = variant_of(product)
    pkey = page.get("variant_key") or ""
    pvol = page.get("volume") or ""
    if vol and pvol and not (set(vol.split(",")) & set(pvol.split(","))):
        return False, f"druga zapremina ({pvol})"
    mine_v, theirs_v = key.split("|")[0], pkey.split("|")[0]
    if mine_v and theirs_v and mine_v != theirs_v:
        return False, "druga varijanta"
    # both declare identifiers, but of different kinds (GTIN vs MPN): a place to look, never "this product's page"
    return True, ("identitet nije potvrđen (različite vrste oznaka)" if unproven else "")


def better_name(a: str, b: str) -> str:
    """The spelling shown for a brand: the one with its diacritics and signs (Lancôme over Lancome)."""
    def rich(s: str) -> int:
        return sum(1 for ch in s if not ch.isascii()) * 2 + sum(1 for ch in s if ch in "-'’&.") + sum(1 for ch in s if ch.isupper())
    return b if rich(b) > rich(a) else a


def pilot_name(n: str) -> str | None:
    return next((p for p in PILOT if norm(p) == n), None)


# ------------------------------------------------------------------ addresses
SECRET_AFTER = {"token", "tokens", "sig", "signature", "signed", "auth", "key", "apikey", "api-key", "access", "access_token",
                "session", "sessions", "jwt", "hmac", "secret", "credential", "credentials", "otp", "magic", "reset", "verify"}
HEXLIKE = re.compile(r"^[0-9a-f]{32,}$", re.I)
TOKENLIKE = re.compile(r"^[A-Za-z0-9_+=~.-]{24,}$")


def _secret_segment(seg: str, prev: str) -> bool:
    """A path segment that may be a secret (review 18.12., second round, point 4): the value after a word like token/
    sig/key/session, a key=value pair, a JWT, or a long random string. Product slugs (words joined by hyphens) are not."""
    s = seg.lower()
    if prev.lower() in SECRET_AFTER or "=" in seg or s.startswith("eyj") or HEXLIKE.match(seg):
        return True
    if TOKENLIKE.match(seg) and any(ch.isdigit() for ch in seg) and any(ch.isalpha() for ch in seg):
        words = [w for w in re.split(r"[-_.]", seg) if w]
        return len(words) < 3 or max(len(w) for w in words) >= 20   # "advanced-genifique-serum-30ml" stays
    return False


def secret_in_path(url: str) -> bool:
    segs = (urlsplit(url or "").path or "").split("/")
    return any(_secret_segment(seg, segs[i - 1] if i else "") for i, seg in enumerate(segs) if seg)


def mask_path(path: str) -> str:
    """The path with every secret-looking segment replaced by a short one-way fingerprint ("…h3f9a0c21b7"): keys stay
    distinct per address, the secret itself is never stored."""
    import hashlib
    segs = (path or "").split("/")
    out = []
    for i, seg in enumerate(segs):
        if seg and _secret_segment(seg, segs[i - 1] if i else ""):
            out.append("…h" + hashlib.sha256(seg.encode()).hexdigest()[:10])
        else:
            out.append(seg)
    return "/".join(out)


def clean_url(url: str) -> str:
    """An address safe to keep: no user name or password, no tracking parameters, no #fragment, secrets masked (photo_checks.safe_url);
    a signed address (it expires, it may grant access) or one with a secret-looking path segment is never kept: ""."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")) or photo_checks.signed(url) or secret_in_path(url):
        return ""
    u = urlsplit(url)
    q = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "fbclid", "gclid", "mc_", "_ga")))
    netloc = (u.hostname or "").lower() + (f":{u.port}" if u.port else "")   # never a user:password@ part
    return photo_checks.safe_url(urlunsplit((u.scheme, netloc, u.path or "/", q, "")))


def host_of(url: str) -> str:
    return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")


def country_of(host: str) -> str:
    """The country an address says it is for (lancome.fr -> fr, audi.rs -> rs, lancome-usa.com -> us), else ""."""
    r = images._PSL(host)
    last = (r.suffix or "").split(".")[-1]
    if len(last) == 2 and last not in NOT_COUNTRY - {"it"}:
        return {"uk": "gb"}.get(last, last)
    for lab in ps._labels(host)[:-1]:
        if lab in COUNTRY_WORDS:
            return COUNTRY_WORDS[lab]
    first = host.split(".")[0]
    if len(first) == 2 and first.isalpha() and first not in ("ww", "m") and first not in NOT_COUNTRY:
        return first
    return ""


LOCALE = re.compile(r"^[a-z]{2}(?:[-_][a-z]{2})?$", re.I)


def is_home(url: str) -> bool:
    """The site's (or a country version's) home page: no path, or only a locale ("/", "/fr-fr/")."""
    return all(LOCALE.match(s) for s in (urlsplit(url).path or "").split("/") if s)


def section_of(url: str) -> str:
    """The section of a site an address belongs to ("/fr-fr/press", "/products"). "" ONLY for the home page; a page
    right under the root ("/advanced-night-repair") is in the root section "/" (or "/fr-fr" under a locale), which is
    never mistaken for the home page."""
    segs = [s for s in (urlsplit(url).path or "").split("/") if s]
    for i, s in enumerate(segs):
        if not LOCALE.match(s):
            # a secret-looking segment is never part of a stored section key (review 18.12., 2nd round, point 4)
            if i + 1 < len(segs):
                return mask_path("/" + "/".join(segs[:i + 1]))
            return mask_path("/" + "/".join(segs[:i])) if i else "/"
    return ""


def safe_key(url: str) -> str:
    """An address that may be stored as a key or shown: clean_url(); for a signed address (never kept) only its
    scheme, host and path — no query, no user name, no token."""
    c = clean_url(url)
    if c:
        return c
    try:
        u = urlsplit((url or "").strip())
        host = (u.hostname or "").lower() + (f":{u.port}" if u.port else "")
    except ValueError:
        return ""
    if not u.hostname:
        return ""
    path = photo_checks.SECRET_PATH.sub("/…", u.path or "/")
    return urlunsplit((u.scheme or "https", host, mask_path(path), "", ""))


URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>)]+")


def scrub(text: str) -> str:
    """A note that may be stored: every address in it made safe (no token, signature or password), and a bare JWT,
    bearer token or key=value secret outside an address masked too."""
    out = URL_IN_TEXT.sub(lambda m: safe_key(m.group(0)) or "[adresa]", text or "")
    return BARE_SECRET.sub("[skriveno]", out)


BARE_SECRET = photo_checks.BARE_SECRET


def press_prefix(url: str) -> str:
    m = images.PRESS_PATH.search(urlsplit(url).path or "")
    return (urlsplit(url).path[:m.end()].rstrip("/?#-")) if m else ""


def describe(url: str, brand: str, media: set[str], others: list[str]) -> dict | None:
    """What an address is for THIS brand, from the address alone (nothing is opened): kind, trust, country, section.
    None = not a source for this brand (media, another brand of the text)."""
    k = ps.classify(url, brand, media, other_brands=others)
    if k in ("medij", "drugi_brend"):
        return None
    host = host_of(url)
    country = country_of(host)
    if k == "press":
        labels = ps._labels(host)
        prefix = "" if labels and labels[0] in ps.PRESS_LABELS else press_prefix(url)
        return {"kind": "press", "trust": "verovatan", "country": country, "prefix": prefix}
    if k == "brend":
        return {"kind": "regionalni" if country else "zvanicni", "trust": "verovatan", "country": country, "prefix": ""}
    if k == "prodavac":
        return {"kind": "prodavac", "trust": "otkriven", "country": country, "prefix": ""}
    return {"kind": "nepoznat", "trust": "otkriven", "country": country, "prefix": ""}


def base_of(host: str, prefix: str = "", like: str = "") -> str:
    """scheme://host[/prefix]; like = an address of the same site whose scheme and port are kept."""
    if like:
        u = urlsplit(like)
        return f"{u.scheme}://{host}" + (f":{u.port}" if u.port else "") + prefix
    return f"https://{host}{prefix}"


# ------------------------------------------------------------------ harvest (no network, no AI)
def _products(v: dict, writer_outputs: list[dict]) -> list[dict]:
    """The text's products, with the links Milica first gave (a removed link stays known)."""
    out = [p for p in ((v.get("extra") or {}).get("products") or []) if isinstance(p, dict) and p.get("brand")]
    known = {product_norm(p["brand"], p.get("name") or "") for p in out}
    for o in writer_outputs:
        for p in (o or {}).get("products") or []:
            if not isinstance(p, dict) or not p.get("brand"):
                continue
            key = product_norm(p["brand"], p.get("name") or "")
            if key in known:
                mine = next(x for x in out if product_norm(x["brand"], x.get("name") or "") == key)
                if p.get("url") and not mine.get("url") and not mine.get("url_removed"):
                    mine.setdefault("_first_url", p["url"])
                continue
            known.add(key)
            out.append({k: p.get(k) for k in pm.PRODUCT_KEYS if p.get(k)} | {"_from_output": True})
    return out


def harvest(v: dict, writer_outputs: list[dict] | None = None, assets: list[dict] | None = None,
            media: set[str] | None = None, category_id: str | None = None) -> dict:
    """Everything one text tells about brands and sources, worked out locally. v = an article_versions row (its extra,
    sources, body); writer_outputs = Milica's saved outputs for the article (agent_runs.output: products and _web.sources);
    assets = its visual_assets rows (photos Nina used). Returns {"brands", "sources", "pages", "stats"}."""
    writer_outputs = [o for o in (writer_outputs or []) if isinstance(o, dict)]
    media = media if media is not None else images.media_hosts()
    prods = _products(v, writer_outputs)
    others = [p["brand"] for p in prods]
    brands: dict[str, dict] = {}
    sources: dict[tuple, dict] = {}
    pages: dict[tuple, dict] = {}
    stats = {"milica_urls": 0, "milica_unique": 0, "milica_media": 0, "milica_kept": 0, "milica_product_pages": 0,
             "kept_by_brand": {}, "pages_by_brand": {}}
    art = str(v.get("article_id") or "") or None

    for p in prods:
        n = norm(p["brand"])
        b = brands.setdefault(n, {"name": p["brand"], "spellings": set(), "categories": set()})
        b["name"] = better_name(b["name"], p["brand"])
        b["spellings"].add(p["brand"])
        if category_id or v.get("category_id"):
            b["categories"].add(str(category_id or v.get("category_id")))

    def add_source(bn: str, url: str, d: dict, origin: str) -> None:
        host = host_of(url)
        if not host:
            return
        key = (bn, host, d["prefix"])
        s = sources.setdefault(key, {"brand": bn, "host": host, "prefix": d["prefix"], "url": base_of(host, d["prefix"], like=url),
                                     "kind": d["kind"], "trust": d["trust"], "country": d["country"], "from": set()})
        if TRUST_ORDER[d["trust"]] > TRUST_ORDER[s["trust"]]:
            s["trust"], s["kind"] = d["trust"], d["kind"]
        s["from"].add(origin)

    def add_page(bn: str, url: str, p: dict, origin: str, *, success: bool = False, chosen: bool = False,
                 approved: bool = False, when=None, w: int | None = None, h: int | None = None) -> None:
        u = clean_url(url)
        if not u:
            return
        label, vkey, vol = variant_of(p)
        pn = product_norm(p.get("brand") or "", p.get("name") or "")
        ik = id_key(p)
        key = (bn, u, pn, vkey, ik)   # one page may hold several products, variants and identities: one row each
        g = pages.setdefault(key, {"brand": bn, "url": u, "host": host_of(u), "product_name": p.get("name") or "",
                                   "product_norm": pn, "variant": label, "variant_key": vkey, "volume": vol, "id_key": ik,
                                   "identifiers": {k: p[k] for k in pm.ID_KEYS if p.get(k)}, "found_via": origin,
                                   "success": False, "chosen": False, "approved": False, "when": None, "w": None, "h": None})
        if success:
            g["success"] = True
            g["when"] = max([x for x in (g["when"], when) if x], default=None)
            if w and (g["w"] or 0) < w:
                g["w"], g["h"] = w, h
        g["chosen"] |= chosen
        g["approved"] |= approved

    # 1. the products' own links (kept, removed, or first given in Milica's output)
    for p in prods:
        bn = norm(p["brand"])
        for url, origin in ((p.get("url"), "link_proizvoda"), (p.get("url_removed"), "uklonjen_link"),
                            (p.get("_first_url"), "uklonjen_link")):
            if not url or not clean_url(url):
                continue
            if origin == "uklonjen_link" and ps._gone(p.get("removed_why") or ps.link_note(p, v)):
                continue   # the site itself said the page does not exist
            d = describe(url, p["brand"], media, others)
            if d is None:
                continue
            add_source(bn, url, d, origin)
            add_page(bn, url, p, "Miličin link" if origin == "link_proizvoda" else "Miličin uklonjeni link")

    # 2. other addresses the text knows (body links, cited sources, verified links) and Milica's search results
    text_urls = [(u, "link_teksta") for u, _, why in ps.known_urls(v) if not ps._gone(why)]
    text_urls += [(s.get("url"), "izvor_teksta") for s in (v.get("sources") or []) if isinstance(s, dict)]
    web: list[str] = []
    for o in writer_outputs:
        for u in ((o.get("_web") or {}).get("sources") or []):
            if isinstance(u, str):
                web.append(u)
    stats["milica_urls"] = len(web)
    seen_web: set[str] = set()
    for u in web:
        c = clean_url(u)
        if c and c not in seen_web:
            seen_web.add(c)
    stats["milica_unique"] = len(seen_web)
    kept_web: set[str] = set()
    for url, origin in text_urls + [(u, "milicina_pretraga") for u in sorted(seen_web)]:
        if not url or not clean_url(url):
            continue
        if images.is_media(url, media):
            if origin == "milicina_pretraga":
                stats["milica_media"] += 1
            continue
        for p in prods:
            d = describe(url, p["brand"], media, others)
            if d is None:
                continue
            ident = pm.Identity(p)
            names = ps._names(url, ident)
            # a shop or an unknown site is kept only for a page that names this product fully; a brand's own site is
            # kept as a source of the brand (its pages naming the product become product pages)
            if d["kind"] in ("prodavac", "nepoznat") and names < 2:
                continue
            add_source(norm(p["brand"]), url, d, origin)
            if origin == "milicina_pretraga":
                kept_web.add(url)
                stats["kept_by_brand"].setdefault(norm(p["brand"]), set()).add(url)
            if names == 2:
                add_page(norm(p["brand"]), url, p, "Miličino istraživanje" if origin == "milicina_pretraga" else "link iz teksta")
                if origin == "milicina_pretraga":
                    stats["milica_product_pages"] += 1
                    stats["pages_by_brand"].setdefault(norm(p["brand"]), set()).add((url, product_norm(p["brand"], p.get("name") or "")))
    stats["milica_kept"] = len(kept_web)

    # 3. photos Nina already used from a product's page (the photo's label is "<brand> <name>", as Nina writes it)
    by_label = {f"{p.get('brand', '')} {p.get('name', '')}".strip().lower(): p for p in prods}
    for a in assets or []:
        if not a.get("third_party") or a.get("origin") != "source_image" or not a.get("source_page_url"):
            continue
        p = by_label.get((a.get("alt_text") or "").strip().lower()) or by_label.get((a.get("caption") or "").strip().lower())
        if not p:
            continue   # no reliable link between the photo and one product: not used
        d = describe(a["source_page_url"], p["brand"], media, others)
        if d is None:
            continue
        add_source(norm(p["brand"]), a["source_page_url"], d, "vizual")
        add_page(norm(p["brand"]), a["source_page_url"], p, "ranije upotrebljena fotografija", success=True, chosen=bool(a.get("active")),
                 approved=bool(a.get("approved")), when=a.get("created_at"), w=a.get("width"), h=a.get("height"))
    for b in brands.values():
        b["spellings"] = sorted(b["spellings"])
        b["categories"] = sorted(b["categories"])
    for s in sources.values():
        s["from"] = sorted(s["from"])
    return {"brands": brands, "sources": list(sources.values()), "pages": list(pages.values()), "stats": stats,
            "article_id": art}


# ------------------------------------------------------------------ pauses (owner, point 6)
DAY = 86400
REFUSAL_WINDOW = timedelta(days=7)


def outcome_of(text: str) -> tuple[str, int | None, int | None]:
    """(outcome, http status, Retry-After seconds) of one check, from the search's own words."""
    t = text or ""
    m = re.search(r"vratio (\d{3})", t)
    code = int(m.group(1)) if m else None
    ra = re.search(r"Retry-After: (\d+)", t)
    retry = int(ra.group(1)) if ra else None
    if t.startswith(("preskočeno", ps.LEASE_STOP)) or "ograničenje" in t[:80] or ps.GATE_STOP in t:
        return "ogranicenje", code, retry
    if "zaštitnu stranicu" in t or "CAPTCHA" in t:
        return "zastita", code, retry
    if "robots.txt" in t:
        return "robots", code, retry
    if code in (404, 410) or "ne postoji" in t:
        return "nije_pronadjeno", code, retry
    if code == 429:
        return "previse_zahteva", code, retry
    if code in (401, 403, 451):
        return "odbijeno", code, retry
    if code and code >= 500:
        return "greska_servera", code, retry
    if "veza nije uspela" in t or "Timeout" in t or "timeout" in t:
        return "mreza", code, retry
    return "bez_rezultata", code, retry


# Review 18.12. (second round, point 6): the site's Retry-After is honoured in FULL, however long. A wait beyond what a
# date can hold (FOREVER) becomes a pause without an end date ("dok sajt ne dozvoli"), never an earlier try.
FOREVER = 100 * 365 * DAY


def pause_for(level: str, outcome: str, *, streak: int = 1, retry_after: int | None = None,
              robots_unreadable: bool = False) -> int | None:
    """Seconds of pause one failed check earns at its level, or None. Never permanent.
    404/410 concern the address only; a refusal pauses the page first, a section or the domain only on more evidence
    (escalate()); 429 honours the site's Retry-After in full, however long (owner 18.12.: never try before the time the
    server asked); a robots.txt rule is checked live every time (no pause needed), an unreadable robots.txt pauses
    the domain for a day."""
    if outcome == "nije_pronadjeno":
        return 30 * DAY if level in ("fotografija", "stranica") else None
    if outcome in ("odbijeno", "zastita"):
        return min(90, 7 * 2 ** (streak - 1)) * DAY
    if outcome == "previse_zahteva":
        return max(60, retry_after if retry_after is not None else DAY)
    # third review, point 1: a 503 (or an unreadable robots.txt) that names its Retry-After is never tried before that time
    if outcome in ("greska_servera", "mreza"):
        return max(min(7, (1, 3, 7)[min(streak, 3) - 1]) * DAY, retry_after or 0)
    if outcome == "robots" and robots_unreadable:
        return max(DAY, retry_after or 0)
    return None


def answering_host(text: str) -> str:
    """The host that actually answered with an error ("x.example je vratio 503"): after a redirect it is the target,
    not the address that was asked, and its pause belongs to it."""
    m = re.search(r"(?:^|\s)([a-z0-9.-]+\.[a-z]{2,}) je vratio \d{3}", text or "", re.I)
    return m.group(1).lower() if m else ""


def escalate(refused_pages: dict[str, set[str]], section: str) -> str:
    """How far THIS refusal reaches (owner: one refused page must not block the whole domain). refused_pages =
    section -> refused page addresses on one host in the last 7 days (this one included); section = the section of the
    page refused now. The home page itself refused, or refused pages in three different sections -> the domain; two
    different pages of THIS section -> this section (never another one, and two pages of one section never pause
    another section or the domain); else only the page."""
    if section == "" or "" in refused_pages:   # the real home page refused
        return "domen"
    if len([s for s, p in refused_pages.items() if p]) >= 3:   # refusals in three different sections: the whole site
        return "domen"
    if len(refused_pages.get(section) or ()) >= 2:
        return "sekcija"
    return "stranica"


def pause_key(level: str, url: str) -> str:
    host = host_of(url)
    if level == "domen":
        return host
    if level == "sekcija":
        return host + section_of(url)
    return safe_key(url)   # never the raw address: a signed one would keep its token


# ------------------------------------------------------------------ rights (review 18.12., point 4)
RIGHTS_STATE_LABEL = {"nepoznato": "nepoznato", "u_proveri": "u proveri", "potvrdjeno": "potvrđeno",
                      "uskoro_istice": "uskoro ističe", "isteklo": "isteklo", "odbijeno": "odbijeno"}
RIGHTS_PLATFORMS = ("portal", "instagram", "facebook", "tiktok", "video")
RIGHTS_USES = ("urednicka", "organska", "placena")
SOON = timedelta(days=30)


def parse_day(value) -> "datetime.date | None":
    """A date the owner wrote (YYYY-MM-DD, or DD.MM.YYYY.); None when empty. Raises ValueError for anything else."""
    from datetime import date
    v = str(value or "").strip().rstrip(".")
    if not v:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    if isinstance(value, date):
        return value
    raise ValueError("datum")


def rights_state(status: str, rights: dict | None, today=None) -> str:
    """The rights as the owner sees them now: nepoznato, u_proveri, potvrdjeno, uskoro_istice (within 30 days),
    isteklo or odbijeno. A confirmed permission past its date is "isteklo": never green, never a ranking bonus."""
    if status != "potvrdjeno":
        return status if status in RIGHTS_STATE_LABEL else "nepoznato"
    today = today or datetime.now(timezone.utc).date()
    try:
        until = parse_day((rights or {}).get("valid_until"))
    except ValueError:
        return "u_proveri"   # an unreadable date is never a valid permission
    if until is None:
        return "potvrdjeno"
    if until < today:
        return "isteklo"
    if until - today <= SOON:
        return "uskoro_istice"
    return "potvrdjeno"


def rights_problems(status: str, r: dict) -> list[str]:
    """What is missing for a rights record to be saved (owner: confirmed rights need evidence, licence type, scope,
    platform and use; a date must be a real date)."""
    out = []
    try:
        parse_day(r.get("valid_until"))
    except ValueError:
        out.append("datum važenja nije ispravan (YYYY-MM-DD)")
    if r.get("evidence_url") and not clean_url(r["evidence_url"]):
        out.append("adresa dokaza nije prihvaćena (potpisane ili privremene adrese se ne čuvaju)")
    bad = [x for x in r.get("platforms") or [] if x not in RIGHTS_PLATFORMS] + [x for x in r.get("uses") or [] if x not in RIGHTS_USES]
    if bad:
        out.append("nepoznato: " + ", ".join(bad))
    if status == "potvrdjeno":
        for key, label in (("license_type", "vrsta dozvole"), ("scope", "obim (za koje materijale)")):
            if not str(r.get(key) or "").strip():
                out.append(f"nedostaje {label}")
        if not (str(r.get("evidence_url") or "").strip() or str(r.get("evidence_note") or "").strip()):
            out.append("nedostaje dokaz (adresa ili napomena)")
        if not r.get("platforms"):
            out.append("nedostaje dozvoljena platforma")
        if not r.get("uses"):
            out.append("nedostaje vrsta upotrebe")
    return out


# ------------------------------------------------------------------ what one search knows (loaded once per run)
class SearchMemory:
    """The library as one search (one article) sees it. Loaded once from the database (load()), or built by tests.
    Only reads during the search; record() writes after it (production) or writes test rows only (mode "test")."""

    def __init__(self, mode: str = "produkcija", *, brands: dict | None = None, sources: list[dict] | None = None,
                 pages: list[dict] | None = None, pauses: dict | None = None, web_sources: list[str] | None = None,
                 article_id: str | None = None, degraded: str = "") -> None:
        self.mode = mode
        # third review, point 3: one id per search; every check it writes carries it, so a repeated save never
        # writes the same search twice (record() looks for it first)
        import uuid
        self.run_id = str(uuid.uuid4())
        # review 18.12., point 7: the library could not be read in full; only the owner's rejections (and pauses) were
        # read again, and a source whose status is unknown is not used for automatic choices
        self.degraded = degraded
        self.brands = brands or {}                      # norm -> brand row (aliases resolved)
        self.alias = {}                                 # any alias norm -> brand norm
        for n, b in self.brands.items():
            for a in [n] + list(b.get("alias_norms") or []):
                self.alias[a] = n
        self.sources = sources or []
        self.pages = pages or []
        self.pauses = pauses or {}                      # pause_key -> {"until", "level", "outcome", "note"}
        self.web_sources = web_sources or []
        self.article_id = article_id
        self.observed: list[dict] = []                  # country versions seen on owner-confirmed sites
        self.order_logs: dict[int, list[dict]] = {}

    # -------------------------------------------------- lookups
    def brand_norm(self, name: str) -> str:
        n = norm(name)
        return self.alias.get(n, n)

    def sources_of(self, brand: str) -> list[dict]:
        bn = self.brand_norm(brand)
        return [s for s in self.sources if s.get("brand_norm") == bn]

    def source_for(self, url: str, brand: str) -> dict | None:
        host, path = host_of(url), urlsplit(url).path or "/"
        best = None
        for s in self.sources_of(brand):
            if s["host"] == host and path.startswith(s.get("path_prefix") or ""):
                if best is None or len(s.get("path_prefix") or "") > len(best.get("path_prefix") or ""):
                    best = s
        return best

    def paused(self, url: str, *, photo: bool = False) -> dict | None:
        """The pause that keeps this address closed now (photo, page, section or domain), or None."""
        now = datetime.now(timezone.utc)
        keys = [("fotografija" if photo else "stranica", safe_key(url)), ("sekcija", pause_key("sekcija", url)),
                ("domen", pause_key("domen", url))]
        for _level, key in keys:
            p = self.pauses.get(key)
            if p and p.get("until") and p["until"] > now:
                return {**p, "key": key}
        return None

    def kind_override(self, url: str, brand: str) -> str | None:
        """A rejected source is never opened; an owner-confirmed source or approved seller is allowed for its kind."""
        s = self.source_for(url, brand)
        if not s:
            return None
        if s["trust_status"] == "odbijen":
            return "odbijen"
        if s["trust_status"] == "potvrdjen":
            if s["kind"] == "press":
                return "press"
            if s["kind"] in ("zvanicni", "regionalni", "medjunarodni", "media_biblioteka"):
                return "brend"
        if s["kind"] in ("prodavac", "distributer") and s.get("approved_seller"):
            return "prodavac"
        return None

    # -------------------------------------------------- what the search should try
    def score(self, url: str, role: str, product: dict, ident: pm.Identity, origin: str) -> tuple[float, list[str]]:
        """Owner, point 7: precision of the product match, trust, past success, quality, region, recency, rights.
        A brand's general home page never beats a checked page of the product itself."""
        why: list[str] = []
        sc = 0.0
        if origin == "biblioteka_uspesna":
            sc += 50
            why.append("ova stranica je ranije dala fotografije ovog proizvoda")
        elif role.startswith("Miličin link"):
            sc += 45
            why.append("Miličin link proizvoda")
        elif role.startswith("Miličin uklonjeni"):
            sc += 40
            why.append("Miličin uklonjeni link (sajt nije rekao da stranica ne postoji)")
        elif origin == "milicina_pretraga":
            sc += 28
            why.append("adresa iz Miličinog već plaćenog istraživanja")
        else:
            sc += 30
        names = ps._names(url, ident)
        if names == 2:
            sc += 12
            why.append("adresa imenuje ceo proizvod")
        elif names == 1:
            sc += 4
        if (urlsplit(url).path or "/").strip("/") == "":
            sc -= 20
            why.append("opšta početna stranica (niži prioritet)")
        s = self.source_for(url, product.get("brand") or "")
        if s:
            t = s["trust_status"]
            sc += {"potvrdjen": 15, "verovatan": 6, "otkriven": 0}.get(t, 0)
            why.append(f"izvor: {TRUST_LABEL.get(t, t)}")
            if s.get("success_count"):
                sc += min(10, 2 * s["success_count"])
                why.append(f"izvor je ranije uspeo {s['success_count']}×")
            elif s.get("fail_count"):
                sc -= 5 * min(3, s["fail_count"])
                why.append(f"izvor ranije nije dao fotografije ({s['fail_count']}×)")
            if (s.get("max_width") or 0) >= 1600:
                sc += 2
            if s.get("country") == "rs":
                sc += 4
                why.append("regionalni sajt za Srbiju")
            elif not s.get("country"):
                sc += 2
            last = s.get("last_success_at")
            if last and last > datetime.now(timezone.utc) - timedelta(days=30):
                sc += 3
            if rights_state(s.get("rights_status") or "", s.get("rights") or {}) in ("potvrdjeno", "uskoro_istice"):
                sc += 5   # an expired permission earns nothing (review 18.12., point 4)
                why.append("prava zabeležila vlasnica (važeća)")
        return sc, why

    def extra_pages(self, product: dict, v: dict) -> list[tuple[str, str, str]]:
        """(url, role, origin) of pages the library adds for this product: product pages that worked before (same
        product, compatible variant) and addresses from Milica's search that name this product on an allowed site."""
        brand = product.get("brand") or ""
        bn = self.brand_norm(brand)
        out = []
        seen: set[str] = set()
        for g in self.pages:
            if g.get("brand_norm") != bn or g.get("status") != "uspesna" or g["url"] in seen:
                continue
            fits, why = page_fits(g, product, self.brands.get(bn, {}).get("name") or brand)
            if not fits:
                continue   # another product, variant, volume or identifier on the same page: never its row (PR 33)
            seen.add(g["url"])
            if why:   # identity not shown by a shared identifier: no "earlier success" bonus, an ordinary place to look
                out.append((g["url"], f"zapamćena stranica istog naziva — {why} (mesto za proveru)", "biblioteka"))
                continue
            out.append((g["url"], "zapamćena stranica ovog proizvoda (biblioteka: mesto za proveru, nije potvrda fotografije)",
                        "biblioteka_uspesna"))
        ident = pm.Identity(product)
        others = ps.text_brands(v)
        media = ps.media_hosts_for(v)
        for u in self.web_sources:
            if self.degraded:
                break   # without the full library a new address can't be checked against the owner's decisions
            c = clean_url(u)
            if not c or images.is_media(c, media) or ps._names(c, ident) < 2:
                continue
            d = describe(c, brand, media, others)
            if d is None or d["kind"] == "nepoznat":
                continue
            out.append((c, "stranica iz Miličinog istraživanja (već plaćeno, bez nove pretrage)", "milicina_pretraga"))
        return out

    def alternate_sites(self, product: dict, have: list[str]) -> list[tuple[str, str]]:
        """(base, why) of OTHER owner-confirmed (or hreflang-confirmed) sites of this brand whose sitemap may hold the
        same product, best first; never a guessed address."""
        hosts = {host_of(h) for h in have}
        out = []
        for s in sorted(self.sources_of(product.get("brand") or ""),
                        key=lambda s: (-(s.get("success_count") or 0), s.get("country") != "rs", bool(s.get("country")))):
            if s["trust_status"] != "potvrdjen" or s["kind"] not in ("zvanicni", "regionalni", "medjunarodni") or s["host"] in hosts:
                continue
            base = (s.get("url") or base_of(s["host"])).removesuffix(s.get("path_prefix") or "") or base_of(s["host"])
            if self.paused(base):
                continue
            out.append((base, f"potvrđen {KIND_LABEL[s['kind']]}" + (f" ({s['country'].upper()})" if s.get("country") else "")))
        return out

    # -------------------------------------------------- what the search sees
    HREFLANG = re.compile(r"<link\b[^>]*>", re.I)

    def observe_page(self, final: str, html: str, brand: str) -> None:
        """Country versions listed by a site the OWNER confirmed (hreflang alternates on the brand's own host): the only
        automatic confirmation, kept with its evidence."""
        s = self.source_for(final, brand)
        if not s or s["trust_status"] != "potvrdjen" or s.get("trust_method") != "vlasnica":
            return
        for tag in self.HREFLANG.findall(html[:300_000]):
            if not re.search(r"rel=[\"']alternate[\"']", tag, re.I):
                continue
            lang = re.search(r"hreflang=[\"']([^\"']+)[\"']", tag, re.I)
            href = re.search(r"href=[\"']([^\"']+)[\"']", tag, re.I)
            if not lang or not href or not href.group(1).startswith("https://"):
                continue
            h = host_of(href.group(1))
            if h and h != s["host"] and clean_url(href.group(1)) and ps.is_brand_host(h, brand):
                self.observed.append({"brand": brand, "host": h, "hreflang": lang.group(1)[:12],
                                      "from_url": clean_url(final), "href": clean_url(href.group(1))})


# ------------------------------------------------------------------ the queue of one product (used by ProductSearch)
def rank_queue(memory: SearchMemory, product: dict, v: dict, base: list[tuple[str, str]]) -> tuple[list[tuple[str, str, bool]], list[dict]]:
    """The product's pages in the order Nina tries them, and the log of why (shown in the photo test). base = the
    pages the text gives (ps.candidate_pages). Paused and rejected sources are left out, with their reason."""
    ident = pm.Identity(product)
    entries: dict[str, dict] = {}
    for i, (u, role) in enumerate(base):
        entries.setdefault(u, {"url": u, "role": role, "origin": "tekst", "order": i})
    for j, (u, role, origin) in enumerate(memory.extra_pages(product, v)):
        if u in entries or clean_url(u) in {clean_url(x) for x in entries}:
            e = entries.get(u) or next(x for x in entries.values() if clean_url(x["url"]) == clean_url(u))
            if origin == "biblioteka_uspesna":
                e["origin"], e["role"] = origin, e["role"] + " · ranije uspešna (biblioteka)"
            continue
        entries[u] = {"url": u, "role": role, "origin": origin, "order": 100 + j}
    log, keep = [], []
    for e in entries.values():
        sc, why = memory.score(e["url"], e["role"], product, ident, e["origin"])
        e["score"], e["why"] = sc, why
        src = memory.source_for(e["url"], product.get("brand") or "")
        e["source_trust"] = TRUST_LABEL.get(src["trust_status"], "") if src else ""
        if src and src["trust_status"] == "odbijen":
            e["skipped"] = "vlasnica je odbila ovaj izvor"
        elif (p := memory.paused(e["url"])):
            e["skipped"] = f"privremeno nedostupan do {p['until']:%d.%m.%Y.} ({p.get('note') or p.get('outcome')})"
        log.append(e)
        if not e.get("skipped"):
            keep.append(e)
    keep.sort(key=lambda e: (-e["score"], e["order"]))
    log.sort(key=lambda e: (bool(e.get("skipped")), -e["score"], e["order"]))
    rows = [{"url": e["url"], "role": e["role"], "origin": FROM_LABEL.get(e["origin"], ""), "origin_key": e["origin"],
             "library_source": bool(e["source_trust"]),
             "score": round(e["score"]), "why": e["why"], "trust": e["source_trust"], "skipped": e.get("skipped", ""),
             "position": (keep.index(e) + 1) if e in keep else None} for e in log]
    return [(e["url"], e["role"], True) for e in keep], rows
