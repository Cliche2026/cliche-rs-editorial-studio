"""Every photo address an opened page offers, with what the page says around it (owner 2026-12-17, PR 33).

The old reader kept the first six photos in page order before anything was ranked, so on a brand's category page the
right model (9th to 12th photo) was never looked at. This reader only READS the page, as text: it runs no script of
the page and loads nothing. It returns up to MAX_IMAGES photo addresses, each with:

* how it was found ("og:image", "ld+json Product", "img", "srcset", "data-zoom", "noscript", "CSS pozadina",
  "skripta (JSON)", "link ka slici"...);
* larger versions the page itself names for the same photo (srcset, data-full / data-zoom / data-large, a link to the
  image file around it): the largest is used, the others kept as alternatives;
* its own words (alt, title, file name) and the words of the product card it sits in (the nearest list item, article,
  figure or element named card / product / tile / item), so a photo called image_01.jpg next to "Volvo XC90" counts;
* the schema.org Product it belongs to, when the page's structured data names one (name, sku, gtin, mpn, color...);
* whether it is a lazy-loading placeholder (a data: image, a .gif, "placeholder", "lazyload", "blank", "spacer",
  "grey_", "transparent", 1x1) — those are never photos, the real address is looked for in the same element.

It also says what kind of page it is (product, category, collection, campaign, offer, home) and lists the page's links
with their text, so links that lead to the product's own page can be followed (within the search's limits).
"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

MAX_IMAGES = 80          # photo addresses ranked per page (after placeholders, icons and repeats are set aside)
MAX_RAW = 600            # elements read per page before that (bounded memory and time on huge pages)
ICON = re.compile(r"(?:^|[/_.-])(?:icons?|sprite|favicon|flag|flags|badge|rating|stars?|arrow|chevron|social|payment|"
                  r"pictogram|piktogram)(?:[/_.-]|$)", re.I)
# PR 34: social networks, share buttons and payment marks: never a product photo, never downloaded
SOCIAL = re.compile(r"(?:^|[/_.\s-])(?:facebook|fb|instagram|insta|ig|youtube|yt|tiktok|twitter|x-logo|pinterest|pin|linkedin|"
                    r"whatsapp|viber|telegram|snapchat|threads|vimeo|share|sharing|social|follow|newsletter|visa|mastercard|"
                    r"paypal|maestro|amex|app-?store|google-?play|qr)(?:[/_.\s-]|\d|$)", re.I)
# tracking pixels of analytics and ad services (an address on these hosts is never a photo)
TRACKING_HOST = re.compile(r"(?:^|\.)(?:facebook\.com|doubleclick\.net|google-analytics\.com|googletagmanager\.com|"
                           r"googleadservices\.com|bat\.bing\.com|ads\.linkedin\.com|analytics\.\w+\.\w+|t\.co|"
                           r"pixel\.\w+\.\w+|ct\.pinterest\.com|scorecardresearch\.com|hotjar\.com|criteo\.\w+)$", re.I)
# page regions that hold navigation, not the product (PR 34): their photos never take the page's identity
ZONE_TAGS = {"header", "footer", "nav", "aside"}
ZONE_CLASS = re.compile(r"^(?:site|global|main|page|top|bottom|primary)?[-_]?(?:header|footer|nav|navbar|navigation|menu|"
                        r"mega-?menu|submenu|breadcrumbs?|social|social-links|share|sharing|share-buttons|cookie|cookies|"
                        r"newsletter|related|recommendations?|upsell|cross-?sell|recently-viewed|you-may-also-like)$", re.I)
ZONE_ROLES = {"navigation", "banner", "contentinfo", "menu", "menubar"}
SMALL = 160              # px: a photo the page declares this small on both sides is an icon or a thumbnail
SIZE_IN_URL = re.compile(r"(?:^|[/_.,=-])(\d{2,4})x(\d{2,4})(?:[/_.,-]|$)", re.I)
SIZE_PARAM = re.compile(r"(?:^|[?&;,/])(?:w|width|wid|imwidth)[=_](\d{2,4})(?:$|[&;,/])", re.I)
SIZE_PARAM_H = re.compile(r"(?:^|[?&;,/])(?:h|height|hei)[=_](\d{2,4})(?:$|[&;,/])", re.I)
MAX_LINKS = 400
MAX_SCRIPT_URLS = 40
CARD_TEXT = 300           # characters of a card's words kept per photo
IMG_EXT = re.compile(r"\.(?:jpe?g|png|webp|avif)(?:$|[?#])", re.I)
# image services that serve photos without a file extension in the address
IMG_SERVICE = re.compile(r"/(?:image/upload|images?/|is/image/|dw/image/|media/catalog/|cdn-cgi/image/|_next/image)", re.I)
URLISH = re.compile(r"(?:https?:)?//[^\s\"'<>()]+|/[^\s\"'<>()]+")
SCRIPT_IMG = re.compile(r"https?:(?://|\\/\\/)[^\s\"'<>()]{6,500}?\.(?:jpe?g|png|webp|avif)(?:\?[^\s\"'<>()\\]{0,300})?", re.I)
CSS_BG = re.compile(r"background(?:-image)?\s*:[^;{}]*?url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", re.I)
# Sure placeholders: never a photo (inline data, tracking pixels, spacers, animated gifs, vector icons, Mercedes grey_N)
SAFE_PLACEHOLDER = re.compile(r"^data:|\.gif(?:$|\?)|\.svg(?:$|\?)|spacer|/1x1[._]|[/_-]pixel\.|/blank\.(?:gif|png)|/grey_\d|/gray_\d|"
                              r"tracking|beacon", re.I)
# PRESUMED placeholders: the file name says so (lazyload, placeholder, loading). A product photo may carry such a name,
# so these are not dropped blindly: without other evidence they are not downloaded, with it they are checked.
# ("transparent" is NOT here: a packshot on a transparent background is a real product photo.)
PRESUMED_PLACEHOLDER = re.compile(r"placeholder|lazy[-_]?load|lazy\.|loading\.|loader\.|no[-_]?image|default[-_]image", re.I)
# attributes that name a bigger version of the same photo (best first)
LARGE_ATTRS = ("data-zoom-image", "data-zoom", "data-zoom-src", "data-large", "data-large-src", "data-full", "data-full-src",
               "data-fullsize", "data-original", "data-hires", "data-hi-res", "data-highres", "data-big", "data-image-large",
               "data-desktop-src", "data-src-desktop", "data-desktop")
# attributes that name the photo itself (lazy loading)
SRC_ATTRS = ("data-src", "data-lazy-src", "data-lazy", "data-image", "data-img", "data-img-src", "data-image-src",
             "data-url", "data-bg", "data-background", "data-background-image", "data-original-src", "data-mobile-src",
             "data-src-mobile", "data-poster", "src")
ID_ATTRS = ("data-sku", "data-ean", "data-gtin", "data-gtin13", "data-mpn")   # declared identifiers on the element
SRCSET_ATTRS = ("srcset", "data-srcset", "data-lazy-srcset", "data-src-set")
CARD_TAGS = {"li", "article", "figure", "section"}
CARD_CLASS = re.compile(r"card|product|tile|item|teaser|grid-cell|model|swatch|variant", re.I)
VOID = {"img", "source", "meta", "link", "br", "hr", "input", "wbr", "area", "base", "col", "embed", "param", "track"}
TEXT_SKIP = {"script", "style", "noscript", "template", "svg"}
KIND_RANK = {"product": 0}
STYLESHEET_HOW = "CSS grafika (stilovi stranice)"   # PR 34: from a <style> block, tied to no element of the page


def is_image_url(u: str) -> bool:
    p = urlsplit(u)
    return bool(IMG_EXT.search(p.path or "") or IMG_SERVICE.search(p.path or ""))


def is_safe_placeholder(u: str) -> bool:
    return bool(SAFE_PLACEHOLDER.search(u or ""))


def is_presumed_placeholder(u: str) -> bool:
    return not is_safe_placeholder(u) and bool(PRESUMED_PLACEHOLDER.search(u or ""))


def is_placeholder(u: str) -> bool:
    """Either kind: used to prefer an element's real address over a stand-in."""
    return is_safe_placeholder(u) or is_presumed_placeholder(u)


