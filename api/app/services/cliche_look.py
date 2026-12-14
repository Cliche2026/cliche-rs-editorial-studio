"""The Cliché social look from the owner's template review of 2026-12-14 (made with ChatGPT, "Šabloni za društvene
mreže"): burgundy and ivory, Playfair Display for titles, Open Sans for small capitals, the real cliché.™ logo.

One drawing function per format, all fed by renderer.render through the template's layout ("look": "cliche"):
  feed   F01  photo over the whole card, logo at the top, category at the bottom (no title: owner's rule)
  story  S02  photo on top, ivory panel with category and title, free space for the Link sticker, CLICHE.RS
  reel   V01  photo over the whole frame, logo at the top, category and title low on the left (inside the safe zone)
  tiktok T01  burgundy band with the logo, photo, panel with category and italic title; next slides numbered tips
              on alternating ivory / burgundy panels
  link   L01  1200x630: burgundy panel with logo, category and title on the left, photo on the right
  sign   H01/H02  horoscope card: category on top, zodiac symbol on a blush tile, sign names in italics, text, logo
  quote  F04/S04  a frame without a photo: burgundy card, logo, italic text
Missing photo: the format falls back to the quote card, so nothing ever shows an empty frame."""
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from ..config import get_settings

BURGUNDY = "#590F20"
IVORY = "#F9F6F1"
BEIGE = "#C6B198"      # logo and small capitals on photos and burgundy
CREAM = "#F2ECE5"      # text on burgundy
BLUSH = "#F1E4DD"      # tile behind a zodiac symbol
WHITE = "#FFFFFF"
SIGN_GLYPHS = {"ovan": "♈", "bik": "♉", "blizanci": "♊", "rak": "♋", "lav": "♌", "devica": "♍", "vaga": "♎",
               "skorpija": "♏", "strelac": "♐", "jarac": "♑", "vodolija": "♒", "ribe": "♓"}


# ------------------------------------------------------------------ fonts, colours, text helpers
def _fonts_dir() -> Path:
    return get_settings().fonts_dir


def _font(file: str, fallback: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    d = _fonts_dir()
    path = next((str(d / n) for n in (file, fallback) if (d / n).exists()), None)
    if not path:
        return ImageFont.load_default(size)
    f = ImageFont.truetype(path, size)
    if weight:
        try:
            f.set_variation_by_axes([weight if a["name"] in (b"Weight", "Weight") else a["default"]
                                     for a in f.get_variation_axes()])
        except (OSError, AttributeError):
            pass
    return f


def serif(size: int, italic: bool = False, weight: int = 400) -> ImageFont.FreeTypeFont:
    return _font("PlayfairDisplay-Italic-VF.ttf" if italic else "PlayfairDisplay-VF.ttf", "CormorantGaramond-VF.ttf",
                 size, weight)


def sans(size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    return _font("OpenSans-VF.ttf", "Inter-VF.ttf", size, weight)


def _rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore


def _wrap(d: ImageDraw.ImageDraw, text: str, f, width: int) -> list[str]:
    lines, cur = [], ""
    for w in (text or "").split():
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= width or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def _fit(d, text: str, make, sizes: list[int], width: int, max_lines: int, report: dict | None):
    """Largest size at which the text fits in max_lines; marks overflow (and cuts) when even the smallest does not."""
    for s in sizes:
        f = make(s)
        ls = _wrap(d, text, f, width)
        if len(ls) <= max_lines:
            return f, ls
    if report is not None:
        report["overflow"] = True
    return f, ls[:max_lines]


def _tracked_width(d, text: str, f, track: float) -> float:
    return sum(d.textlength(ch, font=f) for ch in text) + track * f.size * max(0, len(text) - 1)


def _tracked(d, xy: tuple[float, float], text: str, f, fill: str, track: float = 0.16, anchor: str = "l") -> None:
    """Small capitals with letter spacing (category, CLICHE.RS, page numbers)."""
    x, y = xy
    w = _tracked_width(d, text, f, track)
    if anchor == "c":
        x -= w / 2
    elif anchor == "r":
        x -= w
    for ch in text:
        d.text((x, y), ch, font=f, fill=_rgb(fill))
        x += d.textlength(ch, font=f) + track * f.size


def _lines(d, ls: list[str], f, x0: float, width: float, y: float, fill: str, lh: float, align: str = "c") -> float:
    for ln in ls:
        x = x0 + (width - d.textlength(ln, font=f)) / 2 if align == "c" else x0
        d.text((x, y), ln, font=f, fill=_rgb(fill))
        y += f.size * lh
    return y


def _block_height(ls: list[str], f, lh: float) -> float:
    return f.size * lh * (len(ls) - 1) + f.size * 1.2 if ls else 0


# ------------------------------------------------------------------ images
def _cover(photo: bytes, w: int, h: int) -> Image.Image:
    im = Image.open(io.BytesIO(photo)).convert("RGB")
    s = max(w / im.width, h / im.height)
    im = im.resize((max(w, int(im.width * s + 0.5)), max(h, int(im.height * s + 0.5))), Image.LANCZOS)
    left, top = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))


