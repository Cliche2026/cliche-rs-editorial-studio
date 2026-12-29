"""Reading public pages and photos of brands and shops the way a browser does (owner 2026-12-16: "ne mogu da izvuku
nijednu sliku sa sajtova").

Large brand sites (cars, fashion, beauty) sit behind bot protection (Akamai, Cloudflare...) that answers 403 to a plain
Python client, whatever its User-Agent says: they look at the TLS handshake and HTTP/2 settings too. So pages and photos
are fetched with curl_cffi, which makes the same handshake and headers as Chrome. If curl_cffi is missing or its
connection fails, httpx is tried once.

Every request still goes through the public-internet check (no private network) and to the IP address that was just
checked (pinned, as for RSS), every redirect is checked again, and the body has a size limit.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from ..config import get_settings
from .rss import UnsafeUrl, _pinned, check_public_url

try:   # optional at import time so tests and old images still start; requirements.txt installs it
    from curl_cffi import CurlOpt
    from curl_cffi import requests as curl_requests
except Exception:  # noqa: BLE001
    curl_requests = None

IMPERSONATE = "chrome"
ACCEPT_LANGUAGE = "sr-RS,sr;q=0.9,en-US;q=0.8,en;q=0.7"
# used only when curl_cffi is not there: an honest name, browsers' Accept headers
FALLBACK_UA = "Mozilla/5.0 (compatible; ClicheEditorialStudio/1.1; +https://cliche.rs)"


class TooLarge(Exception):
    """Over the size limit. head = the first `limit` bytes and the content type (owner 2026-12-29: a large page is
    read up to the limit when the caller allows it)."""

    def __init__(self, msg: str = "datoteka je prevelika", head: bytes = b"", ctype: str = "") -> None:
        super().__init__(msg)
        self.head, self.ctype = head, ctype


class Refused(Exception):
    """A redirect target the caller does not allow (robots.txt, request budget): not followed."""


@dataclass
class Page:
    status: int
    content_type: str
    body: bytes
    url: str          # final URL after redirects


def _curl_once(url: str, ip: str, accept: str, limit: int, timeout: float, stats: dict,
               deadline: float | None = None) -> tuple[int, str, str, bytes]:
    """(status, content-type, location, body). The host is pinned to ip with CURLOPT_RESOLVE (TLS still checks the name)."""
    u = urlsplit(url)
    port = u.port or (443 if u.scheme == "https" else 80)
    pin = f"{u.hostname}:{port}:{('[' + ip + ']') if ':' in ip else ip}"
    s = curl_requests.Session(curl_options={CurlOpt.RESOLVE: [pin]}, trust_env=False)
    try:
        r = s.get(url, impersonate=IMPERSONATE, stream=True, allow_redirects=False, timeout=timeout,
                  headers={"Accept": accept, "Accept-Language": ACCEPT_LANGUAGE})
        try:
            loc = r.headers.get("location") or ""
            if r.status_code in (429, 503) and r.headers.get("retry-after"):
                stats["retry_after"] = r.headers.get("retry-after")   # PR 35: the site's own wait is honoured
            if 300 <= r.status_code < 400 or r.status_code >= 400:
                return r.status_code, r.headers.get("content-type", ""), loc, b""
            buf = bytearray()
            for chunk in r.iter_content():
                buf += chunk
                stats["bytes"] = stats.get("bytes", 0) + len(chunk)   # counted as read, also when the transfer fails later
                if len(buf) > limit:
                    raise TooLarge("datoteka je prevelika", bytes(buf[:limit]), r.headers.get("content-type", ""))
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("isteklo vreme za čitanje")   # a page sent byte by byte: stopped at the caller's deadline
            return r.status_code, r.headers.get("content-type", ""), loc, bytes(buf)
        finally:
            r.close()
    finally:
        s.close()


def _httpx_once(url: str, ip: str, accept: str, limit: int, timeout: float, stats: dict,
                deadline: float | None = None) -> tuple[int, str, str, bytes]:
    target, host_header, ext = _pinned(url, ip)
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as c:
        with c.stream("GET", target, extensions=ext, headers={"User-Agent": FALLBACK_UA, "Accept": accept,
                                                               "Accept-Language": ACCEPT_LANGUAGE, **host_header}) as r:
            loc = r.headers.get("location") or ""
            if r.status_code in (429, 503) and r.headers.get("retry-after"):
                stats["retry_after"] = r.headers.get("retry-after")
            if r.is_redirect or r.status_code >= 400:
                return r.status_code, r.headers.get("content-type", ""), loc, b""
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf += chunk
                stats["bytes"] = stats.get("bytes", 0) + len(chunk)
                if len(buf) > limit:
                    raise TooLarge("datoteka je prevelika", bytes(buf[:limit]), r.headers.get("content-type", ""))
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError("isteklo vreme za čitanje")   # a page sent byte by byte: stopped at the caller's deadline
            return r.status_code, r.headers.get("content-type", ""), loc, bytes(buf)


def get(url: str, accept: str, limit: int, *, timeout: float | None = None, max_redirects: int = 6,
        check_redirect=None, stats: dict | None = None, deadline: float | None = None, partial: bool = False) -> Page:
    """GET a public URL like a browser. Redirects are followed by hand (each target checked; check_redirect(url) may
    refuse one with a reason, raising Refused). A status >= 400 is returned with an empty body, not raised;
    UnsafeUrl / TooLarge / connection errors are raised. stats["bytes"] counts every byte read, failed attempts
    included; stats["hops"] the redirects followed. deadline (time.monotonic()), when given, also stops a page that
    keeps sending slowly (read timeouts alone never end it); without it nothing changes for other callers."""
    timeout = timeout or get_settings().http_timeout / 2
    stats = stats if stats is not None else {}
    dl = {"deadline": deadline} if deadline is not None else {}   # passed only when given: other callers see no change
    for hop in range(max_redirects + 1):
        if hop and check_redirect and (why := check_redirect(url)):
            raise Refused(why)
        ip = check_public_url(url)
        status = ctype = loc = None
        body = b""
        if curl_requests is not None:
            try:
                status, ctype, loc, body = _curl_once(url, ip, accept, limit, timeout, stats, **dl)
            except TooLarge as e:
                if partial and e.head:   # an HTML page larger than the limit: its beginning is what is read
                    stats["partial"] = True
                    return Page(200, e.ctype or "", e.head, url)
                raise
            except Exception:  # noqa: BLE001 - curl could not connect: one more try with httpx below
                status = None
        if status is None:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("isteklo vreme za proveru")   # no second client after the caller's deadline
            try:
                status, ctype, loc, body = _httpx_once(url, ip, accept, limit, timeout, stats, **dl)
            except TooLarge as e:
                if partial and e.head:
                    stats["partial"] = True
                    return Page(200, e.ctype or "", e.head, url)
                raise
        if 300 <= status < 400 and loc:
            url = urljoin(url, loc)
            stats["hops"] = stats.get("hops", 0) + 1
            stats.setdefault("chain", []).append(url)   # PR 35: every redirect target, for a later gate check of a cached result
            continue
        return Page(status, ctype or "", body, url)
    raise UnsafeUrl("previše preusmeravanja")
