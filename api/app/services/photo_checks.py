"""What one downloaded photo is, without any AI call (owner 2026-12-17, PR 33): its size, a fingerprint to find
duplicates, a few colour facts to tell a standalone logo from a product photo, which Cliché formats it can fill
without enlarging, and the larger version an image service may give for the same address.

Nothing here judges the photo alone on one sign. A white or transparent background, few colours, a small file, an
elongated format or words such as "promo" or "campaign" are each normal for real product photos (packshots), so none
of them rejects a photo by itself.
"""
from __future__ import annotations

import io
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PIL import Image

from . import images

# Cliché formats (seed.TEMPLATES sizes, unchanged) and what a photo must cover to fill them WITHOUT enlarging
FORMATS = [
    ("featured", "naslovna na sajtu", 1600, 900),
    ("inline", "slika u tekstu", images.MIN_WIDTH, 0),
    ("collage", "element kolaža", 540, 540),
    ("ig_carousel", "Instagram objava i karusel", 1080, 1350),
    ("story", "Story i vertikalni format", 1080, 1920),
    ("video", "budući video (9:16)", 1080, 1920),
]
TARGET_WIDTH = 1600          # what a larger version is asked for
# ONE rule for secret parts of an address (PR 33 review): an address that has any of them is never rewritten
# (signed()), and they are masked before an address is shown or stored (safe_url()). Query keys (case ignored):
SECRET_PARAM = re.compile(r"^(?:sig|signature|token|access_token|id_token|auth|authorization|key|apikey|api_key|policy|hmac|"
                          r"hash|key-pair-id|expires|exp|st|e|s|x-amz-.*|x-goog-.*|x-ms-.*|se|sp|sv|sr|session|sid|jwt|"
                          r"verify|validfrom|validto)$", re.I)
# ...and signatures written in the PATH: Cloudinary "/s--AbCd1234--/", Akamai "/hmac=..." or "~hmac=...", token segments
SECRET_PATH = re.compile(r"/s--[A-Za-z0-9_-]{6,}--(?=/)|[/~](?:hmac|token|sig|signature|exp|acl)=[^/~?#]+", re.I)
LOGO_WORD = re.compile(r"(?:^|[^a-z])(?:logo|logotip|logotype|brandmark|wordmark|favicon|emblem)(?:[^a-z]|$)", re.I)



