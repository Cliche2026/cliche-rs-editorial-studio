"""Does the text around a photo name THIS product? (owner 2026-12-17, PR 33)

The old check counted the words of the product name and required the first one to be present, so "Hydra-Essentiel"
alone looked like Clarins' Hydra-Essentiel Bi-Phase Serum, and an XC40 photo whose description also mentioned
"Volvo" could pass for an XC90. This module compares a product (brand + name, and its variant when Studio knows it)
with the words that describe one photo, in four levels:

* "tacno"      — full match: every model code, the product type and most of the distinctive words are named;
* "delimicno"  — partial: some of it is named (the line, the model without the type...), nothing contradicts it;
* "nepoznato"  — the text says nothing about the product: NOT wrong, but never shown as confirmed;
* "pogresno"   — the text names something else: another model of the same family (XC40 vs XC90, Q5 vs Q7, S24 vs
                 S25), another product type (serum vs krema, maskara vs ajlajner), a night or eye cream for a cream,
                 EDT for EDP, another shade number of the same line.

Only words that are really there count: nothing is guessed, and a text match is never a visual check or a
confirmation of rights. Serbian (Latin and Cyrillic), English, French, Italian and German names of product types are
understood.
"""
from __future__ import annotations

import re
import unicodedata

CYR = dict(zip("абвгдђежзијклљмнњопрстћуфхцчџш", ["a", "b", "v", "g", "d", "dj", "e", "z", "z", "i", "j", "k", "l", "lj", "m",
                                                  "n", "nj", "o", "p", "r", "s", "t", "c", "u", "f", "h", "c", "c", "dz", "s"]))

