"""Programmatic template renderer (Pillow). The free fallback where Canva cannot be used:
renders every channel format from the layouts stored in design_templates."""
import hashlib
import io
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..config import get_settings

PALETTES = {
    "ivory": {"bg": "#FAF7F2", "fg": "#111111", "accent": "#B89B6A", "muted": "#6B6359"},
    "noir": {"bg": "#111111", "fg": "#FAF7F2", "accent": "#B89B6A", "muted": "#A89F93"},
    "champagne": {"bg": "#E9DFCF", "fg": "#111111", "accent": "#7A6440", "muted": "#5E5546"},
    "blush": {"bg": "#F3E4DF", "fg": "#1A1414", "accent": "#A0715F", "muted": "#6E5852"},
    "sage": {"bg": "#E3E7DD", "fg": "#141A14", "accent": "#6F7F5E", "muted": "#58604F"},
}
ZODIAC_GLYPHS = {"ovan": "♈", "bik": "♉", "blizanci": "♊", "rak": "♋", "lav": "♌", "devica": "♍", "vaga": "♎",
                 "skorpija": "♏", "strelac": "♐", "jarac": "♑", "vodolija": "♒", "ribe": "♓"}

_SERIF_CANDIDATES = ["PlayfairDisplay*.ttf", "Cormorant*.ttf", "*Serif*.ttf", "*serif*.otf"]
_SYS_SERIF = ["/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"]
_SYS_SANS = ["/usr/share/fonts/opentype/inter/Inter-Medium.otf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"]
_SYMBOL = ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
_WEIGHT = {"serif": 600, "sans": 500}


def _find(cands: list[str], sys: list[str]) -> str | None:
    d = get_settings().fonts_dir
    if d.exists():
        for pat in cands:
            hits = sorted(d.glob(pat))
            if hits:
                return str(hits[0])
    return next((p for p in sys if Path(p).exists()), None)


