"""Nina's photos INSIDE the text (owner 2026-12-28, Nina V10).

The cover rules (one authentic editorial photo, never an automatic mosaic) now hold for the photos in the text too:

* the art direction depends on the category (beauty, perfume, fashion, lifestyle, cars): DIRECTION;
* a catalogue look is never the default: a product photographed alone on a white or plain background (a packshot) is
  not placed in the text as it is. Authentic editorial and campaign photos come first. When a product has only a
  packshot, Nina may stylize it (the product cut cleanly from its plain background and set in a quiet editorial still
  life with soft light and shadow) — only when the source allows editing, and the processing is recorded for the
  owner's check of the permission at approval. The product itself is never changed, enlarged, recoloured or redrawn;
* before a photo reaches the owner Nina checks it herself (quality()): big and sharp enough, not a banner, not a
  catalogue look. A photo that fails is not placed; the place gets a note and the photo stays among the suggestions;
* Cliché's own AI visuals need no confirmation of someone else's rights (they are Cliché's), but they never show a
  real, named product: ai_prompt() says so in every prompt.

Pillow only: no AI call, no outside service, nothing paid.
"""
from __future__ import annotations

import io
import re

from PIL import Image, ImageFilter

from . import cover_art, images

MIN_W, MIN_H = 900, 560            # a photo in the text is shown about 900 px wide; never enlarged
MIN_SHARPNESS = 20.0               # strength of the strongest 0.5 % of edges at 640 px (sharpness()); blurred or empty photos stay below
MAX_ASPECT, MIN_ASPECT = 2.6, 0.5  # banners and thin strips are not photos for the text
WHITE = 236                        # every channel of the plain background at least this light: "white"

# key -> (name, what Nina looks for, a free-library query, the style of Cliché's own AI visual)
DIRECTION = {
    "parfem": ("parfemi",
               "elegantna editorial kompozicija: materijali (svila, kamen, staklo), senke i refleksije, toplo bočno svetlo",
               "perfume bottle editorial still life silk shadows reflections",
               "elegant editorial perfume still life, glass, silk and stone, soft side light, deep shadows and reflections"),
    "beauty": ("beauty",
               "prirodno svetlo, sofisticirani kadrovi kozmetike, teksture, detalji šminke i kože",
               "makeup texture skin natural light editorial beauty",
               "sophisticated beauty editorial, natural window light, close textures of cosmetics, real skin and makeup details"),
    "moda": ("moda",
             "stilizovani modni kadrovi i kampanjske fotografije, pokret, silueta, materijal",
             "fashion editorial campaign street style",
             "stylised fashion editorial photograph, campaign mood, movement, silhouette and fabric texture"),
    "auto": ("automobili",
             "autentična fotografija baš tog modela u odgovarajućem ambijentu (put, grad, priroda), nikad drugi model",
             "car on road landscape editorial",
             "authentic automotive editorial mood, road and landscape, natural light"),
    # owner 2026-12-29: food, travel and interiors are magazine photos of real places, never a catalogue
    "gastro": ("gastronomija",
               "magazinske fotografije stvarnih jela i ambijenata restorana, prirodno svetlo, detalji i atmosfera",
               "restaurant dish editorial natural light table",
               "editorial food photograph, a real-looking dish and table setting, natural light, magazine mood"),
    "putovanja": ("putovanja",
                  "autentične fotografije stvarnih mesta i ambijenata, karakter grada ili predela, prirodno svetlo",
                  "travel destination editorial street landscape",
                  "authentic travel editorial photograph, a real-looking place, natural light, sense of atmosphere"),
    "enterijer": ("enterijer",
                  "magazinske fotografije stvarnih enterijera: materijali, svetlo, uređen prostor sa karakterom",
                  "interior design editorial natural light",
                  "editorial interior photograph, real-looking styled space, natural light, materials and texture"),
    "lifestyle": ("lifestyle",
                  "autentične, estetski uređene scene iz stvarnog života, prirodno svetlo, bez poziranja za katalog",
                  "lifestyle editorial interior natural light",
                  "authentic, aesthetically styled lifestyle scene, natural light, editorial magazine look"),
}
# Whole words only: "suvu kožu", "Automatski ajlajner", "Autor", "Suveniri" and "Autobusom" are no car texts.
_WORDS = [
    ("parfem", r"\b(?:parfem\w*|edp|edt|kolonjsk\w*|fragrance\w*|perfume\w*)\b"),
    ("auto", r"\b(?:auto|auta|autom|automobil\w*|suv|suv-\w*|vozil[aoiu]\w*|limuzin\w*|kabriolet\w*|karavan\w*|"
             r"krosover\w*|elektricn\w* (?:auto\w*|vozil\w*))\b"),
    ("beauty", r"\b(?:lepot\w*|nega|negu|nege|kozmet\w*|serum\w*|krem\w*|smink\w*|maskar\w*|ruz|ruzev\w*|ajlajner\w*|"
               r"puder\w*|karmin\w*|trepavic\w*|kos[ae]|koz[aeu]|beauty|makeup|derm\w*)\b"),
    ("moda", r"\b(?:mod[aeiu]|modn\w*|fashion|stil|torb\w*|cipel\w*|kaput\w*|haljin\w*|kolekcij\w*|trend\w*)\b"),
    ("gastro", r"\b(?:gastro\w*|hran[aeiu]|restoran\w*|recept\w*|kuhinj\w*|bistro\w*|vin[aoui]|kafan\w*|dezert\w*|"
               r"pic[aeu]|kolac\w*|dorucak|rucak|vecer[aeu])\b"),
    ("putovanja", r"\b(?:putovanj\w*|putuj\w*|destinacij\w*|turizam|turist\w*|hotel\w*|godisnj\w* odmor\w*|vikend\s+u|"
                  r"plaz\w*|planin\w*|travel)\b"),
    ("enterijer", r"\b(?:enterijer\w*|dizajn\s+enterijer\w*|uredjenj\w* stan\w*|dnevn\w* sob\w*|namestaj\w*|dekoracij\w*|interior)\b"),
]
# "miris" is a perfume word only inside a beauty text or next to a perfume product ("miris kafe" is food).
_SCENT = r"\b(?:miris\w*|mirisn\w*)\b"