def declared_size(url: str, width: int = 0, height: int = 0) -> tuple[int, int]:
    """(width, height) the page or the address declares for a photo BEFORE it is downloaded (attributes, a srcset
    width, "200x113" or "w=200" in the address); 0 when unknown. Only a hint: the downloaded file decides."""
    p = urlsplit(url)
    w, h = width, height
    m = SIZE_IN_URL.search(p.path) or SIZE_IN_URL.search(p.query)
    if m and not (w or h):
        w, h = int(m.group(1)), int(m.group(2))
    if not w and (m2 := SIZE_PARAM.search("?" + p.query) or SIZE_PARAM.search(p.path)):
        w = int(m2.group(1))
    if not h and (m3 := SIZE_PARAM_H.search("?" + p.query) or SIZE_PARAM_H.search(p.path)):
        h = int(m3.group(1))
    return w, h


def is_tracking(url: str) -> bool:
    return bool(TRACKING_HOST.search(urlsplit(url).hostname or ""))


def icon_reason(url: str, rec: dict, a: dict | None = None) -> str:
    """Why a photo address is surely an icon, not a product photo ("" when it may be a photo), decided from the
    address, its words and the size the page declares, without downloading it (PR 34). A small product photo is NOT
    an icon: it is a lead to a larger original and is handled by the ranking."""
    path = urlsplit(url).path
    words = " ".join([path.rsplit("/", 2)[-1] if "/" in path else path, rec.get("alt") or "", rec.get("title") or "",
                      (a or {}).get("class", "") if a else ""])
    w, h = rec.get("dw") or 0, rec.get("dh") or 0
    big = w >= 600 or h >= 600
    if is_tracking(url):
        return "praćenje posete (tracking piksel)"
    if 0 < w <= 4 and 0 < h <= 4:
        return "piksel za praćenje"
    if SOCIAL.search(words) and not big:
        return "ikonica društvene mreže, deljenja ili plaćanja"
    small = (0 < w <= SMALL and (h == 0 or h <= SMALL)) or (0 < h <= SMALL // 2 and w == 0)
    if ICON.search(path) and (small or not rec.get("alt")):
        return "ikonica, sprite ili navigacijska grafika"
    if 0 < w <= 100 and 0 < h <= 100:
        return f"sićušna grafika ({w}×{h})"
    return ""


def parse_srcset(v: str) -> list[tuple[str, float]]:
    """srcset with widths (800w), densities (2x) or no descriptor: [(url, size)], size = width, or density × 1000."""
    out = []
    for part in re.split(r",\s+(?=\S)", (v or "").strip()):
        bits = part.strip().split()
        if not bits:
            continue
        url, size = bits[0], 1.0
        if len(bits) > 1:
            d = bits[1].lower()
            try:
                size = float(d[:-1]) if d.endswith("w") else float(d[:-1]) * 1000 if d.endswith("x") else 1.0
            except ValueError:
                size = 1.0
        out.append((url, size))
    return out


class _Reader(HTMLParser):
    def __init__(self, base: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base = base
        self.meta: dict[str, str] = {}
        self.more_og: list[str] = []
        self.title = ""
        self.imgs: list[dict] = []
        self.links: list[tuple[str, str]] = []
        self.ld: list = []
        self.scripts: list[str] = []
        self.styles: list[str] = []
        self.stack: list[dict] = []      # open elements: tag, card?, text, imgs (indexes)
        self._raw: str | None = None     # text of the script/style being read
        self._raw_kind = ""
        self._in_title = False
        self._noscript = 0
        self._link: dict | None = None

    # ---------------------------------------------------------------- photos
    def _abs(self, u: str) -> str:
        u = (u or "").strip()
        if not u or u.startswith(("data:", "javascript:", "#")):
            return u
        return urljoin(self.base, u)

    def _add(self, url: str, how: str, a: dict, *, width: int = 0, larger: list[str] | None = None,
             placeholder_of: str = "") -> None:
        url = self._abs(url)
        if not url.startswith(("http://", "https://")) or len(self.imgs) >= MAX_RAW:
            return
        card = next((e for e in reversed(self.stack) if e["card"]), None)
        rec = {"url": url, "how": how, "alt": (a.get("alt") or a.get("aria-label") or "")[:200],
               "title": (a.get("title") or "")[:200], "width": width, "larger": [self._abs(x) for x in (larger or []) if x],
               "noscript": self._noscript > 0, "placeholder_of": placeholder_of, "card": "", "card_id": id(card) if card else 0,
               "attrs": " ".join(str(v) for k, v in a.items() if k.startswith("data-") and len(str(v)) < 60)[:200]}
        rec["ids"] = {k.removeprefix("data-"): str(a[k]).strip()[:40] for k in ID_ATTRS if str(a.get(k, "")).strip()}
        height = int(a["height"]) if str(a.get("height", "")).isdigit() else 0
        rec["zone"] = next((e["zone"] for e in reversed(self.stack) if e.get("zone")), "")
        rec["dw"], rec["dh"] = declared_size(url, width, height)
        rec["icon"] = icon_reason(url, rec, a)
        if card is not None:
            card["imgs"].append(len(self.imgs))
        if self._link is not None:
            self._link["imgs"].append(len(self.imgs))
        self.imgs.append(rec)

    def _photo_tag(self, tag: str, a: dict) -> None:
        """An <img>, a <source> or any element whose attributes name a photo (data-bg, style background...)."""
        srcset: list[tuple[str, float]] = []
        for k in SRCSET_ATTRS:
            srcset += parse_srcset(a.get(k, ""))
        srcset = [(u, s) for u, s in srcset if not is_placeholder(u)]
        larger = [a[k] for k in LARGE_ATTRS if a.get(k) and not is_placeholder(a[k]) and (is_image_url(self._abs(a[k])) or tag == "img")]
        own = [a[k] for k in SRC_ATTRS if a.get(k)]
        real = [u for u in own if not is_placeholder(u)]
        if tag not in ("img", "source"):
            # other elements: only attributes that clearly hold a photo address
            real = [u for u in real if is_image_url(self._abs(u))]
            m = CSS_BG.search(a.get("style", ""))
            if m and not is_placeholder(m.group(1)):
                real.append(m.group(1))
            if not (real or larger or srcset):
                return
        if tag == "img" and not (real or srcset or larger):
            # every known attribute is a placeholder: look at all the others for an address of a photo
            extra = [v for k, v in a.items() if k not in SRC_ATTRS and isinstance(v, str) and len(v) < 600
                     and not is_placeholder(v) and is_image_url(self._abs(v.split()[0] if v.strip() else ""))]
            real = [v.split()[0] for v in extra]
        width = int(a["width"]) if str(a.get("width", "")).isdigit() else 0
        best, how = "", ""
        if larger:   # the page names a bigger version of this photo (zoom, full, hi-res, desktop): that one first
            best, how = larger[0], "data atribut (veća verzija)"
        elif srcset:
            u, size = max(srcset, key=lambda x: x[1])
            best, width = u, int(size) if size >= 50 else width
        elif real:
            best = real[0]
        placeholder = next((u for u in own if is_presumed_placeholder(u)), "") or next((u for u in own if is_placeholder(u)), "")
        if not best:
            if tag == "img" and placeholder:
                self._add(placeholder, "pretpostavljena privremena slika" if is_presumed_placeholder(placeholder)
                          else "privremena slika", a, placeholder_of="?")
            return
        how = how or ("srcset" if srcset else "CSS pozadina" if tag not in ("img", "source") and CSS_BG.search(a.get("style", ""))
                      else "data atribut" if best != a.get("src") else "img")
        if self._noscript:
            how = "noscript"
        self._add(best, how if tag != "source" else "picture/source", a, width=width,
                  larger=[x for x in larger if x != best] + [u for u, _ in sorted(srcset, key=lambda x: -x[1])[:2] if u != best]
                  + [u for u in real[:1] if u != best],
                  placeholder_of="")

    def _zone(self, tag: str, a: dict) -> str:
        """header / footer / nav / menu … when this element is a navigation region of the page (not inside the main
        content: a <header> of an <article> or <main> is the content's own heading)."""
        in_main = any(e["tag"] in ("main", "article") for e in self.stack)
        if tag in ZONE_TAGS and not in_main:
            return tag
        if (a.get("role") or "").lower() in ZONE_ROLES and not in_main:
            return a["role"].lower()
        for tok in (a.get("class", "") + " " + a.get("id", "")).split():
            if ZONE_CLASS.match(tok):
                return tok.lower()[:30]
        return ""

    # ---------------------------------------------------------------- parser events
    def handle_starttag(self, tag: str, attrs: list) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "meta":
            k = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
            if k == "product:image" and a.get("content") and len(self.more_og) < 8:
                self.more_og.append(a["content"].strip())   # a shop's product photos (Open Graph product)
            elif k and a.get("content") and k not in self.meta:
                self.meta[k] = a["content"].strip()
            elif k in ("og:image", "og:image:secure_url", "product:image") and a.get("content") and len(self.more_og) < 8:
                self.more_og.append(a["content"].strip())   # owner 2026-12-29: a product gallery often lists several
            return
        if tag == "link":   # the page's own preloaded hero photo (often the product's gallery's first photo)
            rel = (a.get("rel") or "").lower()
            if ("preload" in rel and a.get("as", "").lower() == "image") or "image_src" in rel:
                srcs = parse_srcset(a.get("imagesrcset", ""))
                u = max(srcs, key=lambda x: x[1])[0] if srcs else a.get("href", "")
                if u and not is_placeholder(self._abs(u)):
                    self._add(self._abs(u), "preload slika", a)
            return
        if tag == "title":
            self._in_title = True
        if tag in ("script", "style"):
            t = a.get("type", "").lower()
            if tag == "style" or "json" in t or not t or "javascript" in t:
                self._raw, self._raw_kind = "", ("ld" if "ld+json" in t else "style" if tag == "style" else "script")
        if tag == "noscript":
            self._noscript += 1
        if tag == "a" and a.get("href"):
            href = self._abs(a["href"])
            if is_image_url(href) and not is_placeholder(href):
                self._add(href, "link ka slici", a)
            elif len(self.links) < MAX_LINKS:
                self._link = {"href": href, "text": "", "imgs": []}
        if tag in ("img", "source") or any(k in a for k in SRC_ATTRS + LARGE_ATTRS + SRCSET_ATTRS) or "background" in a.get("style", ""):
            self._photo_tag(tag, a)
        if tag not in VOID:
            cls = a.get("class", "") + " " + a.get("id", "")
            card = tag in CARD_TAGS or bool(CARD_CLASS.search(cls)) or "itemtype" in a and "Product" in a.get("itemtype", "")
            self.stack.append({"tag": tag, "card": card, "text": "", "imgs": [], "zone": self._zone(tag, a)})
            if len(self.stack) > 300:
                self.stack.pop(0)

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1]["tag"] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in ("script", "style") and self._raw is not None:
            if self._raw_kind == "ld":
                try:
                    self.ld.append(json.loads(self._raw))
                except ValueError:
                    pass
            elif self._raw_kind == "style":
                self.styles.append(self._raw[:200_000])
            else:
                self.scripts.append(self._raw[:500_000])
            self._raw = None
        if tag == "noscript" and self._noscript:
            self._noscript -= 1
        if tag == "a" and self._link is not None:
            l = self._link
            alts = " ".join(self.imgs[i]["alt"] for i in l["imgs"])
            self.links.append((l["href"], (l["text"] + " " + alts).strip()[:200]))
            self._link = None
        if not any(e["tag"] == tag for e in self.stack):
            return
        while self.stack:
            e = self.stack.pop()
            if e["card"] and e["imgs"]:
                words = re.sub(r"\s+", " ", e["text"]).strip()[:CARD_TEXT]
                for i in e["imgs"]:
                    if not self.imgs[i]["card"]:
                        self.imgs[i]["card"] = words
            if self.stack and e["imgs"]:
                self.stack[-1]["imgs"].extend(i for i in e["imgs"] if not self.imgs[i]["card"])
            if e["tag"] == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._raw is not None:
            if len(self._raw) < 500_000:
                self._raw += data
            return
        if self._in_title and len(self.title) < 200:
            self.title += data.strip()
        if self._link is not None and len(self._link["text"]) < 150:
            self._link["text"] += " " + data.strip()
        d = data.strip()
        if d:
            for e in self.stack[-12:]:
                if e["card"] and len(e["text"]) < CARD_TEXT * 2:
                    e["text"] += " " + d


# ------------------------------------------------------------------ structured data
def _types(n: dict) -> list[str]:
    t = n.get("@type")
    return [x for x in (t if isinstance(t, list) else [t]) if isinstance(x, str)]


def _img_values(x) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, list):
        return [u for y in x for u in _img_values(y)]
    if isinstance(x, dict):
        return [u for k in ("url", "contentUrl", "thumbnailUrl") for u in _img_values(x.get(k))]
    return []


