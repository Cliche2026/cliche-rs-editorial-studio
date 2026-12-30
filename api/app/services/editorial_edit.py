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
MAX_MODEL_DRIFT = 40.0       # mean difference inside the protected product in the model's own picture: above it the
                             # model ignored the mask (reviewer 2026-12-29); a first guess, to be checked on real results
MAX_WHITE_RIM = 0.18         # share of near-white pixels in the ring around the product, above the scene's own

# owner 2026-12-29: the look follows the category, the article's theme and the product's own character
FAMILIES = {
    "parfem": (r"\b(?:parfem|perfume|miris|eau de|edp\b|edt\b|toaletn\w* vod|kolonj)",
               ["a still life on a slab of polished travertine stone, a fold of champagne silk behind, low warm side light "
                "through glass casting long soft shadows and amber caustics",
                "on a dark oiled walnut wood surface, a few dry botanicals out of focus, a single shaft of evening light, "
                "deep velvety shadows, a reflection on the wood",
                "on a pale marble plinth in front of a softly lit limestone wall, morning light through a window, "
                "delicate glass refractions on the stone",
                "on a mirrored tray with a draped ivory satin cloth, candle-warm light, a hint of smoke in the air, "
                "intimate nocturnal mood"]),
    "beauty": (r"\b(?:maskar|mascara|ruž|ruz\b|karmin|lipstick|serum|krem|cream|puder|šmink|smink|tuš\b|ajlajner|eyeliner|"
               r"neg[aeiu]\b|kozmet|lepot|beauty|skin|kož[aeiu]\b|koz[aeiu]\b|kos[aeu]\b)",
               ["a beauty campaign still life: the product on a creamy smear of its own texture and a soft swatch, "
                "diffused studio light from above, a gentle contact shadow, a blush-toned paper backdrop",
                "on a wet glossy surface with small water droplets, crisp natural daylight from the side, "
                "a cool mineral palette, clean reflections",
                "on a sculptural pale plaster pedestal, soft window light, a sheer fabric in the background, "
                "warm skin-like tones",
                "on a textured terracotta tile with a sprig of greenery, sunlit, with a soft dappled leaf shadow"]),
    "fashion": (r"\b(?:moda|modn|fashion|torb|cipel|patik|sat\b|satov|nakit|haljin|kaput|naočar|naocar)",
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


_ART_FAMILY = {"parfem": "parfem", "beauty": "beauty", "moda": "fashion"}


def _match_family(text: str) -> str:
    t = f" {text or ''} ".lower()
    return next((name for name, (rx, _) in FAMILIES.items() if name != "lifestyle" and re.search(rx, t)), "")


def family(art_key: str = "", label: str = "", theme: str = "") -> str:
    """The product's own name decides first (a bag in a text about scents is fashion), then the article's category,
    and only without a category the words of the theme (reviewer 2026-12-29: whole words, no "nega" in "negativne")."""
    got = _match_family(label)
    if got:
        return got
    if art_key:
        return _ART_FAMILY.get(art_key, "lifestyle")
    return _match_family(theme) or "lifestyle"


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
    cut = clean_edge(p.cut, p.plain)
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


def _core(alpha: Image.Image) -> Image.Image:
    """The product's solid inside: what the mask protects and where the original pixels go back. Its soft outline is
    left to the model, so no rim of the old (white) backdrop is pasted over the new scene; a thin part (a wand) that
    would vanish when the outline is trimmed keeps its whole outline instead."""
    hard = alpha.point(lambda v: 255 if v > 200 else 0)
    core = hard.filter(ImageFilter.MinFilter(3))
    if _pieces(core) < _pieces(hard):
        core = hard
    return core


EDGE_PX = 8          # how far in from the cut's outline the old backdrop's colour is looked for
BACKDROP_DIST = 34   # colour distance to the old backdrop under which an edge pixel is backdrop, not product


def clean_edge(cut: Image.Image, plain: tuple | None) -> Image.Image:
    """Reviewer 2026-12-29: the cut reaches a few pixels into the old (white) backdrop, so a strip of it went along under
    the product. Pixels near the outline that have the backdrop's colour are taken out of the cut; the product's inside
    is never touched (a really white product keeps everything deeper than EDGE_PX)."""
    if not plain:
        return cut
    rgb, a = cut.convert("RGB"), cut.getchannel("A")
    solid = a.point(lambda v: 255 if v > 127 else 0)
    inner = solid.filter(ImageFilter.MinFilter(2 * EDGE_PX + 1))
    edge = ImageChops.subtract(solid, inner)
    bg = Image.new("RGB", rgb.size, tuple(plain))
    d = ImageChops.difference(rgb, bg)
    r, g, b = d.split()
    dist = ImageChops.lighter(ImageChops.lighter(r, g), b)
    near_bg = ImageChops.multiply(dist.point(lambda v: 255 if v < BACKDROP_DIST else 0), solid)
    # reviewer 2026-12-29 (round 3): a backdrop-coloured area that reaches deeper into the cut than EDGE_PX is the
    # product itself (a white tube, a white cap): grown from the inside, it is kept whole
    keep = ImageChops.multiply(near_bg, inner)
    if keep.getbbox():
        for _ in range(EDGE_PX + 2):
            keep = ImageChops.multiply(keep.filter(ImageFilter.MaxFilter(3)), near_bg)
    drop = ImageChops.subtract(ImageChops.multiply(edge, near_bg), keep)
    if not drop.getbbox():
        return cut
    out = cut.copy()
    out.putalpha(ImageChops.subtract(a, drop))
    return out


def mask_png(alpha: Image.Image) -> bytes:
    """OpenAI mask: transparent where the model may paint, opaque over the product's solid inside (_core)."""
    m = Image.new("RGBA", alpha.size, (0, 0, 0, 0))
    m.putalpha(_core(alpha))
    return _png(m)


def composite(out: bytes, base: Image.Image, alpha: Image.Image) -> tuple[Image.Image, float]:
    """The product's original pixels (its solid inside) over the model's picture; also how far the model had drifted
    inside the product, which shows whether it respected the mask at all."""
    im = Image.open(io.BytesIO(out)).convert("RGB")
    if im.size != base.size:
        im = im.resize(base.size, Image.LANCZOS)
    core = _core(alpha)
    drift = ImageStat.Stat(ImageChops.difference(im, base).convert("L"), mask=core).mean[0] if core.getbbox() else 0.0
    im.paste(base, (0, 0), core.filter(ImageFilter.GaussianBlur(0.7)))
    return im, drift


def _pieces(alpha: Image.Image) -> int:
    _, comps = cover_art._components(alpha.point(lambda v: 255 if v > 127 else 0))
    big = comps[0][1] if comps else 0
    return sum(1 for c in comps if c[1] >= big * cover_art.PART_MIN_SHARE)


def _white_mask(im: Image.Image) -> Image.Image:
    """255 where a pixel is near-white (bright and colourless), 0 elsewhere."""
    r, g, b = im.convert("RGB").split()
    mn = ImageChops.darker(ImageChops.darker(r, g), b)
    mx = ImageChops.lighter(ImageChops.lighter(r, g), b)
    bright = mn.point(lambda v: 255 if v > 222 else 0)
    grey = ImageChops.subtract(mx, mn).point(lambda v: 255 if v < 26 else 0)
    return ImageChops.multiply(bright, grey)


def _share(white: Image.Image, region: Image.Image) -> float | None:
    if not region.getbbox():
        return None
    st = ImageStat.Stat(region)
    n = st.sum[0] / 255
    if n < 1:
        return None
    return ImageStat.Stat(ImageChops.multiply(white, region)).sum[0] / 255 / n


def white_rim(final: Image.Image, alpha: Image.Image) -> float:
    """Share of near-white pixels in a band along the product's outline (inside it and just outside), at full size,
    above what the scene right around the product and the product itself have: a white rim or a strip of the old
    backdrop. A white surface the model painted (a marble plinth) is white around the product too, so it is not a rim.
    0 = none."""
    white = _white_mask(final)
    solid = alpha.point(lambda v: 255 if v > 127 else 0)
    outer = solid.filter(ImageFilter.MaxFilter(9))
    inner = solid.filter(ImageFilter.MinFilter(7))
    deep = solid.filter(ImageFilter.MinFilter(25))
    band = ImageChops.subtract(outer, inner)
    near = ImageChops.subtract(solid.filter(ImageFilter.MaxFilter(61)), solid.filter(ImageFilter.MaxFilter(21)))
    rb, nb, pb = _share(white, band), _share(white, near), _share(white, deep)
    if rb is None:
        return 0.0
    base = max(1.5 * (nb or 0.0), pb if pb is not None else 0.0)
    # a strip: rows at the bottom of the outline white over most of the product's width while the surface right under
    # the product is not white
    box = solid.getbbox()
    strip = 0.0
    if box and (pb or 0.0) < 0.5:
        x0, y0, x1, y1 = box
        below = white.crop((x0, min(final.height - 1, y1 + 12), x1, min(final.height, y1 + 40)))
        if not below.getbbox() or ImageStat.Stat(below).mean[0] / 255 < 0.3:
            for y in range(max(y0, y1 - 8), min(final.height, y1 + 4)):
                strip = max(strip, ImageStat.Stat(white.crop((x0, y, x1, y + 1))).mean[0] / 255)
            strip = strip if strip > 0.6 else 0.0
    return round(max(0.0, rb - base, strip), 3)


def second_copy(final: Image.Image, base: Image.Image, alpha: Image.Image) -> bool:
    """Does the product appear a second time elsewhere in the picture (a copy the model invented)? A rough match of the
    product's own pixels at a few sizes, away from its real place. A changed, re-lit copy is not caught: the owner
    looks at every processed photo before approving it."""
    hard = alpha.point(lambda v: 255 if v > 200 else 0)
    box = hard.getbbox()
    if not box:
        return False
    sc = 160 / final.width
    f = final.convert("L").resize((160, max(1, round(final.height * sc))), Image.LANCZOS).filter(ImageFilter.GaussianBlur(0.8))
    prod, m = base.convert("L").crop(box), hard.crop(box)
    ox0, oy0, ox1, oy1 = (v * sc for v in box)
    for k in (0.6, 0.8, 1.0, 1.25):
        pw, ph = round(prod.width * sc * k), round(prod.height * sc * k)
        if pw < 6 or ph < 6 or pw >= f.width or ph >= f.height:
            continue
        t = prod.resize((pw, ph), Image.LANCZOS).filter(ImageFilter.GaussianBlur(0.8))
        tm = m.resize((pw, ph)).point(lambda v: 255 if v > 127 else 0).filter(ImageFilter.MinFilter(3))   # no backdrop
        st = ImageStat.Stat(t, mask=tm)
        if not tm.getbbox() or st.stddev[0] < 12:
            continue   # a flat product can't be told from a flat surface
        for y in range(0, f.height - ph + 1):
            for x in range(0, f.width - pw + 1):
                ix = max(0.0, min(x + pw, ox1) - max(x, ox0))
                iy = max(0.0, min(y + ph, oy1) - max(y, oy0))
                if ix * iy > 0.25 * pw * ph:
                    continue
                crop = f.crop((x, y, x + pw, y + ph))
                mad = ImageStat.Stat(ImageChops.difference(crop, t), mask=tm).mean[0]
                if mad < min(12.0, max(7.0, 0.5 * st.stddev[0])) and 0.6 * st.stddev[0] < ImageStat.Stat(crop, mask=tm).stddev[0] < 1.6 * st.stddev[0]:
                    return True
    return False


def compare(base: Image.Image, alpha: Image.Image, final: Image.Image, cut_alpha_pieces: int, drift: float = 0.0) -> dict:
    """Nina's comparison of the original and the processed photo. {"ok", "checks": {...}, "why": [...]}
    cut_alpha_pieces: the pieces of the product in the ORIGINAL photo's cut (not of the placed copy)."""
    from . import inline_art
    core = _core(alpha)
    diff = ImageStat.Stat(ImageChops.difference(final, base).convert("L"), mask=core).mean[0] if core.getbbox() else 255.0
    buf = io.BytesIO()
    final.save(buf, "JPEG", quality=92)
    data = buf.getvalue()
    seen = inline_art.look(data)
    good, bad = inline_art.quality(data, stylized=True)
    rim = white_rim(final, alpha)
    checks = {
        "product_pixels_unchanged": diff <= MAX_PIXEL_DRIFT,
        "model_respected_mask": drift <= MAX_MODEL_DRIFT,
        "all_parts_kept": _pieces(core) == cut_alpha_pieces == _pieces(alpha),
        "no_white_rim": rim <= MAX_WHITE_RIM,
        "no_second_copy": not second_copy(final, base, alpha),
        "editorial_look": seen["look"] != "katalog",
        "quality": good,
    }
    why = []
    if not checks["product_pixels_unchanged"]:
        why.append("proizvod na obrađenoj fotografiji nije isti kao na originalu")
    if not checks["model_respected_mask"]:
        why.append(f"model nije poštovao masku proizvoda (odstupanje {drift:.0f}); rezultat se ne prikazuje")
    if not checks["all_parts_kept"]:
        why.append("nije sačuvan svaki deo proizvoda iz originalne fotografije")
    if not checks["no_white_rim"]:
        why.append("oko proizvoda je ostao beli rub stare pozadine")
    if not checks["no_second_copy"]:
        why.append("proizvod se na slici pojavljuje još jednom (izmišljen primerak)")
    if not checks["editorial_look"]:
        why.append("rezultat i dalje izgleda kao kataloška fotografija")
    if not good:
        why += bad
    return {"ok": all(checks.values()), "checks": checks, "why": why, "data": data, "product_diff": round(diff, 2),
            "white_rim": rim}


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
    pieces = _pieces(clean_edge(p.cut, p.plain).getchannel("A"))   # the pieces of the product in the original photo
    out = editor(_png(base), mask_png(alpha), pl["prompt"], pl["size"])
    if out is None:
        return {"ok": False, "spent": False, "why": "OpenAI nije vratio obrađenu fotografiju"}
    final, drift = composite(out, base, alpha)
    if size == COVER_SIZE:
        final = final.resize((cover_art.W, cover_art.H), Image.LANCZOS)
        base = base.resize(final.size, Image.LANCZOS)
        alpha = alpha.resize(final.size, Image.LANCZOS)
    res = compare(base, alpha, final, pieces, drift)
    record = {"kind": "u_tekstu" if size == INLINE_SIZE else "naslovna", "style": "editorial_ai_obrada",
              "style_label": "editorial obrada originalne fotografije proizvoda (OpenAI Image Edits, proizvod zaštićen)",
              "method": "openai_images_edits", "family": pl["family"], "scene": pl["scene"], "prompt": pl["prompt"],
              "mask": True, "composited_original_pixels": True, "model_drift_inside_product": round(drift, 2),
              "placement": list(at), "size": list(final.size), "checks": res["checks"], "white_rim": res.get("white_rim"),
              "look_before_approval": "pogledaj obrađenu fotografiju pre odobrenja (provera piksela ne vidi sve)",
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
