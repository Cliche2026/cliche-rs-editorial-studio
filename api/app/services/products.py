"""Product and brand links in the writer's texts (owner 2026-12-15: most texts promote brands and their products, with
links to the products).

The writer finds product pages with web search. A model can still write a link that does not exist, so before a text goes
on, every outside link in it is opened from our server:

* the page answers (2xx/3xx)                    -> the link stays;
* the page is gone (404/410) or the host does not exist, or it is a private address -> the link is removed, its words stay;
* the shop refuses robots (403, 429, timeout)   -> the link stays only if the web search really found that page;
* a link to a media site (Vogue, ELLE...) is never a product link -> removed, unless it is one of the text's sources.

Links to cliche.rs and to the text's own sources are not touched. Nothing here invents or rewrites a URL.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from ..config import get_settings
from .rss import UnsafeUrl, _pinned, check_public_url

LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
UA = "Mozilla/5.0 (compatible; ClicheEditorialStudio/1.0; +https://cliche.rs) link check"
MAX_CHECKS = 30


def norm(url: str) -> str:
    """Same page, written a little differently (http/https, www, trailing slash, tracking parameters, #anchor)."""
    u = urlsplit((url or "").strip())
    host = (u.hostname or "").lower().removeprefix("www.")
    q = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "fbclid", "gclid")))
    return urlunsplit(("https", host, u.path.rstrip("/") or "/", q, ""))


def check(url: str, max_redirects: int = 5) -> tuple[bool | None, str]:
    """True = page answers, False = page is gone, None = the shop did not let us look (unknown)."""
    try:
        for _ in range(max_redirects + 1):
            target, host_header, ext = _pinned(url, check_public_url(url))
            with httpx.Client(timeout=min(get_settings().http_timeout, 15), follow_redirects=False, trust_env=False) as c:
                with c.stream("GET", target, extensions=ext,
                              headers={"User-Agent": UA, "Accept": "text/html,*/*;q=0.8", **host_header}) as r:
                    if r.is_redirect and r.headers.get("location"):
                        url = urljoin(url, r.headers["location"])
                        continue
                    if r.status_code < 400:
                        return True, str(r.status_code)
                    if r.status_code in (404, 410):
                        return False, str(r.status_code)
                    return None, str(r.status_code)
        return None, "previše preusmeravanja"
    except UnsafeUrl as e:
        return False, str(e)[:120]
    except httpx.HTTPError as e:
        return None, type(e).__name__


def verify(body_md: str, products: list, *, keep: set[str], found: set[str], media: set[str],
           checker=None) -> tuple[str, list[dict], list[str], list[str]]:
    """Returns (body with only working outside links, products with checked links, links kept, notes for the owner).
    keep: URLs never touched (sources, cliche.rs). found: pages the web search returned. media: hosts of media sites."""
    checker = checker or check
    keep_n = {norm(u) for u in keep}
    found_n = {norm(u) for u in found}
    verdict: dict[str, tuple[bool, str]] = {}
    notes: list[str] = []

    def is_media(url: str) -> bool:
        h = (urlsplit(url).hostname or "").lower().removeprefix("www.")
        return any(h == m or h.endswith("." + m) for m in media)

    def ok(url: str) -> tuple[bool, str]:
        n = norm(url)
        if n in verdict:
            return verdict[n]
        host = (urlsplit(url).hostname or "").lower()
        if n in keep_n or host == "cliche.rs" or host.endswith(".cliche.rs"):
            res = (True, "izvor")
        elif is_media(url):
            res = (False, "medijski sajt, nije stranica proizvoda")
        elif len(verdict) >= MAX_CHECKS:
            res = (n in found_n, "nađeno pretragom" if n in found_n else "previše linkova za proveru")
        else:
            alive, why = checker(url)
            if alive is True:
                res = (True, why)
            elif alive is False:
                res = (False, f"stranica ne postoji ({why})")
            else:
                res = (n in found_n, f"prodavnica ne dozvoljava proveru ({why})" + ("" if n in found_n else ", a pretraga je nije našla"))
        verdict[n] = res
        return res

    def repl(m: re.Match) -> str:
        good, why = ok(m.group(2))
        if not good:
            notes.append(f"Uklonjen link „{m.group(1)[:60]}“ ({m.group(2)[:120]}): {why}")
            return m.group(1)
        return m.group(0)

    body = LINK.sub(repl, body_md or "")
    out: list[dict] = []
    for p in products or []:
        if not isinstance(p, dict) or not (p.get("name") or p.get("brand")):
            continue
        p = {k: p.get(k) for k in ("brand", "name", "url", "price", "shop") if p.get(k)}
        if p.get("url"):
            good, why = ok(p["url"])
            p["link_ok"] = good
            if not good:
                notes.append(f"Proizvod „{p.get('brand', '')} {p.get('name', '')}“ nema ispravan link: {why}")
                p.pop("url")
        out.append(p)
    kept = sorted({m.group(2) for m in LINK.finditer(body)})
    return body, out, kept, notes
