"""WordPress (cliche.rs) adapter.

Simulated mode: nothing leaves the Studio; a SIMULATED publication record is written.
Live mode (only after the owner authorises it in Settings): REST API with a dedicated Author-role user and an
application password. Every post carries the job's idempotency key in post meta `_cliche_studio_key`
(registered by the small cliche-studio-helper plugin, see deploy/wordpress-helper), and before creating a post the
adapter searches for that key / slug, so a retried or reconciled job can never create a second post.
"""
import base64
import hashlib
import html

import httpx
import markdown as md

from .. import db
from ..config import get_settings
from ..services import images, storage
from .base import DefiniteFailure, PublishResult, UnknownOutcome, check_endpoint, integration, is_live, secret, set_status


def to_html(body_md: str) -> str:
    return md.markdown(body_md.replace("[TEST] ", ""), extensions=["extra", "sane_lists"])


def _figure(a: dict, media: dict | None) -> str:
    """One photo in the text. A third-party photo always prints its source under it, linked to the page it came from."""
    if a.get("format") == "web_embed":
        # Instagram's own embed markup, as in the older cliche.rs posts (WordPress no longer turns a bare Instagram link
        # into an embed since 5.5.2). The post stays on Instagram with its account; the Cliché Studio Helper plugin loads
        # Instagram's embed.js (our Author user can't save <script>). Without the script it is a plain link to the post.
        url = html.escape(a["source_url"], quote=True)
        who = html.escape((a.get("credit") or "Instagram").removeprefix("Instagram: "))
        return (f'\n<blockquote class="instagram-media" data-instgrm-permalink="{url}" data-instgrm-version="14">'
                f'<p><a href="{url}" target="_blank" rel="noopener">Pogledajte ovu objavu na Instagramu ({who})</a></p></blockquote>\n')
    credit = html.escape(a.get("credit") or "")
    if a.get("third_party") and a.get("source_page_url"):
        credit = f'<a href="{html.escape(a["source_page_url"], quote=True)}" target="_blank" rel="noopener nofollow">{credit}</a>'
    cap = " · ".join(x for x in (html.escape(a.get("caption") or ""), credit if a.get("third_party") else "") if x)
    img = (f'<img src="{html.escape(media["source_url"], quote=True)}" alt="{html.escape(a.get("alt") or "", quote=True)}" '
           f'class="wp-image-{media["id"]}"/>')
    return (f'\n<figure class="wp-block-image size-large cliche-studio-image">{img}'
            + (f"<figcaption>{cap}</figcaption>" if cap else "") + "</figure>\n")


def compose_html(body_md: str, inline: list[dict], media: dict[str, dict]) -> str:
    """Markdown body with the photos placed where the owner saw them in the Studio (same placement rule)."""
    out = []
    for part in images.compose(body_md, inline):
        if "md" in part:
            out.append(to_html(part["md"]))
        else:
            a = part["asset"]
            if a.get("format") == "web_embed" or str(a.get("id")) in media:
                out.append(_figure(a, media.get(str(a.get("id")))))
    return "\n".join(out)


def _auth() -> dict:
    tok = base64.b64encode(f"{(secret('WP_USERNAME') or '').strip()}:{(secret('WP_APP_PASSWORD') or '').strip()}".encode()).decode()
    # The same credentials again in X-Cliche-Studio-Auth: the cliche.rs host drops the Authorization header before PHP
    # (401 rest_not_logged_in on 2026-12-15 with a correct user), and the Cliché Studio Helper plugin 1.2.0 reads this one.
    return {"Authorization": f"Basic {tok}", "X-Cliche-Studio-Auth": f"Basic {tok}", "User-Agent": "ClicheEditorialStudio/1.0"}


def _base() -> str:
    return check_endpoint(integration("wordpress")["config"].get("base_url", "https://cliche.rs")).rstrip("/") + "/wp-json/wp/v2"


class SlugTaken(Exception):
    """A post with our slug exists on the site but is not ours (no / another Studio key)."""


