"""Product and brand links in the writer's texts (owner 2026-12-15: most texts promote brands and their products, with
links to the products; owner 2026-12-18: every product links to ITS OWN page, and Studio says whether it really is).

The writer finds product pages with web search. A model can still write a link that does not exist, so before a text goes
on, every outside link in it is opened from our server, once (services/webget: public addresses only, every redirect
checked again, limited size):

* the page answers (2xx)                        -> the link stays;
* the page is gone (404/410), the host does not exist, or it is a private address -> the link is removed, its words stay;
* the site refuses robots (401, 403, 429) or the error is temporary (timeout, 5xx) -> the link stays only if the web
  search really found that page;
* the page redirects to the site's home or a category -> the link stays, with a warning (owner 2026-12-18);
* a link to a media site (Vogue, ELLE...) is never a product link -> removed, unless it is one of the text's sources.

A product's page is also READ, from that same answer (no second request): its title, og:title and structured data
(name, GTIN/EAN, MPN, variant) are compared with the product (services/product_match, the same rules Nina uses). The
result is one status per link (LINK_STATUSES): a reliable identifier that contradicts (another GTIN) beats any matching
name, and "not verified" is never "wrong". Statuses are warnings for the owner; they never start a paid revision.

Citations the web search wrote into the text as "([domain](url))" are recorded with their sentence and paragraph
(secret parts of the address masked) and never removed: the owner decides (owner 2026-12-18/19). Links to cliche.rs and
to the text's own sources are not touched. Nothing here invents or rewrites a URL, and utm_source=openai stays.
"""
from __future__ import annotations

import ipaddress
import re
import time
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from ..config import get_settings
from . import page_images, photo_checks, webget
from . import product_match as pm
from .rss import UnsafeUrl

LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
MAX_CHECKS = 30                 # distinct addresses opened per text (unchanged)
TIME_BUDGET_S = 150             # all link checks of one text (owner review 2026-12-19, point 4): after it no new address
                                # or redirect is opened; the rest is "nije provereno". Same 150 s as Nina's per-article budget
LINK_LIMIT = 64_000             # bytes read from an ordinary link (unchanged)
PRODUCT_PAGE_LIMIT = 768_000    # bytes read from a product's own page: its variant and GTIN are often further down
MAX_PRODUCT_PAGES = 12          # product pages read with the larger limit per text; the rest as ordinary links
ACCEPT = "text/html,application/xhtml+xml,*/*;q=0.8"

# best first; the order decides which of two statuses (Studio's and Dušan's) is shown: always the lower one
LINK_STATUSES = ("potvrdjen", "nepotvrdjena_varijanta", "nije_provereno", "bez_linka", "nedostupan_link", "pogresan_proizvod")
STATUS_LABEL = {"potvrdjen": "Potvrđen", "nepotvrdjena_varijanta": "Nepotvrđena varijanta", "nije_provereno": "Nije provereno",
                "bez_linka": "Bez linka", "nedostupan_link": "Nedostupan link", "pogresan_proizvod": "Pogrešan proizvod"}
# a link problem worth the owner's look (yellow and red); "bez_linka" counts only when the writer did not report it
WARN_STATUSES = {"nepotvrdjena_varijanta", "nedostupan_link", "pogresan_proizvod"}
DOMAIN_TEXT = re.compile(r"^(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+$", re.I)
LANG_ROOT = re.compile(r"[a-z]{2}(?:[-_][a-z]{2})?", re.I)


def norm(url: str) -> str:
    """Same page, written a little differently (http/https, www, trailing slash, tracking parameters, #anchor)."""
    u = urlsplit((url or "").strip())
    host = (u.hostname or "").lower().removeprefix("www.")
    q = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "fbclid", "gclid")))
    return urlunsplit(("https", host, u.path.rstrip("/") or "/", q, ""))


def mask(url: str) -> str:
    """An address fit for records: no user name or password, and secret parts (token, signature, key, expiry) masked
    with the rule Studio already uses for Nina's addresses (photo_checks.safe_url). Only for what is STORED beside the
    text; the text itself and the link the reader clicks are never changed."""
    try:
        p = urlsplit(url or "")
        host = p.hostname or ""
        port = p.port
    except ValueError:
        return ""
    netloc = (f"[{host}]" if ":" in host else host) + (f":{port}" if port else "")
    # also the names safe_url does not know (password, refresh_token, client_secret, otp …: round 3)
    query = "&".join((part.split("=", 1)[0] + "=…") if part.split("=", 1)[0].lower() in SECRET_KEYS | MAYBE_SECRET_KEYS
                     and "=" in part else part for part in p.query.split("&")) if p.query else ""
    return photo_checks.safe_url(urlunsplit((p.scheme, netloc, p.path, query, "")))


