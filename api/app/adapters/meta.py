"""Meta (Instagram + Facebook Page) adapter via the Graph API.

Instagram publishing is two-step (create container, then media_publish). The container id is stored on the job
(publication_jobs.progress) before media_publish, so an interrupted call can be reconciled by asking Meta for the
container's status_code instead of publishing again. Status codes (IG Container reference, checked 2026-12-12):
  PUBLISHED   published                      -> confirmed success, bound to the media made from THIS container
  ERROR       failed to complete publishing  -> confirmed failure
  EXPIRED     not published within 24 h      -> confirmed failure
  IN_PROGRESS / FINISHED / anything else     -> undecided: the job stays 'unknown', retry stays blocked
A Story is published frame by frame; each published frame is recorded at once, so a resumed job never repeats one.
"""
import hashlib
import time
from datetime import datetime, timedelta, timezone

import httpx

from .. import db
from ..config import get_settings
from ..security import media_url
from .base import DefiniteFailure, PublishResult, UnknownOutcome, integration, is_live, secret

CONFIRMED_FAILED = ("ERROR", "EXPIRED")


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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save_progress(job_id: str, progress: dict, container_id: str | None = None) -> None:
    if container_id:
        db.exec("update publication_jobs set progress = %s, external_id = %s where id = %s",
                [progress, f"container:{container_id}", job_id])
    else:
        db.exec("update publication_jobs set progress = %s where id = %s", [progress, job_id])


def _caption(payload: dict) -> str:
    return (payload.get("caption", "").replace("[TEST] ", "") + "\n\n" +
            " ".join("#" + h.lstrip("#") for h in payload.get("hashtags", []))).strip()


def _permalink(media_id: str) -> str | None:
    """Only a nice-to-have after a successful media_publish: any error here is swallowed (review 2, finding 3)."""
    try:
        return _call("GET", media_id, fields="permalink").get("permalink")
    except Exception:
        return None


def _status(container_id: str) -> str | None:
    return _call("GET", container_id, fields="status_code").get("status_code")


def _ts(v: str) -> datetime:
    return datetime.fromisoformat(v.replace("Z", "+00:00").replace("+0000", "+00:00"))