# product types: words of one group name the same type in several languages (folded: no accents)
TYPE_GROUPS: dict[str, set[str]] = {
    "serum": {"serum", "seruma", "serumi", "serume", "siero", "concentrate", "koncentrat", "ampule", "ampoule"},
    "krema": {"krema", "kreme", "kremu", "cream", "creme", "crema", "creams", "balm", "balzam", "baume", "gel-krema"},
    "fluid": {"fluid", "fluide", "emulsion", "emulzija", "lotion", "losion", "milk", "mleko", "lait"},
    "maskara": {"maskara", "maskaru", "mascara", "mascaras", "wimperntusche"},
    "ajlajner": {"eyeliner", "ajlajner", "ajlajnera", "liner", "kajal", "khol", "kohl"},
    "karmin": {"karmin", "karmina", "ruz", "lipstick", "labial", "lippenstift", "rossetto"},
    "sjaj za usne": {"gloss", "sjaj", "lipgloss"},
    "puder": {"puder", "powder", "poudre", "cipria"},
    "tecni puder": {"foundation", "fondotinta", "fond"},
    "korektor": {"korektor", "concealer", "correcteur", "anticernes"},
    "rumenilo": {"rumenilo", "blush", "blusher"},
    "senka": {"senka", "senke", "eyeshadow", "shadow", "palette", "paleta"},
    "ulje": {"ulje", "oil", "huile", "olio", "ol"},
    "maska": {"maska", "mask", "masque", "maschera"},
    "tonik": {"tonik", "toner", "tonique", "tonico", "essence", "esencija"},
    "cistac": {"cleanser", "cistac", "nettoyant", "demaquillant", "micelarna", "micellar", "micellaire", "umivanje"},
    "sampon": {"sampon", "shampoo", "shampooing", "shampoing"},
    "regenerator": {"regenerator", "conditioner", "apres-shampooing"},
    "parfem": {"parfem", "perfume", "fragrance", "miris", "eau", "parfum", "profumo"},
    "dezodorans": {"dezodorans", "deodorant", "deo", "antiperspirant"},
    "sat": {"sat", "watch", "montre", "orologio", "uhr"},
    "naocare": {"naocare", "sunglasses", "glasses", "lunettes"},
    "torba": {"torba", "tasna", "bag", "handbag", "sac", "borsa"},
    "patike": {"patike", "sneakers", "sneaker", "trainers"},
    "cipele": {"cipele", "shoes", "chaussures", "boots", "cizme"},
}
# words that change which product of a line it is (a night cream is not the day cream)
MODIFIERS: dict[str, set[str]] = {
    "nocna": {"nocna", "nocni", "nocnu", "night", "nuit", "notte", "nacht"},
    "za oci": {"oci", "eye", "eyes", "yeux", "occhi", "augen", "contour", "kontura"},
    "za telo": {"telo", "body", "corps", "corpo"},
    "za usne": {"usne", "lip", "lips", "levres", "labbra"},
    "za ruke": {"ruke", "hand", "hands", "mains"},
    "za sunčanje": {"spf", "sun", "solaire", "suncanje"},
    "dnevna": {"dnevna", "dnevni", "dnevnu", "day", "jour", "giorno"},
}
NEUTRAL_MODIFIERS = {"dnevna"}   # "krema" names the day cream too: only a night cream contradicts it
PRODUCT_KEYS = ("brand", "name", "url", "url_removed", "link_ok", "removed_why", "variant", "shade", "color", "nijansa", "size",
                "volume", "category", "product_type", "sku", "ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "mpn", "model")
VARIANT_KEYS = ("variant", "shade", "color", "nijansa", "size")
ID_KEYS = ("sku", "ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "mpn")
DIMENSION = re.compile(r"^\d{2,5}x\d{2,5}$|^\d{2,4}w$|^\d@?x$")


def product_fields(p: dict) -> dict:
    """The product as Studio knows it (PR 33): the same fields in the photo test and in production, only those that
    really have a value. Nothing is added."""
    return {k: p[k] for k in PRODUCT_KEYS if isinstance(p, dict) and p.get(k) not in (None, "", [])}
CONCENTRATION = [("edp", re.compile(r"\b(?:edp|eau de parfum)\b")), ("edt", re.compile(r"\b(?:edt|eau de toilette)\b")),
                 ("edc", re.compile(r"\b(?:edc|eau de cologne)\b")), ("ekstrakt", re.compile(r"\b(?:extrait de parfum|elixir)\b"))]
VOLUME = re.compile(r"\b(\d{1,4}(?:[.,]\d)?)\s?(ml|g|l|oz)\b")
CODE = re.compile(r"^([a-z]{1,4})(\d{1,4})([a-z]{0,2})$")      # xc90, q7, s25, x3, a6, glc300
CODE_AFTER = re.compile(r"^()(\d{1,4})([a-z]{1,3})$")            # 350h, 220d, 300e (not 50ml, 100g)
FILE_PREFIXES = {"img", "dsc", "pic", "im", "ph", "sl", "bg", "id", "v", "ver", "rev", "ts", "hd", "uhd", "fhd", "sku", "ean",
                 "web", "mob", "jpg", "png", "cdn", "res", "px", "dpi", "mm", "cm", "kw", "ps", "nm", "kg", "mg", "ml"}
UNITS = {"ml", "g", "l", "oz", "kg", "mg", "cm", "mm", "x", "px", "w", "k"}


def _code(w: str):
    m = CODE.match(w) or CODE_AFTER.match(w)
    if not m or (not m.group(1) and m.group(3) in UNITS):
        return None
    return m
NUMBER = re.compile(r"^\d{2,4}$")
GENERIC = {"the", "and", "za", "i", "sa", "od", "de", "la", "le", "les", "du", "des", "of", "for", "with", "new", "novi",
           "nova", "novo", "edition", "izdanje", "set", "travel", "size", "original", "classic", "by", "a", "en",
           "di", "et", "und", "ml", "g", "oz", "spf", "pa"}
# PR 34 review: words that make another version of a model (Galaxy S25 / S25+ / S25 Ultra, iPhone 17 Pro / Pro Max)
TIERS = {"ultra", "plus", "pro", "max", "mini", "lite", "fe", "edge", "air"}
# Owner 2026-12-18: equipment packages of a CAR model (Volvo EX30 Core / Plus / Ultra). Only for a product that is
# reliably a car (a known car brand, or the product/article says it is a car) AND has a model code: then a package
# written right after the model is noted as the package, not as another model. Other products keep TIERS (S25 Ultra,
# iPhone Pro Max stay other products).
CAR_TRIMS = {"core", "plus", "ultra", "ultimate", "momentum", "inscription", "rdesign", "sportline", "elegance",
             "exclusive", "executive", "highline", "comfortline", "trendline", "titanium"}
CAR_BRANDS = {"volvo", "audi", "bmw", "mercedes", "mercedes-benz", "lexus", "toyota", "volkswagen", "vw", "skoda", "seat",
              "cupra", "porsche", "kia", "hyundai", "mazda", "nissan", "honda", "renault", "peugeot", "citroen", "opel",
              "ford", "fiat", "alfa romeo", "jeep", "land rover", "range rover", "jaguar", "tesla", "polestar", "dacia",
              "suzuki", "subaru", "mitsubishi", "byd", "mg", "genesis", "bentley", "ferrari", "lamborghini", "maserati"}
CAR_WORDS = {"auto", "automobil", "automobila", "automobili", "kola", "car", "cars", "suv", "dzip", "limuzina", "karavan",
             "hecbek", "hatchback", "sedan", "kupe", "coupe", "crossover", "kombi", "vozilo", "vozila"}
TYPE_VOCAB: set[str] = set()   # filled below
# PR 34: words that describe or advertise rather than name (several languages, folded). One of them alone is never
# evidence of a product: "Complex" in Advanced Night Repair … Complex does not make a Double Wear photo a match.
WEAK_WORDS = {"advanced", "ultimate", "intense", "intensive", "intensif", "perfect", "perfecting", "expert", "professional",
              "care", "skin", "skincare", "daily", "essential", "essentials", "active", "activ", "boost", "booster", "glow",
              "complex", "complexe", "multi", "recovery", "repair", "repairing", "reparateur", "hydra", "hydrating", "hydration",
              "hydratant", "hydratante", "moisture", "moisturizing", "moisturising", "ultra", "super", "extra", "total", "age",
              "anti", "youth", "radiance", "bright", "brightening", "lift", "lifting", "firming", "smooth", "soft", "sensitive",
              "natural", "pure", "fresh", "light", "deep", "rich", "nourishing", "renewal", "renew", "regenerating", "power",
              "double", "triple", "long", "lasting", "wear", "longwear", "matte", "limited", "signature", "premium", "luxury",
              "line", "series", "face", "lice", "facial", "visage", "viso", "gesicht", "treatment", "tretman", "formula",
              "technology", "system", "collection", "edition", "family", "porodicni"}
LEVELS = ("tacno", "delimicno", "nepoznato", "pogresno")
LEVEL_LABEL = {"tacno": "potpuno podudaranje u tekstu", "delimicno": "delimično podudaranje u tekstu",
               "nepoznato": "nepoznato: tekst oko slike ne imenuje proizvod", "pogresno": "pogrešan proizvod po tekstu"}
LEVEL_RANK = {"tacno": 3, "delimicno": 2, "nepoznato": 1, "pogresno": 0}


def fold(s: str) -> str:
    """lowercase ASCII words; Serbian Cyrillic transliterated: "Крема за лице" -> "krema za lice"."""
    s = "".join(CYR.get(ch, ch) for ch in (s or "").lower())
    s = re.sub(r"(?<=[a-z0-9])\+", " plus ", s)     # "S25+" names the S25 Plus, not the S25
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    s = re.sub(r"['’`]", "", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def words(s: str) -> list[str]:
    return fold(s).split()


def _split_codes(ws: list[str]) -> list[str]:
    """"glc" "300" stay; "xc90" stays; also join a letter code and its number written apart ("q 7" -> "q7")."""
    out = []
    for i, w in enumerate(ws):
        out.append(w)
        if i + 1 < len(ws) and re.fullmatch(r"[a-z]{1,2}", w) and re.fullmatch(r"\d{1,3}", ws[i + 1]):
            out.append(w + ws[i + 1])
    return out


def types_in(ws: set[str]) -> set[str]:
    return {g for g, vocab in TYPE_GROUPS.items() if ws & vocab}


def modifiers_in(ws: set[str]) -> set[str]:
    return {m for m, vocab in MODIFIERS.items() if ws & vocab}


def concentration_in(text: str) -> set[str]:
    t = " " + fold(text) + " "
    return {k for k, rx in CONCENTRATION if rx.search(t)}


class Identity:
    """What identifies one product, from its brand and name (and variant/shade when Studio has them). Nothing is
    added that the product's own data does not say."""

    def __init__(self, product: dict) -> None:
        self.brand = product.get("brand") or ""
        name = product.get("name") or ""
        variant = " ".join(str(product.get(k) or "") for k in VARIANT_KEYS).strip()
        self.brand_words = set(words(self.brand))
        ws = [w for w in _split_codes(words(name)) if w not in self.brand_words]
        self.all_words = ws
        self.types = types_in(set(ws) | set(words(f"{product.get('category') or ''} {product.get('product_type') or ''}")))
        type_vocab = set().union(*TYPE_GROUPS.values())
        mod_vocab = set().union(*MODIFIERS.values())
        # PR 34: a modifier word INSIDE a commercial name ("Advanced Night Repair": between two words of the name that
        # are not product types) is part of the line's name, not proof of a night cream; it counts as a (weak) name word
        self.line_mods: set[str] = set()
        line_words: list[str] = []
        for i, w in enumerate(ws):
            if w in mod_vocab and 0 < i < len(ws) - 1 and all(
                    x not in type_vocab and x not in mod_vocab and x not in GENERIC for x in (ws[i - 1], ws[i + 1])):
                self.line_mods |= modifiers_in({w})
                line_words.append(w)
        self.modifiers = modifiers_in(set(ws) - set(line_words))
        # the type the ARTICLE gives all its products ("5 seruma …"): only to tell another type apart, never required
        self.context_types = set() if self.types else types_in(set(words(str(product.get("context_type") or ""))))
        self.concentration = concentration_in(name)
        self.codes = [w for w in ws if _code(w)]
        self.numbers = [(ws[i - 1] if i else "", w) for i, w in enumerate(ws) if NUMBER.match(w)
                        and not (i + 1 < len(ws) and ws[i + 1] in ("ml", "g", "l", "oz"))]
        self.volume = volumes_in(f"{name} {product.get('volume') or ''}")
        conc_words = {"edp", "edt", "edc", "eau", "de", "parfum", "toilette", "cologne"} if self.concentration else set()
        # version words of a model (Pro, Max, Ultra, Plus…): each is needed for a full match, and another one written
        # after the model is another version of it
        self.tiers = [w for w in ws if w in TIERS]
        # Owner 2026-12-18: a car model's equipment package (only when the product is reliably a car with a model code)
        hint = set(words(" ".join(str(product.get(k) or "") for k in ("category", "product_type", "context_type"))))
        self.is_car = bool(self.codes or self.letter_codes_raw(name)) and (
            fold(self.brand) in CAR_BRANDS or bool(self.brand_words & {"mercedes", "volvo", "bmw", "audi"}) or bool(hint & CAR_WORDS))
        self.car_trims = [w for w in ws if w in CAR_TRIMS] if self.is_car else []
        if self.car_trims:
            self.tiers = [w for w in self.tiers if w not in self.car_trims]
        self.distinct = [w for w in ws if w not in GENERIC and w not in TIERS and w not in self.car_trims and w not in type_vocab and (w not in mod_vocab or w in line_words)
                         and w not in conc_words and w not in self.codes and not NUMBER.match(w) and (len(w) >= 2) and not w.isdigit()]
        # PR 34: marketing and descriptive words (Advanced, Complex, Repair, Multi…) are weak: alone they never name a
        # product; the distinctive words of the name (Génifique, Synchronized, Nordic, Core…) are strong
        self.weak = [w for w in self.distinct if w in WEAK_WORDS or w in line_words]
        self.strong = [w for w in self.distinct if w not in self.weak]
        # model names written in capitals without a number (GLC, EQS, CLA): a same-length name that differs only in its
        # last letter (GLE, GLA) is another model of the family. Not for a name written all in capitals.
        raw = re.findall(r"[A-Za-z]+", name)
        mixed = any(t != t.upper() for t in re.findall(r"[A-Za-z]+", f"{self.brand} {name}"))
        self.letter_codes = [t.lower() for t in raw if mixed and 3 <= len(t) <= 4 and t.isupper() and t.lower() in ws
                             and t.lower() not in GENERIC and t.lower() not in type_vocab and t.lower() not in conc_words]
        self.variant_words = [w for w in words(variant) if w not in GENERIC]
        self.variant_label = variant
        self.ids = {k: v for k in ID_KEYS if (v := norm_id(k, product.get(k)))}

    @staticmethod
    def letter_codes_raw(name: str) -> bool:
        """a model name in capitals without a number (GLC, EQS)"""
        return any(3 <= len(t) <= 4 and t.isupper() for t in re.findall(r"[A-Za-z]+", name or ""))

    @property
    def empty(self) -> bool:
        return not (self.codes or self.distinct or self.types or self.numbers)

    def label(self) -> str:
        return f"{self.brand} {' '.join(self.all_words)}".strip()


def norm_id(kind: str, value) -> str:
    """An identifier in a comparable form: EAN and every GTIN as 14 digits (EAN-13 = GTIN-13), SKU and MPN as written
    without spaces or case. "" when it isn't a valid value of that kind."""
    if value is None or isinstance(value, bool):
        return ""
    v = str(value).strip()
    if kind in ("ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14"):
        d = re.sub(r"[\s-]", "", v)
        return d.zfill(14) if d.isdigit() and len(d) in (8, 12, 13, 14) else ""
    return re.sub(r"\s+", "", v).lower()[:40] if kind in ("sku", "mpn") else ""


def id_kind(kind: str) -> str:
    return "gtin" if kind in ("ean", "gtin", "gtin8", "gtin12", "gtin13", "gtin14") else kind


def identifier_check(mine: dict, declared: dict) -> tuple[str, str]:
    """(status, note) from DECLARED identifiers only (structured data, data-sku/ean/gtin/mpn), each compared with the
    same kind. PR 33 final review:
    * GTIN/EAN is universal: equal confirms, different PROVES another variant, and nothing else can outweigh that;
    * MPN (the maker's part number) is compared within the same kind: equal supports, different is a contradiction
      that goes to manual check (never an automatic confirmation);
    * a SKU is the seller's own code: different shops number differently, so it is never compared automatically
      (neither a confirmation nor a contradiction);
    * contradicting reliable identifiers never confirm: the candidate stays for the visual/manual check, or is
      rejected when the GTIN proves another variant; a missing identifier is never a confirmation."""
    if not mine:
        return "", ""
    theirs = {k: n for k, v in declared.items() if (n := norm_id(k, v))}
    def pick(kind: str, src: dict) -> str:
        return next((v for k, v in src.items() if id_kind(k) == kind), "")
    my_gtin, their_gtin = pick("gtin", mine), pick("gtin", theirs)
    my_mpn, their_mpn = pick("mpn", mine), pick("mpn", theirs)
    if my_gtin and their_gtin and my_gtin != their_gtin:
        return "druga", "drugi GTIN/EAN (dokazano druga varijanta ili pakovanje; poklapanje SKU ili MPN to ne menja)"
    agree = [k for k, a, b in (("GTIN/EAN", my_gtin, their_gtin), ("MPN", my_mpn, their_mpn)) if a and b and a == b]
    clash = [k for k, a, b in (("MPN", my_mpn, their_mpn),) if a and b and a != b]
    sku_note = " SKU se ne poredi automatski (oznaka prodavca)." if pick("sku", mine) and pick("sku", theirs) else ""
    if clash:
        return "nije potvrđena", f"kontradiktorni identifikatori ({', '.join(agree) or 'nijedan isti'} isti, {', '.join(clash)} drugačiji): " \
                                 f"potrebna ručna provera.{sku_note}"
    if agree:
        return "potvrđena", f"isti identifikator proizvoda ({', '.join(agree)}).{sku_note}"
    return "", f"identifikator proizvoda nije potvrđen.{sku_note}"


def volumes_in(text: str) -> set[str]:
    return {f"{m.group(1).replace(',', '.')}{m.group(2)}" for m in VOLUME.finditer(fold(text))}


def _hay(text: str) -> tuple[set[str], str]:
    ws = _split_codes(words(text))
    return set(ws), " " + " ".join(ws) + " "


def _in_hay(w: str, ws: set[str], toks: list[str], ident: "Identity | None" = None) -> bool:
    """A word of the name is in the text as a WHOLE word (PR 34): written apart ("hydra essentiel"), joined from
    consecutive words ("hyalu" "b5" in "hyalub5", a token that is exactly consecutive words of the name), or split into
    consecutive words ("multi recovery" for "multirecovery"). A longer word that only begins or ends with it is NOT it:
    "complex" is not in "complexion", "mineral" is not in "mineralizing"."""
    if w in ws:
        return True
    for n in (2, 3):
        for i in range(len(toks) - n + 1):
            if "".join(toks[i:i + n]) == w:
                return True
    if ident is not None:
        name = ident.all_words
        for n in (2, 3):
            for i in range(len(name) - n + 1):
                if w in name[i:i + n] and "".join(name[i:i + n]) in ws:
                    return True
    return False


def _code_in(code: str, ws: set[str], toks: list[str]) -> bool:
    """A model code as a word, or inside a word where no digit continues it: "xc90" in "volvoxc90" and "xc90nordic",
    never "q7" in "q70" nor "x3" in "x30"."""
    if code in ws:
        return True
    if len(code) < 3:
        return False
    for t in toks + ["".join(toks[i:i + 2]) for i in range(len(toks) - 1)]:
        i = t.find(code)
        while i >= 0:
            before, after = t[i - 1:i] if i else "", t[i + len(code):i + len(code) + 1]
            if not before.isdigit() and not after.isdigit() and not (code[0].isdigit() and before.isdigit()):
                return True
            i = t.find(code, i + 1)
    return False


def _phrase(ident: "Identity", toks: list[str]) -> int:
    """The longest run of consecutive words of the name (codes and line words included, brand and generic words not)
    that the text writes in the same order: "advanced night repair" = 3."""
    name = [w for w in ident.all_words if w not in GENERIC]
    best = 0
    joined = " " + " ".join(toks) + " "
    for i in range(len(name)):
        for j in range(len(name), i + best, -1):
            if j - i >= 2 and " " + " ".join(name[i:j]) + " " in joined:
                best = j - i
                break
    return best


def detail(ident: "Identity", text: str, file_text: str = "") -> dict:
    """compare() with what it rests on (PR 34): level, hits, wrong, missing words of the name, phrase length and a
    strength that ranks two candidates of the same level (more distinctive words, the type and the line in order weigh
    more than one generic word)."""
    fws = [w for w in words(file_text) if not DIMENSION.match(w)]
    text_only = text
    text = f"{text} {' '.join(fws)}"
    toks = _split_codes(words(text))
    ws = set(toks)
    out = {"level": "nepoznato", "hits": [], "wrong": [], "missing": [], "phrase": 0, "strength": 0, "trim": ""}
    if not ws:
        return out
    wrong: list[str] = []
    hits: list[str] = []
    # model codes of the same family: XC90 vs XC40, Q7 vs Q5, S25 vs S24
    for code in ident.codes:
        m = _code(code)
        if _code_in(code, ws, toks):
            hits.append(code)
            continue
        # the same family: the same letters before the number (XC, Q, S) or after it (h in 350h)
        others = sorted({w for w in ws if (n := _code(w)) and n.group(1) == m.group(1) and w != code and n.group(2) != m.group(2)
                         and (m.group(1) or n.group(3) == m.group(3))})
        if not others and not any(_code_in(c, ws, toks) for c in ident.codes):
            # another model of the brand written with other letters (EX30 for an XC90): a code with 2+ digits
            plain_ws = set(words(text))   # as written, not letters joined to a number by _split_codes
            others = sorted({w for w in plain_ws if (n := CODE.match(w)) and 2 <= len(n.group(1)) <= 3 and 2 <= len(n.group(2)) <= 3
                             and n.group(1) not in FILE_PREFIXES and w not in ident.codes and w not in ident.brand_words})
        if others:
            wrong.append(f"drugi model ({', '.join(others[:3]).upper()} umesto {code.upper()})")
    # another version of the model written right after it: "s25 ultra" / "s25 plus" for the S25, "pro max" for the
    # Pro (PR 34 review). Only after a model code, a model number or a version word of the name.
    trim = ""
    if ident.is_car:
        # Owner 2026-12-18: a car's equipment package right after the model (EX30 Ultra). The article names the model
        # only: the package is noted and the match stays partial, for a visual check. The article names a package
        # (EX30 Core): another package is not a replacement.
        models = set(ident.codes) | set(ident.letter_codes) | {n for _, n in ident.numbers}
        for i in range(len(toks) - 1):
            if toks[i] in models and toks[i + 1] in CAR_TRIMS and toks[i + 1] not in ident.car_trims:
                if ident.car_trims:
                    wrong.append(f"drugi paket opreme ({toks[i].upper()} {toks[i + 1].upper()} umesto "
                                 f"{toks[i].upper()} {' '.join(t.upper() for t in ident.car_trims)})")
                else:
                    trim = toks[i + 1]
                break
    anchors = set(ident.codes) | {n for _, n in ident.numbers} | set(ident.tiers)
    if anchors:
        for i in range(len(toks) - 1):
            if ident.is_car and toks[i + 1] in CAR_TRIMS:
                continue   # a car's equipment package: handled above
            if toks[i] in anchors and toks[i + 1] in TIERS and toks[i + 1] not in ident.tiers:
                wrong.append(f"druga verzija modela ({toks[i].upper()} {toks[i + 1].upper()} umesto "
                             f"{' '.join(w.upper() for w in [toks[i]] + [t for t in ident.tiers if t != toks[i]])})")
                break
    tier_hits = [t for t in ident.tiers + ident.car_trims if t in ws]
    hits += tier_hits
    # model names in capitals without a number (GLC): GLE, GLA… are other models of the family (PR 34)
    for lc in ident.letter_codes:
        if lc in ws:
            continue
        sib = sorted(w for w in ws if len(w) == len(lc) and w.isalpha() and w[:-1] == lc[:-1] and w != lc)
        if sib:
            wrong.append(f"drugi model ({', '.join(sib[:3]).upper()} umesto {lc.upper()})")
    # numbers after a word of the name (a shade, a model number): "rouge dior 999" vs "rouge dior 720"
    plain = " " + " ".join(w for w in _hay(text_only)[1].split() if w not in ident.brand_words) + " "
    for prev, num in ident.numbers:
        if num in ws:
            hits.append(num)
        elif prev and (m_other := re.search(rf" {re.escape(prev)} (\d{{2,4}}) ", plain)):
            other = m_other.group(1)
            if other != num:
                wrong.append(f"drugi broj, nijansa ili model ({prev} {other} umesto {prev} {num})")
    # product type and what kind of that type
    their_types = types_in(ws)
    if ident.types:
        if ident.types & their_types:
            hits += sorted(ident.types & their_types)
        elif their_types:
            wrong.append(f"druga vrsta proizvoda ({', '.join(sorted(their_types))} umesto {', '.join(sorted(ident.types))})")
    elif ident.context_types and their_types and not ident.context_types & their_types:
        # PR 34: the article says what all its products are ("5 seruma"): a photo that names only another type
        # (puder, foundation) is another product of the brand
        wrong.append(f"druga vrsta proizvoda ({', '.join(sorted(their_types))} umesto {', '.join(sorted(ident.context_types))}, "
                     "kako ih navodi tekst)")
    their_mods = modifiers_in(ws)
    extra_mods = their_mods - ident.modifiers - ident.line_mods
    if not ident.modifiers:
        extra_mods -= NEUTRAL_MODIFIERS
    if extra_mods and (not ident.types or ident.types & their_types):
        wrong.append(f"drugi proizvod iste vrste ({', '.join(sorted(extra_mods))})")
    hits += sorted(ident.modifiers & their_mods)
    conc = concentration_in(text)
    if ident.concentration and conc:
        if ident.concentration & conc:
            hits += sorted(ident.concentration & conc)
        else:
            wrong.append(f"druga koncentracija ({', '.join(sorted(conc)).upper()} umesto {', '.join(sorted(ident.concentration)).upper()})")
    if ident.variant_words:
        hits += [w for w in ident.variant_words if w in ws]
    dist_hits = [w for w in ident.distinct if _in_hay(w, ws, toks, ident)]
    hits += dist_hits
    strong_hits = [w for w in ident.strong if w in dist_hits]
    phrase = _phrase(ident, toks)
    code_hits = [c for c in ident.codes if c in hits]
    num_hits = [n for _, n in ident.numbers if n in hits]
    out["trim"] = trim
    out.update(hits=hits, phrase=phrase, missing=[w for w in ident.distinct + ident.tiers + ident.car_trims
                                                  if w not in dist_hits and w not in tier_hits],
               strength=12 * len(code_hits) + 8 * len(strong_hits) + 6 * len(num_hits) + 3 * (len(dist_hits) - len(strong_hits))
               + (6 if ident.types & their_types else 0) + (4 * phrase if phrase >= 2 else 0) - (5 if trim else 0))
    if wrong:
        out.update(level="pogresno", wrong=wrong)
        return out
    need_codes = all(c in hits for c in ident.codes)
    need_type = not ident.types or bool(ident.types & their_types)
    share = len(dist_hits) / len(ident.distinct) if ident.distinct else 1.0
    # PR 34: every distinctive word of the name is needed for a full match (Core of XC90 Nordic Core too); of the
    # descriptive words most are enough
    enough_words = len(strong_hits) == len(ident.strong) and share >= (1.0 if len(ident.distinct) <= 2 else 0.6)
    if ident.distinct and not ident.strong:
        # a name made only of marketing words (Advanced Night Repair, Double Wear) names the product only WHOLE
        enough_words = len(dist_hits) == len(ident.distinct)
    enough_words = enough_words and len(tier_hits) == len(ident.tiers) + len(ident.car_trims)
    # one generic word is never an anchor: a code, a number, a distinctive word or two words of the name in order
    anchored = bool(code_hits) or bool(strong_hits) or bool(num_hits) or phrase >= 2
    if ident.codes or ident.distinct or ident.numbers:
        if need_codes and need_type and enough_words and anchored and len(num_hits) == len(ident.numbers) and not trim:
            out["level"] = "tacno"
            return out
    elif ident.types and need_type:   # a product known only by its type ("krema"): the type alone is weak
        out["level"] = "delimicno"
        return out
    if anchored:
        out["level"] = "delimicno"
    return out


def compare(ident: Identity, text: str, file_text: str = "") -> tuple[str, list[str], list[str]]:
    """(level, what matches, what contradicts) for one piece of text (a photo's description, its product card, or a
    page's title and address). file_text (a photo's file name) can only add matches and model codes: its numbers are
    often sizes (1080x810, 400), so they never contradict a shade or a number of the name."""
    d = detail(ident, text, file_text)
    return d["level"], d["hits"], d["wrong"]


def variant_check(ident: Identity, text: str, file_text: str = "", ids: dict | None = None) -> dict:
    """Is the exact variant the text asks for named? {"status": "", "potvrđena", "druga" or "nije potvrđena", "note"}.
    "" = the product names no variant. A missing detail is "nije potvrđena", never proof of a match and never
    "wrong"; a reliably named different volume, colour or identifier is "druga" (another variant of the product)."""
    hay = f"{text} {file_text}"
    ws = set(_split_codes(words(hay)))
    checks, notes = [], []
    id_status, id_note = identifier_check(ident.ids, ids or {})
    if id_status:
        checks.append(id_status)
    if id_note:
        notes.append(id_note)
    if ident.volume:
        theirs = volumes_in(hay)
        if ident.volume & theirs:
            checks.append("potvrđena")
        elif theirs:
            checks.append("druga")
            notes.append(f"druga zapremina ({', '.join(sorted(theirs))} umesto {', '.join(sorted(ident.volume))})")
        else:
            checks.append("nije potvrđena")
            notes.append(f"zapremina {', '.join(sorted(ident.volume))} nije potvrđena")
    if ident.variant_words:
        mine = [w for w in ident.variant_words if w not in TYPE_VOCAB]
        their_numbers = {w for w in words(text) if NUMBER.match(w)} - {re.sub(r"\D", "", v) for v in volumes_in(text)}
        my_numbers = {w for w in mine if NUMBER.match(w)}
        if mine and all(w in ws for w in mine):
            checks.append("potvrđena")
        elif not ident.is_car and my_numbers and their_numbers - my_numbers - {n for _, n in ident.numbers} and not my_numbers & their_numbers:
            # a shade given by its number, and the description names another number (not a file size)
            checks.append("druga")
            notes.append(f"druga nijansa ({', '.join(sorted(their_numbers - my_numbers))[:20]} umesto {ident.variant_label})")
        else:
            other_colours = sorted((ws & COLOR_WORDS) - set(mine) - set(ident.all_words) - ident.brand_words)
            if other_colours and (not ident.is_car or bool(set(mine) & COLOR_WORDS)) and not any(w in ws for w in mine):
                checks.append("druga")
                notes.append(f"druga nijansa ili boja ({', '.join(other_colours[:3])} umesto {ident.variant_label})")
            else:
                checks.append("nije potvrđena")
                notes.append(f"varijanta „{ident.variant_label}“ nije potvrđena")
    hw = set(_split_codes(words(text)))
    missing_mods = ident.modifiers - modifiers_in(hw | set(words(file_text)))
    if missing_mods:
        checks.append("nije potvrđena")
        notes.append(f"nije potvrđeno da je {', '.join(sorted(missing_mods))}")
    if ident.concentration and not concentration_in(hay):
        checks.append("nije potvrđena")
        notes.append(f"koncentracija {', '.join(sorted(ident.concentration)).upper()} nije navedena")
    status = ("druga" if "druga" in checks else "nije potvrđena" if "nije potvrđena" in checks
              else "potvrđena" if checks else "")
    return {"status": status, "note": "; ".join(notes)}


def judge(ident: Identity, own: str, card: str = "", page: str = "", *, product_page: bool = False, file_text: str = "",
          ids: dict | None = None) -> dict:
    """The level of one photo, looking at its own words first (alt, title; file_text = its file name), then its
    product card (or the structured data of the product it belongs to), then, on a product's own page only, the
    page's title and address. On a category, collection or campaign page the page's title says nothing about one
    photo. A full match needs the exact variant too: a variant that is missing or different makes it partial.
    PR 34: the result also says how strong the match is ("strength") and which words of the name are missing."""
    def res(level, scope, d, reason, var=None, wrong=None):
        return {"level": level, "scope": scope, "hits": sorted(set(d["hits"])) if d else [], "wrong": wrong or [],
                "reason": reason, "variant": var or {"status": "", "note": ""}, "strength": d["strength"] if d else 0,
                "missing": d["missing"] if d else [], "phrase": d["phrase"] if d else 0, "trim": (d or {}).get("trim", "")}
    if ident.empty:
        return res("nepoznato", "", None, "proizvod nema naziv po kom se prepoznaje")
    d_own = detail(ident, own, file_text)
    d_card = detail(ident, card) if card else {"level": "nepoznato", "hits": [], "wrong": [], "missing": [], "phrase": 0, "strength": 0,
                                               "trim": ""}
    if d_own["wrong"] or d_card["wrong"]:
        d = d_own if d_own["wrong"] else d_card
        d = {**d, "hits": d_own["hits"] + d_card["hits"]}
        return res("pogresno", "fotografija" if d_own["wrong"] else "kartica", d, "; ".join(d["wrong"]), wrong=d["wrong"])
    best = max((d_own, "fotografija"), (d_card, "kartica"), key=lambda x: (LEVEL_RANK[x[0]["level"]], x[0]["strength"]))
    d_both = detail(ident, own + " " + card, file_text)
    if not d_both["wrong"] and (LEVEL_RANK[d_both["level"]], d_both["strength"]) > (LEVEL_RANK[best[0]["level"]], best[0]["strength"]) \
            and LEVEL_RANK[d_both["level"]] > LEVEL_RANK[best[0]["level"]]:
        best = (d_both, "fotografija i kartica")
    d, scope = best
    if d["level"] in ("tacno", "delimicno"):
        var = variant_check(ident, own + " " + card, file_text, ids)
        level = d["level"]
        reason = f"{LEVEL_LABEL[level]} ({scope}: {', '.join(sorted(set(d['hits'])))[:80]})"
        if var["status"] == "druga":
            # PROVEN another variant (volume, shade, colour, size, identifier): never offered for this product's photo
            return res("pogresno", scope, d, f"dokazano druga varijanta: {var['note']}", var, wrong=[var["note"]])
        if level == "tacno" and var["status"] == "nije potvrđena":
            level = "delimicno"
            reason = f"{LEVEL_LABEL['delimicno']}: proizvod je imenovan, ali {var['note']} ({scope})"
        elif var["note"]:
            reason += f"; {var['note']}"
        if level == "delimicno" and d["missing"]:
            reason += f"; nije potvrđeno: {', '.join(d['missing'][:5])}"
        if d.get("trim"):
            reason += f"; {trim_note(ident, d['trim'])}"
        return res(level, scope, d, reason, var)
    if product_page and page:
        d_p = detail(ident, page)
        if d_p["wrong"]:
            return res("pogresno", "stranica", d_p, "stranica proizvoda je o drugom proizvodu: " + "; ".join(d_p["wrong"]),
                       wrong=d_p["wrong"])
        if d_p["level"] == "tacno":
            var = variant_check(ident, page, "", ids)
            if var["status"] == "druga":
                return res("pogresno", "stranica", d_p, f"stranica je o drugoj varijanti: {var['note']}", var, wrong=[var["note"]])
            return res("delimicno", "stranica", {**d_p, "strength": 0}, "na stranici ovog proizvoda; sama fotografija ga ne imenuje"
                       + (f"; {var['note']}" if var["note"] else ""), var)
        if d_p["level"] == "delimicno" and d_p.get("trim"):
            # the product's page is about one equipment package of the model the article names in general (EX30 Ultra)
            return res("delimicno", "stranica", {**d_p, "strength": 0}, "na stranici ovog modela; sama fotografija ga ne imenuje; "
                       + trim_note(ident, d_p["trim"]))
    return res("nepoznato", "", None, LEVEL_LABEL["nepoznato"])


def trim_note(ident: "Identity", trim: str) -> str:
    model = " ".join(w.upper() for w in ident.codes or ident.letter_codes) or "model"
    return f"paket opreme {trim.upper()} (tekst govori o modelu {model} uopšte; potrebna vizuelna provera)"




def variant_key(text: str) -> str:
    """Words that tell two variants apart (shade numbers, colours, volumes, codes): two photos with different keys are
    never treated as duplicates."""
    ws = words(text)
    keep = [w for w in ws if NUMBER.match(w) or _code(w) or w in COLOR_WORDS] + [f"{a}{b}" for a, b in VOLUME.findall(fold(text))]
    return " ".join(sorted(set(keep)))


COLOR_WORDS = {"crna", "crni", "black", "noir", "nero", "bela", "beli", "white", "blanc", "bianco", "crvena", "crveni", "red",
               "rouge", "rosso", "plava", "plavi", "blue", "bleu", "zelena", "zeleni", "green", "vert", "siva", "sivi", "grey",
               "gray", "gris", "roze", "pink", "rose", "nude", "bez", "beige", "braon", "brown", "smeda", "zlatna", "gold",
               "srebrna", "silver", "ljubicasta", "purple", "violet", "zuta", "yellow", "narandzasta", "orange", "bordo",
               "burgundy", "coral", "koral", "berry", "plum", "mauve", "taupe", "navy", "teget", "kamel", "camel", "ivory"}

TYPE_VOCAB.update(*TYPE_GROUPS.values())
