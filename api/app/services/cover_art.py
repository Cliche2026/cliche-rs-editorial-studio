"""Nina's portal cover as a clean photographic visual (owner 2026-12-22).

The cover of a text about products is a full 1600 × 900 photograph with no title, category or other text on it. Order:

1. a good original editorial / campaign photo that fits the topic and fills 1600 × 900 without being enlarged → "foto";
2. otherwise a composition of the text's own original product photos, in one of three styles:
   * P1 — elegant warm studio scene (products cut from their plain background, standing on a warm floor);
   * P2 — thematic editorial composition (colours and light taken from the topic and from the products);
   * P3 — editorial mosaic: full-height panels, for photos that cannot be joined on one background (scenes, or a
     cut-out that would damage the product);
3. one usable photo → the same styles with one dominant product; none → no cover (the caller reports it).

What is never done to a product: it is never enlarged, generated, retouched, recoloured, reshaped or distorted; its
logo, name and label stay as photographed. A product is cut from its background only when that background is plain
and the cut is clean: when the outline is ambiguous (e.g. a white cap on a white background) the cut is refused and
that photo goes into P3 on a panel of its own background colour, untouched. Products never overlap, so the decoration
of one product's photo (a flower, bubbles) never reads as part of another product.

Shadows, reflections, the cut-out and trimming of an empty plain margin are processing of someone else's photo: every
one is recorded per part (visual_assets.composition) and the owner confirms the permission for exactly this processing
before approval. Nothing here decides that a photo may be published. Pillow only, no AI, no outside service.
"""
from __future__ import annotations

import hashlib
import re
import io
from dataclasses import dataclass, field

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

W, H = 1600, 900
STYLES = ("p1", "p2", "p3")
STYLE_LABEL = {"foto": "originalna editorial fotografija", "p1": "P1 · topla studijska scena",
               "p2": "P2 · tematska editorial kompozicija", "p3": "P3 · editorial mozaik"}
CUT_MAX_SIDE = 1100          # photos are made smaller (never larger) before cutting: faster, and the cover needs no more
BORDER_SHARE = 0.965         # this share of the frame must be one plain colour for a cut-out to be tried
BORDER_TOL = 14              # distance (per channel) still counted as the same background colour
LEAK_LIMIT = 0.004           # share of the product that may move when the tolerance changes (ambiguous edge)
MIN_FG, MAX_FG = 0.02, 0.88  # a product covers this share of its photo
FOTO_ASPECT = (1.6, 1.95)    # an editorial photo is used whole only when filling 16:9 crops ≤ ~10 % of it
GUTTER = 8

# owner 2026-12-22: colours, light and atmosphere follow the topic. Words of the headline/category → a light tint.
THEMES = [
    (("hidrat", "vlaž", "vod", "aqua", "more", "mor", "leto", "letn", "osvež", "sveže", "serum", "kupa"), (205, 229, 239)),
    (("zim", "sneg", "hladn", "ledn", "decemb", "januar", "novogod", "božić"), (222, 232, 242)),
    (("jesen", "topl", "kafa", "čokolad", "vanil", "zlat", "oktob"), (241, 225, 204)),
    (("noć", "noc", "večer", "vecer", "glam", "parfem", "miris"), (221, 212, 230)),
    (("ruž", "roze", "ljubav", "valentin", "cvet", "proleć", "prolec"), (245, 222, 224)),
    (("zelen", "prirod", "organ", "biljn", "eko", "čaj"), (220, 234, 218)),
]
WARM = [((246, 240, 232), (236, 226, 212), (226, 212, 194), (214, 198, 178)),     # ivory / sand
        ((247, 238, 234), (238, 222, 214), (228, 208, 198), (216, 192, 180)),     # blush sand
        ((244, 241, 235), (232, 226, 216), (220, 211, 197), (206, 195, 178))]     # stone
BEAUTY = ("lepot", "nega", "kozmet", "serum", "krem", "šmink", "smink", "parfem", "kos", "kož", "koz", "make", "maskar", "ruž")
STUDIO = ("auto", "automobil", "sat", "satov", "nakit", "moda", "torb", "cipel", "parfem", "muški", "muski", "enterijer", "nameštaj")


