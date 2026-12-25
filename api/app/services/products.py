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
from urllib.parse import unquote, urlsplit, urlunsplit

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


# parameters that only follow the reader; the page is the same without them (owner 2026-12-25)
TRACKING = re.compile(r"^(?:utm_[a-z0-9_]+|fbclid|gclid|gbraid|wbraid|msclkid|srsltid|mc_cid|mc_eid|igshid|yclid)$", re.I)


def norm(url: str) -> str:
    """Same page, written a little differently (http/https, www, trailing slash, tracking parameters, #anchor)."""
    u = urlsplit((url or "").strip())
    host = (u.hostname or "").lower().removeprefix("www.")
    q = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "fbclid", "gclid"))
                 and not TRACKING.match(p.split("=", 1)[0]))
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
    query = "&".join((part.split("=", 1)[0] + "=…") if "=" in part and _key(part.split("=", 1)[0]) in _SECRET_N | _MAYBE_N
                     else part for part in p.query.replace("&amp;", "&").split("&")) if p.query else ""
    path = "/".join(seg.split(";", 1)[0] + (";…" if ";" in seg else "") for seg in p.path.split("/"))   # ;jsessionid=…
    masked = photo_checks.safe_url(urlunsplit((p.scheme, netloc, path, query, "")))
    q = urlsplit(masked)
    if "/" in "".join(_dec(x) for x in q.path.split("/")):   # an encoded slash (%2F) hides segments: nothing of the path
        return urlunsplit((q.scheme, q.netloc, "/…", q.query, ""))
    # round 5: EVERY value after a secret marker (/token/, /reset/, /session/… also encoded) becomes a plain "…", short
    # or long; a fingerprint of a short value could be guessed back. JWT segments too.
    segs = q.path.split("/")
    segs = [("…" if (i and _key(_dec(segs[i - 1])) in _AFTER_N and x) or JWT.match(_dec(x)) else x)
            for i, x in enumerate(segs)]
    return urlunsplit((q.scheme, q.netloc, "/".join(segs), q.query, ""))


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


PRODUCT_FIELDS = ("brand", "name", "url", "price", "shop", "product_type", "variant", "kind", "link_kind", "shop_url",
                  "link_status", "no_link_reason")


def verify(body_md: str, products: list, *, keep: set[str], found: set[str], media: set[str],
           checker=None, report: dict | None = None, comparison: set[str] | None = None
           ) -> tuple[str, list[dict], list[str], list[str]]:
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

    def is_media(url: str, hosts: set[str] = media) -> bool:
        h = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        return any(h == m or h.endswith("." + m) for m in hosts)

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
        if not own and comparison and is_media(url, comparison):
            # owner 2026-12-22/25: a price-comparison site is never the reader's link, also when the topic lists it as
            # a source (the page stays among the sources; only the link in the text goes)
            res = (False, "sajt za poređenje cena, nije stranica proizvoda")
        elif own or (n in keep_n and n not in product_n and n not in cite_n):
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
        if why.startswith(("medijski", "sajt za poređenje")):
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


