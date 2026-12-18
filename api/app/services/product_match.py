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
           "nova", "novo", "edition", "izdanje", "set", "mini", "travel", "size", "original", "classic", "by", "a", "en",
           "di", "et", "und", "ml", "g", "oz", "spf", "pa", "plus"}
TYPE_VOCAB: set[str] = set()   # filled below
LEVELS = ("tacno", "delimicno", "nepoznato", "pogresno")
LEVEL_LABEL = {"tacno": "potpuno podudaranje u tekstu", "delimicno": "delimično podudaranje u tekstu",
               "nepoznato": "nepoznato: tekst oko slike ne imenuje proizvod", "pogresno": "pogrešan proizvod po tekstu"}
LEVEL_RANK = {"tacno": 3, "delimicno": 2, "nepoznato": 1, "pogresno": 0}


def fold(s: str) -> str:
    """lowercase ASCII words; Serbian Cyrillic transliterated: "Крема за лице" -> "krema za lice"."""
    s = "".join(CYR.get(ch, ch) for ch in (s or "").lower())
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
        self.modifiers = modifiers_in(set(ws))
        self.concentration = concentration_in(name)
        self.codes = [w for w in ws if _code(w)]
        self.numbers = [(ws[i - 1] if i else "", w) for i, w in enumerate(ws) if NUMBER.match(w)
                        and not (i + 1 < len(ws) and ws[i + 1] in ("ml", "g", "l", "oz"))]
        self.volume = volumes_in(f"{name} {product.get('volume') or ''}")
        conc_words = {"edp", "edt", "edc", "eau", "de", "parfum", "toilette", "cologne"} if self.concentration else set()
        self.distinct = [w for w in ws if w not in GENERIC and w not in type_vocab and w not in mod_vocab and w not in conc_words
                         and w not in self.codes and not NUMBER.match(w) and (len(w) >= 2) and not w.isdigit()]
        self.variant_words = [w for w in words(variant) if w not in GENERIC]
        self.variant_label = variant
        self.ids = {k: v for k in ID_KEYS if (v := norm_id(k, product.get(k)))}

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


