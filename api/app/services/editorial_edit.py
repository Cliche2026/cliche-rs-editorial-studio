"""Nina's editorial processing of a real product photo (owner 2026-12-29, V12).

The original photo of the product (found by Nina, never invented) goes to OpenAI's Image Edits (/v1/images/edits,
GPT Image 2.6 Sunburst by default) with Nina's own creative prompt for this product and a MASK that protects the
product: only the surroundings are painted (light, surfaces, materials, shadow). A mask alone does not guarantee an
identical product, so the product's ORIGINAL pixels are composited back over the result, and Nina then compares the
original and the processed photo:

* the product's pixels are those of the original (packaging, name, logo, colour, shape and proportions unchanged),
* every separate piece of the product is still there (a mascara and its wand, a lipstick and its cap),
* the result looks like an editorial or a campaign photo (not a packshot on a plain background), sharp and big enough,
* source and rights are kept with the photo (handlers stores them; the record says what was done).

No credit is spent when the product can't be cut cleanly (the mask would be a guess): the place stays unresolved.
A photo that already is editorial is never processed. Text-to-image is never a stand-in for a product.
The caller gives `editor(image_png, mask_png, prompt, size) -> bytes | None` (handlers: budget + provider); tests give
a stand-in, so nothing here calls the network.
"""
from __future__ import annotations

import io
import random
import re

from PIL import Image, ImageChops, ImageFilter, ImageStat

from . import cover_art

INLINE_SIZE = (1536, 1024)   # in the text (3:2)
COVER_SIZE = (1600, 896)     # portal cover: edges in multiples of 16 for the API, then fitted to 1600 × 900
MAX_PIXEL_DRIFT = 3.0        # mean difference of the product's pixels after compositing (JPEG rounding only)

# owner 2026-12-29: the look follows the category, the article's theme and the product's own character
FAMILIES = {
    "parfem": (r"parfem|perfume|miris|eau de|edp|edt|toaletna voda|kolonj",
               ["a still life on a slab of polished travertine stone, a fold of champagne silk behind, low warm side light "
                "through glass casting long soft shadows and amber caustics",
                "on a dark oiled walnut wood surface, a few dry botanicals out of focus, a single shaft of evening light, "
                "deep velvety shadows, a reflection on the wood",
                "on a pale marble plinth in front of a softly lit limestone wall, morning light through a window, "
                "delicate glass refractions on the stone",
                "on a mirrored tray with a draped ivory satin cloth, candle-warm light, a hint of smoke in the air, "
                "intimate nocturnal mood"]),
    "beauty": (r"maskar|mascara|ruž|ruz|karmin|lipstick|serum|krem|cream|puder|šmink|smink|tuš|ajlajner|eyeliner|"
               r"nega|kozmet|lepot|beauty|skin|koža|koza|kos[ae]",
               ["a beauty campaign still life: the product on a creamy smear of its own texture and a soft swatch, "
                "diffused studio light from above, a gentle contact shadow, a blush-toned paper backdrop",
                "on a wet glossy surface with small water droplets, crisp natural daylight from the side, "
                "a cool mineral palette, clean reflections",
                "on a sculptural pale plaster pedestal, soft window light, a sheer fabric in the background, "
                "warm skin-like tones",
                "on a textured terracotta tile with a sprig of greenery, sunlit, with a soft dappled leaf shadow"]),
    "fashion": (r"moda|fashion|torb|cipel|patik|sat\b|satov|nakit|haljin|kaput|naočar|naocar",
                ["a luxury fashion campaign: the product on a minimal concrete step in front of clean architecture, "
                 "hard late-afternoon sun, graphic shadows",
                 "on a premium leather and brushed metal surface, a single directional studio light, rich shadows",
                 "against a travertine wall with a strong diagonal shadow, quiet minimalism, warm neutral palette"]),
    "lifestyle": (r".",
                  ["an authentic, atmospheric lifestyle scene: the product on a linen-covered table by a window, "
                   "soft natural light, lived-in details out of focus",
                   "on a wooden shelf in a calm, beautifully composed interior, golden-hour light, gentle shadows",
                   "on a stone kitchen counter with morning light, a ceramic cup out of focus, warm and calm"]),
}

RULES = ("Keep the product exactly as it is: do not redraw, retouch, move, resize or recolour it, do not change its "
         "packaging, name, logo, label text, colour, shape, proportions or applicator, keep every part of it. Paint only "
         "the surroundings: a sophisticated editorial photograph in the style of a luxury fashion and lifestyle "
         "magazine, photorealistic, natural depth of field, real materials and textures, believable light and a soft "
         "shadow under the product that matches the light. No added text, words, letters, titles, logos or watermarks, "
         "no other products, no people, no hands, no collage, no mosaic, no frame, no plain white or one-colour backdrop.")


