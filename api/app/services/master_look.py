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
        y = _text_center(d, W, y, title.replace("\n", " "), tf, renderer._hex("#FFFFFF"),
                         int(W * (0.76 if vertical_app else 0.8))) + int(H * 0.018)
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


def video_readability(data: bytes, key: str, frames: int = 8) -> dict:
    """White text over the owner's clip, checked on `frames` frames spread over the whole video (ffmpeg, when the
    server has it). The text zone of the master is measured as for photos; Canva adds no gradient to a video, so a frame
    where white text does not read is reported."""
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path
    if not shutil.which("ffmpeg"):
        return {"checked": False, "why": "na serveru nema alata za čitanje kadrova videa (ffmpeg)"}
    m = MASTERS[key]
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "clip.mp4"
        src.write_bytes(data)
        try:
            dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                                       capture_output=True, text=True, timeout=30).stdout.strip() or 0)
        except (ValueError, subprocess.SubprocessError):
            dur = 0
        if dur <= 0:
            return {"checked": False, "why": "trajanje snimka nije pročitano"}
        out = []
        for i in range(frames):
            t = dur * (i + 0.5) / frames
            f = Path(d) / f"f{i}.jpg"
            subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1",
                            "-vf", "scale=270:480:force_original_aspect_ratio=increase,crop=270:480", "-y", str(f)],
                           capture_output=True, timeout=30)
            if f.exists():
                out.append(readability(_open(f.read_bytes()), m["text_zone"], m.get("text_x", (0.1, 0.9))))
    if not out:
        return {"checked": False, "why": "kadrovi nisu pročitani"}
    low = [r for r in out if r["contrast"] < MIN_CONTRAST]
    return {"checked": True, "frames": len(out), "low": len(low), "worst_contrast": min(r["contrast"] for r in out)}