def open_link(url: str, limit: int = LINK_LIMIT, stats: dict | None = None, deadline: float | None = None) -> dict:
    """Opens one link like a browser (services/webget, all its protections). Returns
    {"alive": True/False/None, "kind", "code", "final", "html"}; kind is ok, gone, unsafe, blocked, temporary or too_large.
    alive None = no proof either way (the site refused us, or the error was temporary)."""
    try:
        page = webget.get(url, ACCEPT, limit, timeout=min(get_settings().http_timeout, 15), max_redirects=5, stats=stats,
                          deadline=deadline,
                          check_redirect=(lambda _u: "isteklo vreme za proveru linkova" if time.monotonic() >= deadline
                                          else None) if deadline else None)
    except UnsafeUrl as e:
        why = str(e)
        return {"alive": False, "kind": "gone" if "ne postoji" in why else "unsafe", "code": why[:120], "final": url,
                "html": None}
    except webget.Refused as e:   # the text's time budget ran out between two redirects: not checked, not broken
        return {"alive": None, "kind": "limit", "code": str(e)[:120], "final": url, "html": None}
    except webget.TooLarge:
        return {"alive": True, "kind": "too_large", "code": "200", "final": url, "html": None}
    except Exception as e:  # noqa: BLE001 - timeout, broken connection: temporary
        return {"alive": None, "kind": "temporary", "code": type(e).__name__, "final": url, "html": None}
    code = str(page.status)
    if page.status < 400:
        html = None
        if "html" in (page.content_type or "html").lower() or not page.content_type:
            html = page.body.decode("utf-8", errors="replace")
        return {"alive": True, "kind": "ok", "code": code, "final": page.url or url, "html": html}
    if page.status in (404, 410):
        return {"alive": False, "kind": "gone", "code": code, "final": page.url or url, "html": None}
    if page.status >= 500:
        return {"alive": None, "kind": "temporary", "code": code, "final": page.url or url, "html": None}
    return {"alive": None, "kind": "blocked", "code": code, "final": page.url or url, "html": None}


def check(url: str, max_redirects: int = 5) -> tuple[bool | None, str]:
    """True = page answers, False = page is gone, None = the shop did not let us look (unknown)."""
    r = open_link(url)
    return r["alive"], r["code"]


def _as_result(r, url: str) -> dict:
    """A checker may answer (alive, code) like check() (older callers and tests) or a dict like open_link()."""
    if isinstance(r, dict):
        return {"final": url, "html": None, **r}
    alive, code = r
    kind = ("ok" if alive else "gone" if alive is False else
            "temporary" if not str(code).isdigit() or str(code).startswith("5") else "blocked")
    return {"alive": alive, "kind": kind, "code": str(code), "final": url, "html": None}


def moved_away(url: str, final: str) -> str:
    """The product link was redirected to the site's home page or up to a category: the product page is gone even if
    the site answers 200. Returns where it went ("naslovnu stranu", "kategoriju") or ""."""
    if not final or norm(url) == norm(final):
        return ""
    a, b = urlsplit(url).path.strip("/"), urlsplit(final).path.strip("/")
    if not b or LANG_ROOT.fullmatch(b):
        return "naslovnu stranu"
    if a and a != b and (a + "/").startswith(b + "/"):
        return "kategoriju"
    for kind, rx in page_images.PATH_KIND:
        if kind == "category" and rx.search("/" + b + "/") and not rx.search("/" + a + "/"):
            return "kategoriju"
    return ""


def page_facts(html: str, final: str) -> dict:
    """What a page says about its product: title, og:title and the structured data of ONE product (name, brand,
    variant, identifiers). A page that lists several products names none of them reliably. Nothing is executed."""
    info = page_images.read(html or "", final)
    prods = info.get("products") or []
    one = prods[0] if len(prods) == 1 else None
    return {"title": (info.get("html_title") or "")[:200], "og_title": (info.get("title") or "")[:200],
            "ld_name": (one or {}).get("name", ""), "ld_brand": (one or {}).get("brand", ""),
            "ld_variant": (one or {}).get("variant", ""), "ids": dict((one or {}).get("ids") or {}),
            "ld_products": len(prods)}