def _match(text: str) -> str:
    t = images._fold(text or "")
    for key, rx in _WORDS:
        if re.search(rx, t):
            return key
    return ""


def category_key(category: str, headline: str = "", products: list[dict] | None = None) -> str:
    """Which art direction fits. A beauty category (Lepota) wins, except that a perfume headline in it is a perfume
    text; otherwise the headline decides, then the category, then the products' names. Everything else is lifestyle."""
    names = " ".join(f"{p.get('brand') or ''} {p.get('name') or ''}" for p in (products or []) if isinstance(p, dict))
    cat, head, prod = _match(category), _match(headline), _match(names)
    scent = bool(re.search(_SCENT, images._fold(headline or "")))
    if cat in ("beauty", "parfem"):
        return "parfem" if (head == "parfem" or cat == "parfem" or (scent and head in ("", "parfem"))) else "beauty"
    if scent and prod == "parfem":
        return "parfem"
    return head or cat or prod or "lifestyle"


def direction(key: str) -> dict:
    name, look, query, ai = DIRECTION.get(key, DIRECTION["lifestyle"])
    return {"kategorija": name, "trazi": look, "stock_query": query, "ai_style": ai}


def pick_rules(key: str) -> str:
    """The part of the Designer's instruction about photos in the text (replaces the old rule that a clean product
    photo on a neutral background is a good choice in the text)."""
    d = direction(key)
    return ("Fotografije u tekstu biraju se kao editorial, ne kao katalog: kataloška fotografija proizvoda na beloj ili "
            "jednobojnoj pozadini NIJE dobar izbor ni za tekst ni za naslovnu, i mozaik ili kolaž nikada nije podrazumevani izbor. "
            "Prednost uvek imaju autentične editorial i kampanjske fotografije stvarnog proizvoda ili mesta (kandidati sa "
            "izgled='editorial'). Kandidata sa izgled='katalog' izaberi samo kada za to mesto nema editorial kadra koji "
            "verno prikazuje baš taj proizvod: Studio ga tada stilizuje (proizvod ostaje netaknut, menja se samo pozadina) "
            "ili ga ne koristi. Proizvod, ambalaža, boja i logotip moraju biti verno prikazani. "
            f"Za ovu temu ({d['kategorija']}) traži: {d['trazi']}.")