def _walk(n, out: dict, depth: int = 0) -> None:
    if depth > 8:
        return
    if isinstance(n, list):
        for y in n:
            _walk(y, out, depth + 1)
        return
    if not isinstance(n, dict):
        return
    types = _types(n)
    out["types"].update(types)
    if "Product" in types or "ProductModel" in types or "Car" in types or "Vehicle" in types or "IndividualProduct" in types:
        brand = n.get("brand")
        out["products"].append({
            "name": str(n.get("name") or "")[:200],
            "brand": str(brand.get("name") if isinstance(brand, dict) else brand or "")[:80],
            # identifiers by their own kind (PR 33 review): only these are compared with the product's SKU/EAN/GTIN/MPN
            "ids": {k: str(n.get(k)).strip()[:40] for k in ("sku", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "mpn")
                    if isinstance(n.get(k), (str, int)) and str(n.get(k)).strip()},
            "codes": " ".join(str(n.get(k)) for k in ("sku", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "mpn", "productID", "model")
                              if isinstance(n.get(k), (str, int)))[:200],
            "variant": " ".join(str(n.get(k)) for k in ("color", "size", "pattern", "material", "vehicleConfiguration")
                                if isinstance(n.get(k), (str, int)))[:200],
            "category": str(n.get("category") or "")[:100],
            "images": _img_values(n.get("image"))[:20], "url": str(n.get("url") or "")})
    if "ImageObject" in types or "Photograph" in types:
        out["ld_images"] += _img_values(n.get("contentUrl") or n.get("url"))[:5]
    elif isinstance(n.get("image"), (str, list, dict)) and not any(t in types for t in ("Product", "ProductModel", "Car", "Vehicle",
                                                                                         "IndividualProduct", "Organization", "Person")):
        out["ld_images"] += _img_values(n.get("image"))[:5]
    if "ItemList" in types:
        out["list_items"] += len(n.get("itemListElement") or []) if isinstance(n.get("itemListElement"), list) else 0
    for k, v in n.items():
        if isinstance(v, (dict, list)) and k not in ("review", "aggregateRating", "author", "publisher", "logo"):
            _walk(v, out, depth + 1)
    # "@graph" is a list value of n: the loop above has already walked it (walking it again counted products twice)