def judge_page(product: dict, facts: dict, ref_ids: dict | None = None) -> tuple[str, str]:
    """(status, note) for one product page. Order (owner 2026-12-18): identifiers first (another GTIN/EAN = wrong
    product whatever else matches; another MPN = manual check; a SKU is never compared), then the name (another product
    of the line = wrong; nothing named = not verified, never wrong), then the variant (confirmed only when the page
    names it). ref_ids: identifiers already known for this product (its own, or from its confirmed official page)."""
    ident = pm.Identity(product)
    if ident.empty:
        return "nije_provereno", "proizvod nema naziv po kom se prepoznaje"
    mine = dict(ident.ids) or {k: v for k, v in (ref_ids or {}).items() if pm.norm_id(k, v)}
    mine = {k: pm.norm_id(k, v) for k, v in mine.items() if pm.norm_id(k, v)}
    theirs = facts.get("ids") or {}
    id_status, id_note = pm.identifier_check(mine, theirs)
    if id_status == "druga":
        return "pogresan_proizvod", id_note
    text = " · ".join(x for x in (facts.get("og_title"), facts.get("title"), facts.get("ld_brand"), facts.get("ld_name"),
                                  facts.get("ld_variant")) if x)
    if not text.strip():
        return "nije_provereno", "stranica nema naslov ni podatke o proizvodu"
    level, hits, wrong = pm.compare(ident, text)
    if level == "pogresno":
        return "pogresan_proizvod", "stranica je o drugom proizvodu: " + "; ".join(wrong)[:200]
    if level == "nepoznato":
        return "nije_provereno", "stranica ne imenuje ovaj proizvod u naslovu ni u podacima o proizvodu"
    var = pm.variant_check(ident, text, "", theirs)
    if var["status"] == "druga":
        return "pogresan_proizvod", f"dokazano druga varijanta: {var['note']}"[:240]
    seen = ", ".join(sorted(set(hits)))[:80]
    if id_status == "nije potvrđena":
        return "nepotvrdjena_varijanta", id_note[:240]
    if level == "tacno" and var["status"] in ("", "potvrđena"):
        return "potvrdjen", f"stranica imenuje proizvod ({seen})" + ("; " + var["note"] if var["note"] and var["status"] else "")
    if level == "tacno":
        return "nepotvrdjena_varijanta", f"proizvod je imenovan ({seen}), ali {var['note']}"[:240]
    return "nepotvrdjena_varijanta", f"proizvod je delimično imenovan ({seen}); varijanta nije potvrđena"[:240]


def lower(a: str, b: str) -> str:
    """The lower of two statuses (Dušan's and Studio's): an unconfirmed variant never shows as confirmed."""
    ra = LINK_STATUSES.index(a) if a in LINK_STATUSES else 2
    rb = LINK_STATUSES.index(b) if b in LINK_STATUSES else 2
    return LINK_STATUSES[max(ra, rb)]


PRODUCT_FIELDS = ("brand", "name", "url", "price", "shop", "product_type", "variant", "link_kind", "shop_url",
                  "link_status", "no_link_reason")


