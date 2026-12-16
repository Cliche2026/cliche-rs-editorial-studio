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
    pass


@dataclass
class Page:
    status: int
    content_type: str
    body: bytes
    url: str          # final URL after redirects


def _curl_once(url: str, ip: str, accept: str, limit: int, timeout: float) -> tuple[int, str, str, bytes]:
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
            if 300 <= r.status_code < 400 or r.status_code >= 400:
                return r.status_code, r.headers.get("content-type", ""), loc, b""
            buf = bytearray()
            for chunk in r.iter_content():
                buf += chunk
                if len(buf) > limit:
                    raise TooLarge("datoteka je prevelika")
            return r.status_code, r.headers.get("content-type", ""), loc, bytes(buf)
        finally:
            r.close()
    finally:
        s.close()


def _httpx_once(url: str, ip: str, accept: str, limit: int, timeout: float) -> tuple[int, str, str, bytes]:
    target, host_header, ext = _pinned(url, ip)
    with httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False) as c:
        with c.stream("GET", target, extensions=ext, headers={"User-Agent": FALLBACK_UA, "Accept": accept,
                                                               "Accept-Language": ACCEPT_LANGUAGE, **host_header}) as r:
            loc = r.headers.get("location") or ""
            if r.is_redirect or r.status_code >= 400:
                return r.status_code, r.headers.get("content-type", ""), loc, b""
            buf = bytearray()
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > limit:
                    raise TooLarge("datoteka je prevelika")
            return r.status_code, r.headers.get("content-type", ""), loc, bytes(buf)


def get(url: str, accept: str, limit: int, *, timeout: float | None = None, max_redirects: int = 6) -> Page:
    """GET a public URL like a browser. Redirects are followed by hand (each target checked). A status >= 400 is
    returned with an empty body, not raised; UnsafeUrl / TooLarge / connection errors are raised."""
    timeout = timeout or get_settings().http_timeout / 2
    for _ in range(max_redirects + 1):
        ip = check_public_url(url)
        status = ctype = loc = None
        body = b""
        if curl_requests is not None:
            try:
                status, ctype, loc, body = _curl_once(url, ip, accept, limit, timeout)
            except TooLarge:
                raise
            except Exception:  # noqa: BLE001 - curl could not connect: one more try with httpx below
                status = None
        if status is None:
            status, ctype, loc, body = _httpx_once(url, ip, accept, limit, timeout)
        if 300 <= status < 400 and loc:
            url = urljoin(url, loc)
            continue
        return Page(status, ctype or "", body, url)
    raise UnsafeUrl("previše preusmeravanja")
