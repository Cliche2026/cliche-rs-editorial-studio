"""Domestic shops for beauty links (owner 2026-12-22/25).

For cosmetics, make-up, face/body/hair care, perfume and dermo-cosmetics Milica looks for the product on checked shops in
Serbia before she falls back to regional or global pages. The list is the owner's, completed by her in Podešavanja
(setting "domestic_shops"); this default holds only the addresses whose shop and product pages were seen on 2026-12-22.
Unconfirmed ones (sephora.rs, apotekasrbotrade.rs, apotekaprima.rs) are added by the owner once she has checked them.

A shop being trusted as a place to buy says nothing about the right to use its photos: rights stay a separate check
(brand library rights_status), and nothing here touches Nina. Price-comparison sites are never a product link.
"""
from __future__ import annotations

import re

from .. import db

KINDS = ("drogerija", "parfimerija", "apoteka", "beauty_prodavnica", "distributer")

DEFAULT_SHOPS = [
    {"host": "lilly.rs", "kind": "drogerija"},
    {"host": "dm.rs", "kind": "drogerija"},
    {"host": "jasmin.rs", "kind": "parfimerija"},
    {"host": "metropoliten.rs", "kind": "parfimerija"},
    {"host": "alexandar-cosmetics.com", "kind": "beauty_prodavnica"},
    {"host": "benu.rs", "kind": "apoteka"},
    {"host": "drmax.rs", "kind": "apoteka"},
    {"host": "apotekajankovic.rs", "kind": "apoteka"},
    {"host": "apotekaonline.rs", "kind": "apoteka"},
]

# sites that compare prices across shops: they may help to find a shop, never a link for the reader
COMPARISON_HOSTS = {"lori.rs"}

BEAUTY_CATEGORIES = {"lepota"}
BEAUTY_WORDS = re.compile(
    r"\b(?:kozmetik\w*|dermokozmetik\w*|šmink\w*|smink\w*|make-?up\w*|maskar\w*|ruž(?:evi|eve|em|a)? za usne|karmin\w*|"
    r"ajlajner\w*|eyeliner\w*|olovk\w* za oči|puder\w*|korektor\w*|rumenil\w*|senk\w* za oči|parfem\w*|toaletn\w* vod\w*|"
    r"serum\w*|krem(?:a|e|u|om|ama)?|losion\w*|piling\w*|maska za (?:lice|kosu|oči)|balzam\w* za usne|dezodorans\w*|"
    r"neg\w* (?:lica|kože|koze|tela|kose|usana)|negova\w*|šampon\w*|sampon\w*|regenerator\w*|spf\b|zaštit\w* od sunca|"
    r"lak\w* za nokte)\b", re.I)


HOST = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$")


def _host(h: str) -> str:
    h = (h if isinstance(h, str) else "").strip().lower()
    h = re.sub(r"^https?://", "", h).split("/")[0].strip(",; ")
    return h.removeprefix("www.")


def domestic_shops() -> list[dict]:
    """The owner's list (setting "domestic_shops": [{"host", "kind"}]), else the checked default. A saved list with no
    usable entry also gives the default, so a broken setting never leaves a beauty text without shops."""
    value = db.setting("domestic_shops", None)
    out = _clean(value) if isinstance(value, list) else []
    return out or _clean(DEFAULT_SHOPS)


def _clean(rows: list) -> list[dict]:
    out, seen, compare = [], set(), comparison_hosts()
    for r in rows:
        if not isinstance(r, dict):
            continue
        h = _host(r.get("host", ""))
        if not HOST.match(h) or h in seen or h in compare:
            continue
        seen.add(h)
        out.append({"host": h, "kind": r.get("kind") if r.get("kind") in KINDS else "beauty_prodavnica"})
    return out


def comparison_hosts() -> set[str]:
    extra = db.setting("comparison_hosts", None)
    return COMPARISON_HOSTS | ({_host(x) for x in extra if isinstance(x, str)} if isinstance(extra, list) else set())


def is_beauty(category_slug: str | None, *texts: str) -> bool:
    """A beauty topic: the Lepota category, or a topic about cosmetics, make-up, care or perfume in another category."""
    if (category_slug or "") in BEAUTY_CATEGORIES:
        return True
    return any(BEAUTY_WORDS.search(t or "") for t in texts)