def family(art_key: str = "", label: str = "", theme: str = "") -> str:
    text = f" {label} {theme} {art_key} ".lower()
    for name, (rx, _) in FAMILIES.items():
        if name != "lifestyle" and re.search(rx, text):
            return name
    return "lifestyle"


def prompt(label: str, *, fam: str, theme: str = "", scene: str = "", seed: int = 0) -> tuple[str, str]:
    """(full prompt, the scene chosen). scene: Nina's own idea for this product (the art director's words); else one of
    the category's scenes, varied per product so two products never share the same composition and backdrop."""
    scenes = FAMILIES[fam][1]
    chosen = (scene or "").strip() or scenes[seed % len(scenes)]
    mood = f" The mood follows the article: {theme.strip()[:200]}." if theme.strip() else ""
    return (f"Editorial photograph of the product „{label}“, {chosen}.{mood} {RULES}"), chosen


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def build(p: cover_art.Part, size: tuple[int, int], seed: int) -> tuple[Image.Image, Image.Image, tuple[int, int]]:
    """The edit's input: the product cut-out placed on the new frame (position and size vary with seed), the rest a
    neutral tone the model paints over. Returns (input RGB, product alpha at frame size, top-left of the product)."""
    W, H = size
    rnd = random.Random(seed)
    cut = p.cut
    target_h = H * rnd.uniform(0.56, 0.68)
    s = min(target_h / cut.height, W * 0.42 / cut.width)
    s = min(s, 1.0 / max(p.scale0, 1e-6))          # never enlarged past the original's own pixels
    pw, ph = max(1, round(cut.width * s)), max(1, round(cut.height * s))
    prod = cut.resize((pw, ph), Image.LANCZOS)
    cx = W * rnd.choice((0.36, 0.5, 0.64))
    x = int(min(max(8, cx - pw / 2), W - pw - 8))
    y = int(min(H - ph - 8, H * rnd.uniform(0.80, 0.88) - ph))
    y = max(8, y)
    base = Image.new("RGB", size, tuple(p.plain or (236, 230, 222)))
    base.paste(prod, (x, y), prod)
    alpha = Image.new("L", size, 0)
    alpha.paste(prod.getchannel("A"), (x, y))
    return base, alpha, (x, y)


def mask_png(alpha: Image.Image) -> bytes:
    """OpenAI mask: transparent where the model may paint, opaque over the product's solid inside. The soft outline
    stays paintable (so no rim of the old backdrop is left); the original pixels are composited back over it anyway."""
    keep = alpha.point(lambda v: 255 if v > 200 else 0).filter(ImageFilter.MinFilter(3))
    m = Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    m.putalpha(keep)
    return _png(m)


def composite(out: bytes, base: Image.Image, alpha: Image.Image) -> tuple[Image.Image, float]:
    """The product's original pixels over the model's picture; also how far the model had drifted inside the product."""
    im = Image.open(io.BytesIO(out)).convert("RGB")
    if im.size != base.size:
        im = im.resize(base.size, Image.LANCZOS)
    hard = alpha.point(lambda v: 255 if v > 200 else 0)
    drift = ImageStat.Stat(ImageChops.difference(im, base).convert("L"), mask=hard).mean[0] if hard.getbbox() else 0.0
    im.paste(base, (0, 0), alpha)
    return im, drift


def _pieces(alpha: Image.Image) -> int:
    _, comps = cover_art._components(alpha.point(lambda v: 255 if v > 127 else 0))
    big = comps[0][1] if comps else 0
    return sum(1 for c in comps if c[1] >= big * cover_art.PART_MIN_SHARE)


def compare(base: Image.Image, alpha: Image.Image, final: Image.Image, cut_alpha_pieces: int) -> dict:
    """Nina's comparison of the original and the processed photo. {"ok", "checks": {...}, "why": [...]}"""
    from . import inline_art
    hard = alpha.point(lambda v: 255 if v > 200 else 0)
    diff = ImageStat.Stat(ImageChops.difference(final, base).convert("L"), mask=hard).mean[0] if hard.getbbox() else 255.0
    buf = io.BytesIO()
    final.save(buf, "JPEG", quality=92)
    data = buf.getvalue()
    seen = inline_art.look(data)
    good, bad = inline_art.quality(data, stylized=True)
    checks = {
        "product_pixels_unchanged": diff <= MAX_PIXEL_DRIFT,
        "all_parts_kept": _pieces(alpha) == cut_alpha_pieces,
        "editorial_look": seen["look"] != "katalog",
        "quality": good,
    }
    why = []
    if not checks["product_pixels_unchanged"]:
        why.append("proizvod na obrađenoj fotografiji nije isti kao na originalu")
    if not checks["all_parts_kept"]:
        why.append("nije sačuvan svaki deo proizvoda")
    if not checks["editorial_look"]:
        why.append("rezultat i dalje izgleda kao kataloška fotografija")
    if not good:
        why += bad
    return {"ok": all(checks.values()), "checks": checks, "why": why, "data": data, "product_diff": round(diff, 2)}


