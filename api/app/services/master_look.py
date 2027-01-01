"""Photo preparation for the Cliché master templates, and the Studio's own drawing of the same layouts.

Owner's visual rules (2026-12-24): photo or video over the whole format, no frame; small original Cliché logo; palette
burgundy #4A292D, champagne #C7B299, ivory #FAF7F2; typography of the approved Canva templates; the photo is chosen
and cropped so the title, category and logo stay readable — a discreet gradient only where needed, never aggressive
effects. The portal cover is a separate rule: a clean photo, no text, logo or collage (clean_cover).

render_local() draws the masters' layout with Pillow. It is used when Canva is not live (test mode), when a
photo's rights do not allow sending it to Canva, or when the Canva limit for the day is reached — the post then still
has its visual, labelled as drawn by the Studio.
"""
import io

from PIL import Image, ImageDraw, ImageOps, ImageStat

from . import renderer
from .canva_masters import MASTERS, PALETTE

MAX_SCRIM = 150          # strongest darkening at the very bottom (of 255): discreet, the photo stays a photo
BUSY_STD = 0.20          # luminance spread in the text zone above which white text needs help


def _open(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data))
    im = ImageOps.exif_transpose(im)
    return im.convert("RGB")


def cover_crop(im: Image.Image, w: int, h: int, focus_y: float = 0.4) -> Image.Image:
    """Fills w×h without a frame: scale to cover, crop the overflow. Vertically the crop keeps the upper-middle part
    (faces and products sit there), leaving the calmer lower part for the text."""
    s = max(w / im.width, h / im.height)
    nw, nh = max(w, round(im.width * s)), max(h, round(im.height * s))
    im = im.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = min(max(0, round((nh - h) * focus_y)), nh - h)
    return im.crop((left, top, left + w, top + h))


MIN_CONTRAST = 3.0       # WCAG AA for large text (titles from 24 px): white text against the brighter part of the zone


def _linear(v: float) -> float:
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def readability(im: Image.Image, zone: tuple[float, float], x: tuple[float, float] = (0.0, 1.0)) -> dict:
    """How well white text reads where the text really sits (rows `zone`, columns `x`): mean luminance, spread, and the
    contrast of white against the brighter quarter of the zone (75th percentile), which the text must beat."""
    y0, y1 = int(im.height * zone[0]), int(im.height * zone[1])
    x0, x1 = int(im.width * x[0]), int(im.width * x[1])
    g = im.crop((x0, y0, x1, y1)).convert("L")
    st = ImageStat.Stat(g)
    mean, std = st.mean[0] / 255, st.stddev[0] / 255
    hist, total, acc, p75 = g.histogram(), g.width * g.height, 0, 255
    for i, n in enumerate(hist):
        acc += n
        if acc >= total * 0.75:
            p75 = i
            break
    contrast = 1.05 / (_linear(p75 / 255) + 0.05)
    need = max(0.0, min(1.0, (mean - 0.35) / 0.4 + max(0.0, std - BUSY_STD) * 2))
    if contrast < MIN_CONTRAST:
        need = max(need, 0.5)
    return {"mean": round(mean, 3), "spread": round(std, 3), "contrast": round(contrast, 2), "scrim": round(need, 2)}


def _scrim(im: Image.Image, start: float, strength: float, full: float | None = None) -> Image.Image:
    """Discreet vertical gradient from transparent (at `start`) to MAX_SCRIM×strength, reached at `full` (by default
    the bottom) and held below it, so text in the middle of a tall format gets the same help as text at the bottom."""
    if strength <= 0:
        return im
    h, w = im.height, im.width
    y0 = int(h * start)
    mask = Image.new("L", (1, h), 0)
    peak = int(MAX_SCRIM * strength)
    y1 = int(h * full) if full else h
    for y in range(y0, h):
        t = min(1.0, (y - y0) / max(1, y1 - y0))
        mask.putpixel((0, y), int(peak * (t ** 1.4)))
    mask = mask.resize((w, h))
    dark = Image.new("RGB", (w, h), (12, 10, 10))
    return Image.composite(dark, im, mask)