def verify(body_md: str, products: list, *, keep: set[str], found: set[str], media: set[str],
           checker=None, report: dict | None = None) -> tuple[str, list[dict], list[str], list[str]]:
    """Returns (body with only working outside links, products with checked links, links kept, notes for the owner).
    keep: URLs never touched (sources, cliche.rs). found: pages the web search returned. media: hosts of media sites.
    Each product gets "links": one record per link (official, shop) with its status, and "status": the lowest of them.
    A citation (a link whose words are a domain) is never removed or changed, whatever its page answers (owner
    2026-12-19): a problem is only noted. report, when given, receives what each address answered ("links") and what
    the network did ("network": addresses opened, redirects followed, bytes read)."""
    keep_n = {norm(u) for u in keep}
    found_n = {norm(u) for u in found}
    body_n = {norm(m.group(2)) for m in LINK.finditer(body_md or "")}
    prods = [p for p in products or [] if isinstance(p, dict) and (p.get("name") or p.get("brand"))]
    # product pages are read with the larger limit (at most MAX_PRODUCT_PAGES); the shop's link only if it is in the text
    product_n = []
    for p in prods:
        for k in ("url", "shop_url"):
            if p.get(k) and (k == "url" or norm(p[k]) in body_n) and norm(p[k]) not in product_n:
                product_n.append(norm(p[k]))
    big = set(product_n[:MAX_PRODUCT_PAGES])
    # citations are opened too, also when they are sources of the text, so their check is real (never assumed)
    cite_n = {norm(m.group(2)) for m in LINK.finditer(body_md or "") if DOMAIN_TEXT.match(m.group(1).strip())}
    opened: dict[str, dict] = {}
    verdict: dict[str, tuple[bool, str]] = {}
    notes: list[str] = []
    net = {"opened": 0, "redirects": 0, "bytes": 0, "out_of_time": 0}
    started = time.monotonic()
    deadline = started + TIME_BUDGET_S

    def is_media(url: str) -> bool:
        h = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        return any(h == m or h.endswith("." + m) for m in media)

    def fetch(url: str, n: str) -> dict:
        """One address, opened once: MAX_CHECKS counts addresses opened (each may follow up to 5 redirects, and a
        failed connection is tried once more with the second client, as webget always does)."""
        if net["opened"] >= MAX_CHECKS:
            r = {"alive": None, "kind": "limit", "code": "", "final": url, "html": None}
        elif time.monotonic() >= deadline:
            net["out_of_time"] += 1
            r = {"alive": None, "kind": "limit", "code": "isteklo vreme", "final": url, "html": None}
        else:
            net["opened"] += 1
            limit = PRODUCT_PAGE_LIMIT if n in big else LINK_LIMIT
            stats: dict = {}
            r = _as_result(checker(url) if checker else open_link(url, limit, stats, deadline=deadline), url)
            net["redirects"] += int(stats.get("hops") or 0)
            net["bytes"] += int(stats.get("bytes") or 0)
        opened[n] = r
        return r

    def ok(url: str) -> tuple[bool, str]:
        n = norm(url)
        if n in verdict:
            return verdict[n]
        host = (urlsplit(url).hostname or "").lower()
        own = host == "cliche.rs" or host.endswith(".cliche.rs")
        if own or (n in keep_n and n not in product_n and n not in cite_n):
            res = (True, "izvor")
        elif n in keep_n:
            # a product page or a citation that is also a source of the text: opened, never removed (it is a source)
            fetch(url, n)
            res = (True, "izvor")
        elif is_media(url):
            res = (False, "medijski sajt, nije stranica proizvoda")
        else:
            r = fetch(url, n)
            if r["kind"] == "limit":
                why = "isteklo vreme za proveru" if r.get("code") else "previše linkova za proveru"
                res = (n in found_n, "nađeno pretragom" if n in found_n else why)
            elif r["alive"] is True:
                res = (True, r["code"])
            elif r["alive"] is False:
                res = (False, ("adresa nije bezbedna ili ne postoji" if r["kind"] == "unsafe" else "stranica ne postoji")
                       + f" ({r['code']})")
            else:
                why = "sajt ne dozvoljava proveru" if r["kind"] == "blocked" else "privremena greška"
                res = (n in found_n, f"{why} ({r['code']})" + ("" if n in found_n else ", a pretraga je nije našla"))
        verdict[n] = res
        return res

    def repl(m: re.Match) -> str:
        good, why = ok(m.group(2))
        if DOMAIN_TEXT.match(m.group(1).strip()):
            r = opened.get(norm(m.group(2))) or {}
            if r.get("kind") in ("gone", "unsafe", "blocked", "temporary"):
                notes.append(f"Citat „{m.group(1)[:60]}“ ({mask(m.group(2))[:120]}) ostaje u tekstu, ali ne prolazi "
                             f"proveru: {CITE_CHECK[r['kind']]} ({r.get('code', '')[:60]})")
            return m.group(0)       # a citation: never removed or changed (owner 2026-12-19)
        if not good:
            notes.append(f"Uklonjen link „{m.group(1)[:60]}“ ({mask(m.group(2))[:120]}): {why}")
            return m.group(1)
        return m.group(0)

    body = LINK.sub(repl, body_md or "")
    out_n = {norm(m.group(2)) for m in LINK.finditer(body)}

    def link_record(p: dict, url: str, role: str, ref_ids: dict | None) -> dict:
        n = norm(url)
        rec = {"role": role, "url": mask(url), "in_text": n in out_n}
        if role == "drugi" and n not in body_n:
            return {**rec, "status": "nije_provereno", "note": "drugi link nije u tekstu, pa nije otvaran"}
        good, why = ok(url)
        r = opened.get(n)
        rec["removed"] = not good and n in body_n
        if why == "izvor" and r is None:
            return {**rec, "status": "nije_provereno", "note": "link je cliche.rs ili izvor koji nije stranica proizvoda"}
        if why == "izvor":
            rec["source"] = True    # also a source of the text: kept whatever the page answers
            why = {"gone": "stranica ne postoji", "unsafe": "adresa nije bezbedna", "blocked": "sajt ne dozvoljava proveru",
                   "temporary": "privremena greška"}.get(r["kind"], "") + (f" ({r['code']}); link ostaje jer je izvor teksta"
                                                                           if r["kind"] not in ("ok", "too_large", "limit") else "")
        if why.startswith("medijski"):
            return {**rec, "status": "nedostupan_link", "note": why}
        if r is None or r["kind"] == "limit":
            return {**rec, "status": "nije_provereno", "note": ("isteklo vreme za proveru linkova ovog teksta"
                                                                if (r or {}).get("code") else "previše linkova za proveru u jednom tekstu")}
        rec["code"] = r["code"][:60]
        if r["kind"] in ("gone", "unsafe"):
            return {**rec, "status": "nedostupan_link", "note": why}
        if r["kind"] in ("blocked", "temporary"):
            return {**rec, "status": "nije_provereno", "note": why, "retry": r["kind"] == "temporary"}
        if r["kind"] == "too_large":
            return {**rec, "status": "nije_provereno", "note": "stranica prevelika za proveru"}
        where = moved_away(url, r["final"])
        if where:
            return {**rec, "status": "nedostupan_link", "final": mask(r["final"]),
                    "note": f"link preusmerava na {where}, ne na stranicu proizvoda"}
        if not r.get("html"):
            return {**rec, "status": "nije_provereno", "note": "stranica nije pročitana (nije HTML ili nema sadržaja)"}
        facts = page_facts(r["html"], r["final"])
        status, note = judge_page(p, facts, ref_ids)
        rec.update(status=status, note=note, title=(facts["og_title"] or facts["title"])[:160])
        if facts["ids"]:
            rec["ids"] = {k: v for k, v in facts["ids"].items() if k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "mpn")}
        return rec

    out: list[dict] = []
    for p in prods:
        p = {k: p.get(k) for k in PRODUCT_FIELDS if p.get(k)}
        links: list[dict] = []
        if p.get("url"):
            links.append(link_record(p, p["url"], "glavni", None))
            good, why = ok(p["url"])
            p["link_ok"] = good
            if not good:
                notes.append(f"Proizvod „{p.get('brand', '')} {p.get('name', '')}“ nema ispravan link: {why}")
                # the link is not shown in the text, but its address stays known for Nina's search for official
                # photos on the brand's own site (owner 2026-12-17)
                p["url_removed"] = p.pop("url")
        if p.get("shop_url"):
            # the official page's identifiers (when it really is this product) are the reference for the shop's page
            ref = links[0].get("ids") if links and links[0]["status"] in ("potvrdjen", "nepotvrdjena_varijanta") else None
            links.append(link_record(p, p["shop_url"], "drugi", ref))
        counted = [x for x in links if x["role"] == "glavni" or norm(p["shop_url"]) in body_n]
        if links:
            p["links"] = links
            p["status"] = max((x["status"] for x in counted or links), key=LINK_STATUSES.index)
        else:
            p["status"] = "bez_linka"
            p["unreported"] = p.get("link_status") != "nije_pronadjen"
        out.append(p)
    kept = sorted({m.group(2) for m in LINK.finditer(body)})
    if report is not None:
        report["links"] = {n: {"kind": r["kind"], "code": r["code"][:60], "note": verdict.get(n, (None, ""))[1]}
                           for n, r in opened.items()}
        report["network"] = {**net, "seconds": round(time.monotonic() - started, 1)}
    return body, out, kept, notes