def find_existing(key: str, slug: str) -> dict | None:
    """Reconciliation lookup: ONLY a post that carries exactly our idempotency key counts as ours.
    A different post with the same slug (an older article, or one whose key we cannot read) is never claimed:
    SlugTaken is raised so nothing is marked published that the Studio did not publish (review 2, finding 2)."""
    with httpx.Client(timeout=get_settings().http_timeout, headers=_auth()) as c:
        # 1) by idempotency key (needs the Cliché Studio Helper plugin; WordPress may have changed the slug)
        r = c.get(f"{_base()}/posts", params={"cliche_studio_key": key, "status": "publish,future,draft,pending,private",
                                              "context": "edit", "_fields": "id,link,slug,status,meta"})
        if r.status_code >= 400:
            raise UnknownOutcome(f"lookup failed {r.status_code}")
        for p in r.json():
            if (p.get("meta") or {}).get("_cliche_studio_key") == key:
                return p
        # 2) the slug: a post there that is not provably ours blocks publishing instead of being taken over
        r = c.get(f"{_base()}/posts", params={"slug": slug, "status": "publish,future,draft,pending,private",
                                              "context": "edit", "_fields": "id,link,slug,status,meta"})
        if r.status_code >= 400:
            raise UnknownOutcome(f"lookup failed {r.status_code}")
        for p in r.json():
            if (p.get("meta") or {}).get("_cliche_studio_key") == key:
                return p
            raise SlugTaken(f"na sajtu već postoji tekst sa slug-om „{slug}“ (ID {p.get('id')}, {p.get('link')}); promenite slug")
    return None


def publish(job: dict, payload: dict) -> PublishResult:
    if job["mode"] == "simulated" or not is_live("wordpress"):
        fake = "sim-wp-" + hashlib.sha1(job["idempotency_key"].encode()).hexdigest()[:10]
        return PublishResult(fake, f"https://cliche.rs/{payload['slug']}/?studio-simulacija=1",
                             {"simulated": True, "would_post": {"title": payload["headline"], "slug": payload["slug"],
                                                                "images_in_text": sum(1 for a in payload.get("assets") or []
                                                                                      if a.get("format") in ("web_inline", "web_embed")),
                                                                "categories": [(payload.get("category") or {}).get("wp_category_id")]}})
    cfg = integration("wordpress")["config"]
    try:
        existing = find_existing(job["idempotency_key"], payload["slug"])
    except SlugTaken as e:
        raise DefiniteFailure(str(e)) from e
    if existing:
        return PublishResult(str(existing["id"]), existing.get("link"), {"reconciled_existing": True})
    headers = _auth()
    featured_id, featured_url = None, ""
    try:
        with httpx.Client(timeout=get_settings().http_timeout, headers=headers) as c:
            assets = payload.get("assets") or []
            web = [a for a in assets if a.get("format") in ("web_featured", None)]
            prim = next((a for a in web if a.get("primary")), None) or (web or [None])[0]
            inline = [a for a in assets if a.get("format") in ("web_inline", "web_embed")]

            def upload(a: dict, name: str) -> dict:
                mime = a.get("mime") or "image/png"
                ext = "jpg" if mime == "image/jpeg" else "png"
                r = c.post(f"{_base()}/media", content=storage.read(a["path"]),
                           headers={**headers, "Content-Type": mime, "Content-Disposition": f'attachment; filename="{name}.{ext}"'})
                if r.status_code >= 400:
                    raise DefiniteFailure(f"media upload {r.status_code}: {r.text[:300]}")
                m = r.json()
                caption = a.get("credit", "") if a.get("third_party") or a.get("primary") else ""
                c.post(f"{_base()}/media/{m['id']}", json={"alt_text": a.get("alt", ""), "caption": caption,
                                                            "description": a.get("source_page_url") or ""})
                return {"id": m["id"], "source_url": m.get("source_url", "")}

            if prim:
                fm = upload(prim, payload["slug"])
                featured_id, featured_url = fm["id"], fm["source_url"]
            media = {str(a["id"]): upload(a, f"{payload['slug']}-{n + 1}") for n, a in enumerate(inline) if a.get("format") == "web_inline"}
            lead = (f"*{payload['subtitle']}*\n\n" if payload.get("subtitle") else "") + payload.get("intro", "")
            body = {"title": payload["headline"].replace("[TEST] ", ""),
                    "content": to_html(lead) + "\n" + compose_html(payload["body_md"], inline, media),
                    "excerpt": payload.get("intro", ""), "slug": payload["slug"],
                    "status": cfg.get("post_status_on_publish", "publish"),
                    "meta": {"_cliche_studio_key": job["idempotency_key"],
                             "_yoast_wpseo_title": payload.get("seo_title", ""),
                             "_yoast_wpseo_metadesc": payload.get("meta_description", "")}}
            if (payload.get("category") or {}).get("wp_category_id"):
                body["categories"] = [payload["category"]["wp_category_id"]]
            if featured_id:
                body["featured_media"] = featured_id
            if cfg.get("default_author_id"):
                body["author"] = cfg["default_author_id"]
            r = c.post(f"{_base()}/posts", json=body)
    except httpx.TimeoutException as e:
        raise UnknownOutcome(f"timeout: {e}") from e
    except httpx.TransportError as e:
        raise UnknownOutcome(f"connection: {e}") from e
    if r.status_code >= 500:
        raise UnknownOutcome(f"server {r.status_code}")
    if r.status_code >= 400:
        raise DefiniteFailure(f"post create {r.status_code}: {r.text[:300]}")
    p = r.json()
    return PublishResult(str(p["id"]), p.get("link"), {"status": p.get("status"), "featured_image_url": featured_url})