def _shade(img: Image.Image, y0: int, y1: int, a0: int, a1: int) -> None:
    """Dark gradient from alpha a0 at y0 to a1 at y1, so light text reads on any photo."""
    if y1 <= y0:
        return
    W = img.width
    col = Image.linear_gradient("L").resize((1, y1 - y0))
    lo, hi = min(a0, a1), max(a0, a1)
    if a0 > a1:
        col = col.transpose(Image.FLIP_TOP_BOTTOM)
    mask = col.point(lambda v: lo + (hi - lo) * v // 255).resize((W, y1 - y0))
    img.paste(Image.new("RGB", (W, y1 - y0), (12, 6, 8)), (0, y0), mask)


def _logo_path() -> Path | None:
    p = _fonts_dir().parent / "logo.png"
    return p if p.exists() else None


def logo(img: Image.Image, x: float, top: float, height: int, color: str = BEIGE, anchor: str = "c") -> float:
    """The real cliché.™ logo (brand/logo.png, tinted); a drawn wordmark if the file is missing. Returns its bottom."""
    p = _logo_path()
    if p:
        mark = Image.open(p).convert("RGBA")
        w = int(mark.width * height / mark.height)
        mark = mark.resize((w, height), Image.LANCZOS)
        left = x - w / 2 if anchor == "c" else x
        img.paste(Image.new("RGB", mark.size, _rgb(color)), (int(left), int(top)), mark.getchannel("A"))
        return top + height
    d = ImageDraw.Draw(img)
    f = serif(int(height * 1.35))
    l, t, r, b = d.textbbox((0, 0), "cliché.", font=f)
    left = x - (r - l) / 2 if anchor == "c" else x
    d.text((left - l, top - t), "cliché.", font=f, fill=_rgb(color))
    return top + (b - t)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def _caps(text: str) -> str:
    return (text or "").strip().upper()


# ------------------------------------------------------------------ formats
def feed(W: int, H: int, c: dict, photo: bytes, report: dict | None) -> bytes:
    """F01: photo, logo at the top, category at the bottom. The title goes in the caption (owner's rule)."""
    img = _cover(photo, W, H)
    _shade(img, 0, int(H * 0.2), 110, 0)
    _shade(img, int(H * 0.72), H, 0, 190)
    logo(img, W / 2, H * 0.045, int(H * 0.034))
    d = ImageDraw.Draw(img)
    if c.get("label"):   # sponsored content
        lf = sans(int(H * 0.014), 700)
        lw = _tracked_width(d, c["label"], lf, 0.16)
        ly = H * 0.1
        d.rectangle([(W - lw) / 2 - 16, ly, (W + lw) / 2 + 16, ly + lf.size + 16], fill=_rgb(IVORY))
        _tracked(d, (W / 2, ly + 6), c["label"], lf, BURGUNDY, anchor="c")
    cat = _caps(c.get("category") or c.get("kicker"))
    if cat:
        _tracked(d, (W / 2, H * 0.915), cat, sans(int(H * 0.0165), 700), WHITE, 0.14, "c")
    return _png(img)


def story(W: int, H: int, c: dict, photo: bytes, report: dict | None) -> bytes:
    """S02: photo on top, ivory panel with category and title, free space under it for the Link sticker."""
    img = Image.new("RGB", (W, H), _rgb(IVORY))
    ph = int(H * 0.53)
    img.paste(_cover(photo, W, ph), (0, 0))
    _shade(img, 0, int(H * 0.16), 120, 0)
    logo(img, W / 2, H * 0.075, int(H * 0.026))   # below Instagram's own top bar
    d = ImageDraw.Draw(img)
    m = int(W * 0.12)
    y = ph + H * 0.045
    cat = _caps(c.get("category") or c.get("kicker"))
    if cat:
        f = sans(int(H * 0.0115), 700)
        _tracked(d, (W / 2, y), cat, f, BURGUNDY, 0.16, "c")
        y += f.size * 2.4
    tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s), [int(H * k) for k in (0.042, 0.037, 0.033, 0.029)],
                  W - 2 * m, 3, report)
    y = _lines(d, tl, tf, m, W - 2 * m, y, BURGUNDY, 1.18)
    if c.get("body"):
        bf, bl = _fit(d, c["body"], lambda s: sans(s), [int(H * 0.017), int(H * 0.015)], W - 2 * m, 3, report)
        _lines(d, bl, bf, m, W - 2 * m, y + H * 0.015, "#5C4A44", 1.4)
    # the Link sticker "cliche.rs" goes in the free space below (added in the app); the address is small at the bottom
    _tracked(d, (W / 2, H * 0.86), "CLICHE.RS", sans(int(H * 0.0095), 700), BURGUNDY, 0.2, "c")
    return _png(img)