def _find_media(job: dict, container: dict, story: bool, exclude: set[str]) -> dict | None:
    """The media made from one PUBLISHED container: the Graph API has no container -> media field, so take the
    earliest media created after the container was made, of the right kind (and caption), not already recorded.
    Never simply the newest media (that can be a later, unrelated post)."""
    ig = _cfg().get("ig_user_id")
    since = _ts(container["since"]) - timedelta(minutes=2)
    taken = exclude | {r["external_id"] for r in db.all("select external_id from publications where channel = %s", [job["channel"]])}
    if story:
        items = _call("GET", f"{ig}/stories", fields="id,permalink,timestamp,media_type").get("data", [])
    else:
        items = _call("GET", f"{ig}/media", fields="id,permalink,timestamp,caption,media_type", limit=25).get("data", [])
        want = _caption(job.get("payload") or {})
        kind = "CAROUSEL_ALBUM" if job["channel"] == "instagram_carousel" else None
        items = [m for m in items if (m.get("caption") or "").strip() == want and (not kind or m.get("media_type") == kind)]
    items = [m for m in items if m.get("timestamp") and _ts(m["timestamp"]) >= since and m["id"] not in taken]
    return min(items, key=lambda m: _ts(m["timestamp"])) if items else None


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
    caption = _caption(payload)
    if job["mode"] == "simulated" or not is_live("meta"):
        fake = "sim-meta-" + hashlib.sha1(job["idempotency_key"].encode()).hexdigest()[:10]
        return PublishResult(fake, None, {"simulated": True, "channel": ch, "caption_chars": len(caption),
                                          "assets": len(payload.get("assets", []))})
    cfg = _cfg()
    ig, page = cfg.get("ig_user_id"), cfg.get("page_id")
    assets = payload.get("assets", [])
    if ch == "facebook":
        if payload.get("link_url"):
            # a link post: Facebook shows the article's own preview (og:image) and the click goes to cliche.rs (review 3)
            r = _call("POST", f"{page}/feed", message=caption, link=payload["link_url"])
            pid = r["id"]
        elif assets:
            r = _call("POST", f"{page}/photos", url=_public(assets[0]["path"]), caption=caption)
            pid = r.get("post_id") or r["id"]
        else:
            r = _call("POST", f"{page}/feed", message=caption)
            pid = r["id"]
        return PublishResult(pid, f"https://www.facebook.com/{pid}", r)
    if not assets:
        raise DefiniteFailure("instagram objava zahteva bar jednu sliku")
    limit = _call("GET", f"{ig}/content_publishing_limit", fields="quota_usage,config")
    used = (limit.get("data") or [{}])[0].get("quota_usage", 0)
    if used >= ((limit.get("data") or [{}])[0].get("config", {}).get("quota_total", 50)):
        raise DefiniteFailure("dostignut dnevni Instagram limit objava")
    progress = dict(job.get("progress") or {})
    if ch == "instagram_story":
        return _publish_story(job, ig, assets, progress)
    if ch == "instagram_carousel":
        children = [_call("POST", f"{ig}/media", image_url=_public(a["path"]), is_carousel_item="true")["id"] for a in assets[:10]]
        cont = _call("POST", f"{ig}/media", media_type="CAROUSEL", children=",".join(children), caption=caption)["id"]
    else:
        cont = _call("POST", f"{ig}/media", image_url=_public(assets[0]["path"]), caption=caption)["id"]
    progress["container"] = {"id": cont, "since": _now()}
    _save_progress(job["id"], progress, cont)
    _wait_ready(cont)
    r = _call("POST", f"{ig}/media_publish", creation_id=cont)
    # published from here on: nothing after this line may turn the job into a failure (a retry would post twice)
    return PublishResult(r["id"], _permalink(r["id"]), {"container": cont})


def _story_frames(assets: list[dict], progress: dict) -> list[dict]:
    """One record per approved frame, in order; earlier records are kept only for the same asset."""
    prev = progress.get("frames") or []
    return [prev[i] if i < len(prev) and prev[i].get("asset_id") == str(a["id"]) else {"asset_id": str(a["id"])}
            for i, a in enumerate(assets)]


def _story_result(frames: list[dict]) -> PublishResult:
    return PublishResult(frames[0]["media_id"], frames[0].get("permalink"),
                         {"frames": [{"media_id": f["media_id"], "permalink": f.get("permalink")} for f in frames]})


def _publish_story(job: dict, ig: str, assets: list[dict], progress: dict) -> PublishResult:
    frames = _story_frames(assets, progress)
    progress["frames"] = frames
    done = lambda: sum(1 for f in frames if f.get("media_id"))  # noqa: E731
    for i, (a, f) in enumerate(zip(assets, frames)):
        if f.get("media_id"):
            continue  # published in an earlier attempt: never again
        try:
            if f.get("container"):  # left from an interrupted attempt: look before making a new one
                st = _status(f["container"])
                if st == "PUBLISHED":
                    m = _find_media(job, f, True, {x.get("media_id") for x in frames if x.get("media_id")})
                    if not m:
                        raise UnknownOutcome(f"Story kadar {i + 1}: objavljen, ali objava još nije pronađena")
                    f.update(media_id=m["id"], permalink=m.get("permalink"))
                    _save_progress(job["id"], progress)
                    continue
                if st in CONFIRMED_FAILED:
                    f.pop("container", None)
            if not f.get("container"):
                cont = _call("POST", f"{ig}/media", media_type="STORIES", image_url=_public(a["path"]))["id"]
                f.update(container=cont, since=_now())
                _save_progress(job["id"], progress, f["container"])
            _wait_ready(f["container"])
            r = _call("POST", f"{ig}/media_publish", creation_id=f["container"])
            f["media_id"] = r["id"]
            _save_progress(job["id"], progress)  # recorded before anything else can fail
            f["permalink"] = _permalink(r["id"])
            _save_progress(job["id"], progress)
        except DefiniteFailure as e:
            raise DefiniteFailure(f"Story delimično objavljen ({done()}/{len(frames)} kadrova): {e}") from e
        except UnknownOutcome as e:
            raise UnknownOutcome(f"Story kadar {i + 1}/{len(frames)} ({done()} objavljeno): {e}") from e
    return _story_result(frames)