def offline(products: list) -> list[dict]:
    """Test mode never opens outside pages: the products keep their fields, every link is "not verified"."""
    out = []
    for p in products or []:
        if not isinstance(p, dict) or not (p.get("name") or p.get("brand")):
            continue
        p = {k: p.get(k) for k in PRODUCT_FIELDS if p.get(k)}
        links = [{"role": r, "url": mask(p[k]), "in_text": True, "status": "nije_provereno",
                  "note": "probni režim: linkovi se ne otvaraju"} for k, r in (("url", "glavni"), ("shop_url", "drugi"))
                 if p.get(k)]
        p.update({"links": links, "status": "nije_provereno"} if links else
                 {"status": "bez_linka", "unreported": p.get("link_status") != "nije_pronadjen"})
        out.append(p)
    return out


# ------------------------------------------------------------------ citations
def _paragraphs(body: str) -> list[tuple[int, int, str]]:
    """(start, end, text) of each paragraph (blocks separated by an empty line)."""
    out, pos = [], 0
    for block in re.split(r"(\n\s*\n)", body or ""):
        if block.strip() and not re.fullmatch(r"\n\s*\n", block):
            out.append((pos, pos + len(block), block))
        pos += len(block)
    return out


def _sentence(par: str, start: int, end: int) -> str:
    """The sentence of a paragraph around [start:end], with links shown as their words."""
    left = max((par.rfind(x, 0, start) for x in (". ", "! ", "? ", "\n")), default=-1)
    rights = [i for i in (par.find(x, end) for x in (". ", "! ", "? ", "\n")) if i != -1]
    right = min(rights) + 1 if rights else len(par)
    s = par[left + 1:right].strip()
    return LINK.sub(lambda m: m.group(1), s)[:400]