def prepare_photo(data: bytes, key: str, *, image_field: str = "IMAGE") -> tuple[bytes, dict]:
    """Crops a photo to its master's size and adds the discreet gradient only when the text zone needs it.
    Returns JPEG bytes and a report (kept with the visual) of what was done."""
    m = MASTERS[key]
    w, h = m["size"]
    im = cover_crop(_open(data), w, h)
    zone, x = m["text_zone"], m.get("text_x", (0.1, 0.9))
    # Owner-approved lower Story placement applies to TikTok still photos, not MP4.
    if key == "tiktok_cover":
        zone, x = (0.70, 0.87), (0.12, 0.88)
    rep = readability(im, zone, x)
    if rep["scrim"] > 0:   # the lightest gradient that makes white text readable, up to the discreet maximum
        base, strength = im, rep["scrim"]
        while True:
            im = _scrim(base, max(0.0, zone[0] - 0.18), strength, full=min(1.0, zone[0] + 0.03))
            after = readability(im, zone, x)
            if after["contrast"] >= MIN_CONTRAST and after["spread"] <= BUSY_STD * 1.5 or strength >= 1.0:
                break
            strength = min(1.0, strength + 0.25)
        rep.update(after=after, applied=round(strength, 2))
    rep["readable"] = (rep.get("after") or rep)["contrast"] >= MIN_CONTRAST
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue(), {"field": image_field, "crop": f"{w}x{h}", **rep}


def clean_cover(data: bytes, w: int = 1600, h: int = 900) -> bytes:
    """Portal cover (owner 2026-12-22 and 2026-12-24): the photo alone over the whole 16:9 frame — no panel, title,
    category, logo or collage."""
    im = cover_crop(_open(data), w, h, focus_y=0.45)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=92)
    return buf.getvalue()


# Pixel rectangles based on the approved 1080px Canva masters. Category is an independent
# anchored element, never moved down by the title. Vertical app covers keep the safe area above controls.
LAYOUT_VERSION = "measured-title-v2"
LAYOUTS = {
    "ig_post": ((160, 980, 920, 1175), (90, 1200, 990, 1245), 72, 28),
    "sponsored_ig": ((160, 980, 920, 1175), (90, 1200, 990, 1245), 72, 28),
    "ig_carousel": ((120, 890, 960, 1110), (90, 1135, 990, 1180), 80, 28),
    "ig_story": ((100, 1350, 980, 1580), (90, 1605, 990, 1655), 88, 32),
    "ig_reel_cover": ((130, 930, 950, 1155), (130, 1180, 950, 1240), 80, 32),
    "tiktok_cover": ((130, 1350, 950, 1580), (130, 1605, 950, 1655), 88, 32),
}
WHITE = "#FFFFFF"


def fit_text(d, text, box, kind, maximum, minimum, *, weight=None, spacing=1.15):
    """Measure actual font glyph bounds, not character counts. Do not truncate or overlap;
    if the full text cannot fit at the readable minimum, refuse the render."""
    x0, y0, x1, y1 = box
    for size in range(maximum, minimum - 1, -1):
        f = renderer.font(kind, size, weight=weight)
        lines = renderer._wrap(d, text, f, x1 - x0)
        if not lines:
            return f, [], size, 0
        bounds = [d.textbbox((0, 0), line, font=f) for line in lines]
        step = max(round(size * spacing), max(b[3]-b[1] for b in bounds))
        height = (len(lines)-1)*step + max(b[3]-b[1] for b in bounds)
        if height <= y1-y0 and all(b[2]-b[0] <= x1-x0 for b in bounds):
            return f, list(zip(lines, bounds)), step, height
    raise ValueError("Pun tekst ne staje u predviđeno polje šablona.")


def _draw_fit(d, text, box, kind, maximum, minimum, *, weight=None, spacing=1.15, fill=WHITE):
    x0, y0, x1, y1 = box
    f, lines, step, height = fit_text(d, text, box, kind, maximum, minimum, weight=weight, spacing=spacing)
    y = y0 + (y1-y0-height)//2
    for line, (l, t, r, b) in lines:
        d.text((round((x0+x1-r+l)/2)-l, y-t), line, font=f, fill=fill)
        y += step
    return {"font_px": f.size, "box": list(box), "lines": [line for line, _ in lines]}