@dataclass
class Part:
    """One photo going into the cover, with what Studio found out about it."""
    data: bytes
    label: str = ""
    img: Image.Image | None = None          # RGB, already made smaller if it was huge
    scale0: float = 1.0                     # scale applied when opening
    plain: tuple[int, int, int] | None = None   # its background colour when the frame is one plain colour
    cut: Image.Image | None = None          # RGBA product without its background (only when clean)
    cut_box: tuple[int, int, int, int] | None = None
    cut_refused: str = ""                   # why no cut-out
    scene: bool = False
    info: dict = field(default_factory=dict)


def _open(data: bytes, max_side: int = CUT_MAX_SIDE) -> tuple[Image.Image, float, tuple[int, int]]:
    im = Image.open(io.BytesIO(data))
    im.load()
    orig = im.size
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        base = Image.new("RGB", rgba.size, (255, 255, 255))
        base.paste(rgba, mask=rgba.getchannel("A"))
        im = base
    else:
        im = im.convert("RGB")
    s = min(1.0, max_side / max(im.size))
    if s < 1.0:
        im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
    return im, s, orig


def _frame(im: Image.Image) -> list[tuple[int, int, int]]:
    w, h = im.size
    step = max(1, (w + h) // 400)
    px = im.load()
    pts = [(x, 0) for x in range(0, w, step)] + [(x, h - 1) for x in range(0, w, step)]
    pts += [(0, y) for y in range(0, h, step)] + [(w - 1, y) for y in range(0, h, step)]
    return [px[p] for p in pts]


def plain_background(im: Image.Image) -> tuple[int, int, int] | None:
    """The photo's background colour when its whole frame is one plain colour (a packshot), else None (a scene)."""
    fr = _frame(im)
    med = tuple(sorted(c[i] for c in fr)[len(fr) // 2] for i in range(3))
    same = sum(1 for c in fr if max(abs(c[i] - med[i]) for i in range(3)) <= BORDER_TOL)
    return med if same / len(fr) >= BORDER_SHARE else None


def _fg_mask(im: Image.Image, bg: tuple[int, int, int], thresh: int) -> Image.Image:
    """Foreground = everything the plain background does NOT reach from the frame (holes inside a product stay)."""
    work = im.copy()
    marker = (bg[0] ^ 0x5A, 255 - bg[1], bg[2] ^ 0xA5)
    w, h = work.size
    px = work.load()
    step = max(1, (w + h) // 300)
    seeds = [(x, 0) for x in range(0, w, step)] + [(x, h - 1) for x in range(0, w, step)]
    seeds += [(0, y) for y in range(0, h, step)] + [(w - 1, y) for y in range(0, h, step)]
    for s in seeds:
        c = px[s]
        if c != marker and max(abs(c[i] - bg[i]) for i in range(3)) <= BORDER_TOL:
            ImageDraw.floodfill(work, s, marker, thresh=thresh)
    diff = ImageChops.difference(work, Image.new("RGB", work.size, marker)).convert("L")
    return diff.point(lambda v: 255 if v > 2 else 0)


def _area(mask: Image.Image) -> int:
    return int(ImageStat.Stat(mask).sum[0] / 255)


COMP_SIDE = 320               # components are found on a small copy of the mask
MULTI_PART = re.compile(r"(?i)maskar|mascara|ruž|ruz\b|karmin|lipstick|lip ?gloss|sjaj za usne|ajlajner|eyeliner|olovk|pencil|"
                        r"četkic|cetkic|brush|aplikator|applicator|puder sa|kompakt|olovka za")
PART_MIN_SHARE = 0.08        # a separate piece of a multi-part product is at least this share of the largest piece
MAX_PARTS_CUT = 4            # at most this many pieces (the product's parts), never a scattered set
SPECK_SHARE = 0.0015         # separate pixels below this share of the foreground (and SEPARATE_MIN_PX) are JPEG noise
SEPARATE_MIN_PX = 60


def _components(mask: Image.Image) -> tuple[Image.Image, list[tuple[int, int, tuple]]]:
    """Separate pieces of a foreground mask, on a small copy: (label image, [(label, area, bbox)]) largest first."""
    s = min(1.0, COMP_SIDE / max(mask.size))
    small = mask.resize((max(1, round(mask.width * s)), max(1, round(mask.height * s))), Image.NEAREST) if s < 1 else mask.copy()
    small = small.point(lambda v: 255 if v > 127 else 0)
    found, label = [], 1
    while label < 250:
        box = small.point(lambda v: 255 if v == 255 else 0).getbbox()
        if not box:
            break
        px = small.load()
        seed = next(((x, y) for y in range(box[1], box[3]) for x in range(box[0], box[2]) if px[x, y] == 255), None)
        if seed is None:
            break
        ImageDraw.floodfill(small, seed, label)
        only = small.point(lambda v, l=label: 255 if v == l else 0)
        found.append((label, _area(only), only.getbbox()))
        label += 1
    return small, sorted(found, key=lambda t: -t[1])


def try_cut(p: Part) -> None:
    """Cut the product from a plain background, or say why not.

    Astra's review of PR 39, point 3: a separate piece beside the product (a badge, but just as well an applicator, a
    part of the product, a watermark or an author's mark) can't be told apart reliably, so it is never removed: when
    there is one, the photo stays whole (no cut; P3 shows it untouched, with the piece). Also refused when the
    product's outline is ambiguous (it moves when the tolerance changes: part of the packaging has the background's
    colour, e.g. a white cap on a white background), when the product touches the frame (the photo itself cuts it)
    or when it is implausibly small or large."""
    if p.plain is None:
        p.cut_refused = "fotografija nema jednobojnu pozadinu"
        return
    lo, hi = _fg_mask(p.img, p.plain, 2), _fg_mask(p.img, p.plain, 12)
    total = p.img.width * p.img.height
    if not _area(lo):
        p.cut_refused = "na fotografiji nije nađen proizvod"
        return
    labels, comps = _components(lo)
    keep_ids = {comps[0][0]}
    if MULTI_PART.search(p.label or "") and len(comps) > 1:
        # owner 2026-12-29 (V12): a product made of separate physical pieces (a mascara and its wand, a lipstick and its
        # cap) is cut whole: every piece of real size is kept together; specks, letters of a mark or a small badge still
        # stop the cut (they are far smaller than a part of the product)
        big = [c for c in comps[1:MAX_PARTS_CUT] if c[1] >= comps[0][1] * PART_MIN_SHARE]
        keep_ids |= {c[0] for c in big}
    kept = labels.point(lambda v: 255 if v in keep_ids else 0).filter(ImageFilter.MaxFilter(3))
    kept = kept.resize(p.img.size, Image.NEAREST).filter(ImageFilter.MaxFilter(9))
    # everything of the foreground away from the product, at full size (small letters of a watermark count too)
    outside = _area(ImageChops.subtract(lo, kept))
    if outside >= max(SEPARATE_MIN_PX, _area(lo) * SPECK_SHARE):
        p.cut_refused = ("pored proizvoda je odvojen element (možda aplikator, deo proizvoda, vodeni žig ili oznaka "
                         "autorstva); fotografija ostaje cela")
        return
    lo = ImageChops.multiply(lo, kept)
    hi = ImageChops.multiply(hi, kept)
    a_lo = _area(lo)
    if not MIN_FG <= a_lo / total <= MAX_FG:
        p.cut_refused = "proizvod zauzima neuobičajen deo fotografije"
        return
    # a thin rim that moves with the tolerance is only the soft edge; a patch that moves is the product leaking away
    moved = ImageChops.subtract(lo, hi).filter(ImageFilter.MinFilter(5))
    if _area(moved) / a_lo > LEAK_LIMIT:
        p.cut_refused = "ivica proizvoda se ne razlikuje dovoljno od pozadine (izdvajanje bi oštetilo ambalažu)"
        return
    box = lo.getbbox()
    w, h = p.img.size
    if box[0] <= 1 or box[1] <= 1 or box[2] >= w - 1 or box[3] >= h - 1:
        p.cut_refused = "proizvod dodiruje ivicu fotografije"
        return
    # two pixels of the outline are softened so the old background colour does not show as a halo; nothing inside changes
    alpha = lo.filter(ImageFilter.MinFilter(5)).filter(ImageFilter.GaussianBlur(0.8))
    rgba = p.img.convert("RGBA")
    rgba.putalpha(alpha)
    p.cut_box = box
    p.cut = rgba.crop(box)


def prepare(data: bytes, label: str = "", *, cut: bool = True) -> Part:
    im, s, orig = _open(data)
    p = Part(data=data, label=label, img=im, scale0=s)
    p.info = {"original_size": list(orig)}
    p.plain = plain_background(im)
    p.scene = p.plain is None
    if cut:
        try_cut(p)
    return p


def _seed(key: str) -> int:
    return int(hashlib.sha256((key or "cliche").encode()).hexdigest()[:8], 16)


def _theme_tint(text: str) -> tuple[int, int, int] | None:
    t = (text or "").lower()
    for words, tint in THEMES:
        if any(w in t for w in words):
            return tint
    return None


def _mix(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _product_tint(parts: list[Part]) -> tuple[int, int, int] | None:
    """The average colour of the products themselves (cut-outs only), when it has some colour."""
    acc, n = [0, 0, 0], 0
    for p in parts:
        if p.cut is None:
            continue
        small = p.cut.copy()
        small.thumbnail((120, 120))
        st = ImageStat.Stat(small.convert("RGB"), mask=small.getchannel("A").point(lambda v: 255 if v > 200 else 0))
        if st.count[0]:
            for i in range(3):
                acc[i] += st.mean[i]
            n += 1
    if not n:
        return None
    c = tuple(int(x / n) for x in acc)
    return c if max(c) - min(c) > 25 else None


def choose(parts: list[Part], theme: str, category: str = "", requested: str = "auto") -> tuple[str, str, list[int]]:
    """The style, why, and which parts it uses. Asked P1/P2: the products that can be cut cleanly (a cut that would
    damage the packaging, or a photo of a scene, is never cut); the others are left out and named — a product is
    never shown damaged. None can be cut: P3. Automatic: P3 as soon as one photo can't join a common background."""
    everyone = list(range(len(parts)))
    cuttable = [i for i, p in enumerate(parts) if p.cut is not None]
    if requested in ("p1", "p2"):
        if len(cuttable) == len(parts):
            return requested, "stil koji je izabrala vlasnica", everyone
        out = [parts[i] for i in everyone if i not in cuttable]
        names = "; ".join(f"„{p.label}“ ({p.cut_refused})" for p in out)
        if cuttable:
            return requested, f"stil koji je izabrala vlasnica; izostavljeno jer se ne može izdvojiti bez oštećenja: {names}", cuttable
        return "p3", f"{STYLE_LABEL[requested]} nije moguć: {names}; korišćen je mozaik", everyone
    if requested == "p3":
        return "p3", "stil koji je izabrala vlasnica", everyone
    if len(cuttable) < len(parts):
        bad = next(p for p in parts if p.cut is None)
        return "p3", f"fotografije se ne mogu skladno objediniti („{bad.label}“: {bad.cut_refused})", everyone
    t = f"{theme} {category}".lower()
    if any(w in t for w in BEAUTY):
        return "p2", "beauty proizvodi: tematska kompozicija", everyone
    if any(w in t for w in STUDIO):
        return "p1", "studijska scena za ovu vrstu proizvoda", everyone
    return "p2", "tematska kompozicija", everyone


# ------------------------------------------------------------------------------------------------------ drawing
def _gradient(top, bot, horizon, floor_top, floor_bot, w=W, h=H) -> Image.Image:
    im = Image.new("RGB", (w, h), top)
    d = ImageDraw.Draw(im)
    for y in range(h):
        if y < horizon:
            c = _mix(top, bot, y / max(1, horizon))
        else:
            c = _mix(floor_top, floor_bot, (y - horizon) / max(1, h - horizon))
        d.line([(0, y), (w, y)], fill=c)
    return im.convert("RGBA")


def _glow(base: Image.Image, cx, cy, r, color, alpha) -> None:
    small = (base.width // 4, base.height // 4)
    m = Image.new("L", small, 0)
    ImageDraw.Draw(m).ellipse([(cx - r) / 4, (cy - r * 0.7) / 4, (cx + r) / 4, (cy + r * 0.7) / 4], fill=alpha)
    m = m.filter(ImageFilter.GaussianBlur(r / 8)).resize(base.size, Image.BILINEAR)
    g = Image.new("RGBA", base.size, color + (0,))
    g.putalpha(m)
    base.alpha_composite(g)


def _shadow(base: Image.Image, x, w, ybase, color, alpha) -> None:
    pad = 60
    box = Image.new("L", (int(w * 0.9) + 2 * pad, 2 * pad), 0)
    ImageDraw.Draw(box).ellipse([pad, pad - 13, pad + int(w * 0.9), pad + 15], fill=alpha)
    box = box.filter(ImageFilter.GaussianBlur(13))
    sh = Image.new("RGBA", box.size, color + (0,))
    sh.putalpha(box)
    base.alpha_composite(sh, (int(x + w * 0.05) - pad, int(ybase) - pad))


def _reflection(base: Image.Image, im: Image.Image, x, ybase, strength) -> None:
    r = im.transpose(Image.FLIP_TOP_BOTTOM)
    fade = Image.new("L", r.size, 0)
    fd = ImageDraw.Draw(fade)
    for y in range(r.height):
        fd.line([(0, y), (r.width, y)], fill=int(255 * strength * max(0.0, 1 - y / (r.height * 0.33))))
    r.putalpha(ImageChops.multiply(r.getchannel("A"), fade))
    base.alpha_composite(r, (int(x), int(ybase)))


def _arrange(parts: list[Part], seed: int) -> tuple[list[tuple[int, Part, float, bool]], str]:
    """Per part, left to right: its index in `parts`, the part, target height and whether it stands back; the
    arrangement differs from text to text. Nothing is ever enlarged, so a hero is the product whose photo can stand
    tallest. The index travels with the part so its record is never mixed up with another product's (Astra, PR 39)."""
    n = len(parts)
    target = {1: 0.84, 2: 0.8, 3: 0.78, 4: 0.7, 5: 0.64}[n] * H
    kinds = ["linija", "stepenasto", "heroj"] if n >= 3 else (["linija", "stepenasto"] if n == 2 else ["heroj"])
    kind = kinds[seed % len(kinds)]
    if kind == "heroj" and n >= 3:
        hero = max(range(n), key=lambda i: parts[i].cut.height)
        rest = [i for i in range(n) if i != hero]
        order = rest[: (n - 1) // 2] + [hero] + rest[(n - 1) // 2:]
        return [(i, parts[i], target * (1.0 if i == hero else 0.88), False) for i in order], kind
    out = []
    for i, p in enumerate(parts):
        back = kind == "stepenasto" and i % 2 == 0 and n > 1
        out.append((i, p, target * (0.88 if back else 1.0), back))
    return out, kind


def _studio(parts: list[Part], style: str, theme: str, seed: int) -> tuple[Image.Image, list[dict], dict]:
    """P1 / P2: cut-out products on one scene, never overlapping, never enlarged."""
    if style == "p1":
        top, bot, ftop, fbot = WARM[seed % len(WARM)]
        glow_c, sh_c, sh_a, refl = (255, 252, 246), (70, 52, 36), 105, 0.11
        palette = "topla (ivory/pesak)"
    else:
        tint = _theme_tint(theme) or _product_tint(parts) or (214, 230, 238)
        tint = _mix(tint, (255, 255, 255), 0.25) if max(tint) < 200 else tint
        top, bot = _mix(tint, (255, 255, 255), 0.55), _mix(tint, (255, 255, 255), 0.18)
        ftop, fbot = _mix(tint, (120, 140, 150), 0.08), _mix(tint, (90, 110, 120), 0.2)
        glow_c, sh_c, sh_a, refl = (255, 255, 255), _mix(tint, (20, 40, 60), 0.75), 95, 0.17
        palette = "tematska rgb(%d,%d,%d)" % tint
    horizon = int(H * (0.70 + (seed % 5) * 0.01))
    base = _gradient(top, bot, horizon, ftop, fbot)
    gx = [0.3, 0.5, 0.7][seed % 3] * W
    _glow(base, gx, H * 0.38, 640, glow_c, 175)
    if style == "p2":
        _glow(base, W - gx * 0.6, H * 0.8, 360, _mix(top, (150, 200, 225), 0.3), 70)
    plan, kind = _arrange(parts, seed)
    # sizes: never above the photo's own size (cut taken from an image already made smaller only if it was huge)
    sized = []
    for idx, p, th, back in plan:
        cw, ch = p.cut.size
        s = min(1.0, th / ch) * p.scale0          # relative to the ORIGINAL photo, for the record
        s_local = min(1.0, th / ch)
        sized.append([p, s_local, back, s, idx])
    gap = 46
    avail = W - 2 * 90

    def widths():
        return [p.cut.width * sl for p, sl, _, _, _ in sized]
    total = sum(widths()) + gap * (len(sized) - 1)
    if total > avail:                               # too wide: everything a little smaller, same proportions
        f = (avail - gap * (len(sized) - 1)) / sum(widths())
        for t in sized:
            t[1] *= f
            t[3] *= f
        total = sum(widths()) + gap * (len(sized) - 1)
    if len(sized) == 1:
        x = [W * 0.5, W * 0.38, W * 0.62][seed % 3] - total / 2
    else:
        x = (W - total) / 2
    front_base, back_base = H * 0.88, H * 0.88 - 44
    layers, records = [], []
    for p, sl, back, s_orig, idx in sized:
        im = p.cut.resize((max(1, round(p.cut.width * sl)), max(1, round(p.cut.height * sl))), Image.LANCZOS) if sl < 1 else p.cut
        yb = back_base if back else front_base
        if yb - im.height < 8:                     # never cut by the top edge
            yb = im.height + 8
        layers.append((back, im, x, yb))
        records.append({"part_index": idx, "original_size": p.info["original_size"], "placed_size": [im.width, im.height],
                        "position": [int(x), int(yb - im.height)], "scale": round(s_orig, 3), "enlarged": False,
                        "background_removed": True, "edge": "spoljna ivica omekšana 2 px (bez oreola stare pozadine)",
                        "margin_trimmed": False, "cropped": False, "shadow": True, "reflection": True,
                        "retouched": False, "product_changed": False,
                        "background": f"jednobojna pozadina fotografije uklonjena; proizvod na sceni {STYLE_LABEL[style]}"})
        x += im.width + gap
    for back, im, x0, yb in sorted(layers, key=lambda t: not t[0]):   # back row first
        _shadow(base, x0, im.width, yb, sh_c, sh_a)
        _reflection(base, im, x0, yb, refl)
        base.alpha_composite(im, (int(x0), int(yb - im.height)))
    records.sort(key=lambda r: r["part_index"])   # back in the order of `parts`: record i belongs to part i
    return base.convert("RGB"), records, {"arrangement": kind, "palette": palette}


def _trim(p: Part) -> tuple[Image.Image, bool]:
    """A packshot without its empty plain margin (only the margin: the product and some air around it stay)."""
    if p.plain is None:
        return p.img, False
    m = _fg_mask(p.img, p.plain, 4)
    box = m.getbbox()
    if not box:
        return p.img, False
    w, h = p.img.size
    pad = int(0.06 * max(box[2] - box[0], box[3] - box[1]))
    box = (max(0, box[0] - pad), max(0, box[1] - pad), min(w, box[2] + pad), min(h, box[3] + pad))
    return (p.img.crop(box), True) if box != (0, 0, w, h) else (p.img, False)


def _cells(n: int, weights_in: list[float]) -> list[tuple[int, int, int, int]]:
    rows = {1: [1], 2: [2], 3: [3], 4: [2, 2], 5: [3, 2]}[n]
    out, k = [], 0
    rh = (H - GUTTER * (len(rows) - 1)) // len(rows)
    y = 0
    for cols in rows:
        weights = weights_in[k:k + cols]
        free = W - GUTTER * (cols - 1)
        x = 0
        for i in range(cols):
            cw = round(free * weights[i] / sum(weights)) if i < cols - 1 else W - x
            out.append((x, y, cw, rh))
            x += cw + GUTTER
        k += cols
        y += rh + GUTTER
    return out


def _weight(p: Part) -> float:
    src = p.cut if p.cut is not None else p.img
    return max(0.5, min(1.8, src.width / src.height)) * (1.3 if p.scene else 1.0)


def _mosaic(parts: list[Part], theme: str, seed: int) -> tuple[Image.Image, list[dict], dict]:
    """P3: full-height panels edge to edge. A cleanly cut product stands on a toned panel with a soft shadow; a
    packshot that can't be cut sits untouched on a panel of its OWN background colour (seamless); a scene fills its
    panel when that needs no enlarging and crops little, otherwise it is shown whole."""
    tint = _theme_tint(theme) or _product_tint(parts) or (236, 230, 222)
    tones = [_mix(tint, (255, 255, 255), 0.45), _mix(tint, (255, 255, 255), 0.2), _mix(tint, (246, 238, 228), 0.55)]
    base = Image.new("RGB", (W, H), (250, 248, 244))
    records = []
    for i, (p, (x, y, cw, ch)) in enumerate(zip(parts, _cells(len(parts), [_weight(q) for q in parts]))):
        rec = {"part_index": i, "original_size": p.info["original_size"], "position": [x, y], "enlarged": False, "background_removed": False,
               "margin_trimmed": False, "cropped": False, "shadow": False, "reflection": False,
               "retouched": False, "product_changed": False}
        if p.cut is not None:
            tone = tones[(i + seed) % len(tones)]
            panel = _gradient(_mix(tone, (255, 255, 255), 0.3), tone, int(ch * 0.78), _mix(tone, (0, 0, 0), 0.04),
                              _mix(tone, (0, 0, 0), 0.1), w=cw, h=ch)
            s = min(1.0, cw * 0.8 / p.cut.width, ch * 0.8 / p.cut.height)
            im = p.cut.resize((max(1, round(p.cut.width * s)), max(1, round(p.cut.height * s))), Image.LANCZOS) if s < 1 else p.cut
            yb = int(ch * 0.9)
            px = (cw - im.width) // 2
            _shadow(panel, px, im.width, yb, _mix(tone, (30, 30, 30), 0.7), 80)
            panel.alpha_composite(im, (px, yb - im.height))
            base.paste(panel.convert("RGB"), (x, y))
            rec.update({"placed_size": [im.width, im.height], "scale": round(s * p.scale0, 3), "background_removed": True,
                        "shadow": True,
                        "edge": "spoljna ivica omekšana 2 px (bez oreola stare pozadine)",
                        "background": "jednobojna pozadina fotografije uklonjena; proizvod na tonskom panelu"})
            records.append(rec)
            continue
        src, trimmed = _trim(p)
        panel = Image.new("RGB", (cw, ch), p.plain or tones[i % len(tones)])
        sw, sh = src.size
        cover_s = max(cw / sw, ch / sh)
        if p.scene and cover_s <= 1.0 and (sw * cover_s - cw) / (sw * cover_s) <= 0.3 and (sh * cover_s - ch) / (sh * cover_s) <= 0.3:
            im = src.resize((max(cw, round(sw * cover_s)), max(ch, round(sh * cover_s))), Image.LANCZOS)
            ox, oy = (im.width - cw) // 2, (im.height - ch) // 2
            panel.paste(im.crop((ox, oy, ox + cw, oy + ch)), (0, 0))
            rec.update({"placed_size": [cw, ch], "scale": round(cover_s * p.scale0, 3), "cropped": True,
                        "background": "originalna fotografija, ambijent skraćen da popuni panel"})
        else:
            pad = 0.08 if not p.scene else 0.04
            s = min(1.0, cw * (1 - 2 * pad) / sw, ch * (1 - 2 * pad) / sh)
            im = src.resize((max(1, round(sw * s)), max(1, round(sh * s))), Image.LANCZOS) if s < 1 else src
            panel.paste(im, ((cw - im.width) // 2, (ch - im.height) // 2))
            rec.update({"placed_size": [im.width, im.height], "scale": round(s * p.scale0, 3), "margin_trimmed": trimmed,
                        "background": ("originalna pozadina; prazan jednobojni rub skraćen, panel u boji te pozadine" if trimmed
                                       else "originalna fotografija, cela")})
        base.paste(panel, (x, y))
        records.append(rec)
    return base, records, {"arrangement": "mozaik", "palette": "tonski paneli"}


def editorial_fit(p: Part) -> bool:
    """An editorial / campaign photo used whole: a scene, at least 1600 × 900, close to 16:9 (crop ≤ ~10 %)."""
    if not p.scene:
        return False
    w, h = p.info["original_size"]
    return w >= W and h >= H and FOTO_ASPECT[0] <= w / h <= FOTO_ASPECT[1]


def _foto(p: Part) -> tuple[Image.Image, list[dict], dict]:
    im, s, orig = _open(p.data, max_side=4000)
    cs = max(W / im.width, H / im.height)
    big = im.resize((max(W, round(im.width * cs)), max(H, round(im.height * cs))), Image.LANCZOS)
    ox, oy = (big.width - W) // 2, (big.height - H) // 2
    out = big.crop((ox, oy, ox + W, oy + H))
    rec = {"part_index": 0, "original_size": list(orig), "placed_size": [W, H], "position": [0, 0], "scale": round(cs * s, 3), "enlarged": False,
           "background_removed": False, "margin_trimmed": False, "cropped": (big.width, big.height) != (W, H),
           "shadow": False, "reflection": False, "retouched": False, "product_changed": False,
           "background": "originalna fotografija; samo skraćena na 16:9" if (big.width, big.height) != (W, H) else "originalna fotografija"}
    return out, [rec], {"arrangement": "jedna fotografija", "palette": "originalna"}


def render(parts: list[Part], *, theme: str = "", category: str = "", key: str = "", requested: str = "auto",
           editorial: Part | None = None) -> tuple[bytes, list[dict], dict]:
    """The cover (JPEG 1600 × 900), per part what was done, and the style record. `editorial` is the topic's
    editorial photo when there is one; it wins in the automatic choice."""
    seed = _seed(key)
    if editorial is not None and requested == "auto" and editorial_fit(editorial):
        img, recs, extra = _foto(editorial)
        style, why = "foto", "kvalitetna originalna editorial fotografija teme"
        extra["used"] = []
    else:
        if not parts:
            raise ValueError("nema fotografija za naslovnu")
        style, why, used = choose(parts, theme, category, requested)
        chosen = [parts[i] for i in used]
        if style in ("p1", "p2"):
            img, recs, extra = _studio(chosen, style, f"{theme} {category}", seed)
        else:
            img, recs, extra = _mosaic(chosen, f"{theme} {category}", seed)
        extra["used"] = used
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, optimize=True, progressive=True)
    return buf.getvalue(), recs, {"style": style, "style_label": STYLE_LABEL[style], "why": why, **extra}


def processing_summary(recs: list[dict]) -> str:
    """One plain sentence about what was done to the photos, for the record and the approval page."""
    done = ["smanjene (nijedna uvećana)"]
    if any(r.get("background_removed") for r in recs):
        done.append("jednobojna pozadina uklonjena kod " + str(sum(1 for r in recs if r.get("background_removed"))))
    if any(r.get("shadow") for r in recs):
        done.append("dodata diskretna senka" + (" i odraz" if any(r.get("reflection") for r in recs) else ""))
    if any(r.get("margin_trimmed") for r in recs):
        done.append("skraćen prazan rub pozadine")
    if any(r.get("cropped") for r in recs):
        done.append("ambijent skraćen da popuni kadar")
    return ("Fotografije su " + ", ".join(done) + ". Proizvodi nisu menjani: bez retuša, promene boje, oblika, proporcija, "
            "logotipa i etikete, bez AI-ja.")