CITE_CHECK = {"ok": "stranica se otvara", "too_large": "stranica se otvara", "gone": "stranica ne postoji",
              "unsafe": "adresa nije bezbedna (nije otvarana)", "blocked": "sajt ne dozvoljava proveru",
              "temporary": "privremena greška", "limit": "nije provereno (limit provera)",
              "not_checked": "nije provereno"}


def citations(body_md: str, checked: dict | None = None) -> list[dict]:
    """The sources web search wrote into the text as a link whose words are a domain, usually "([vichy.rs](url))".
    Nothing in the text changes. For each: domain, the address with its secret parts masked, the words, the sentence
    and the paragraph (counted from 1). "maybe_redundant" is only a suggestion for the owner, and only when the SAME
    page (the same address once tracking parameters are set aside, not merely the same domain) is already linked
    earlier in the same paragraph."""
    out: list[dict] = []
    for i, (s, e, par) in enumerate(_paragraphs(body_md), start=1):
        seen: list[str] = []
        for m in LINK.finditer(par):
            text, url = m.group(1).strip(), m.group(2)
            n = norm(url)
            if DOMAIN_TEXT.match(text):
                before, after = par[max(0, m.start() - 1):m.start()], par[m.end():m.end() + 1]
                out.append({"domain": (urlsplit(url).hostname or "").lower().removeprefix("www."), "url": mask(url),
                            "text": text, "in_parens": before == "(" and after == ")",
                            "openai": "utm_source=openai" in url, "paragraph": i,
                            "sentence": _sentence(par, m.start(), m.end()),
                            "maybe_redundant": n in seen})
                # what the page answered when the text was checked; never opened = "nije provereno", never "ok"
                info = (checked or {}).get(n) or {"kind": "not_checked", "code": ""}
                out[-1]["check"] = {"kind": info["kind"], "code": info["code"], "note": CITE_CHECK.get(info["kind"], info["kind"]),
                                    "warning": info["kind"] in ("gone", "unsafe", "blocked", "temporary")}
            seen.append(n)
    return out


def summary(prods: list[dict], cites: list[dict]) -> dict:
    """Counts for the owner's warning line (Approvals, the decision slide)."""
    counts: dict[str, int] = {}
    for p in prods:
        counts[p.get("status", "bez_linka")] = counts.get(p.get("status", "bez_linka"), 0) + 1
    warn = sum(1 for p in prods if p.get("status") in WARN_STATUSES or (p.get("status") == "bez_linka" and p.get("unreported")))
    return {"by_status": counts, "warnings": warn, "citations": len(cites),
            "maybe_redundant": sum(1 for c in cites if c["maybe_redundant"]),
            "citation_warnings": sum(1 for c in cites if (c.get("check") or {}).get("warning"))}


