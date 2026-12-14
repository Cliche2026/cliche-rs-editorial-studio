"""Lnk.Bio adapter: the "link u bio" page of the Instagram profile (owner's request 2026-12-14).

Checked on api.lnk.bio on 2026-12-14:
  - Private App (lnk.bio/manage/developers → Create new App → Private App) can access only the owner's own profile
    and needs no review; its token comes from POST https://lnk.bio/oauth/token with HTTP Basic client_id:client_secret
    and grant_type=client_credentials (expires_in 3600 s).
  - POST https://lnk.bio/oauth/v1/lnk/add (form: title, link, image, group_id, position) publishes a Lnk at the top.
  - POST https://lnk.bio/oauth/v1/lnk/delete (form: link_id), GET https://lnk.bio/oauth/v1/lnk/list (cursor).

What the Studio does: when an article goes live on cliche.rs, its link is added to the top of the bio page, once
(table bio_links). In test mode, or when the website itself is simulated, nothing is sent and the row is marked
simulated. Optional config keep_last (0 = keep all) removes the oldest links the Studio itself added; links the
owner added by hand are never touched. A Lnk.Bio problem never affects the article's publication.
"""
import time

import httpx

from .. import db
from .base import DefiniteFailure, integration, is_live, secret, set_status
from . import notify

API = "https://lnk.bio/oauth/v1"
TOKEN_URL = "https://lnk.bio/oauth/token"
_token: dict = {}


def _access_token() -> str:
    if _token.get("value") and _token.get("exp", 0) > time.time() + 60:
        return _token["value"]
    cid, csec = secret("LNKBIO_CLIENT_ID"), secret("LNKBIO_CLIENT_SECRET")
    if not cid or not csec:
        raise DefiniteFailure("nedostaju LNKBIO_CLIENT_ID i LNKBIO_CLIENT_SECRET")
    r = httpx.post(TOKEN_URL, auth=(cid, csec), data={"grant_type": "client_credentials"}, timeout=20)
    if r.status_code >= 400:
        raise DefiniteFailure(f"Lnk.Bio prijava {r.status_code}: {r.text[:200]}")
    j = r.json()
    _token.update(value=j["access_token"], exp=time.time() + int(j.get("expires_in", 3600)))
    return _token["value"]


def _call(method: str, path: str, **kw) -> dict:
    r = httpx.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {_access_token()}"}, timeout=20, **kw)
    if r.status_code in (400, 401):
        _token.clear()
    if r.status_code >= 400:
        raise DefiniteFailure(f"Lnk.Bio {path} {r.status_code}: {r.text[:200]}")
    j = r.json()
    if j.get("status") is False:
        raise DefiniteFailure(f"Lnk.Bio {path}: {', '.join(j.get('errors') or []) or 'odbijeno'}")
    return j


def list_links() -> list[dict]:
    return _call("GET", "/lnk/list").get("data") or []


def add_link(title: str, url: str, image: str | None = None) -> dict:
    cfg = integration("linkbio")["config"] or {}
    form = {"title": title[:100], "link": url}
    if image and cfg.get("with_image", True):
        form["image"] = image
    if cfg.get("group_id"):
        form["group_id"] = str(cfg["group_id"])
    return _call("POST", "/lnk/add", data=form).get("data") or {}


def delete_link(link_id: str) -> None:
    _call("POST", "/lnk/delete", data={"link_id": link_id})


def check() -> dict:
    links = list_links()
    set_status("linkbio", "connected")
    return {"ok": True, "links_on_page": len(links), "first": [x.get("title") for x in links[:3]]}


def _mode_for(website_mode: str) -> str | None:
    i = integration("linkbio")
    if i["mode"] == "disabled":
        return None
    return "live" if website_mode == "live" and is_live("linkbio") else "simulated"


def article_published(article_id: str, title: str, url: str | None, website_mode: str, image: str | None = None) -> dict | None:
    """Called after the article's website publication completed. Never raises."""
    try:
        mode = _mode_for(website_mode)
        if not mode or not url:
            return None
        title = title.replace("[TEST] ", "").strip()
        row = db.one("""insert into bio_links(article_id, mode, title, url, image_url) values (%s,%s,%s,%s,%s)
                        on conflict (article_id, mode) do nothing returning id""", [article_id, mode, title, url, image])
        if not row:
            return {"skipped": "already added"}
        if mode == "simulated":
            db.exec("update bio_links set state = 'added', external_id = 'simulacija', updated_at = now() where id = %s", [row["id"]])
            return {"mode": mode}
        try:
            data = add_link(title, url, image)
        except Exception as e:  # noqa: BLE001
            db.exec("update bio_links set state = 'failed', error = %s, updated_at = now() where id = %s", [str(e)[:300], row["id"]])
            set_status("linkbio", "error", str(e)[:200])
            notify.send("Link u bio nije dodat", f"{title}: {str(e)[:200]}. Tekst je objavljen; link dodaj ručno ili pokušaj ponovo "
                        "u Podešavanjima → Lnk.Bio.", "warning", "/settings")
            return {"error": str(e)[:200]}
        db.exec("update bio_links set state = 'added', external_id = %s, updated_at = now() where id = %s",
                [str(data.get("id") or ""), row["id"]])
        _trim()
        return {"mode": mode, "id": data.get("id")}
    except Exception as e:  # noqa: BLE001  the bio link never breaks publishing
        return {"error": str(e)[:200]}


def _trim() -> None:
    keep = int((integration("linkbio")["config"] or {}).get("keep_last") or 0)
    if keep <= 0:
        return
    for r in db.all("""select id, external_id from bio_links where mode = 'live' and state = 'added' and external_id <> ''
                       order by created_at desc offset %s""", [keep]):
        try:
            delete_link(r["external_id"])
            db.exec("update bio_links set state = 'removed', updated_at = now() where id = %s", [r["id"]])
        except Exception:  # noqa: BLE001  tried again after the next publication
            break


def retry_failed() -> list[dict]:
    """Owner's "Pokušaj ponovo": failed live rows are sent again."""
    out = []
    for r in db.all("select * from bio_links where mode = 'live' and state = 'failed' order by created_at"):
        try:
            data = add_link(r["title"], r["url"], r["image_url"])
            db.exec("update bio_links set state = 'added', external_id = %s, error = null, updated_at = now() where id = %s",
                    [str(data.get("id") or ""), r["id"]])
            out.append({"article_id": str(r["article_id"]), "ok": True})
        except Exception as e:  # noqa: BLE001
            db.exec("update bio_links set error = %s, updated_at = now() where id = %s", [str(e)[:300], r["id"]])
            out.append({"article_id": str(r["article_id"]), "ok": False, "error": str(e)[:200]})
    if out:
        _trim()
    return out