def _base(key, photo, export=None, *, text_card=False):
    w, h = MASTERS[key]["size"]
    if text_card:
        img = Image.new("RGB", (w, h), renderer._hex(PALETTE["bordo"]))
    elif photo:
        img = cover_crop(_open(photo), w, h)
    else:
        img = Image.new("RGB", (w, h), renderer._hex(PALETTE["bordo"]))
    if export is not None:
        original = _open(export)
        if original.size != (w, h):
            raise ValueError("Canva je vratila pogrešne dimenzije.")
        # Retain the exported original Canva logo and its surrounding photograph.
        # Below the logo use the same prepared full-bleed source, so no overflowing
        # old title or category can survive. Feather the boundary above any text.
        mask = Image.new("L", (1, h), 0)
        start, end = (220, 360) if text_card else (int(h*.18), int(h*.35))
        for y in range(end):
            mask.putpixel((0, y), 255 if y <= start else round(255*(end-y)/(end-start)))
        img = Image.composite(original, img, mask.resize((w,h)))
    else:
        top = .105 if key in ("ig_reel_cover", "tiktok_cover") else .065 if h > w*1.5 else .05
        renderer._draw_logo(img, w/2, int(h*top), int(h*.022), PALETTE["champagne"])
    return img


def _png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


TIKTOK_CTA = "Pročitaj ceo tekst na cliche.rs"


def render_tiktok_excerpt(excerpt, category):
    """Vertical counterpart to the approved burgundy Instagram excerpt card."""
    key = "tiktok_cover"
    img = _base(key, None, text_card=True)
    d = ImageDraw.Draw(img)
    body = _draw_fit(d, excerpt, (120, 440, 960, 1330), "sans", 54, 34,
                     spacing=1.4, fill=PALETTE["ivory"])
    kb = LAYOUTS[key][1]
    cat = _draw_fit(d, category, kb, "sans", 32, 20)
    return [_png(img)], [{"body": body, "category": cat, "heading": {"lines": []}}]


def _product_base(key, photo, title_box):
    """Keep the original product photo wholly outside the logo and title fields."""
    w, h = MASTERS[key]["size"]
    canvas = Image.new("RGB", (w, h), renderer._hex(PALETTE["bordo"]))
    top, bottom = int(h * .16), title_box[1] - int(h * .035)
    bounds = None
    if photo:
        im = _open(photo)
        im.thumbnail((int(w * .96), bottom - top), Image.LANCZOS)
        x, y = (w - im.width) // 2, top + (bottom - top - im.height) // 2
        canvas.paste(im, (x, y))
        bounds = [x, y, x + im.width, y + im.height]
    renderer._draw_logo(canvas, w / 2, int(h * (.105 if key in ("ig_reel_cover", "tiktok_cover") else .065)), int(h * .022), PALETTE["champagne"])
    return canvas, bounds


def render_fitted(key, texts, photos, exports=None, *, product_safe=False):
    """One deterministic fit pass on every still PNG, including Canva exports.
    Preserve the Canva logo, original image and approved composition; fit text
    inside separate rectangles. The editable Canva copy remains unchanged."""
    layout = LAYOUTS[key]
    pages, report = [], []
    title_box, category_box, title_size, category_size = layout
    if product_safe and key == "tiktok_cover":
        title_box, category_box, title_size, category_size = LAYOUTS["ig_reel_cover"]
    def page(photo, idx, title, kicker, tb=title_box, kb=category_box, ts=title_size, ks=category_size):
        if product_safe:
            img, bounds = _product_base(key, photo, tb)
        else:
            img, bounds = _base(key, photo, exports[idx] if exports is not None else None), None
        d = ImageDraw.Draw(img)
        entries = {"title": _draw_fit(d, title, tb, "serif", ts, 32, weight=700),
                   "category": _draw_fit(d, kicker, kb, "sans", ks, 20)}
        if product_safe:
            entries["photo_box"] = bounds
        pages.append(_png(img))
        report.append(entries)
    page(photos.get("IMAGE"), 0, texts.get("TITLE", ""), texts.get("KICKER", ""))
    if key == "ig_carousel":
        img = _base(key, None, exports[1] if exports is not None else None, text_card=True)
        d = ImageDraw.Draw(img)
        # The second card is the article excerpt alone, centered on burgundy.
        # No generic "Iz teksta" label or duplicate headline.
        heading = {"lines": []}
        body = _draw_fit(d, texts.get("BODY", ""), (120, 390, 960, 1040), "sans", 44, 30,
                         spacing=1.4, fill=PALETTE["ivory"])
        pages.append(_png(img))
        report.append({"heading": heading, "body": body})
        page(photos.get("IMAGE2"), 2, texts.get("TITLE2", ""), "VIŠE NA CLICHE.RS",
             (90, 980, 990, 1145), (90, 1175, 990, 1220), 64, 26)
    return pages, report


def render_local(key, texts, photos):
    prepared = {k: prepare_photo(v, key)[0] if v else None for k, v in photos.items()}
    return render_fitted(key, texts, prepared)[0]