class NotProcessable(ValueError):
    pass


def plan(data: bytes, label: str, *, art_key: str = "", theme: str = "", scene: str = "", key: str = "",
         size: tuple[int, int] = INLINE_SIZE) -> dict:
    """Everything a processing needs, decided before any credit is spent: the family, Nina's scene and the full prompt.
    Raises NotProcessable when the product can't be protected by a mask (no clean cut): then nothing is paid."""
    p = cover_art.prepare(data, label)
    if p.cut is None:
        raise NotProcessable(f"proizvod se ne može pouzdano zaštititi maskom ({p.cut_refused or 'nije izdvojen'})")
    seed = cover_art._seed(key or label)
    fam = family(art_key, label, theme)
    full, chosen = prompt(label, fam=fam, theme=theme, scene=scene, seed=seed)
    return {"family": fam, "scene": chosen, "prompt": full, "seed": seed, "size": f"{size[0]}x{size[1]}"}


def execute(data: bytes, label: str, pl: dict, editor) -> dict:
    """One processing (one paid call through editor). {"ok", "data", "w", "h", "composition", "original", "note"} or
    {"ok": False, "why", "spent", "composition"}. Never retried here."""
    size = tuple(int(x) for x in pl["size"].split("x"))
    p = cover_art.prepare(data, label)
    if p.cut is None:
        return {"ok": False, "spent": False, "why": f"proizvod se ne može pouzdano zaštititi maskom ({p.cut_refused})"}
    base, alpha, at = build(p, size, pl["seed"])
    pieces = _pieces(alpha)
    out = editor(_png(base), mask_png(alpha), pl["prompt"], pl["size"])
    if out is None:
        return {"ok": False, "spent": False, "why": "obrada nije pokrenuta (budžet, cena modela ili veza sa OpenAI)"}
    final, drift = composite(out, base, alpha)
    if size == COVER_SIZE:
        final = final.resize((cover_art.W, cover_art.H), Image.LANCZOS)
        base = base.resize(final.size, Image.LANCZOS)
        alpha = alpha.resize(final.size, Image.LANCZOS)
    res = compare(base, alpha, final, pieces)
    record = {"kind": "u_tekstu" if size == INLINE_SIZE else "naslovna", "style": "editorial_ai_obrada",
              "style_label": "editorial obrada originalne fotografije proizvoda (OpenAI Image Edits, proizvod zaštićen)",
              "method": "openai_images_edits", "family": pl["family"], "scene": pl["scene"], "prompt": pl["prompt"],
              "mask": True, "composited_original_pixels": True, "model_drift_inside_product": round(drift, 2),
              "placement": list(at), "size": list(final.size), "checks": res["checks"],
              "parts": [{"product": label, "pieces": pieces}],
              "processing_note": "okolina nova (OpenAI Image Edits), proizvod i svi njegovi delovi su pikseli originala",
              "rights_note": ("Obrađena je fotografija izvora: okolina je nova (OpenAI Image Edits), proizvod je original "
                              "(pikseli originala vraćeni preko rezultata). Dozvolu za obradu potvrđuješ pri odobravanju.")}
    if not res["ok"]:
        return {"ok": False, "spent": True, "why": "Ninina provera obrade nije prošla: " + "; ".join(res["why"]),
                "composition": record}
    return {"ok": True, "data": res["data"], "w": final.width, "h": final.height, "composition": record,
            "original": data, "note": f"„{label}“: originalna fotografija je editorial obrađena ({pl['family']}), proizvod netaknut."}


def edit(data: bytes, label: str, *, editor, art_key: str = "", theme: str = "", scene: str = "", key: str = "",
         size: tuple[int, int] = INLINE_SIZE) -> dict:
    """plan() and execute() at once (tests and tools)."""
    try:
        pl = plan(data, label, art_key=art_key, theme=theme, scene=scene, key=key, size=size)
    except NotProcessable as e:
        return {"ok": False, "spent": False, "why": f"{e}; bez obrade, bez troška"}
    return execute(data, label, pl, editor)
