"""Meta (Instagram + Facebook Page) adapter via the Graph API.

Instagram publishing is two-step (create container, then media_publish). The container id is stored on the job
before media_publish, so an interrupted call can be reconciled by asking Meta for the container's status_code
(PUBLISHED / FINISHED / ERROR) instead of publishing again.
"""
import hashlib
import time

import httpx

from .. import db
from ..config import get_settings
from ..security import media_url
from .base import DefiniteFailure, PublishResult, UnknownOutcome, integration, is_live, secret


def _cfg() -> dict:
    return integration("meta")["config"]


def _g(path: str) -> str:
    return f"https://graph.facebook.com/{_cfg().get('graph_version', 'v24.0')}/{path.lstrip('/')}"


def _public(path: str) -> str:
    return get_settings().public_base_url.rstrip("/") + media_url(path, hours=72)


def _call(method: str, path: str, **params) -> dict:
    params["access_token"] = secret("META_PAGE_TOKEN")
    try:
        r = httpx.request(method, _g(path), params=params if method == "GET" else None,
                          data=params if method == "POST" else None, timeout=get_settings().http_timeout)
    except httpx.TimeoutException as e:
        raise UnknownOutcome(f"meta timeout: {e}") from e
    except httpx.TransportError as e:
        raise UnknownOutcome(f"meta connection: {e}") from e
    if r.status_code >= 500:
        raise UnknownOutcome(f"meta {r.status_code}")
    if r.status_code >= 400:
        raise DefiniteFailure(f"meta {r.status_code}: {r.text[:300]}")
    return r.json()


def _remember_container(job_id: str, container_id: str) -> None:
    db.exec("update publication_jobs set external_id = %s where id = %s", [f"container:{container_id}", job_id])


def _wait_ready(container_id: str, tries: int = 10) -> None:
    for _ in range(tries):
        st = _call("GET", container_id, fields="status_code").get("status_code")
        if st in ("FINISHED", "PUBLISHED"):
            return
        if st == "ERROR":
            raise DefiniteFailure("instagram container error")
        time.sleep(3)


def publish(job: dict, payload: dict) -> PublishResult:
    ch = job["channel"]
    caption = (payload.get("caption", "").replace("[TEST] ", "") + "\n\n" +
               " ".join("#" + h.lstrip("#") for h in payload.get("hashtags", []))).strip()
    if job["mode"] == "simulated" or not is_live("meta"):
        fake = "sim-meta-" + hashlib.sha1(job["idempotency_key"].encode()).hexdigest()[:10]
        return PublishResult(fake, None, {"simulated": True, "channel": ch, "caption_chars": len(caption),
                                          "assets": len(payload.get("assets", []))})
    cfg = _cfg()
    ig, page = cfg.get("ig_user_id"), cfg.get("page_id")
    assets = payload.get("assets", [])
    if ch == "facebook":
        if assets:
            r = _call("POST", f"{page}/photos", url=_public(assets[0]["path"]), caption=caption)
            pid = r.get("post_id") or r["id"]
        else:
            r = _call("POST", f"{page}/feed", message=caption, link=payload.get("link_url") or "")
            pid = r["id"]
        return PublishResult(pid, f"https://www.facebook.com/{pid}", r)
    if not assets:
        raise DefiniteFailure("instagram objava zahteva bar jednu sliku")
    limit = _call("GET", f"{ig}/content_publishing_limit", fields="quota_usage,config")
    used = (limit.get("data") or [{}])[0].get("quota_usage", 0)
    if used >= ((limit.get("data") or [{}])[0].get("config", {}).get("quota_total", 50)):
        raise DefiniteFailure("dostignut dnevni Instagram limit objava")
    if ch == "instagram_carousel":
        children = [_call("POST", f"{ig}/media", image_url=_public(a["path"]), is_carousel_item="true")["id"] for a in assets[:10]]
        cont = _call("POST", f"{ig}/media", media_type="CAROUSEL", children=",".join(children), caption=caption)["id"]
    elif ch == "instagram_story":
        cont = _call("POST", f"{ig}/media", media_type="STORIES", image_url=_public(assets[0]["path"]))["id"]
    else:
        cont = _call("POST", f"{ig}/media", image_url=_public(assets[0]["path"]), caption=caption)["id"]
    _remember_container(job["id"], cont)
    _wait_ready(cont)
    r = _call("POST", f"{ig}/media_publish", creation_id=cont)
    info = _call("GET", r["id"], fields="permalink")
    return PublishResult(r["id"], info.get("permalink"), {"container": cont})


def reconcile(job: dict) -> PublishResult | None:
    if job["mode"] == "simulated":
        return None
    ext = job.get("external_id") or ""
    if ext.startswith("container:"):
        cont = ext.split(":", 1)[1]
        st = _call("GET", cont, fields="status_code").get("status_code")
        if st == "PUBLISHED":
            ig = _cfg().get("ig_user_id")
            media = _call("GET", f"{ig}/media", fields="id,permalink,timestamp", limit=10).get("data", [])
            m = media[0] if media else {"id": cont}
            return PublishResult(m["id"], m.get("permalink"), {"reconciled": True, "container": cont})
        return None
    if job["channel"] == "facebook":
        msg = ((job.get("payload") or {}).get("caption") or "").replace("[TEST] ", "")[:80]
        posts = _call("GET", f"{_cfg().get('page_id')}/posts", fields="id,message,created_time,permalink_url", limit=15).get("data", [])
        for p in posts:
            if msg and (p.get("message") or "").startswith(msg):
                return PublishResult(p["id"], p.get("permalink_url"), {"reconciled": True})
    return None


def insights(days: int = 1) -> dict:
    if not is_live("meta"):
        return {"simulated": True}
    ig = _cfg().get("ig_user_id")
    return _call("GET", f"{ig}/insights", metric="reach,views,accounts_engaged,follows_and_unfollows",
                 period="day", metric_type="total_value")