def reconcile(job: dict) -> PublishResult | None:
    """PublishResult = found on the site; DefiniteFailure = confirmed not there (WordPress creates posts synchronously)."""
    if job["mode"] == "simulated":
        raise DefiniteFailure("simulacija: ništa nije poslato na sajt")
    try:
        p = find_existing(job["idempotency_key"], (job.get("payload") or {}).get("slug", ""))
    except SlugTaken as e:  # someone else's post under our slug: we cannot tell whether ours exists
        raise UnknownOutcome(f"{e}; ishod se ne može potvrditi") from e
    if not p:
        raise DefiniteFailure("tekst nije pronađen na sajtu")
    return PublishResult(str(p["id"]), p.get("link"), {"reconciled": True})


def import_archive(pages: int = 50) -> dict:
    """Read-only import of existing cliche.rs posts (public REST) for duplicate detection and internal links: all of them,
    up to `pages` pages of 100."""
    i = integration("wp_archive")
    if i["mode"] != "live":
        return _simulate_archive()
    base = check_endpoint(i["config"].get("base_url", "https://cliche.rs")).rstrip("/") + "/wp-json/wp/v2"
    n = 0
    with httpx.Client(timeout=get_settings().http_timeout, headers={"User-Agent": "ClicheEditorialStudio/1.0"}) as c:
        cats = {x["id"]: x["name"] for x in c.get(f"{base}/categories", params={"per_page": 100}).json()}
        for page in range(1, pages + 1):
            r = c.get(f"{base}/posts", params={"per_page": 100, "page": page,
                                               "_fields": "id,title,slug,link,date,categories,excerpt"})
            if r.status_code >= 400:
                break
            rows = r.json()
            for p in rows:
                n += db.exec("""insert into wp_archive(wp_post_id, title, slug, url, categories, excerpt, published_at)
                                values (%s,%s,%s,%s,%s,%s,%s) on conflict (wp_post_id) do update set title = excluded.title""",
                             [p["id"], md_strip(p["title"]["rendered"]), p["slug"], p["link"],
                              [cats.get(cid, str(cid)) for cid in p["categories"]], md_strip(p["excerpt"]["rendered"])[:500], p["date"]])
            if len(rows) < 100:
                break
    return {"imported": n, "simulated": False}


