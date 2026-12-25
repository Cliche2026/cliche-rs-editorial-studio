"""Deterministic quality checks that run before (and independent of) the QC model, and again after human edits."""
import re

from .products import (BRACKET_ADDRESS, BROKEN_LINK, DOMAIN_TEXT, LINK, STATUS_LABEL, WARN_STATUSES, checked_from_extra, norm,
                       unsafe_links)

CYRILLIC = re.compile(r"[Ѐ-ӿ]")
AI_PHRASES = ["u današnjem brzom svetu", "nije tajna da", "zaronimo", "u svetu u kojem", "game changer", "igra menja",
              "neizostavan deo", "u eri digitalizacije", "bez sumnje,", "hajde da", "kao što svi znamo", "ključno je napomenuti"]
CLICKBAIT = ["nećete verovati", "šok", "šokantno", "neverovatno!", "ovo morate videti", "pogledajte šta se desilo"]
INJECTION = ["ignore previous", "ignore all previous", "ignoriši prethodn", "system prompt", "disregard the above",
             "you are now", "ti si sada"]
# owner 2026-12-25: "ako voliš / ako želiš / ako ti prija" is not the way to address the reader in every paragraph
IF_YOU = re.compile(r"\bako\s+(?:ti|vam|te|vas|se|baš|samo|već|inače|više|uvek)?\s*(?:voli(?:š|te)|žel(?:iš|ite)|prija|traži(?:š|te)|"
                    r"treba|preferira(?:š|te)|planira(?:š|te)|razmišlja(?:š|te)|odgovara)\b", re.I)
MIN_RECOMMENDATIONS = 3     # concrete products, brands, models, places or services in a lifestyle text (owner 2026-12-25)
SIGNS = ["ovan", "bik", "blizanci", "rak", "lav", "devica", "vaga", "skorpija", "strelac", "jarac", "vodolija", "ribe"]


WORDS_MIN, WORDS_MAX = 350, 700   # owner's style guide 2026-12-16: 400–550 words; intro + body, some room either way
# owner 2026-12-21: length follows the kind of text (Milica's article_format). Intro and body are counted together.
# A list of products: about 60–150 words per product plus intro and ending (80–250).
LENGTHS = {"vest": (120, 400, "kratka vest"), "prica": (WORDS_MIN, WORDS_MAX, "lifestyle priča"),
           "vodic": (350, 900, "vodič"), "intervju": (400, 1500, "intervju")}


def length_range(v: dict) -> tuple[int, int, str]:
    extra = v.get("extra") or {}
    fmt = extra.get("article_format") or ""
    if fmt == "lista_proizvoda":
        n = max(1, len([p for p in extra.get("products") or [] if isinstance(p, dict)]))
        return 80 + 60 * n, 250 + 150 * n, f"lista od {n} proizvoda"
    return LENGTHS.get(fmt, (WORDS_MIN, WORDS_MAX, "tekst"))
MEASURED = {"seo_title_length", "meta_description_length", "length", "repetition"}


def _c(check: str, ok: bool, severity: str, message: str) -> dict:
    # a passed yes/no check says "OK", never the failure text (QC read those as contradictions)
    return {"check": check, "ok": ok, "severity": severity, "message": "OK" if ok and check not in MEASURED else message}


def _slug_taken(slug: str, article_id=None) -> str | None:
    """URL of an existing cliche.rs post (archive) or another Studio article already published with this slug."""
    if not slug:
        return None
    try:
        from .. import db
        return db.val("""select url from wp_archive where slug = %s
                         union all
                         select 'Studio članak ' || a.id::text from articles a join article_versions v on v.id = a.current_version_id
                          where v.slug = %s and a.state in ('published', 'publishing', 'scheduled', 'approved')
                            and a.id is distinct from %s::uuid
                         limit 1""", [slug, slug, article_id])
    except Exception:  # no database (pure unit use): the publish-time check on the site still applies
        return None