def font(kind: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont:
    path = _find(_SERIF_CANDIDATES, _SYS_SERIF) if kind == "serif" else \
        _find(["Inter*.ttf", "Inter*.otf"], _SYS_SANS) if kind == "sans" else _find(["DejaVuSans.ttf"], _SYMBOL)
    if not path:
        return ImageFont.load_default(size)
    f = ImageFont.truetype(path, size)
    try:  # variable brand fonts (Cormorant Garamond, Inter): pick the brand weight
        axes = f.get_variation_axes()
        f.set_variation_by_axes([weight or _WEIGHT.get(kind, 400) if a["name"] in (b"Weight", "Weight") else
                                 min(max(size, a["minimum"]), a["maximum"]) for a in axes])
    except (OSError, AttributeError):
        pass
    return f


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore


def _wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if draw.textlength(t, font=f) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def placeholder_photo(seed_text: str, w: int, h: int) -> bytes:
    """Soft abstract editorial backdrop used in test mode instead of a paid AI image."""
    rnd = random.Random(int(hashlib.md5(seed_text.encode()).hexdigest(), 16))
    pal = list(PALETTES.values())[rnd.randrange(len(PALETTES))]
    img = Image.new("RGB", (w, h), _hex(pal["bg"]))
    d = ImageDraw.Draw(img)
    for _ in range(7):
        r = rnd.randint(min(w, h) // 6, min(w, h) // 2)
        x, y = rnd.randint(-r // 2, w), rnd.randint(-r // 2, h)
        col = _hex(rnd.choice([pal["accent"], pal["muted"], "#FFFFFF", "#D9CBB4"]))
        d.ellipse([x - r, y - r, x + r, y + r], fill=col)
    img = img.filter(ImageFilter.GaussianBlur(radius=min(w, h) // 10))
    d = ImageDraw.Draw(img)
    d.text((24, h - 48), "TEST VIZUAL — bez AI troška", font=font("sans", max(14, w // 50)), fill=_hex(pal["fg"]))
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def _cover(photo: Image.Image, w: int, h: int) -> Image.Image:
    pw, ph = photo.size
    scale = max(w / pw, h / ph)
    photo = photo.resize((int(pw * scale) + 1, int(ph * scale) + 1), Image.LANCZOS)
    left, top = (photo.width - w) // 2, (photo.height - h) // 2
    return photo.crop((left, top, left + w, top + h))


def _render_full_bleed(W: int, H: int, L: dict, content: dict, photo: bytes | None, report: dict | None) -> bytes:
    """The owner's "Cliche Tik Tok" look (Canva, folder "Cliché Studio šabloni"): photo over the whole screen, small
    cliché. logo on top, headline in white capitals and the category in bold white under it. A slide without a photo
    is black, like that design's text page. The text block ends where TikTok's own caption starts (bottom ~20 %)."""
    if photo:
        img = _cover(Image.open(io.BytesIO(photo)).convert("RGB"), W, H)
        shade = Image.new("L", (1, 256))
        for y in range(256):  # darker towards the bottom, so white text reads on any photo
            shade.putpixel((0, y), int(max(0, (y / 255 - 0.45) / 0.55) * 150))
        img.paste(Image.new("RGB", (W, H), (0, 0, 0)), (0, 0), shade.resize((W, H)))
    else:
        img = Image.new("RGB", (W, H), (0, 0, 0))
    d = ImageDraw.Draw(img)
    white, soft = (255, 255, 255), (235, 230, 222)
    lf = font("serif", int(H * 0.034))
    logo = "cliché."
    d.text(((W - d.textlength(logo, font=lf)) / 2, int(H * 0.045)), logo, font=lf, fill=_hex("#D9C7A6"))
    ta = L.get("text_area") or [0.1, 0.5, 0.9, 0.79]
    x0, x1, top, bottom = int(ta[0] * W), int(ta[2] * W), int(ta[1] * H), int(ta[3] * H)
    tw = x1 - x0
    tf, bf, kf = font("sans", int(H * L.get("title_size", 0.034))), font("sans", int(H * L.get("body_size", 0.024))), \
        font("sans", int(H * L.get("kicker_size", 0.03)), weight=700)
    blocks: list[tuple[list[str], ImageFont.FreeTypeFont, tuple, float]] = []
    if content.get("title"):
        blocks.append((_wrap(d, content["title"].upper(), tf, tw)[:5], tf, white, 1.12))
    if content.get("body"):
        blocks.append((_wrap(d, content["body"], bf, tw)[:6], bf, soft, 1.35))
    if content.get("kicker"):
        blocks.append((_wrap(d, content["kicker"].upper(), kf, tw)[:1], kf, white, 1.2))
    gap = int(H * 0.022)
    height = sum(int(f.size * g) * len(ls) for ls, f, _, g in blocks) + gap * max(0, len(blocks) - 1)
    y = max(top, bottom - height)
    if report is not None and bottom - height < top:
        report["overflow"] = True
    for ls, f, col, g in blocks:
        for ln in ls:
            if y + f.size > bottom:
                if report is not None:
                    report["overflow"] = True
                break
            d.text((x0 + (tw - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=col)
            y += int(f.size * g)
        y += gap
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=6)
    return buf.getvalue()


LIGHT = "#FAF7F2"
BRAND_BEIGE = "#C7B299"  # logo and feed category colour in the owner's Canva designs
STORY_LINK = "cliche.rs"
STORY_BIO = "Link u bio"


def _logo_file() -> Path | None:
    """The real Cliché logo, if the owner put it in brand/ (transparent PNG); otherwise the wordmark is drawn."""
    brand = get_settings().fonts_dir.parent
    # The bundled image is the exact logo layer used in the approved Canva master.
    for name in ("logo.webp", "logo.png"):
        p = brand / name
        if p.is_file():
            return p
    return None


def _draw_logo(img: Image.Image, cx: float, top: int, height: int, color: str) -> int:
    """Draws the Cliché logo centred on cx with its top at `top`; returns its bottom edge."""
    f = _logo_file()
    if f:
        mark = Image.open(f).convert("RGBA")
        # The master asset has transparent padding; size the visible logo, not its canvas.
        bounds = mark.getchannel("A").getbbox()
        if not bounds:
            raise ValueError("Originalni Cliché logo nema vidljiv sadržaj.")
        mark = mark.crop(bounds)
        w = max(1, int(mark.width * height / mark.height))
        mark = mark.resize((w, height), Image.LANCZOS)
        solid = Image.new("RGBA", mark.size, _hex(color) + (255,))
        img.paste(solid, (int(cx - w / 2), top), mark.getchannel("A"))
        return top + height
    d = ImageDraw.Draw(img)  # stand-in wordmark in the brand serif, lower case like the logo
    lf = font("serif", int(height * 1.7))
    logo = "cliché."
    l, t, r, b = d.textbbox((0, 0), logo, font=lf)
    d.text((cx - (r - l) / 2 - l, top - t), logo, font=lf, fill=_hex(color))
    return top + (b - t)


def _shade(img: Image.Image, y0: float, y1: float, top_alpha: int, bottom_alpha: int) -> None:
    """Vertical dark gradient between y0 and y1 (fractions of the height) so light text stays readable on a photo."""
    W, H = img.size
    a0, a1 = int(y0 * H), int(y1 * H)
    if a1 <= a0:
        return
    col = Image.linear_gradient("L").resize((1, a1 - a0))
    if top_alpha > bottom_alpha:
        col = col.transpose(Image.FLIP_TOP_BOTTOM)
    lo, hi = min(top_alpha, bottom_alpha), max(top_alpha, bottom_alpha)
    mask = col.point(lambda v: lo + (hi - lo) * v // 255).resize((W, a1 - a0))
    img.paste(Image.new("RGB", (W, a1 - a0), (10, 8, 6)), (0, a0), mask)


def _render_ig(template: dict, content: dict, photo: bytes | None, report: dict | None) -> bytes:
    """Instagram formats (owner's rules, 2026-12-14):
    - feed (post, carousel, horoscope card): Cliché logo at the top, category at the bottom of every image;
    - Reel / short video cover: logo at the top, the article title at the bottom;
    - Story: logo at the top; category, title, cliche.rs and „Link u bio" at the bottom.
    Everything stays inside Instagram's safe zone (profile/grid crops and the app's own buttons)."""
    W, H = template["width"], template["height"]
    L = template.get("layout") or {}
    pal = PALETTES.get(content.get("palette") or "ivory", PALETTES["ivory"])
    bottom = L.get("bottom", "category")
    on_photo = bool(L.get("photo", True)) and photo is not None
    img = Image.new("RGB", (W, H), _hex(pal["bg"]))
    if on_photo:
        img.paste(_cover(Image.open(io.BytesIO(photo)).convert("RGB"), W, H), (0, 0))
        _shade(img, 0, 0.24, 120, 0)
        _shade(img, 0.42 if bottom != "category" else 0.7, 1, 0, 200)
    fg = LIGHT if on_photo else pal["fg"]
    accent = BRAND_BEIGE if on_photo and bottom == "category" else LIGHT if on_photo else pal["accent"]
    muted = "#E8E1D6" if on_photo else pal["muted"]
    d = ImageDraw.Draw(img)
    safe_top, safe_bottom = L.get("safe", [0.05, 0.95])
    m = int(W * 0.08)
    tw = W - 2 * m
    category = (content.get("category") or content.get("kicker") or "").strip()
    title = (content.get("title") or "").strip()

    def lines(text: str, f, width: int = tw) -> list[str]:
        return _wrap(d, text, f, width)

    def centred(ln: str, f, y: int, fill: str) -> None:
        d.text(((W - d.textlength(ln, font=f)) / 2, y), ln, font=f, fill=_hex(fill))

    logo_h = int(H * L.get("logo_size", 0.034))
    logo_bottom = _draw_logo(img, W / 2, int(H * safe_top), logo_h, BRAND_BEIGE if on_photo else fg)
    d = ImageDraw.Draw(img)
    label = content.get("label") or L.get("label")
    if label:
        sf = font("sans", int(H * 0.018))
        lw = d.textlength(label, font=sf)
        ly = logo_bottom + int(H * 0.015)
        d.rectangle([(W - lw) / 2 - 12, ly, (W + lw) / 2 + 12, ly + sf.size + 14], fill=_hex(fg))
        d.text(((W - lw) / 2, ly + 7), label, font=sf, fill=_hex(pal["bg"] if not on_photo else "#111111"))

    # ---- bottom block, built upwards from the safe bottom edge
    y_end = int(H * safe_bottom)
    blocks: list[tuple[list[str], ImageFont.FreeTypeFont, str, float]] = []
    kf = font("sans", int(H * L.get("kicker_size", 0.024)))
    spaced = " ".join(category.upper()) if category else ""
    if bottom == "category":
        if spaced:
            blocks.append(([spaced], kf, accent, 1.0))
    elif bottom == "title":
        tf = font("serif", int(H * L.get("title_size", 0.05)))
        tl = lines(title, tf)[:4]
        if len(lines(title, tf)) > 4 and report is not None:
            report["overflow"] = True
        blocks.append((tl, tf, fg, 1.12))
    elif bottom == "story":
        tf = font("serif", int(H * L.get("title_size", 0.042)))
        if spaced:
            blocks.append(([spaced], kf, accent, 1.0))
        tl = lines(title, tf)
        if len(tl) > 5 and report is not None:
            report["overflow"] = True
        blocks.append((tl[:5], tf, fg, 1.12))
        if content.get("body"):
            bf = font("sans", int(H * L.get("body_size", 0.022)))
            bl = lines(content["body"], bf)
            if len(bl) > 3 and report is not None:
                report["overflow"] = True
            blocks.append((bl[:3], bf, muted, 1.35))
        lf = font("sans", int(H * 0.024))
        blocks.append(([content.get("link_text") or STORY_LINK], lf, fg, 1.0))
        blocks.append((["↑  " + (content.get("bio_text") or STORY_BIO).upper()], font("sans", int(H * 0.017)), accent, 1.0))
    gap = int(H * 0.018)
    extra = {len(blocks) - 2: int(H * 0.03)} if bottom == "story" else {}  # more air before cliche.rs
    heights = [int(f.size * lh) * (len(ls) - 1) + f.size for ls, f, _, lh in blocks]
    y = y_end - sum(heights) - gap * max(0, len(blocks) - 1) - sum(extra.values())
    bottom_top = y
    for i, ((ls, f, fill, lh), h) in enumerate(zip(blocks, heights)):
        y += extra.get(i, 0)
        for j, ln in enumerate(ls):
            centred(ln, f, y + int(f.size * lh) * j, fill)
        y += h + gap

    # ---- middle: text slides (carousel / horoscope) or a title card when the post has no photo
    middle_title = title if (not on_photo and bottom == "category") else ""
    body = content.get("body") if bottom == "category" else None
    if middle_title or body or (L.get("zodiac_glyph") and content.get("sign")):
        x0 = m
        top_lim, bot_lim = logo_bottom + int(H * 0.08), bottom_top - int(H * 0.05)
        parts: list[tuple[list[str], ImageFont.FreeTypeFont, str, float, int]] = []
        if L.get("zodiac_glyph") and content.get("sign"):
            g = font("symbol", int(H * 0.08))
            parts.append(([ZODIAC_GLYPHS.get(content["sign"], "✦")], g, pal["accent"], 1.3, int(H * 0.01)))
        if middle_title:
            tf = font("serif", int(H * L.get("title_size", 0.06)))
            parts.append((lines(middle_title, tf), tf, fg, 1.15, int(H * 0.025)))
        if body:
            bf = font("sans", int(H * L.get("body_size", 0.032)))
            bl: list[str] = []
            for para in (p for p in body.split("\n\n") if p.strip()):
                if bl:
                    bl.append("")
                bl += lines(para, bf)
            parts.append((bl, bf, muted, 1.45, 0))
        need = sum(int(f.size * lh) * len(ls) + after for ls, f, _, lh, after in parts)
        y = max(top_lim, top_lim + (bot_lim - top_lim - need) // 2)
        align_left = L.get("align") == "left"
        for ls, f, fill, lh, after in parts:
            for ln in ls:
                if y + f.size > bot_lim:
                    if report is not None:
                        report["overflow"] = True
                    break
                if align_left:
                    d.text((x0, y), ln, font=f, fill=_hex(fill))
                else:
                    centred(ln, f, y, fill)
                y += int(f.size * lh)
            y += after
    if L.get("page_numbers") and content.get("total"):
        pf = font("sans", int(H * 0.02))
        t = f"{content.get('page', 1)} / {content['total']}"
        d.text((W - m - d.textlength(t, font=pf), int(H * safe_bottom) - pf.size), t, font=pf, fill=_hex(muted))
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=6)
    return buf.getvalue()


def render(template: dict, content: dict, photo: bytes | None = None, report: dict | None = None) -> bytes:
    """content: kicker, title, body, palette, page, total, sign, label (+ category on Instagram formats).
    Body paragraphs are split on blank lines. report (optional dict) gets overflow=True when some text did not fit."""
    W, H = template["width"], template["height"]
    L = template.get("layout") or {}
    if L.get("full_bleed"):
        return _render_full_bleed(W, H, L, content, photo, report)
    if L.get("style") == "ig":
        return _render_ig(template, content, photo, report)
    pal = PALETTES.get(content.get("palette") or "ivory", PALETTES["ivory"])
    img = Image.new("RGB", (W, H), _hex(pal["bg"]))
    d = ImageDraw.Draw(img)
    m = int(min(W, H) * L.get("margin", 0.07))

    ia = L.get("image_area")
    if ia:
        box = (int(ia[0] * W), int(ia[1] * H), int(ia[2] * W), int(ia[3] * H))
        src = Image.open(io.BytesIO(photo or placeholder_photo(content.get("title", ""), box[2] - box[0], box[3] - box[1]))).convert("RGB")
        img.paste(_cover(src, box[2] - box[0], box[3] - box[1]), box[:2])

    ta = L.get("text_area") or [0.08, 0.1, 0.92, 0.9]
    x0, y0, x1, y1 = int(ta[0] * W), int(ta[1] * H), int(ta[2] * W), int(ta[3] * H)
    tw = x1 - x0
    center = L.get("align") == "center"
    y = y0
    drawing = True

    def line(text: str, f, fill, gap: float = 1.25) -> None:
        nonlocal y
        for ln in _wrap(d, text, f, tw):
            if y + f.size > y1:
                if report is not None and drawing:
                    report["overflow"] = True
                return
            if drawing:
                x = x0 + (tw - d.textlength(ln, font=f)) / 2 if center else x0
                d.text((x, y), ln, font=f, fill=fill)
            y += int(f.size * gap)

    def kicker_line(text: str, f, fill) -> None:
        """Letter-spaced kicker; words keep a visible gap (_wrap would collapse it into a letter space)."""
        nonlocal y
        spaced = "   ".join(" ".join(w) for w in text.upper().split())
        if d.textlength(spaced, font=f) > tw:
            line(" ".join(text.upper()), f, fill, 1.6)
            return
        if y + f.size > y1:
            if report is not None and drawing:
                report["overflow"] = True
            return
        if drawing:
            d.text((x0 + (tw - d.textlength(spaced, font=f)) / 2 if center else x0, y), spaced, font=f, fill=fill)
        y += int(f.size * 1.6)

    def text_block() -> None:
        nonlocal y
        if L.get("zodiac_glyph") and content.get("sign"):
            g = font("symbol", int(H * 0.09))
            glyph = ZODIAC_GLYPHS.get(content["sign"], "✦")
            if drawing:
                d.text((x0 + (tw - d.textlength(glyph, font=g)) / 2 if center else x0, y), glyph, font=g, fill=_hex(pal["accent"]))
            y += int(H * 0.12)
        if content.get("kicker"):
            kicker_line(content["kicker"], font("sans", int(H * L.get("kicker_size", 0.03))), _hex(pal["accent"]))
            y += int(H * 0.01)
        if content.get("title"):
            line(content["title"], font("serif", int(H * L.get("title_size", 0.06))), _hex(pal["fg"]), 1.15)
        if content.get("body"):
            y += int(H * 0.02)
            bf = font("sans", int(H * L.get("body_size", 0.032)))
            for i, para in enumerate(p for p in content["body"].split("\n\n") if p.strip()):
                if i:
                    y += int(bf.size * 0.8)
                line(para, bf, _hex(pal["muted"]), 1.45)

    if L.get("valign") == "center":   # measure first, then draw the block centred in its text area
        drawing = False
        text_block()
        used = y - y0
        y, drawing = y0 + max(0, (y1 - y0 - used) // 2), True
    text_block()

    if L.get("logo", True):
        lf = font("serif", int(min(W, H) * 0.035))
        logo = "C L I C H É"
        lx = W - m - d.textlength(logo, font=lf) if not center else (W - d.textlength(logo, font=lf)) / 2
        ly = H - m - lf.size if not ia or ia[3] < 0.95 else m
        if ia and ia[0] == 0 and ia[2] < 1:  # web layout: logo on the text side
            lx, ly = x0, H - m - lf.size
        d.text((lx, ly), logo, font=lf, fill=_hex(pal["fg"]))
    if L.get("page_numbers") and content.get("total"):
        pf = font("sans", int(H * 0.022))
        d.text((x0, H - m - pf.size), f"{content.get('page', 1)} / {content['total']}", font=pf, fill=_hex(pal["muted"]))
    if L.get("swipe_hint"):
        sf = font("sans", int(H * 0.022))
        hint = L["swipe_hint"]
        hy = H - m - int(min(W, H) * 0.035) - sf.size - int(H * 0.025)   # above the logo, never overlapping it
        d.text(((W - d.textlength(hint, font=sf)) / 2, hy), hint, font=sf, fill=_hex(pal["accent"]))
    label = content.get("label") or L.get("label")
    if label:
        sf = font("sans", int(H * 0.02))
        d.rectangle([m, m, m + d.textlength(label, font=sf) + 24, m + sf.size + 16], fill=_hex(pal["fg"]))
        d.text((m + 12, m + 8), label, font=sf, fill=_hex(pal["bg"]))
    buf = io.BytesIO()
    img.save(buf, "PNG", compress_level=6)
    return buf.getvalue()
