"""RSS monitoring for the Trend agent. Stores only headline, short summary, link and date (never full articles)."""
import hashlib
import html
import re
from datetime import datetime, timezone

import feedparser
import httpx

from .. import db
from ..config import get_settings

UA = "ClicheEditorialStudio/1.0 (+RSS reader; headlines and links only)"


def _clean(s: str, n: int = 400) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    return re.sub(r"\s+", " ", s).strip()[:n]


def fetch_source(src: dict) -> dict:
    try:
        r = httpx.get(src["url"], timeout=get_settings().http_timeout / 2, follow_redirects=True,
                      headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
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
