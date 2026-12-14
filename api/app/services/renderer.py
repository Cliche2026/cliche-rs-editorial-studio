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


def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    path = _find(_SERIF_CANDIDATES, _SYS_SERIF) if kind == "serif" else \
        _find(["Inter*.ttf", "Inter*.otf"], _SYS_SANS) if kind == "sans" else _find(["DejaVuSans.ttf"], _SYMBOL)
    if not path:
        return ImageFont.load_default(size)
    f = ImageFont.truetype(path, size)
    try:  # variable brand fonts (Cormorant Garamond, Inter): pick the brand weight
        axes = f.get_variation_axes()
        f.set_variation_by_axes([_WEIGHT.get(kind, 400) if a["name"] in (b"Weight", "Weight") else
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


def render(template: dict, content: dict, photo: bytes | None = None, report: dict | None = None) -> bytes:
    """content: kicker, title, body, palette, page, total, sign, label. Body paragraphs are split on blank lines.
    report (optional dict) gets overflow=True when some text did not fit the text area."""
    W, H = template["width"], template["height"]
    L = template.get("layout") or {}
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

    def line(text: str, f, fill, gap: float = 1.25) -> None:
        nonlocal y
        for ln in _wrap(d, text, f, tw):
            if y + f.size > y1:
                if report is not None:
                    report["overflow"] = True
                return
            x = x0 + (tw - d.textlength(ln, font=f)) / 2 if center else x0
            d.text((x, y), ln, font=f, fill=fill)
            y += int(f.size * gap)

    if L.get("zodiac_glyph") and content.get("sign"):
        g = font("symbol", int(H * 0.09))
        glyph = ZODIAC_GLYPHS.get(content["sign"], "✦")
        d.text((x0 + (tw - d.textlength(glyph, font=g)) / 2 if center else x0, y), glyph, font=g, fill=_hex(pal["accent"]))
        y += int(H * 0.12)
    if content.get("kicker"):
        line(" ".join(content["kicker"].upper()), font("sans", int(H * L.get("kicker_size", 0.03))), _hex(pal["accent"]), 1.6)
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

    if L.get("logo", True):
        lf = font("serif", int(min(W, H) * 0.035))
        logo = "C L I C H É"
        lx = W - m - d.textlength(logo, font=lf) if not center else (W - d.textlength(logo, font=lf)) / 2
        ly = H - m - lf.size if not ia or ia[3] < 0.95 else m
        if ia and ia[0] == 0 and ia[2] < 1:  # web layout: logo on the text side
            lx, ly = x0, H - m - lf.size
        if L.get("logo_at"):  # fixed place (TikTok: inside the area the app's own buttons and caption leave free)
            ly = int(L["logo_at"][1] * H)
            lx = (L["logo_at"][0] * W - d.textlength(logo, font=lf) / 2) if center else int(L["logo_at"][0] * W)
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
