"""WordPress (cliche.rs) adapter.

Simulated mode: nothing leaves the Studio; a SIMULATED publication record is written.
Live mode (only after the owner authorises it in Settings): REST API with a dedicated Author-role user and an
application password. Every post carries the job's idempotency key in post meta `_cliche_studio_key`
(registered by the small cliche-studio-helper plugin, see deploy/wordpress-helper), and before creating a post the
adapter searches for that key / slug, so a retried or reconciled job can never create a second post.
"""
import base64
import hashlib

import httpx
import markdown as md

from .. import db
from ..config import get_settings
from ..services import storage
from .base import DefiniteFailure, PublishResult, UnknownOutcome, check_endpoint, integration, is_live, secret


def to_html(body_md: str) -> str:
    return md.markdown(body_md.replace("[TEST] ", ""), extensions=["extra", "sane_lists"])


def _auth() -> dict:
    tok = base64.b64encode(f"{secret('WP_USERNAME')}:{secret('WP_APP_PASSWORD')}".encode()).decode()
    return {"Authorization": f"Basic {tok}", "User-Agent": "ClicheEditorialStudio/1.0"}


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
                                                                "categories": [(payload.get("category") or {}).get("wp_category_id")]}})
    cfg = integration("wordpress")["config"]
    try:
        existing = find_existing(job["idempotency_key"], payload["slug"])
    except SlugTaken as e:
        raise DefiniteFailure(str(e)) from e
    if existing:
        return PublishResult(str(existing["id"]), existing.get("link"), {"reconciled_existing": True})
    headers = _auth()
    featured_id = None
    try:
        with httpx.Client(timeout=get_settings().http_timeout, headers=headers) as c:
            prim = next((a for a in payload.get("assets", []) if a.get("primary")), None) or \
                (payload.get("assets") or [None])[0]
            if prim:
                data = storage.read(prim["path"])
                r = c.post(f"{_base()}/media", content=data,
                           headers={**headers, "Content-Type": "image/png",
                                    "Content-Disposition": f'attachment; filename="{payload["slug"]}.png"'})
                if r.status_code >= 400:
                    raise DefiniteFailure(f"media upload {r.status_code}: {r.text[:300]}")
                featured_id = r.json()["id"]
                c.post(f"{_base()}/media/{featured_id}", json={"alt_text": prim.get("alt", ""), "caption": prim.get("credit", "")})
            body = {"title": payload["headline"].replace("[TEST] ", ""), "content": to_html(
                        (f"*{payload['subtitle']}*\n\n" if payload.get("subtitle") else "") + payload.get("intro", "") + "\n\n" + payload["body_md"]),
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
    return PublishResult(str(p["id"]), p.get("link"), {"status": p.get("status")})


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


def import_archive(pages: int = 5) -> dict:
    """Read-only import of existing cliche.rs posts (public REST) for duplicate detection and internal links."""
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
            for p in r.json():
                n += db.exec("""insert into wp_archive(wp_post_id, title, slug, url, categories, excerpt, published_at)
                                values (%s,%s,%s,%s,%s,%s,%s) on conflict (wp_post_id) do update set title = excluded.title""",
                             [p["id"], md_strip(p["title"]["rendered"]), p["slug"], p["link"],
                              [cats.get(cid, str(cid)) for cid in p["categories"]], md_strip(p["excerpt"]["rendered"])[:500], p["date"]])
    return {"imported": n, "simulated": False}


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