def compare(ident: Identity, text: str, file_text: str = "") -> tuple[str, list[str], list[str]]:
    """(level, what matches, what contradicts) for one piece of text (a photo's description, its product card, or a
    page's title and address). file_text (a photo's file name) can only add matches and model codes: its numbers are
    often sizes (1080x810, 400), so they never contradict a shade or a number of the name."""
    fws = [w for w in words(file_text) if not DIMENSION.match(w)]
    text_only = text
    text = f"{text} {' '.join(fws)}"
    ws, joined = _hay(text)
    squashed = joined.replace(" ", "")
    if not ws:
        return "nepoznato", [], []
    wrong: list[str] = []
    hits: list[str] = []
    # model codes of the same family: XC90 vs XC40, Q7 vs Q5, S25 vs S24
    for code in ident.codes:
        m = _code(code)
        found = code in ws or (len(code) >= 3 and code in squashed)
        if found:
            hits.append(code)
            continue
        # the same family: the same letters before the number (XC, Q, S) or after it (h in 350h)
        others = sorted({w for w in ws if (n := _code(w)) and n.group(1) == m.group(1) and w != code and n.group(2) != m.group(2)
                         and (m.group(1) or n.group(3) == m.group(3))})
        if not others and not any(c in ws or c in squashed for c in ident.codes):
            # another model of the brand written with other letters (EX30 for an XC90): a code with 2+ digits
            plain_ws = set(words(text))   # as written, not letters joined to a number by _split_codes
            others = sorted({w for w in plain_ws if (n := CODE.match(w)) and 2 <= len(n.group(1)) <= 3 and 2 <= len(n.group(2)) <= 3
                             and n.group(1) not in FILE_PREFIXES and w not in ident.codes and w not in ident.brand_words})
        if others:
            wrong.append(f"drugi model ({', '.join(others[:3]).upper()} umesto {code.upper()})")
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
    their_mods = modifiers_in(ws)
    extra_mods = their_mods - ident.modifiers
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
        v_hits = [w for w in ident.variant_words if w in ws]
        hits += v_hits
    dist_hits = [w for w in ident.distinct if w in ws or (len(w) >= 4 and w in squashed)]
    hits += dist_hits
    if wrong:
        return "pogresno", hits, wrong
    need_codes = all(c in hits for c in ident.codes)
    need_type = not ident.types or bool(ident.types & their_types)
    share = len(dist_hits) / len(ident.distinct) if ident.distinct else 1.0
    if ident.codes and need_codes:   # the model code names it; trim words (Core, Plus) may be missing
        enough_words = share >= 0.5 or not ident.distinct
    else:
        enough_words = share >= (1.0 if len(ident.distinct) <= 2 else 0.6)
    anchored = bool(ident.codes and need_codes) or bool(dist_hits) or bool([n for _, n in ident.numbers if n in hits])
    if ident.codes or ident.distinct or ident.numbers:
        if need_codes and need_type and enough_words and anchored and all(n in hits for _, n in ident.numbers):
            return "tacno", hits, []
    elif ident.types and need_type:   # a product known only by its type ("krema"): the type alone is weak
        return "delimicno", hits, []
    if hits and (dist_hits or any(c in hits for c in ident.codes) or any(n in hits for _, n in ident.numbers)):
        return "delimicno", hits, []
    return "nepoznato", hits, []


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
        elif my_numbers and their_numbers - my_numbers - {n for _, n in ident.numbers} and not my_numbers & their_numbers:
            # a shade given by its number, and the description names another number (not a file size)
            checks.append("druga")
            notes.append(f"druga nijansa ({', '.join(sorted(their_numbers - my_numbers))[:20]} umesto {ident.variant_label})")
        else:
            other_colours = sorted((ws & COLOR_WORDS) - set(mine) - set(ident.all_words) - ident.brand_words)
            if other_colours and not any(w in ws for w in mine):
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
    photo. A full match needs the exact variant too: a variant that is missing or different makes it partial."""
    if ident.empty:
        return {"level": "nepoznato", "scope": "", "hits": [], "wrong": [], "reason": "proizvod nema naziv po kom se prepoznaje",
                "variant": {"status": "", "note": ""}}
    lv_own, h_own, w_own = compare(ident, own, file_text)
    lv_card, h_card, w_card = compare(ident, card) if card else ("nepoznato", [], [])
    if w_own or w_card:
        wrong = w_own or w_card
        return {"level": "pogresno", "scope": "fotografija" if w_own else "kartica", "hits": h_own + h_card, "wrong": wrong,
                "reason": "; ".join(wrong), "variant": {"status": "", "note": ""}}
    best = max((lv_own, "fotografija", h_own), (lv_card, "kartica", h_card), key=lambda x: LEVEL_RANK[x[0]])
    lv_both, h_both, w_both = compare(ident, own + " " + card, file_text)
    if not w_both and LEVEL_RANK[lv_both] > LEVEL_RANK[best[0]]:
        best = (lv_both, "fotografija i kartica", h_both)
    if best[0] in ("tacno", "delimicno"):
        var = variant_check(ident, own + " " + card, file_text, ids)
        level = best[0]
        reason = f"{LEVEL_LABEL[best[0]]} ({best[1]}: {', '.join(sorted(set(best[2])))[:80]})"
        if var["status"] == "druga":
            # PROVEN another variant (volume, shade, colour, size, identifier): never offered for this product's photo
            return {"level": "pogresno", "scope": best[1], "hits": sorted(set(best[2])), "wrong": [var["note"]], "variant": var,
                    "reason": f"dokazano druga varijanta: {var['note']}"}
        if level == "tacno" and var["status"] == "nije potvrđena":
            level = "delimicno"
            reason = f"{LEVEL_LABEL['delimicno']}: proizvod je imenovan, ali {var['note']} ({best[1]})"
        elif var["note"]:
            reason += f"; {var['note']}"
        return {"level": level, "scope": best[1], "hits": sorted(set(best[2])), "wrong": [], "reason": reason, "variant": var}
    if product_page and page:
        lv_p, h_p, w_p = compare(ident, page)
        if w_p:
            return {"level": "pogresno", "scope": "stranica", "hits": h_p, "wrong": w_p,
                    "reason": "stranica proizvoda je o drugom proizvodu: " + "; ".join(w_p), "variant": {"status": "", "note": ""}}
        if lv_p == "tacno":
            var = variant_check(ident, page, "", ids)
            if var["status"] == "druga":
                return {"level": "pogresno", "scope": "stranica", "hits": h_p, "wrong": [var["note"]], "variant": var,
                        "reason": f"stranica je o drugoj varijanti: {var['note']}"}
            return {"level": "delimicno", "scope": "stranica", "hits": h_p, "wrong": [], "variant": var,
                    "reason": "na stranici ovog proizvoda; sama fotografija ga ne imenuje" + (f"; {var['note']}" if var["note"] else "")}
    return {"level": "nepoznato", "scope": "", "hits": [], "wrong": [], "reason": LEVEL_LABEL["nepoznato"], "variant": {"status": "", "note": ""}}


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
