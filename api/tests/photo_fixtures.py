"""Test photos that look like photographs (owner 2026-12-28, Nina V10): a flat one-colour picture is an empty
packshot background for Nina now, never a photo for the text. A scene: the given colour with fine texture and a few
soft shapes, deterministic for the same arguments (so the same colour still gives the same file)."""
import io
import random

from PIL import Image, ImageDraw, ImageFilter


def scene_jpeg(w: int, h: int, color=(200, 180, 150)) -> bytes:
    rnd = random.Random(hash((w, h, tuple(color))) & 0xFFFFFFFF)
    im = Image.new("RGB", (w, h), tuple(color))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(w), rnd.randrange(h)
        r = rnd.randrange(max(8, w // 40), max(9, w // 8))
        tone = tuple(max(0, min(255, c + rnd.randint(-70, 70))) for c in color)
        d.ellipse([x - r, y - r, x + r, y + r], fill=tone)
    noise = Image.effect_noise((w, h), 40).convert("RGB")
    im = Image.blend(im, noise, 0.18).filter(ImageFilter.GaussianBlur(0.6))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=88)
    return b.getvalue()