def reel(W: int, H: int, c: dict, photo: bytes, report: dict | None) -> bytes:
    """V01: photo over the whole frame, logo at the top, category and title low on the left, above the app's buttons."""
    img = _cover(photo, W, H)
    _shade(img, 0, int(H * 0.2), 110, 0)
    _shade(img, int(H * 0.5), H, 0, 215)
    logo(img, W / 2, H * 0.13, int(H * 0.026))
    d = ImageDraw.Draw(img)
    m = int(W * 0.09)
    tw = int(W * 0.72)   # the app's like/comment buttons sit on the right
    tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s), [int(H * k) for k in (0.042, 0.037, 0.033)], tw, 3, report)
    bottom = H * 0.84
    y = bottom - _block_height(tl, tf, 1.15)
    cat = _caps(c.get("category") or c.get("kicker"))
    if cat:
        f = sans(int(H * 0.0105), 700)
        _tracked(d, (m, y - f.size * 2.4), cat, f, WHITE, 0.16)
    _lines(d, tl, tf, m, tw, y, WHITE, 1.15, "l")
    return _png(img)


def tiktok(W: int, H: int, c: dict, photo: bytes, report: dict | None) -> bytes:
    """T01: burgundy (or ivory) band with the logo, the photo, a panel with text. Slide 1: category + italic title on
    burgundy; next slides: "01  Title" and a short text, ivory and burgundy in turn. TikTok's caption covers the
    bottom ~20 %, so the text ends above it."""
    page = int(c.get("page") or 1)
    dark = page == 1 or page % 2 == 1
    bg, fg, soft = (BURGUNDY, CREAM, "#E3D3CC") if dark else (IVORY, BURGUNDY, "#5C4A44")
    img = Image.new("RGB", (W, H), _rgb(bg))
    band = int(H * 0.11)
    logo(img, W / 2, band * 0.42, int(H * 0.022), BEIGE)
    ph0, ph1 = band, int(H * (0.5 if page == 1 else 0.44))
    img.paste(_cover(photo, W, ph1 - ph0), (0, ph0))
    d = ImageDraw.Draw(img)
    m = int(W * 0.1)
    y = ph1 + H * 0.045
    if page == 1:
        cat = _caps(c.get("kicker") or c.get("category"))
        if cat:
            f = sans(int(H * 0.0115), 700)
            _tracked(d, (W / 2, y), cat, f, BEIGE, 0.16, "c")
            y += f.size * 2.6
        tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s, italic=True), [int(H * k) for k in (0.042, 0.037, 0.032)],
                      W - 2 * m, 3, report)
        _lines(d, tl, tf, m, W - 2 * m, y, CREAM, 1.18)
    else:
        nf = serif(int(H * 0.03), italic=True)
        num = f"{page - 1:02d}"
        d.text((m, y), num, font=nf, fill=_rgb(fg))
        x = m + d.textlength(num, font=nf) + W * 0.035
        tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s), [int(H * 0.026), int(H * 0.023)], int(W - m - x), 2, report)
        y = _lines(d, tl, tf, x, W - m - x, y + (nf.size - tf.size) * 0.6, fg, 1.2, "l")
        if c.get("body"):
            bf, bl = _fit(d, c["body"], lambda s: sans(s), [int(H * 0.021), int(H * 0.019), int(H * 0.017)], W - 2 * m, 6, report)
            _lines(d, bl, bf, m, W - 2 * m, max(y, ph1 + H * 0.1) + H * 0.015, soft, 1.45, "l")
    _tracked(d, (W / 2, H * 0.78), "CLICHE.RS", sans(int(H * 0.009), 700), BEIGE if dark else BURGUNDY, 0.2, "c")
    return _png(img)