def read_post(post_id: int) -> dict:
    """One published post of cliche.rs, read from the public REST API (GET, no login): the real title, address, text and
    photos. Nothing is ever written to the site here. A post that is not public is not readable this way."""
    i = integration("wp_archive")
    if i["mode"] != "live":
        raise ValueError("Čitanje arhive cliche.rs nije uključeno (Podešavanja → Integracije → cliche.rs arhiva → Uživo).")
    base = check_endpoint(i["config"].get("base_url", "https://cliche.rs")).rstrip("/")
    with httpx.Client(timeout=get_settings().http_timeout, headers={"User-Agent": "ClicheEditorialStudio/1.0"}) as c:
        r = c.get(f"{base}/wp-json/wp/v2/posts/{int(post_id)}", params={"_embed": "wp:featuredmedia,wp:term"})
    if r.status_code in (401, 403, 404, 410):
        raise LookupError("Tekst više nije javno dostupan na sajtu.")
    if r.status_code >= 400:
        raise httpx.HTTPError(f"cliche.rs je vratio grešku {r.status_code}")
    p = r.json()
    return {"id": p["id"], "url": p["link"], "published_at": p.get("date"), "title": md_strip(p["title"]["rendered"]),
            "excerpt": md_strip(p["excerpt"]["rendered"]), "text": html_text(p["content"]["rendered"]),
            "photos": post_photos(p, base)}


def html_text(html: str) -> str:
    import re
    html = re.sub(r"(?is)<(script|style|figure|iframe|form)\b.*?</\1>", " ", html or "")
    html = re.sub(r"(?i)</(p|h[1-6]|li|div|blockquote)>|<br\s*/?>", "\n", html)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", md_strip(html))).strip()