def run(v: dict, kind: str = "article") -> list[dict]:
    text_all = " ".join(str(v.get(k) or "") for k in ("headline", "subtitle", "intro", "body_md", "seo_title", "meta_description"))
    body = v.get("body_md") or ""
    low = text_all.lower()
    out = []
    out.append(_c("latin_script", not CYRILLIC.search(text_all), "high", "Tekst sadrži ćirilicu; Cliché koristi isključivo latinicu."))
    st = v.get("seo_title") or ""
    out.append(_c("seo_title_length", 0 < len(st) <= 60, "medium", f"SEO naslov ima {len(st)} znakova (cilj: do 60)."))
    md_ = v.get("meta_description") or ""
    out.append(_c("meta_description_length", 120 <= len(md_) <= 160, "medium" if not md_ else "low",
                  f"Meta opis ima {len(md_)} znakova (cilj: 140–155)."))
    slug = v.get("slug") or ""
    out.append(_c("slug_format", bool(re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", slug)) and len(slug) <= 90, "medium",
                  "Slug mora biti malim slovima, latinica bez dijakritika, reči spojene crticom."))
    taken = _slug_taken(slug, v.get("article_id"))
    out.append(_c("slug_unique", not taken, "high",
                  f"Slug već postoji na cliche.rs ({taken}); izaberite drugi." if taken else "OK"))
    inj = [p for p in INJECTION if p in low]
    out.append(_c("prompt_injection", not inj, "high", f"Sumnjive instrukcije u tekstu: {', '.join(inj)}" if inj else "OK"))
    cb = [p for p in CLICKBAIT if p in low]
    out.append(_c("clickbait", not cb, "medium", f"Klikbejt izrazi: {', '.join(cb)}" if cb else "OK"))
    ai = [p for p in AI_PHRASES if p in low]
    out.append(_c("generic_ai_language", len(ai) == 0, "low", f"Generičke fraze: {', '.join(ai)}" if ai else "OK"))
    sents = [s.strip().lower() for s in re.split(r"[.!?]\s", body) if len(s.strip()) > 40]
    dup = len(sents) - len(set(sents))
    out.append(_c("repetition", dup <= 1, "low", f"Ponovljenih rečenica: {dup}"))
    sources = v.get("sources") or []
    if kind == "horoscope":
        signs = (v.get("extra") or {}).get("signs") or {}
        missing = [s for s in SIGNS if s not in signs]
        out.append(_c("all_signs", not missing, "high", f"Nedostaju znakovi: {', '.join(missing)}" if missing else "OK"))
        out.append(_c("disclaimer", bool((v.get("extra") or {}).get("disclaimer")), "high",
                      "Horoskop mora imati napomenu da je zabavnog karaktera."))
        risky = [w for w in ["investirajte", "prestanite sa terapijom", "dijagnoz", "lek ", "kredit"] if w in low]
        out.append(_c("risky_advice", not risky, "high", f"Rizični saveti: {', '.join(risky)}" if risky else "OK"))
    else:
        # owner 2026-12-21: intro + body, range by kind of text; low = information only, never a reason to pad a text
        # that is complete for its kind (link addresses don't count)
        lo, hi, what = length_range(v)
        words = len(re.findall(r"\w+", re.sub(r"\]\([^)]*\)", "]", f"{v.get('intro') or ''} {body}")))
        out.append(_c("length", lo <= words <= hi, "low",
                      f"Tekst ima {words} reči (okvir za {what}: {lo}–{hi}; samo informacija, ne razlog za dopisivanje)."))
        if (v.get("extra") or {}).get("article_format") == "lista_proizvoda":
            # each product of a list gets its own ### subheading with its name (Nina also puts its photo there)
            heads = " ".join(re.findall(r"(?m)^###\s+(.+)$", body)).lower()
            loose = [p.get("name") for p in (v.get("extra") or {}).get("products") or []
                     if isinstance(p, dict) and p.get("name") and p["name"].lower() not in heads]
            out.append(_c("list_subheadings", not loose, "low",
                          ("Proizvodi bez svog ### podnaslova: " + ", ".join(loose[:5])) if loose else "OK"))
        # the style guide wants few, interesting subheadings (## or ###), not many
        out.append(_c("structure_h2", "\n## " in "\n" + body or "\n### " in "\n" + body, "low", "Tekst nema nijedan podnaslov."))
        out.append(_c("has_sources", len(sources) > 0, "medium", "Nema navedenih izvora."))
        quotes = re.findall(r"[„\"]([^“\"]{25,})[“\"]", body)
        out.append(_c("quotes_need_sources", not quotes or len(sources) > 0, "high",
                      "Tekst sadrži citate bez ijednog izvora — citati se ne smeju izmišljati."))
        src_urls = {s.get("url") for s in sources if isinstance(s, dict)}
        extra = v.get("extra") or {}
        # product and brand pages the Studio opened and found working when the text was written (owner 2026-12-15)
        src_urls |= set(extra.get("verified_links") or [])
        src_urls |= {p.get(k) for p in extra.get("products") or [] if isinstance(p, dict) for k in ("url", "shop_url") if p.get(k)}
        known = {norm(u) for u in src_urls if u}
        visible = "\n\n".join(str(v.get(k) or "") for k in ("subtitle", "intro", "body_md"))
        links = re.findall(r"\]\((https?://[^)]+)\)", visible)
        foreign = [l for l in links if norm(l) not in known and "cliche.rs" not in l]
        out.append(_c("unknown_links", not foreign, "medium", f"Linkovi koji nisu iz izvora: {', '.join(foreign[:3])}" if foreign else "OK"))
        # owner 2026-12-18: product link statuses are a warning for the owner only (low: never blocks, never revises)
        prods = [p for p in extra.get("products") or [] if isinstance(p, dict) and p.get("status")]
        bad = [f"{(p.get('brand') or '')} {(p.get('name') or '')}".strip() + f": {STATUS_LABEL.get(p['status'], p['status'])}"
               for p in prods if p["status"] in WARN_STATUSES or (p["status"] == "bez_linka" and p.get("unreported"))]
        out.append(_c("product_links", not bad, "low", ("Linkovi proizvoda za proveru: " + "; ".join(bad[:5])) if bad else "OK"))
        # owner 2026-12-19: a dangerous link (secret, private address) blocks approval until removed; one that may hold
        # a secret waits for her look. Here it is only shown (low: never a paid revision, never a change to the text)
        risky = unsafe_links(v.get("subtitle") or "", v.get("intro") or "", body, checked=checked_from_extra(extra))
        out.append(_c("unsafe_links", not risky, "low",
                      ("Linkovi pre objave: " + "; ".join(f"{u['text']} ({u['level']}: {', '.join(u['reasons'])})" for u in risky[:3]))
                      if risky else "OK"))
        # owner 2026-12-25: information for Dušan and the owner; never a paid revision by itself
        fmt = extra.get("article_format") or ""
        names = {norm(p["url"]) if p.get("url") else f"{p.get('brand') or ''} {p.get('name') or ''}".strip().lower()
                 for p in extra.get("products") or [] if isinstance(p, dict) and (p.get("name") or p.get("brand"))}
        if fmt not in ("vest", "intervju"):
            why = str(extra.get("recommendations_note") or "").strip()
            out.append(_c("recommendations", len(names) >= MIN_RECOMMENDATIONS, "low",
                          f"Konkretnih preporuka: {len(names)} (pravilo: najmanje {MIN_RECOMMENDATIONS} kada tema to prirodno traži)."
                          + (f" Milica: {why}" if why else " Razlog nije naveden.")))
        bare = LINK.sub(" ", visible)
        shown = [m.group(1) for m in LINK.finditer(visible) if DOMAIN_TEXT.match(m.group(1).strip())]
        shown += [m.group(0).strip() for m in BRACKET_ADDRESS.finditer(bare)]
        shown += re.findall(r"https?://[^\s<>\"'\])]+", BRACKET_ADDRESS.sub(" ", bare))
        out.append(_c("visible_addresses", not shown, "low", ("Domeni ili gole adrese u vidljivom tekstu: "
                      + ", ".join(x[:60] for x in shown[:4])) if shown else "OK"))
        plain = " ".join(str(v.get(k) or "") for k in ("headline", "subtitle", "seo_title", "meta_description"))
        md_left = bool(re.search(r"\*\*|\]\(|(?m:^#{1,6}\s)|`", plain)) or bool(BROKEN_LINK.search(visible)) \
            or any(len(re.findall(r"\*\*", x)) % 2 for x in visible.split("\n\n"))
        out.append(_c("visible_markdown", not md_left, "low", "U vidljivom tekstu su ostale oznake za formatiranje (Markdown)."))
        many = len(IF_YOU.findall(visible))
        out.append(_c("reader_address", many <= 2, "low",
                      f"Obraćanje „ako voliš / ako želiš / ako ti prija“ ponavlja se {many} puta."))
        if v.get("section_slug") == "cliche-people":
            out.append(_c("interview_material", bool((v.get("extra") or {}).get("transcript_ref")), "high",
                          "Cliché People: intervju mora imati stvaran transkript ili verifikovan materijal."))
    return out


def blocking(checks: list[dict]) -> bool:
    return any(not c["ok"] and c["severity"] == "high" for c in checks)
