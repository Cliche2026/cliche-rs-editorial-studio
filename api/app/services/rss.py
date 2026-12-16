"""RSS monitoring for the Trend agent. Stores only headline, short summary, link and date (never full articles)."""
import hashlib
import html
import ipaddress
import re
import socket
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import feedparser
import httpx

from .. import db
from ..config import get_settings

UA = "ClicheEditorialStudio/1.0 (+RSS reader; headlines and links only)"


def _clean(s: str, n: int = 400) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()[:n]


class UnsafeUrl(Exception):
    pass


def check_public_url(url: str) -> str:
    """Feeds may only come from public internet hosts: never the server itself or the private network
    (n8n, the database, the cloud metadata address). Checked for the URL and for every redirect (review 2)."""
    u = urlsplit(url)
    if u.scheme not in ("https", "http") or not u.hostname or u.username or u.password:
        raise UnsafeUrl(f"nedozvoljena adresa: {url}")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as e:
        raise UnsafeUrl(f"adresa {u.hostname} ne postoji: {e}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise UnsafeUrl(f"adresa {u.hostname} vodi u privatnu mrežu ({ip})")
    # IPv4 first: the server's containers have no IPv6 route, and brand CDNs publish both
    return next((i[4][0] for i in infos if i[0] == socket.AF_INET), infos[0][4][0])


def _pinned(url: str, ip: str) -> tuple[str, dict, dict]:
    """The request goes to the IP address that was just checked, not to a second DNS answer (DNS rebinding,
    review 3). The name still travels in the Host header and in TLS (SNI + certificate check)."""
    u = urlsplit(url)
    host = f"[{ip}]" if ":" in ip else ip
    netloc = host + (f":{u.port}" if u.port else "")
    return (u._replace(netloc=netloc).geturl(), {"Host": u.netloc},
            {"sni_hostname": u.hostname} if u.scheme == "https" else {})


def _http_get(url: str, max_redirects: int = 5) -> httpx.Response:
    for _ in range(max_redirects + 1):
        target, host_header, ext = _pinned(url, check_public_url(url))
        with httpx.Client(timeout=get_settings().http_timeout / 2, follow_redirects=False, trust_env=False) as c:
            r = c.get(target, extensions=ext, headers={"User-Agent": UA, **host_header,
                                                       "Accept": "application/rss+xml, application/xml, text/xml, */*"})
        if r.is_redirect and r.headers.get("location"):
            url = urljoin(url, r.headers["location"])
            continue
        return r
    raise UnsafeUrl("previše preusmeravanja")


def fetch_source(src: dict) -> dict:
    try:
        r = _http_get(src["url"])
        r.raise_for_status()
        feed = feedparser.parse(r.content)
    except Exception as e:  # network or parse error: recorded, never fatal
        db.exec("update sources set last_fetched_at = now(), last_status = %s where id = %s", [f"error: {str(e)[:180]}", src["id"]])
        return {"source": src["name"], "ok": False, "error": str(e)[:200], "new": 0}
    new = 0
    with db.tx() as c:
        for e in feed.entries[:40]:
            link = e.get("link")
            title = _clean(e.get("title", ""), 300)
            if not link or not title:
                continue
            pub = None
            for k in ("published_parsed", "updated_parsed"):
                if e.get(k):
                    pub = datetime(*e[k][:6], tzinfo=timezone.utc)
                    break
            h = hashlib.sha256(link.split("?")[0].encode()).hexdigest()
            cur = c.execute("""insert into source_items(source_id, url, url_hash, title, summary, published_at)
                               values (%s,%s,%s,%s,%s,%s) on conflict (url_hash) do nothing""",
                            [src["id"], link, h, title, _clean(e.get("summary", "")), pub])
            new += cur.rowcount
        c.execute("update sources set last_fetched_at = now(), last_status = %s where id = %s",
                  [f"ok: {len(feed.entries)} stavki, {new} novih", src["id"]])
    return {"source": src["name"], "ok": True, "entries": len(feed.entries), "new": new}


def fetch_all() -> list[dict]:
    return [fetch_source(s) for s in db.all("select * from sources where enabled and kind = 'rss' order by trust desc")]


SAMPLE = [  # (source headline, category slug, Serbian headline a real Trend agent would propose)
    ("Quiet luxury gives way to 'expressive minimalism' this winter", "moda",
     "Posle tihog luksuza stiže ekspresivni minimalizam: kako ga nositi ove zime"),
    ("The skincare ingredient dermatologists say to watch in 2027", "lepota",
     "Sastojak koji dermatolozi izdvajaju za 2027. i gde ga naći u Beogradu"),
    ("Why sober-curious bars are opening in every European capital", "lifestyle",
     "Barovi bez alkohola osvajaju Evropu: da li je Beograd spreman?"),
    ("Five films everyone will discuss over the holidays", "zabava",
     "Pet filmova o kojima će svi pričati za praznike"),
    ("The return of the tailored overcoat for men", "mans-world",
     "Krojeni muški kaput se vraća: vodič za kupovinu ove sezone"),
    ("Winter sleep routines backed by new research", "zdravlje",
     "Zimska rutina za bolji san: šta kažu nova istraživanja"),
    ("Belgrade's new wave of natural wine bars", "lifestyle",
     "Novi talas vinskih barova sa prirodnim vinima u Beogradu"),
    ("Chocolate-brown manicures dominate December", "lepota",
     "Čokoladni manikir je boja decembra: nijanse koje nose Beograđanke"),
]
SAMPLE_SR = {t: (cat, sr) for t, cat, sr in SAMPLE}


def simulate_items() -> int:
    """Test mode only: adds clearly simulated items when no feed is reachable."""
    src = db.one("select id from sources order by trust desc limit 1")
    n = 0
    for i, (t, _cat, _sr) in enumerate(SAMPLE):
        url = f"https://example.invalid/simulated/{hashlib.md5((t + str(datetime.now().date())).encode()).hexdigest()[:10]}"
        n += db.exec("""insert into source_items(source_id, url, url_hash, title, summary, published_at, is_simulated)
                        values (%s,%s,%s,%s,%s,now(),true) on conflict (url_hash) do nothing""",
                     [src["id"], url, hashlib.sha256(url.encode()).hexdigest(), "[SIMULACIJA] " + t, "Simulirana stavka za test režim."])
    return n