def inspect(data: bytes) -> dict:
    """{w, h, alpha, dhash, fg_colour, colours, flat, transparent} or ImageRejected (not an image, too large)."""
    try:
        img = Image.open(io.BytesIO(data))
        w, h = img.size
    except Exception as e:  # noqa: BLE001
        raise images.ImageRejected(f"nije ispravna slika: {str(e)[:80]}") from e
    if w * h > images.MAX_PIXELS:
        raise images.ImageRejected(f"slika je prevelika ({w}x{h})")
    try:
        img.draft("RGB", (128, 128))
        alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        small = img.convert("RGBA").resize((64, 64))
    except Exception as e:  # noqa: BLE001
        raise images.ImageRejected(f"nije ispravna slika: {str(e)[:80]}") from e
    px = list(small.getdata())
    transparent = sum(1 for p in px if p[3] < 16) / len(px)
    opaque = [p[:3] for p in px if p[3] >= 16] or [(255, 255, 255)]
    q = {}
    for r, g, b in opaque:
        k = (r >> 4, g >> 4, b >> 4)
        q[k] = q.get(k, 0) + 1
    top = max(q.values()) / len(opaque)
    # the background is the colour of the corners; the product's colour is the mean of everything else
    corners = [small.getpixel(xy) for xy in ((0, 0), (63, 0), (0, 63), (63, 63))]
    bg = tuple(sum(c[i] for c in corners) // 4 for i in range(3))
    fg = [p for p in opaque if sum(abs(p[i] - bg[i]) for i in range(3)) > 48] or opaque
    fg_colour = tuple(sum(p[i] for p in fg) // len(fg) for i in range(3))
    gray = small.convert("L").resize((9, 8))
    gp = list(gray.getdata())
    bits = 0
    for row in range(8):
        for col in range(8):
            bits = (bits << 1) | (1 if gp[row * 9 + col] > gp[row * 9 + col + 1] else 0)
    return {"w": w, "h": h, "alpha": bool(alpha), "transparent": round(transparent, 2), "colours": len(q),
            "flat": round(top, 2), "fg_colour": fg_colour, "dhash": bits, "bytes": len(data)}


def distance(a: dict, b: dict) -> tuple[int, int]:
    """(fingerprint bits that differ of 64, colour difference of the product part)."""
    return bin(a["dhash"] ^ b["dhash"]).count("1"), sum(abs(x - y) for x, y in zip(a["fg_colour"], b["fg_colour"]))


def same_material(a: dict, b: dict) -> bool:
    """The same photo at two sizes: nearly the same fingerprint and colour, and the same shape (aspect ratio)."""
    bits, col = distance(a, b)
    ra, rb = a["w"] / max(1, a["h"]), b["w"] / max(1, b["h"])
    return bits <= 10 and col <= 45 and abs(ra - rb) / max(ra, rb) <= 0.03


def duplicate(a: dict, b: dict) -> bool:
    """Two photos that are the same picture (one may be larger). Different colours (shades, car colours, garments) are
    never duplicates; the caller also compares the variant words."""
    bits, col = distance(a, b)
    ra, rb = a["w"] / max(1, a["h"]), b["w"] / max(1, b["h"])
    return bits <= 5 and col <= 24 and abs(ra - rb) / max(ra, rb) <= 0.05


def logo_check(info: dict, own_text: str, matched: bool) -> tuple[bool, list[str]]:
    """(standalone logo?, signals). A photo whose own words name the product is never called a logo: a product with
    its logo on it is a product photo. Several independent signs are needed; one never decides."""
    signals = []
    named = bool(LOGO_WORD.search(own_text or ""))
    if named:
        signals.append("ime ili opis kaže logo")
    if info["colours"] <= 12:
        signals.append(f"vrlo malo boja ({info['colours']})")
    if info["flat"] >= 0.7 or info["transparent"] >= 0.6:
        signals.append("jednobojna ili providna površina")
    ratio = info["w"] / max(1, info["h"])
    if ratio >= 2.5 or ratio <= 0.4:
        signals.append("izdužen format")
    graphic = info["colours"] <= 12 and (info["flat"] >= 0.7 or info["transparent"] >= 0.6)
    if matched:
        return False, signals
    if named and graphic:
        return True, signals
    # without the word: only a flat, few-coloured AND elongated graphic (a wordmark) with nothing naming a product
    return (info["colours"] <= 6 and info["flat"] >= 0.75 and (ratio >= 3 or ratio <= 0.34)), signals


def suitability(w: int, h: int) -> dict[str, dict]:
    """For each Cliché format: can the photo fill it by cropping only (never enlarged)?"""
    out = {}
    for key, label, tw, th in FORMATS:
        ok = w >= tw and (th == 0 or h >= th)
        out[key] = {"label": label, "ok": ok, "need": f"{tw}×{th}" if th else f"{tw} px širine"}
    return out


def signed(url: str) -> bool:
    """An address with a signature, a token or an expiry: never rewritten."""
    p = urlsplit(url)
    if any(SECRET_PARAM.match(k) for k, _ in parse_qsl(p.query, keep_blank_values=True)):
        return True
    return bool(SECRET_PATH.search(p.path))


def _scaled(v: str, factor: float) -> str:
    return str(max(1, round(int(v) * factor)))


def image_service(url: str) -> str:
    """The image service an address belongs to, recognised by its documented address form, or "" (unknown: never
    rewritten). Salesforce Commerce Cloud (/dw/image/, demandware.static), Adobe Scene7 (/is/image/, scene7.com),
    imgix (*.imgix.net), Shopify (cdn.shopify.com, /cdn/shop/, /s/files/), Cloudinary (/image/upload/)."""
    p = urlsplit(url)
    host, path = (p.hostname or "").lower(), p.path
    if "/dw/image/" in path or "demandware.static" in path or host.endswith("demandware.net"):
        return "salesforce"
    if "/is/image/" in path or host.endswith("scene7.com"):
        return "scene7"
    if host.endswith(".imgix.net"):
        return "imgix"
    if host == "cdn.shopify.com" or path.startswith("/cdn/shop/") or "/s/files/" in path:
        return "shopify"
    if "/image/upload/" in path or host.endswith("cloudinary.com"):
        return "cloudinary"
    return ""


SERVICE_PARAMS = {"salesforce": ("sw", "sh"), "scene7": ("wid", "hei"), "imgix": ("w", "h"), "shopify": ("width", "height")}


def larger_variant(url: str, have_w: int = 0) -> str | None:
    """The same photo at a larger size from a RECOGNISED image service, using only that service's size parameters
    (image_service). Never a signed or protected address, never an unknown host. None when nothing can be asked for."""
    if signed(url):
        return None
    svc = image_service(url)
    if not svc:
        return None
    p = urlsplit(url)
    q = parse_qsl(p.query, keep_blank_values=True)
    keys = {k.lower(): (k, v) for k, v in q}
    if svc in SERVICE_PARAMS:
        wk, hk = SERVICE_PARAMS[svc]
        if wk in keys and keys[wk][1].isdigit():
            cur = int(keys[wk][1])
            if cur >= TARGET_WIDTH:
                return None
            f = TARGET_WIDTH / max(1, cur)
            new = []
            for k, v in q:
                if k.lower() == wk:
                    v = str(TARGET_WIDTH)
                elif k.lower() == hk and v.isdigit():
                    v = _scaled(v, f)
                new.append((k, v))
            return urlunsplit((p.scheme, p.netloc, p.path, urlencode(new), p.fragment))
    if svc == "shopify":
        m = re.search(r"_(\d{2,4})x(\d{2,4})?(?=(?:@2x)?\.(?:jpe?g|png|webp)$)", p.path, re.I)
        if m and int(m.group(1)) < TARGET_WIDTH:
            path = p.path[:m.start()] + f"_{TARGET_WIDTH}x" + p.path[m.end():]
            return urlunsplit((p.scheme, p.netloc, path, p.query, p.fragment))
    if svc == "cloudinary":
        m = re.search(r"/(?:[a-z]_[^/,]+,)*w_(\d{2,4})(?:,[a-z]_[^/,]+)*/", p.path)
        if m and int(m.group(1)) < TARGET_WIDTH:
            seg = m.group(0)
            f = TARGET_WIDTH / int(m.group(1))
            seg2 = re.sub(r"w_(\d+)", f"w_{TARGET_WIDTH}", seg)
            seg2 = re.sub(r"h_(\d+)", lambda x: "h_" + _scaled(x.group(1), f), seg2)
            return urlunsplit((p.scheme, p.netloc, p.path.replace(seg, seg2, 1), p.query, p.fragment))
    return None


def safe_url(url: str) -> str:
    """An address fit for records, reports and logs: the same secret parts signed() looks for (SECRET_PARAM query keys,
    SECRET_PATH segments) are replaced by "…". The full address is used only inside the run that read it.
    PR 35, third review, point 5: also no user name/password, and every secret-looking path segment (a value after
    token/sig/key…, a JWT, a long random or hex string) becomes a one-way fingerprint (brand_library.mask_path)."""
    from .brand_library import mask_path   # lazy: brand_library imports this module
    try:
        p = urlsplit(url or "")
        host = p.hostname or ""
        port = p.port
    except ValueError:
        return ""
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    path = SECRET_PATH.sub(lambda m: m.group(0).split("=", 1)[0] + "=…" if "=" in m.group(0) else "/s--…--", p.path)
    path = mask_path(path)
    parts = [(part.split("=", 1)[0] + "=…") if SECRET_PARAM.match(part.split("=", 1)[0]) else part
             for part in p.query.split("&")] if p.query else []
    return urlunsplit((p.scheme, netloc, path, "&".join(parts), ""))


# a secret outside an address (an error message quoting a header or a parameter): JWT, Bearer token, token=…
BARE_SECRET = re.compile(r"\beyJ[\w-]{8,}\.[\w-]+(?:\.[\w-]*)?|(?i:bearer)\s+[\w.~+/=-]{12,}"
                         r"|(?i:\b(?:token|signature|sig|api_?key|access_token|password|secret)=)(?!…)[^\s&\"']+")   # a value already masked ("…") stays as it is


URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>()]+")


def scrub_text(text: str) -> str:
    """Every address inside a message with its secret parts masked, and bare secrets too (for notes kept in the
    database, reports and the screen)."""
    return BARE_SECRET.sub("[skriveno]", URL_IN_TEXT.sub(lambda m: safe_url(m.group(0)), text or ""))


LABEL = re.compile(r"(?!-)[a-z0-9-]{1,63}(?<!-)")


def source_page_error(page: str, https_only: bool = False) -> str:
    """Why an address cannot stand as the source page of someone else's photo, or "" when it can (owner 2026-12-25,
    check before release): a public web page with a real host. Refused: no host, spaces, a broken address, a user
    name/password, localhost, a local name or a private/local IP. Only the form is checked here; nothing is opened."""
    import ipaddress
    page = (page or "").strip()
    if not page.lower().startswith(("https://",) if https_only else ("https://", "http://")):
        return "adresa mora da počne sa https://" if https_only else "adresa mora da počne sa https:// ili http://"
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in page):
        return "adresa ne sme da sadrži razmak ni kontrolne znakove"
    try:
        p = urlsplit(page)
        host = (p.hostname or "").lower().rstrip(".")
        p.port   # raises on a bad port
    except ValueError:
        return "adresa nije ispravna"
    if p.username or p.password:
        return "adresa ne sme da sadrži korisničko ime ili lozinku"
    if not host:
        return "u adresi nedostaje sajt (npr. https://www.primer.rs/stranica)"
    try:
        if not ipaddress.ip_address(host.strip("[]")).is_global:
            return "lokalna ili privatna IP adresa nije javni izvor"
        return ""
    except ValueError:
        pass
    labels = host.split(".")
    try:
        ascii_labels = host.encode("idna").decode("ascii").split(".")
    except UnicodeError:
        return "ime sajta u adresi nije ispravno"
    if len(labels) < 2 or not all(LABEL.fullmatch(x) for x in ascii_labels) or ascii_labels[-1].isdigit():
        return "ime sajta u adresi nije ispravno (npr. https://www.primer.rs/stranica)"
    if host == "localhost" or "." not in host or host.endswith(
            (".local", ".internal", ".lan", ".localhost", ".intranet", ".corp", ".home.arpa")):
        return "lokalna adresa nije javni izvor"
    return ""
