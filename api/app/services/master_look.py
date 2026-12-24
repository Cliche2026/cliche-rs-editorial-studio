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


def readability(im: Image.Image, zone: tuple[float, float]) -> dict:
    """How well white text reads in the text zone: mean luminance and spread (0..1). Bright or busy = needs help."""
    y0, y1 = int(im.height * zone[0]), int(im.height * zone[1])
    st = ImageStat.Stat(im.crop((0, y0, im.width, y1)).convert("L"))
    mean, std = st.mean[0] / 255, st.stddev[0] / 255
    need = max(0.0, min(1.0, (mean - 0.35) / 0.4 + max(0.0, std - BUSY_STD) * 2))
    return {"mean": round(mean, 3), "spread": round(std, 3), "scrim": round(need, 2)}


def _scrim(im: Image.Image, start: float, strength: float) -> Image.Image:
    """Discreet vertical gradient from transparent (at `start`) to MAX_SCRIM×strength at the bottom."""
    if strength <= 0:
        return im
    h, w = im.height, im.width
    y0 = int(h * start)
    mask = Image.new("L", (1, h), 0)
    peak = int(MAX_SCRIM * strength)
    for y in range(y0, h):
        t = (y - y0) / max(1, h - y0)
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
    zone = m["text_zone"]
    rep = readability(im, zone)
    if rep["scrim"] > 0:
        im = _scrim(im, max(0.0, zone[0] - 0.18), rep["scrim"])
        rep["after"] = readability(im, zone)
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


def _text_center(d: ImageDraw.ImageDraw, W: int, y: int, text: str, f, fill, max_w: int, spacing: float = 1.12) -> int:
    for ln in renderer._wrap(d, text, f, max_w):
        tw = d.textlength(ln, font=f)
        d.text(((W - tw) / 2, y), ln, font=f, fill=fill)
        y += int(f.size * spacing)
    return y


def _spaced(s: str) -> str:
    return " ".join(s.upper())


def _page_photo(photo: bytes | None, key: str) -> Image.Image:
    w, h = MASTERS[key]["size"]
    if photo is None:
        return Image.new("RGB", (w, h), renderer._hex(PALETTE["bordo"]))
    prepared, _ = prepare_photo(photo, key)
    return _open(prepared)


def _photo_page(img: Image.Image, key: str, title: str, kicker: str) -> bytes:
    m = MASTERS[key]
    W, H = img.size
    # small logo at the top, like the masters: lower on 9:16 Reels/TikTok so the apps' top bar never covers it
    vertical_app = key in ("ig_reel_cover", "tiktok_cover", "reels_video", "tiktok_video")
    top = 0.105 if vertical_app else 0.065 if H > W * 1.5 else 0.05
    renderer._draw_logo(img, W / 2, int(H * top), int(H * 0.022), PALETTE["champagne"])
    d = ImageDraw.Draw(img)
    tf = renderer.font("serif", int(W * (0.074 if H > 1500 else 0.067)), weight=700)
    kf = renderer.font("sans", int(W * 0.026))
    y = int(H * m["text_zone"][0])
    if title:
        y = _text_center(d, W, y, title, tf, renderer._hex("#FFFFFF"), int(W * 0.8)) + int(H * 0.018)
    if kicker:
        _text_center(d, W, y, _spaced(kicker), kf, renderer._hex("#FFFFFF"), int(W * 0.9))
    return _png(img)


def _text_page(key: str, heading: str, body: str) -> bytes:
    W, H = MASTERS[key]["size"]
    img = Image.new("RGB", (W, H), renderer._hex(PALETTE["bordo"]))
    renderer._draw_logo(img, W / 2, int(H * 0.05), int(H * 0.022), PALETTE["champagne"])
    d = ImageDraw.Draw(img)
    y = int(H * 0.32)
    if heading:
        y = _text_center(d, W, y, heading, renderer.font("serif", int(W * 0.07), weight=700),
                         renderer._hex("#FFFFFF"), int(W * 0.82)) + int(H * 0.04)
    if body:
        _text_center(d, W, y, body, renderer.font("sans", int(W * 0.04)), renderer._hex(PALETTE["ivory"]), int(W * 0.78), 1.4)
    return _png(img)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def render_local(key: str, texts: dict, photos: dict[str, bytes | None]) -> list[bytes]:
    """The master's layout drawn by the Studio: one PNG per page (carousel: three)."""
    if key == "ig_carousel":
        return [_photo_page(_page_photo(photos.get("IMAGE"), key), key, texts.get("TITLE", ""), texts.get("KICKER", "")),
                _text_page(key, texts.get("BODY_TITLE", ""), texts.get("BODY", "")),
                _photo_page(_page_photo(photos.get("IMAGE2"), key), key, texts.get("TITLE2", ""), "više na cliche.rs")]
    return [_photo_page(_page_photo(photos.get("IMAGE"), key), key, texts.get("TITLE", ""), texts.get("KICKER", ""))]