AI_CAPTION = "AI ilustracija (Cliché): atmosfera teme, ne prikazuje konkretan proizvod."


ILLUSTRATION_VIEWS = ("a close detail of materials and texture in soft light",
                      "a wider calm composition with depth and negative space",
                      "an overhead arrangement of natural materials and shadows")


def illustration_prompt(key: str, n: int = 0) -> str:
    """Cliché's own AI editorial illustration for a place whose product photo could not be found (owner 2026-12-29):
    the mood of the category's story, never a product, a brand, a package or a label. n varies the view, so two places
    of one text never get the same picture."""
    d = direction(key)
    view = ILLUSTRATION_VIEWS[n % len(ILLUSTRATION_VIEWS)]
    return ai_prompt(f"Editorial magazine illustration evoking the mood of a {d['kategorija']} story: {view}; "
                     "atmosphere of light, materials and setting only, no object that could be read as a product", key)


def ai_prompt(prompt: str, key: str) -> str:
    """Cliché's own AI visual for a place in the text: the category's style, and never an invented real product."""
    return (f"{prompt}. Style: {direction(key)['ai_style']}. Single photograph, not a collage or grid. No real or named "
            "product, no brand, logo, label or readable text; nothing that imitates a specific existing product.")


# ------------------------------------------------------------------------------------------- looking at a photo
def look(data: bytes) -> dict:
    """editorial (a scene) or katalog (the product alone on a plain background); for a packshot also whether it is
    white and whether the product can be cut cleanly (cover_art's careful cut, never a damaged product)."""
    try:
        p = cover_art.prepare(data, "")
    except Exception as e:  # noqa: BLE001 - an image that can't be read is judged by quality(), not here
        return {"look": "nepoznat", "why": str(e)[:80], "white": False, "cuttable": False}
    if p.scene:
        bg, share = _dominant_plain(p.img)
        if share >= PLAIN_SHARE:   # a packshot whose product touches the frame: still a catalogue look, never cut
            return {"look": "katalog", "why": "proizvod na " + ("beloj" if all(c >= WHITE for c in bg) else "jednobojnoj")
                    + " pozadini", "white": all(c >= WHITE for c in bg), "cuttable": False,
                    "cut_refused": "proizvod dodiruje ivicu fotografije", "plain": list(bg)}
        return {"look": "editorial", "why": "fotografija scene", "white": False, "cuttable": False}
    white = all(c >= WHITE for c in p.plain)
    return {"look": "katalog", "why": "proizvod na " + ("beloj" if white else "jednobojnoj") + " pozadini",
            "white": white, "cuttable": p.cut is not None, "cut_refused": p.cut_refused,
            "plain": list(p.plain)}


PLAIN_SHARE = 0.6                  # this share of the whole photo in the frame's own plain colour: a packshot
FRAME_SHARE = 0.75                 # ... and at least this share of its frame (a product may touch the edge)