# ------------------------------------------------------------------ links that must not reach the portal unnoticed
# a value under these names is a secret: the link never goes to the portal as it is (owner 2026-12-19, round 3)
SECRET_KEYS = {"token", "access_token", "refresh_token", "id_token", "auth_token", "authorization", "signature",
               "apikey", "api_key", "password", "passwd", "pwd", "secret", "client_secret", "jwt", "hmac",
               "x-amz-signature", "x-amz-credential", "x-amz-security-token", "x-goog-signature", "x-goog-credential"}
# these names are often harmless (?key=leto, ?session=jesen) but may hold a secret: a person looks before approval
MAYBE_SECRET_KEYS = {"key", "auth", "pass", "sid", "session", "sessionid", "sig", "code", "otp", "ticket"}
LOCAL_SUFFIX = (".local", ".internal", ".lan", ".localhost", ".intranet", ".corp", ".home.arpa")
DANGEROUS, REVIEW = "opasno", "provera"


def unsafe_links(*texts: str, checked: dict | None = None) -> list[dict]:
    """Visible links that must not reach the public portal as they are (owner 2026-12-19). Each finding has a level:
    "opasno" = a user name or password in the address, a value under a secret name (token, signature, password, API
    key), a private/local/loopback address, or an address Studio's check found leading into a private network: approval
    is refused until the link is removed or replaced (the original stays in the immutable version history);
    "provera" = a name that may hold a secret, an address Studio refused for another reason, or one it cannot read:
    the owner confirms after looking. Nothing is removed by Studio; addresses are shown masked."""
    out, seen = [], set()
    for text in texts:
        for m in LINK.finditer(text or ""):
            url = m.group(2)
            n = norm(url)
            if n in seen:
                continue
            danger, review = [], []
            try:
                u = urlsplit(url)
                host = (u.hostname or "").lower()
                if u.username or u.password:
                    danger.append("korisničko ime ili lozinka u adresi")
            except ValueError:
                u, host = None, ""
                review.append("neispravna adresa")
            if u is not None:
                params = parse_qsl(u.query, keep_blank_values=True) + parse_qsl(u.fragment, keep_blank_values=True)
                if any(k.lower() in SECRET_KEYS and v.strip() for k, v in params):
                    danger.append("tajni podatak u adresi (token, potpis, lozinka ili ključ)")
                elif any(k.lower() in SECRET_KEYS | MAYBE_SECRET_KEYS for k, _ in params):
                    review.append("parametar koji može biti tajni podatak (ključ, sesija, kod)")
                try:
                    ip = ipaddress.ip_address(host.strip("[]"))
                    if not ip.is_global:
                        danger.append("privatna ili lokalna IP adresa")
                except ValueError:
                    if host == "localhost" or host.endswith(LOCAL_SUFFIX) or (host and "." not in host):
                        danger.append("lokalna adresa, nije javni sajt")
            chk = (checked or {}).get(n) or {}
            if chk.get("kind") == "unsafe":
                code = str(chk.get("code") or "")
                (danger if "privatnu mrežu" in code else review).append(
                    "Studio je adresu odbio kao nebezbednu pri proveri" + (f" ({code[:80]})" if code else ""))
            if danger or review:
                seen.add(n)
                out.append({"text": m.group(1)[:80], "url": mask(url), "level": DANGEROUS if danger else REVIEW,
                            "reasons": danger + review})
    return out


def mask_dangerous(text: str) -> str:
    """The text with every dangerous link's address masked (for showing old versions to people other than the owner)."""
    bad = {norm(m.group(2)) for m in LINK.finditer(text or "") if unsafe_links(m.group(0))
           and unsafe_links(m.group(0))[0]["level"] == DANGEROUS}
    return LINK.sub(lambda m: f"[{m.group(1)}]({mask(m.group(2))})" if norm(m.group(2)) in bad else m.group(0), text or "")


def checked_from_extra(extra: dict) -> dict:
    """What the last check said about each address, rebuilt from a version's extra (citations and product links)."""
    out: dict = {}
    for c in (extra or {}).get("citations") or []:
        if isinstance(c, dict) and c.get("check"):
            out[norm(c.get("url") or "")] = c["check"]
    return out