def drop_repeated(body_md: str, every: bool = False) -> tuple[str, list[int]]:
    """Owner 2026-12-22/25: a search citation (a link whose words are a domain, usually "([vichy.rs](url))") that leads to
    the SAME page already linked earlier in the same paragraph, typically the product's own link, is a repeat: it leaves
    the visible text. Only citations in brackets go, the way search writes them: "([a.rs](A), [b.rs](B))" loses one
    member with its comma or semicolon, and the brackets only when nothing is left in them. A citation that is part of a
    sentence ("prema sajtu [a.rs](A)") stays as it is, and so does any address that is not safe as it is (it must stay
    visible for the owner's look, round 4). The same domain is not the same page: other citations stay. Its record stays
    in extra.citations (citations() of the text before this). Returns the text and the positions (counted from 0, in
    the order citations() lists them) of the citations taken out.
    every=True (owner 2026-12-25): no domain in brackets stays in the visible text, whatever page it leads to."""
    out, removed, pos, k = [], [], 0, -1
    for s, e, par in _paragraphs(body_md):
        out.append(body_md[pos:s])
        links = list(LINK.finditer(par))
        drop, index, seen = set(), {}, set()
        for j, m in enumerate(links):
            n = norm(m.group(2))
            if DOMAIN_TEXT.match(m.group(1).strip()):
                k += 1
                index[j] = k
                if (every or n in seen) and not url_findings(m.group(2))[0]:
                    drop.add(j)
            seen.add(n)
        # bracket groups made only of citations: "(" link [ ,; link ]* ")"
        groups, j = [], 0
        while j < len(links):
            a = links[j].start()
            pre = par[:a].rstrip(" \t")
            if j in index and pre.endswith("("):
                members, b, ok = [j], links[j].end(), False
                while True:
                    rest = par[b:]
                    gap = len(rest) - len(rest.lstrip(" \t"))
                    c = par[b + gap:b + gap + 1]
                    if c == ")":
                        ok, b = True, b + gap + 1
                        break
                    nxt = members[-1] + 1
                    if c in (",", ";") and nxt < len(links) and nxt in index and \
                            not par[b + gap + 1:links[nxt].start()].strip():
                        members.append(nxt)
                        b = links[nxt].end()
                        continue
                    break
                if ok:
                    groups.append((len(pre) - 1, b, members))
                    j = members[-1] + 1
                    continue
            j += 1
        pieces, last = [], 0
        for g0, g1, members in groups:
            gone = [x for x in members if x in drop]
            if not gone:
                continue
            kept = [x for x in members if x not in drop]
            if kept:
                sep = next((ch for ch in par[links[members[0]].end():g1] if ch in ",;"), ",")
                text = "(" + f"{sep} ".join(links[x].group(0) for x in kept) + ")"
                a = g0
            else:
                text, a = "", g0
                while a > 0 and par[a - 1] in " \t":
                    a -= 1
            pieces.append(par[last:a] + text)
            last = g1
            removed += [index[x] for x in gone]
        pieces.append(par[last:])
        out.append("".join(pieces))
        pos = e
    out.append(body_md[pos:])
    return "".join(out), sorted(removed)


# ------------------------------------------------------------------ what the reader sees (owner 2026-12-25)
_TLD = "rs|com|net|org|eu|co|info|fr|de|it|uk|me|ba|hr|si|mk|at|ch|es|us|io|shop|store|beauty|jp|kr"
_ADDRESS = (r"(?:https?://[^\s()\[\]]+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:" + _TLD + r")(?:/[^\s()\[\]]*)?)")
# "(vichy.rs)", "(izvor: https://…)", "(a.rs, b.com)": addresses in brackets that are not the target of a Markdown link
BRACKET_ADDRESS = re.compile(r"(?<!\])[ \t]*(?<!\])\((?:(?:izvori?|source|vidi)\s*:?\s*)?" + _ADDRESS
                             + r"(?:\s*[,;]\s*" + _ADDRESS + r")*\s*\)", re.I)