def _dominant_plain(im: Image.Image) -> tuple[tuple[int, int, int], float]:
    """The frame's most common colour and the share of the photo in (almost) that colour."""
    small = im.copy()
    small.thumbnail((200, 200))
    fr = cover_art._frame(small)
    med = tuple(sorted(c[i] for c in fr)[len(fr) // 2] for i in range(3))
    close = lambda c: max(abs(c[i] - med[i]) for i in range(3)) <= cover_art.BORDER_TOL  # noqa: E731
    if sum(1 for c in fr if close(c)) / max(1, len(fr)) < FRAME_SHARE:   # a gradient or a scene: no plain backdrop
        return med, 0.0
    px = list(small.getdata())
    return med, sum(1 for c in px if close(c)) / max(1, len(px))


def sharpness(im: Image.Image) -> float:
    """Edge strength of the photo's detailed part: the mean of its strongest 0.5 % of edges at 640 px. A plain
    background counts for nothing either way (a sharp packshot is mostly empty); a blurred photo has no strong edges."""
    g = im.convert("L")
    g.thumbnail((640, 640))
    e = g.filter(ImageFilter.FIND_EDGES)
    hist = e.crop((2, 2, max(3, e.width - 2), max(3, e.height - 2))).histogram()   # the filter's own frame is no edge
    want, acc, total = max(1, sum(hist) // 200), 0, 0
    for v in range(255, -1, -1):
        take = min(hist[v], want - acc)
        acc += take
        total += take * v
        if acc >= want:
            break
    return total / want


def quality(data: bytes, *, stylized: bool = False) -> tuple[bool, list[str]]:
    """Nina's own check of a photo before it goes to the owner. Returns (good, what is wrong)."""
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:  # noqa: BLE001
        return False, [f"fotografija ne može da se pročita ({str(e)[:60]})"]
    w, h = im.size
    bad = []
    if w < MIN_W or h < MIN_H:
        bad.append(f"premala ({w}×{h}, treba najmanje {MIN_W}×{MIN_H}; ne uvećava se)")
    if not MIN_ASPECT <= w / max(1, h) <= MAX_ASPECT:
        bad.append("neobičan format (traka ili baner), nije fotografija za tekst")
    if sharpness(im.convert("RGB")) < MIN_SHARPNESS:
        bad.append("mutna ili prazna fotografija")
    if not stylized and look(data)["look"] == "katalog":
        bad.append("kataloški izgled: proizvod na beloj ili jednobojnoj pozadini")
    return not bad, bad


# A studio shot of a person (fashion look, campaign model) is an editorial photo even on a plain backdrop: never cut,
# never put on a scene, never refused for it (reviewer's probe 2026-12-28).
_PERSON = r"\b(?:manekenk\w*|kampanj\w*|campaign|lookbook|portret\w*|portrait|na modelu|model nosi|modni editorial)\b"


def studio_shot_ok(key: str, text: str = "", person: bool = False) -> bool:
    """A plain-backdrop photo that stays as it is: a person or campaign shot, as Nina saw it (person) or as its words
    say. An object alone (a bag, shoes, a watch), also in fashion, is a packshot; "model" alone proves nothing."""
    return person or (key != "auto" and bool(re.search(_PERSON, images._fold(text or ""))))


def may_process(rights: dict | None) -> tuple[bool, str]:
    """May someone else's photo be processed (stylized) at all? Never from a refused or expired source of the
    product's own brand, nor when the recorded terms limit editing. Allowed here still means: the owner checks the
    real permission for exactly this processing at approval."""
    from .cover import eligible
    return eligible(rights or {})


def stylize(data: bytes, label: str, *, theme: str = "", key: str = "") -> tuple[bytes, dict]:
    """A packshot as a quiet editorial still life (1600 × 900): the product cut cleanly from its plain background,
    standing on a soft tonal scene with light, shadow and a faint reflection. Raises ValueError when the cut would
    damage the product (then the photo is not used)."""
    p = cover_art.prepare(data, label)
    if p.cut is None:
        raise ValueError(p.cut_refused or "proizvod se ne može čisto izdvojiti")
    style = "p1" if any(w in (theme or "").lower() for w in cover_art.STUDIO) else "p2"
    img, recs, info = cover_art._studio([p], style, theme, cover_art._seed(key or label))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90, optimize=True, progressive=True)
    rec = recs[0]
    return buf.getvalue(), {
        "kind": "u_tekstu", "style": "stilizovano", "style_label": "stilizovana fotografija proizvoda (editorial mrtva priroda)",
        "palette": info.get("palette", ""), "size": [cover_art.W, cover_art.H], "parts": [{"product": label, "processing": rec}],
        "processing_note": cover_art.processing_summary(recs),
        "rights_note": ("Stilizovana je fotografija izvora: pozadina je zamenjena, dodati su senka i odraz. Proizvod nije "
                        "menjan. Dozvolu za ovu obradu potvrđuješ pri odobravanju.")}


def prepare_inline(data: bytes, candidate: dict, label: str, *, theme: str = "", key: str = "", art: str = "",
                   edits: bool = False, local_fallback: bool = False) -> dict:
    """What goes into the text from a chosen photo, after Nina's own check. key seeds the stylizing; art is the
    category's art direction (category_key): a fashion or person studio shot is never stylized or refused for its backdrop.
    edits (owner 2026-12-29, V12): a catalogue packshot whose source allows processing is planned for Nina's editorial
    processing (OpenAI Image Edits): nothing is paid here, the answer carries the plan ({"ok": False, "pending": True,
    "plan"}); the old cut-out on a drawn backdrop only when local_fallback.
    {"ok": True, "data", "w", "h", "composition" (None or the stylizing record), "note"} or {"ok": False, "why"}."""
    seen = look(data)
    words = " ".join(str(candidate.get(k) or "") for k in ("alt", "page_title", "caption")) + " " + label
    if seen["look"] == "katalog" and studio_shot_ok(art or (key if key in DIRECTION else ""), words, bool(candidate.get("person"))):
        good, bad = quality(data, stylized=True)   # size and sharpness only: a studio portrait is not a packshot
        if not good:
            return {"ok": False, "why": "fotografija nije prošla Ninu proveru kvaliteta: " + "; ".join(bad)}
        w, h = Image.open(io.BytesIO(data)).size
        return {"ok": True, "data": data, "w": w, "h": h, "composition": None, "original": None, "note": ""}
    if seen["look"] == "katalog" and candidate.get("stock"):
        return {"ok": False, "why": "fotografija iz besplatne biblioteke ima kataloški izgled"}
    if seen["look"] == "katalog":
        ok, why = may_process(candidate.get("rights"))
        if not ok:
            return {"ok": False, "why": f"samo kataloška fotografija, a obrada nije dozvoljena: {why}"}
        good, bad = quality(data, stylized=True)   # the source itself: big and sharp enough
        if not good:
            return {"ok": False, "why": "kataloška fotografija nije prošla Ninu proveru kvaliteta: " + "; ".join(bad)}
        if edits:
            # owner 2026-12-29 (V12): the main processing is an editorial edit of the original photo (OpenAI Image Edits,
            # product protected by a mask and its original pixels); the old cut-out on a drawn backdrop is no longer
            # the main mechanism and is used only where the setting allows it
            from . import editorial_edit
            try:
                pl = editorial_edit.plan(data, label, art_key=art or key, theme=theme,
                                         scene=str(candidate.get("scene") or ""), key=key)
                return {"ok": False, "pending": True, "plan": pl,
                        "why": "kataloška fotografija čeka Ninu editorial obradu (tvoje odobrenje troška)"}
            except editorial_edit.NotProcessable as e:
                if not local_fallback:
                    return {"ok": False, "why": f"samo kataloška fotografija, a editorial obrada nije moguća ({e}); bez troška"}
        try:
            out, rec = stylize(data, label, theme=theme, key=key)
        except ValueError as e:
            return {"ok": False, "why": f"samo kataloška fotografija, a stilizovanje nije moguće ({e})"}
        return {"ok": True, "data": out, "w": cover_art.W, "h": cover_art.H, "composition": rec, "original": data,
                "note": f"„{label}“: imali smo samo katalošku fotografiju, pa je stilizovana (proizvod netaknut)."}
    good, bad = quality(data)
    if not good:
        return {"ok": False, "why": "fotografija nije prošla Ninu proveru kvaliteta: " + "; ".join(bad)}
    w, h = Image.open(io.BytesIO(data)).size
    return {"ok": True, "data": data, "w": w, "h": h, "composition": None, "original": None, "note": ""}