# ------------------------------------------------------------------ page kind
PATH_KIND = [
    ("offer", re.compile(r"/(?:akcij\w*|ponud\w*|offers?|promo\w*|sale|popust\w*|special-offers?)(?:/|$|[-_.])", re.I)),
    ("campaign", re.compile(r"/(?:kampanj\w*|campaigns?|lookbook|editorial|stories|story|magazin\w*|inspiration)(?:/|$|[-_.])", re.I)),
    ("collection", re.compile(r"/(?:kolekcij\w*|collections?|linij\w*|range|gamme|series)(?:/|$|[-_.])", re.I)),
    ("category", re.compile(r"/(?:l|c|cat|category|categories|kategorij\w*|shop-all|all-\w+|vozila\w*|modeli|models|"
                            r"products|proizvodi|catalog\w*)(?:/|$)", re.I)),
]


def page_kind(url: str, data: dict, n_named_products: int) -> str:
    """product / category / collection / campaign / offer / home, from the structured data, the address and how many
    different products the page's photos name."""
    path = urlsplit(url).path.strip("/")
    types = data["types"]
    if not path or re.fullmatch(r"[a-z]{2}(?:[-_][a-z]{2})?", path, re.I):
        return "home"
    if ("Product" in types or "Car" in types) and len(data["products"]) == 1 and data["list_items"] == 0:
        return "product"
    for kind, rx in PATH_KIND:
        if rx.search("/" + path + "/"):
            return kind
    if "CollectionPage" in types or "ItemList" in types or data["list_items"] or len(data["products"]) > 1 or n_named_products > 2:
        return "category"
    return "product" if "Product" in types or "Car" in types else "unknown"