def link(W: int, H: int, c: dict, photo: bytes, report: dict | None) -> bytes:
    """L01 (Facebook / link image 1200x630): burgundy panel with logo, category and title, photo on the right."""
    img = Image.new("RGB", (W, H), _rgb(BURGUNDY))
    pw = int(W * 0.44)
    img.paste(_cover(photo, pw, H), (W - pw, 0))
    m = int(W * 0.045)
    logo(img, m, H * 0.1, int(H * 0.06), BEIGE, anchor="l")
    d = ImageDraw.Draw(img)
    tw = W - pw - 2 * m
    tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s), [int(H * k) for k in (0.085, 0.075, 0.066, 0.058)], tw, 3, report)
    th = _block_height(tl, tf, 1.15)
    cat = _caps(c.get("kicker") or c.get("category"))
    kf = sans(int(H * 0.024), 700)
    y = H * 0.56 - th / 2
    if cat:
        _tracked(d, (m, y - kf.size * 2.6), cat, kf, BEIGE, 0.16)
    _lines(d, tl, tf, m, tw, y, CREAM, 1.15, "l")
    _tracked(d, (m, H * 0.88), "CLICHE.RS", sans(int(H * 0.02), 700), BEIGE, 0.2)
    return _png(img)


def quote(W: int, H: int, c: dict, report: dict | None, *, light: bool = False) -> bytes:
    """F04 / S04 / Q02: a frame without a photo. Burgundy (or ivory), logo, category, italic text, CLICHE.RS."""
    bg, fg, acc = (IVORY, BURGUNDY, BURGUNDY) if light else (BURGUNDY, CREAM, BEIGE)
    img = Image.new("RGB", (W, H), _rgb(bg))
    tall = H / W > 1.5
    top = H * (0.075 if tall else 0.06)
    logo(img, W / 2, top, int(H * (0.024 if tall else 0.032)), BEIGE)
    d = ImageDraw.Draw(img)
    m = int(W * 0.13)
    tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s, italic=True),
                  [int(W * k) for k in (0.078, 0.068, 0.06, 0.052)], W - 2 * m, 5, report)
    bl, bf = [], None
    if c.get("body"):
        bf, bl = _fit(d, c["body"], lambda s: sans(s), [int(W * 0.03), int(W * 0.026)], W - 2 * m, 6, report)
    total = _block_height(tl, tf, 1.18) + (bf.size * 1.4 * len(bl) + W * 0.04 if bl else 0)
    y = H * 0.5 - total / 2
    cat = _caps(c.get("category") or c.get("kicker"))
    if cat:
        f = sans(int(W * 0.018), 700)
        _tracked(d, (W / 2, y - f.size * 3), cat, f, acc, 0.16, "c")
    y = _lines(d, tl, tf, m, W - 2 * m, y, fg, 1.18)
    if bl:
        _lines(d, bl, bf, m, W - 2 * m, y + W * 0.03, fg, 1.4)
    _tracked(d, (W / 2, H * (0.86 if tall else 0.92)), "CLICHE.RS", sans(int(W * 0.016), 700), acc, 0.2, "c")
    return _png(img)