def reconcile(job: dict) -> PublishResult | None:
    """PublishResult = confirmed published; DefiniteFailure = confirmed NOT (fully) published, a retry may follow;
    None = still undecided, the job stays 'unknown' and cannot be retried."""
    if job["mode"] == "simulated":
        raise DefiniteFailure("simulacija: ništa nije poslato na kanal")
    progress = job.get("progress") or {}
    ext = job.get("external_id") or ""
    if job["channel"] == "instagram_story" and progress.get("frames"):
        return _reconcile_story(job, progress)
    cont = progress.get("container") or (
        # jobs started before migration 010 only have the container id; it was made after the job was claimed
        {"id": ext.split(":", 1)[1], "since": (job.get("claimed_at") or datetime.now(timezone.utc)).isoformat()}
        if ext.startswith("container:") else None)
    if cont:
        st = _status(cont["id"])
        if st == "PUBLISHED":
            m = _find_media(job, cont, job["channel"] == "instagram_story", set())
            if not m:
                return None  # published, but the matching media is not visible yet: check again later
            return PublishResult(m["id"], m.get("permalink"), {"reconciled": True, "container": cont["id"]})
        if st in CONFIRMED_FAILED:
            raise DefiniteFailure(f"instagram kontejner {st}: nije objavljeno")
        return None  # IN_PROGRESS, FINISHED or unknown: not a confirmed failure
    if job["channel"] == "facebook":
        msg = ((job.get("payload") or {}).get("caption") or "").replace("[TEST] ", "")[:80]
        posts = _call("GET", f"{_cfg().get('page_id')}/posts", fields="id,message,created_time,permalink_url", limit=15).get("data", [])
        for p in posts:
            if msg and (p.get("message") or "").startswith(msg):
                return PublishResult(p["id"], p.get("permalink_url"), {"reconciled": True})
        raise DefiniteFailure("objava nije pronađena na Facebook stranici")
    # Instagram without any container record: media_publish was never reached
    raise DefiniteFailure("instagram kontejner nije ni napravljen: nije objavljeno")


def _reconcile_story(job: dict, progress: dict) -> PublishResult | None:
    frames = progress["frames"]
    total = len((job.get("payload") or {}).get("assets") or frames)
    for i, f in enumerate(frames):
        if f.get("media_id"):
            continue
        if not f.get("container"):
            break  # never started: nothing to check after it
        st = _status(f["container"])
        if st == "PUBLISHED":
            m = _find_media(job, f, True, {x.get("media_id") for x in frames if x.get("media_id")})
            if not m:
                return None
            f.update(media_id=m["id"], permalink=m.get("permalink"))
            _save_progress(job["id"], progress)
        elif st in CONFIRMED_FAILED:
            f.pop("container", None)
            _save_progress(job["id"], progress)
            break
        else:
            return None  # this frame is still being processed: keep the job blocked
    done = [f for f in frames if f.get("media_id")]
    if len(done) == total == len(frames):
        return _story_result(frames)
    raise DefiniteFailure(f"Story delimično objavljen ({len(done)}/{total} kadrova); ponovni pokušaj objavljuje samo preostale")


def insights(days: int = 1) -> dict:
    if not is_live("meta"):
        return {"simulated": True}
    ig = _cfg().get("ig_user_id")
    return _call("GET", f"{ig}/insights", metric="reach,views,accounts_engaged,follows_and_unfollows",
                 period="day", metric_type="total_value")