def post_photos(post: dict, base: str, limit: int = 6) -> list[dict]:
    """[{url, alt, credit}] of a post: its featured photo, then the photos in the text. Only files on the site itself (or
    on WordPress's own copy of them): never somebody else's server."""
    from html.parser import HTMLParser
    from urllib.parse import urlsplit

    from ..services.images import _largest
    site = (urlsplit(base).hostname or "").removeprefix("www.")
    out: list[dict] = []

    def add(url: str, alt: str, credit: str = "") -> None:
        u = urlsplit(url or "")
        host = (u.hostname or "").removeprefix("www.")
        ours = host == site or (host in ("i0.wp.com", "i1.wp.com", "i2.wp.com", "i3.wp.com") and u.path.startswith((f"/{site}/", f"/www.{site}/")))
        if u.scheme == "https" and ours and len(out) < limit and url not in {x["url"] for x in out}:
            out.append({"url": url, "alt": md_strip(alt)[:200], "credit": md_strip(credit)[:120]})

    for m in (post.get("_embedded") or {}).get("wp:featuredmedia") or []:
        if m.get("media_type") == "image":
            add(m.get("source_url") or "", m.get("alt_text") or "", (m.get("caption") or {}).get("rendered") or "")

    class Imgs(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag == "img":
                a = dict(attrs)
                add(_largest(a.get("srcset") or "", a.get("data-src") or a.get("src") or "")[0], a.get("alt") or "")
    Imgs().feed(post["content"]["rendered"] or "")
    return out


def md_strip(s: str) -> str:
    import html
    import re
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _simulate_archive() -> dict:
    titles = ["Trendovi zime: šta nosimo ove sezone", "Najbolji novi restorani u Beogradu", "Dnevni horoskop",
              "Rutina nege kože za hladne dane", "Filmovi koje čekamo u decembru", "Muški kaput: vodič za kupovinu"]
    n = 0
    for i, t in enumerate(titles):
        n += db.exec("""insert into wp_archive(wp_post_id, title, slug, url, categories, is_simulated)
                        values (%s,%s,%s,%s,%s,true) on conflict (wp_post_id) do nothing""",
                     [-(i + 1), "[SIMULACIJA] " + t, f"sim-{i}", f"https://cliche.rs/?sim={i}", ["Lifestyle"]])
    return {"imported": n, "simulated": True}


NEEDED_CAPS = {"publish_posts": "objavljivanje tekstova", "upload_files": "slanje fotografija"}


def readiness(me: dict, client: httpx.Client) -> dict:
    """What "Proveri vezu" tells the owner after the login worked: may this user publish and upload photos, is the
    Cliché Studio Helper plugin active (idempotency key, Yoast fields, Instagram embeds), and which Studio categories
    still have no cliche.rs category. Read-only: nothing is written to the site."""
    caps = me.get("capabilities") or {}
    missing_caps = [label for cap, label in NEEDED_CAPS.items() if not caps.get(cap)]
    # The helper plugin answers on its own read-only route (1.3.0+); an Author cannot list plugins.
    helper = None
    r = client.get(_base().removesuffix("/wp/v2") + "/cliche-studio/v1/diag")
    if r.status_code == 200:
        helper = (r.json() or {}).get("helper_version") or None
    elif r.status_code == 404:
        helper = False
    site_cats = {}
    r = client.get(f"{_base()}/categories", params={"per_page": 100, "_fields": "id,name"})
    if r.status_code == 200:
        site_cats = {c["id"]: md_strip(c["name"]) for c in r.json()}
    rows = db.all("select slug, name_sr, wp_category_id from categories where kind = 'category' and active order by sort")
    cats = {x["name_sr"]: (site_cats.get(x["wp_category_id"]) if x["wp_category_id"] else None) for x in rows}
    unmapped = [n for n, v in cats.items() if not v]
    notes = []
    if missing_caps:
        notes.append("Korisnik nema prava za: " + ", ".join(missing_caps) + " (uloga mora biti bar Autor).")
    if not helper:
        notes.append("Dodatak „Cliché Studio Helper“ nije aktivan: objava radi, ali bez zaštite od duplih objava, "
                     "Yoast SEO polja i Instagram ugradnji.")
    if unmapped:
        notes.append("Kategorije bez para na sajtu: " + ", ".join(unmapped) + " (Podešavanja → Kategorije).")
    return {"ok": not missing_caps, "user": me.get("name"), "roles": me.get("roles"), "helper_plugin": helper,
            "categories": cats, "notes": notes or ["Sve spremno. Prebaci WordPress na Uživo kad želiš da odobreni tekstovi idu na sajt."]}


def keep_alive() -> str:
    from . import notify
    """Hourly (owner 2026-12-15: "da se ne gasi povezivanje sa sajtom nikada"). The Studio never switches WordPress
    off by itself; application passwords do not expire. This only watches: a refused login (401/403, e.g. the
    application password was revoked in wp-admin) is reported to the owner ONCE, and once more when it works again.
    A slow or unreachable site changes nothing (that is not a lost connection)."""
    if not is_live("wordpress"):
        return "skip"
    try:
        r = httpx.get(f"{_base()}/users/me", params={"_fields": "id"}, headers=_auth(), timeout=20)
    except httpx.HTTPError:
        return "network"
    was_ok = db.setting("wp_login_ok", True)
    if r.status_code == 200:
        set_status("wordpress", "connected")
        if not was_ok:
            db.set_setting("wp_login_ok", True)
            notify.send("WordPress veza ponovo radi", "Studio je opet prijavljen na cliche.rs.", "info", "/settings")
        return "ok"
    if r.status_code in (401, 403):
        set_status("wordpress", "error", r.text[:200])
        if was_ok:
            db.set_setting("wp_login_ok", False)
            notify.send("WordPress veza je prekinuta",
                      "cliche.rs je odbio prijavu Studija (lozinka za aplikaciju je možda obrisana ili promenjena). "
                      "Napravi novu na korisniku cliche-studio i unesi je: studio.sh secret WP_APP_PASSWORD. "
                      "Do tada se ništa ne objavljuje, odobreni tekstovi čekaju.", "error", "/settings")
        return "refused"
    return f"http {r.status_code}"