def sign(W: int, H: int, c: dict, report: dict | None) -> bytes:
    """H01 (4:5, ivory) / H02 (9:16, burgundy): category on top, zodiac symbol on a blush tile, the sign names in
    italics, the text, the logo. The first card of a carousel (no sign) is the H03 cover: burgundy, three symbols."""
    tall = H / W > 1.5
    cover = not c.get("body")
    dark = tall or cover
    bg, fg, soft, acc = (BURGUNDY, CREAM, "#E3D3CC", BEIGE) if dark else (IVORY, BURGUNDY, "#4A3B36", BURGUNDY)
    img = Image.new("RGB", (W, H), _rgb(bg))
    d = ImageDraw.Draw(img)
    m = int(W * 0.1)
    y = H * (0.07 if not tall else 0.08)
    if tall:   # Story: the block sits in the middle of the frame, the logo above it
        logo(img, W / 2, y, int(H * 0.022), BEIGE)
        y = H * 0.3
    elif dark:
        y = logo(img, W / 2, y, int(H * (0.03 if not tall else 0.02)), BEIGE) + H * 0.025
    cat = _caps(c.get("kicker") or c.get("category") or "HOROSKOP")
    f = sans(int(H * (0.0135 if not tall else 0.0095)), 700)
    _tracked(d, (W / 2, y), cat, f, acc, 0.16, "c")
    y += f.size * 2.8
    signs = [s for s in (c.get("signs") or ([c["sign"]] if c.get("sign") else [])) if s in SIGN_GLYPHS]
    if not signs and cover:
        signs = ["ovan", "bik", "blizanci"]   # cover: three symbols, like the review's "Svih 12 znakova"
    n = len(signs[:3])
    tile = int(min(W * 0.62 / n if n > 1 else W * 0.42, H * (0.2 if cover or n == 1 else 0.15))) if n else 0
    tiles_h = tile + H * 0.035 if n else 0
    tf, tl = _fit(d, c.get("title", ""), lambda s: serif(s, italic=not cover),
                  [int(H * k) for k in ((0.05, 0.044, 0.038) if not tall else (0.036, 0.032, 0.028))], W - 2 * m, 3, report)
    title_h = _block_height(tl, tf, 1.15)
    bottom = H * (0.86 if dark else 0.84)
    bl: list[str] = []
    bf = sans(int(H * 0.02))
    if c.get("body"):
        sizes = [int(H * k) for k in ((0.024, 0.021, 0.019, 0.017) if not tall else (0.016, 0.014))]
        for sz in sizes:
            bf = sans(sz)
            bl = []
            for para in (p for p in c["body"].split("\n\n") if p.strip()):
                bl += ([""] if bl else []) + _wrap(d, para, bf, W - 2 * m)
            if y + tiles_h + title_h + H * 0.025 + bf.size * 1.4 * len(bl) <= bottom:
                break
        else:
            if report is not None:
                report["overflow"] = True
    body_h = H * 0.025 + bf.size * 1.4 * len(bl) if bl else 0
    # the whole block sits in the middle of the free space under the heading
    y = max(y, y + (bottom - y - (tiles_h + title_h + body_h)) / 2)
    if n:
        gap = int(W * 0.012)
        x = (W - (tile * n + gap * (n - 1))) / 2
        gf = _font("DejaVuSans.ttf", "DejaVuSans.ttf", int(tile * 0.62))
        for s in signs[:3]:
            d.rectangle([x, y, x + tile, y + tile], fill=_rgb(BLUSH))
            g = SIGN_GLYPHS[s]
            l, t, r, b = d.textbbox((0, 0), g, font=gf)
            d.text((x + (tile - (r - l)) / 2 - l, y + (tile - (b - t)) / 2 - t), g, font=gf, fill=_rgb(BURGUNDY))
            x += tile + gap
        y += tiles_h
    y = _lines(d, tl, tf, m, W - 2 * m, y, fg, 1.15)
    yy = y + H * 0.025 - tf.size * 0.15
    for ln in bl:
        if yy + bf.size > bottom:
            if report is not None:
                report["overflow"] = True
            break
        d.text((m + (W - 2 * m - d.textlength(ln, font=bf)) / 2, yy), ln, font=bf, fill=_rgb(soft))
        yy += bf.size * 1.4
    if not dark:
        logo(img, W / 2, H * 0.9, int(H * 0.026), BEIGE)
    if tall:
        _tracked(d, (W / 2, H * 0.86), "CLICHE.RS", sans(int(H * 0.0095), 700), BEIGE, 0.2, "c")
    if c.get("total"):
        pf = sans(int(H * (0.012 if not tall else 0.008)), 700)
        _tracked(d, (W - m, H * 0.95), f"{int(c.get('page') or 1):02d} / {int(c['total']):02d}", pf, acc, 0.16, "r")
    return _png(img)


def render(template: dict, content: dict, photo: bytes | None, report: dict | None) -> bytes:
    W, H = template["width"], template["height"]
    fmt = (template.get("layout") or {}).get("format")
    c = dict(content)
    if fmt == "sign":
        return sign(W, H, c, report)
    if photo is None:   # a frame without a photo is a burgundy text card, never an empty photo frame
        return quote(W, H, c, report)
    draw = {"feed": feed, "story": story, "reel": reel, "tiktok": tiktok, "link": link}.get(fmt, feed)
    return draw(W, H, c, photo, report)