PAGE_KIND_LABEL = {"product": "stranica proizvoda", "category": "stranica kategorije", "collection": "stranica kolekcije",
                   "campaign": "stranica kampanje", "offer": "stranica promotivne ponude", "home": "početna stranica",
                   "unknown": "nepoznata vrsta stranice"}


# ------------------------------------------------------------------ the page
def read(html: str, final_url: str) -> dict:
    """{"kind", "title", "images": [...], "links": [(url, text)], "products": [...], "found": n}. Nothing is executed."""
    r = _Reader(final_url)
    try:
        r.feed(html[:3_000_000])
        r.close()
    except Exception:  # noqa: BLE001 - a broken page still gives what was read so far
        pass
    data = {"types": set(), "products": [], "list_items": 0, "ld_images": []}
    for block in r.ld:
        _walk(block, data)
    images: list[dict] = []
    by_url: dict[str, dict] = {}
    set_aside = {"placeholders": [], "icons": [], "repeats": 0}

    def key(u: str) -> str:
        return u.split("#", 1)[0]

    def add(rec: dict) -> None:
        """One record per address: the same photo met again (og:image, then the product's structured data, then an
        <img> with its alt) adds what it knows instead of being dropped."""
        u = key(rec["url"])
        rec["url"] = u
        if rec["how"] == "privremena slika" or is_safe_placeholder(u):
            if len(set_aside["placeholders"]) < 10:
                set_aside["placeholders"].append(u)
            return
        if rec.get("icon"):
            if len(set_aside["icons"]) < 10:
                set_aside["icons"].append({"url": u, "why": rec["icon"]})
            set_aside["icon_count"] = set_aside.get("icon_count", 0) + 1
            return
        if is_tracking(u):
            set_aside["placeholders"].append(u) if len(set_aside["placeholders"]) < 10 else None
            return
        old = by_url.get(u)
        if old is None:
            if len(images) >= MAX_IMAGES:
                return
            rec["how_all"] = [rec["how"]]
            by_url[u] = rec
            images.append(rec)
            return
        set_aside["repeats"] += 1
        if rec["how"] not in old["how_all"]:
            old["how_all"].append(rec["how"])
        for k in ("alt", "title", "card", "attrs"):
            if rec.get(k) and not old.get(k):
                old[k] = rec[k]
        old["ids"] = {**(rec.get("ids") or {}), **(old.get("ids") or {})}
        old["width"] = max(old.get("width") or 0, rec.get("width") or 0)
        old["dw"], old["dh"] = max(old.get("dw") or 0, rec.get("dw") or 0), max(old.get("dh") or 0, rec.get("dh") or 0)
        if not rec.get("zone"):
            old["zone"] = ""    # met in the page's content too: not only navigation
        old["larger"] = list(dict.fromkeys((old.get("larger") or []) + [x for x in rec.get("larger") or [] if x != u]))
        if rec.get("ld_product"):
            if not old.get("ld_product"):
                old["ld_product"] = rec["ld_product"]
            elif rec["ld_product"]["name"] != old["ld_product"]["name"]:
                # the page links this photo to two different products: kept, but never as a sure match
                old.setdefault("ld_conflict", [old["ld_product"]["name"]]).append(rec["ld_product"]["name"])

    def plain(url: str, how: str, **kw) -> dict:
        u = urljoin(final_url, url)
        rec = {"url": u, "how": how, "alt": kw.get("alt", ""), "title": "", "width": 0, "larger": [],
               "noscript": False, "placeholder_of": "", "card": kw.get("card", ""), "card_id": 0, "attrs": "", "zone": ""}
        rec["dw"], rec["dh"] = declared_size(u)
        rec["icon"] = icon_reason(u, rec)
        return rec

    for k in ("og:image:secure_url", "og:image", "twitter:image", "image"):
        if r.meta.get(k) and not is_placeholder(r.meta[k]):
            add(plain(r.meta[k], "og:image" if k.startswith("og") else k, alt=r.meta.get("og:image:alt", "")))
            break
    for u in r.more_og:   # the other photos of the page's gallery that it names for sharing
        if not is_placeholder(u) and key(urljoin(final_url, u)) not in by_url:
            add(plain(u, "og:image"))
    for p in data["products"]:      # the product's own photos, from its structured data
        for u in p["images"]:
            if not is_placeholder(u):
                rec = plain(u, "ld+json Product", card=" ".join(x for x in (p["brand"], p["name"], p["codes"], p["variant"]) if x))
                rec["ld_product"] = p
                add(rec)
    for u in data["ld_images"][:10]:   # photos the page's structured data names (ImageObject, an article's image)
        if not is_placeholder(u):
            add(plain(u, "ld+json"))
    for rec in r.imgs:
        add(rec)
    for css in r.styles:
        for m in CSS_BG.finditer(css):
            if not is_placeholder(m.group(1)):
                rec = plain(m.group(1), STYLESHEET_HOW)
                rule = css[max(css.rfind("{", 0, m.start()), m.start() - 400, 0):css.find("}", m.end()) % (len(css) + 1) or len(css)]
                if not rec["icon"] and re.search(r"background-position\s*:\s*-|sprite", rule, re.I):
                    rec["icon"] = "CSS sprite (više ikonica u jednoj slici)"
                add(rec)
    n = 0
    for sc in r.scripts:          # addresses in the page's own data (galleries, Next.js/Nuxt): read as text, never run
        for m in SCRIPT_IMG.finditer(sc):
            if n >= MAX_SCRIPT_URLS:
                break
            u = m.group(0).replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")
            if not is_placeholder(u) and key(u) not in by_url:
                add(plain(u, "skripta (JSON)"))
                n += 1
    found = len(r.imgs) + n
    return {"title": (r.meta.get("og:title") or r.title)[:200], "site_name": r.meta.get("og:site_name", ""),
            "images": images, "links": r.links, "products": data["products"], "types": sorted(data["types"]),
            "list_items": data["list_items"], "found": found, "set_aside": set_aside,
            "kind": "", "html_title": r.title[:200]}