BROKEN_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\((?!https?://|/|#|mailto:|tel:)[^)\n]*\)", re.I)
HEADING = re.compile(r"(?m)^#{1,6}[ \t].*$")
VISIBLE = ("intro", "body_md", "subtitle")   # reading order for "first mention"; a subtitle gives its link up first


def strip_tracking(url: str) -> str:
    """The same address without parameters that only follow the reader. Everything else stays byte for byte; an address
    that may hold a secret is left for the owner's look, unchanged."""
    if not url or "?" not in url or url_findings(url)[0]:
        return url
    base, _, frag = url.partition("#")
    path, _, query = base.partition("?")
    kept = [p for p in query.split("&") if p and not TRACKING.match(p.replace("amp;", "", 1).split("=", 1)[0])]
    return path + ("?" + "&".join(kept) if kept else "") + ("#" + frag if frag else "")


def tidy_visible(fields: dict[str, str], checked: dict | None = None) -> tuple[dict[str, str], list[dict], dict]:
    """Owner 2026-12-25, for subtitle, intro and body alike, without any AI call: no domains or bare addresses in
    brackets, no broken Markdown links, no tracking parameters, one link per page. The link in a subheading wins, else
    the first mention. Every citation taken out keeps its record (source, sentence, check, field) for Dušan and Nina.
    An address that may hold a secret is never removed quietly: it stays for the owner's look before approval.
    Returns the fields, the citation records and what was done."""
    out = {k: str(fields.get(k) or "") for k in VISIBLE}
    cites: list[dict] = []
    done: dict = {"tracking": 0, "repeated_links": 0, "bracket_addresses": [], "broken_links": 0}
    for k in ("subtitle", "intro", "body_md"):
        recs = citations(out[k], checked)
        text, gone = drop_repeated(out[k], every=True)
        for r in recs:
            r["field"] = k
        for i in gone:
            recs[i]["removed_repeat" if recs[i]["maybe_redundant"] else "removed_display"] = True
        cites += recs

        def bracket(m: re.Match) -> str:
            urls = ANY_URL.findall(m.group(0))
            if any(url_findings(u)[0] for u in urls):
                return m.group(0)
            done["bracket_addresses"].append(mask_dangerous(m.group(0).strip())[:200])
            return ""

        text = BRACKET_ADDRESS.sub(bracket, text)
        text, n = BROKEN_LINK.subn(r"\1", text)
        done["broken_links"] += n

        def clean(m: re.Match) -> str:
            url = strip_tracking(m.group(2))
            done["tracking"] += url != m.group(2)
            return f"[{m.group(1)}]({url})"

        out[k] = LINK.sub(clean, text)
    in_heading = {norm(m.group(2)) for h in HEADING.finditer(out["body_md"]) for m in LINK.finditer(h.group(0))}
    seen: set[str] = set()
    for k in VISIBLE:
        heads = [(h.start(), h.end()) for h in HEADING.finditer(out[k])] if k == "body_md" else []

        def once(m: re.Match) -> str:
            n = norm(m.group(2))
            if DOMAIN_TEXT.match(m.group(1).strip()) or url_findings(m.group(2))[0]:
                return m.group(0)
            here = any(a <= m.start() < b for a, b in heads)
            if n in seen or (n in in_heading and not here):
                done["repeated_links"] += 1
                return m.group(1)
            seen.add(n)
            return m.group(0)

        out[k] = LINK.sub(once, out[k])
    return out, cites, {k: x for k, x in done.items() if x}


def summary(prods: list[dict], cites: list[dict]) -> dict:
    """Counts for the owner's warning line (Approvals, the decision slide)."""
    counts: dict[str, int] = {}
    for p in prods:
        counts[p.get("status", "bez_linka")] = counts.get(p.get("status", "bez_linka"), 0) + 1
    warn = sum(1 for p in prods if p.get("status") in WARN_STATUSES or (p.get("status") == "bez_linka" and p.get("unreported")))
    return {"by_status": counts, "warnings": warn, "citations": len(cites),
            "maybe_redundant": sum(1 for c in cites if c["maybe_redundant"] and not c.get("removed_repeat")),
            "removed_repeats": sum(1 for c in cites if c.get("removed_repeat")),
            "removed_display": sum(1 for c in cites if c.get("removed_display")),
            "citation_warnings": sum(1 for c in cites if (c.get("check") or {}).get("warning"))}


# ------------------------------------------------------------------ links that must not reach the portal unnoticed
# a value under these names is a secret: the link never goes to the portal as it is (owner 2026-12-19, rounds 3 and 4).
# Names are compared after decoding and without separators, so "access-token", "Access_Token", "to%6Ben" match too.
SECRET_KEYS = {"token", "access_token", "refresh_token", "id_token", "auth_token", "authorization", "signature",
               "apikey", "api_key", "password", "passwd", "pwd", "secret", "client_secret", "jwt", "hmac",
               "x-amz-signature", "x-amz-credential", "x-amz-security-token", "x-goog-signature", "x-goog-credential",
               "sessionid", "jsessionid", "phpsessid"}
# these names are often harmless (?key=leto, ?session=jesen) but may hold a secret: a person looks before approval
MAYBE_SECRET_KEYS = {"key", "auth", "pass", "sid", "session", "sig", "code", "otp", "ticket"}
LOCAL_SUFFIX = (".local", ".internal", ".lan", ".localhost", ".intranet", ".corp", ".home.arpa")
DANGEROUS, REVIEW = "opasno", "provera"
ANY_URL = re.compile(r"https?://[^\s<>\"'\])]+", re.I)
JWT = re.compile(r"^eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*$")


def _dec(text: str) -> str:
    """Percent-decoded up to three times (a doubly encoded "%252F" is a slash too)."""
    for _ in range(3):
        text = unquote(text)
    return text


def _key(name: str) -> str:
    """A parameter name as it is meant: percent-decoded (also twice), lower case, without - _ . and spaces."""
    for _ in range(3):
        name = unquote(name)
    return re.sub(r"[^a-z0-9]", "", name.lower())


_SECRET_N = {_key(k) for k in SECRET_KEYS}
_MAYBE_N = {_key(k) for k in MAYBE_SECRET_KEYS}


def _after_markers() -> set[str]:
    from .brand_library import SECRET_AFTER   # the path words after which a value is a secret (PR 35's list)
    return {_key(x) for x in SECRET_AFTER} | {"token", "reset", "session", "secret", "password", "apikey", "accesstoken"}


_AFTER_N: set[str] = set()


def _pairs(u) -> list[tuple[str, str]]:
    """Every name=value of the query, the #fragment and ;matrix parts of the path (HTML &amp; read as &)."""
    raw = "&".join(x for x in (u.query, u.fragment, ";".join(seg.split(";", 1)[1] for seg in u.path.split("/") if ";" in seg)) if x)
    raw = raw.replace("&amp;", "&").replace(";", "&")
    return [(k, v) for k, v in (part.split("=", 1) if "=" in part else (part, "") for part in raw.split("&")) if k]


def url_findings(url: str, checked: dict | None = None) -> tuple[str, list[str]]:
    """("opasno" | "provera" | "", reasons) for one address. opasno: credentials, a value under a secret name, a secret
    in the path (the value after token/sig/key/session…, a key=value segment with a secret name, a JWT), a private,
    local or loopback address, or one the check found leading into a private network. provera: a name that may hold a
    secret, a long random path segment or a signed CDN path, an address refused for another reason, an unreadable one."""
    from .brand_library import SECRET_AFTER, _secret_segment   # lazy: brand_library imports photo_checks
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
        pairs = _pairs(u)
        if any(_key(k) in _SECRET_N and unquote(v).strip() for k, v in pairs):
            danger.append("tajni podatak u adresi (token, potpis, lozinka ili ključ)")
        elif any(_key(k) in _SECRET_N | _MAYBE_N for k, _ in pairs):
            review.append("parametar koji može biti tajni podatak (ključ, sesija, kod)")
        # decoded first, then split: an encoded slash (%2F, %252F) cannot hide a marker or its value (round 5)
        segs = [x.split(";", 1)[0] for x in _dec(u.path).split("/")]
        # round 5: ANY value after a secret marker is dangerous, short or long, with or without digits
        after = [i for i, x in enumerate(segs) if i and _key(segs[i - 1]) in _AFTER_N and x.strip()]
        kv = [x for x in segs if "=" in x and _key(x.split("=", 1)[0]) in _SECRET_N | {"sig", "hmac", "acl", "exp"}]
        if after or kv or any(JWT.match(x) for x in segs):
            danger.append("tajni podatak u putanji adrese")
        elif any(x and _secret_segment(x, segs[i - 1] if i else "") for i, x in enumerate(segs)) or "/s--" in u.path:
            review.append("putanja sadrži dug nasumičan niz ili potpis (može biti tajni podatak)")
        try:
            ip = ipaddress.ip_address(host.strip("[]"))
            if not ip.is_global:
                danger.append("privatna ili lokalna IP adresa")
        except ValueError:
            if host == "localhost" or host.endswith(LOCAL_SUFFIX) or (host and "." not in host):
                danger.append("lokalna adresa, nije javni sajt")
    chk = (checked or {}).get(norm(url)) or {}
    if chk.get("kind") == "unsafe":
        code = str(chk.get("code") or "")
        (danger if "privatnu mrežu" in code else review).append(
            "Studio je adresu odbio kao nebezbednu pri proveri" + (f" ({mask(code)[:80]})" if code else ""))
    return (DANGEROUS if danger else REVIEW if review else ""), danger + review


def unsafe_links(*texts: str, checked: dict | None = None) -> list[dict]:
    """Every address in the texts (Markdown links, bare addresses, HTML href) that must not reach the public portal as
    it is, with its level and reasons (url_findings). Nothing is removed by Studio; addresses are shown masked."""
    out, seen = [], set()
    for text in texts:
        text = text or ""
        named = [(m.group(1), m.group(2)) for m in LINK.finditer(text)]
        bare = [(urlsplit(x).hostname or x[:40], x.rstrip(".,;:!?")) for x in ANY_URL.findall(LINK.sub(" ", text))]
        for label, url in named + bare:
            n = norm(url)
            if n in seen:
                continue
            level, reasons = url_findings(url, checked)
            if level:
                seen.add(n)
                out.append({"text": label[:80], "url": mask(url), "level": level, "reasons": reasons})
    return out


def redact(obj):
    """obj (dict, list or text) with every dangerous address masked, wherever it stands. For what Studio SHOWS (API
    answers, reports): the stored original is never changed."""
    if isinstance(obj, str):
        if "://" not in obj:
            return obj
        return ANY_URL.sub(lambda m: mask(m.group(0)) if url_findings(m.group(0))[0] == DANGEROUS else m.group(0), obj)
    if isinstance(obj, dict):   # keys too (round 5): a dict keyed by addresses must not show them
        return {(redact(k) if isinstance(k, str) else k): redact(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    return obj


def mask_dangerous(text: str) -> str:
    return redact(text or "")


def dangerous_in(obj, skip: tuple = ("path", "idempotency_key", "hash")) -> list[dict]:
    """Dangerous addresses anywhere in obj (e.g. a whole publication payload), masked, with the field they are in."""
    out: list[dict] = []

    def walk(x, where: str):
        if isinstance(x, dict):
            for k, v in x.items():
                if k in skip:
                    continue
                name = redact(str(k))   # the field's name is shown in reports: never with a secret in it
                if isinstance(k, str) and "://" in k:   # an address used as a key is checked like any value (round 5)
                    out.extend({**f, "field": f"{where}.{{ključ}}" if where else "{ključ}"}
                               for f in unsafe_links(k) if f["level"] == DANGEROUS)
                walk(v, f"{where}.{name}" if where else name)
        elif isinstance(x, (list, tuple)):
            for i, v in enumerate(x):
                walk(v, f"{where}[{i}]")
        elif isinstance(x, str) and "://" in x:
            for f in unsafe_links(x):
                if f["level"] == DANGEROUS:
                    out.append({**f, "field": where})
    walk(obj, "")
    return out


def checked_from_extra(extra: dict) -> dict:
    """What the last check said about each address, rebuilt from a version's extra (citations and product links)."""
    out: dict = {}
    for c in (extra or {}).get("citations") or []:
        if isinstance(c, dict) and c.get("check"):
            out[norm(c.get("url") or "")] = c["check"]
    return out


_AFTER_N.update(_after_markers())
