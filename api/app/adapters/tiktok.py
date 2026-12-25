"""TikTok adapter: photo posts through the Content Posting API (checked on developers.tiktok.com 2026-12-14).

  POST /v2/post/publish/content/init/   media_type PHOTO, source PULL_FROM_URL (up to 35 JPEG/WebP images,
                                        max 1080p, 20 MB each; the URL prefix/domain must be verified in the
                                        TikTok developer portal, https without redirects)
  POST /v2/post/publish/status/fetch/   PROCESSING_DOWNLOAD -> SEND_TO_USER_INBOX | PUBLISH_COMPLETE | FAILED

post_mode (integration config):
  MEDIA_UPLOAD (default)  the post lands in the Cliché account's TikTok inbox; the owner adds a sound and posts it
                          in the TikTok app. Works before TikTok audits the app.
  DIRECT_POST             posts at once. Until TikTok audits the app, it may only post privately (SELF_ONLY).

The publish_id is stored on the job (publication_jobs.progress) as soon as TikTok returns it, so an interrupted
job is reconciled by asking TikTok for that id's status, never by posting again.

Sign-in: TikTok Login Kit (authorization code, scopes user.info.basic and video.upload; video.publish only for an explicitly configured Direct Post mode). The access token
lives 24 h, the refresh token about a year; the newest refresh token is kept in the Studio's secrets directory.

Test mode: no TikTok call; the job is simulated and labelled as such.
"""
import base64
import hashlib
import io
import json
import secrets as pysecrets
import threading
import time
from urllib.parse import urlencode

import httpx
from PIL import Image

from .. import db
from ..config import get_settings
from ..security import media_url
from ..services import storage
from .base import (DefiniteFailure, PublishResult, UnknownOutcome, connection_lost, integration, is_live, secret,
                   set_status, write_rotating_secret)

API = "https://open.tiktokapis.com"   # fixed: the token is never sent to an address set in the dashboard
AUTHORIZE = "https://www.tiktok.com/v2/auth/authorize/"
SCOPES = ["user.info.basic", "video.upload"]
TITLE_MAX = 90            # UTF-16 units
DESCRIPTION_MAX = 4000
PHOTOS_MAX = 35
DONE = {"SEND_TO_USER_INBOX": "u TikTok inboksu (vlasnik dodaje zvuk i objavljuje u aplikaciji)",
        "PUBLISH_COMPLETE": "objavljeno"}
_token: dict = {}
_refresh_lock = threading.Lock()


def _cfg() -> dict:
    return integration("tiktok")["config"]


def _api(path: str) -> str:
    return API + path


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + "/api/integrations/tiktok/callback"


# ------------------------------------------------------------------ sign-in
def start_oauth() -> str:
    verifier = pysecrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(24)
    write_rotating_secret("TIKTOK_PKCE", json.dumps({"verifier": verifier, "state": state, "ts": time.time()}))
    scopes = SCOPES + (["video.publish"] if _cfg().get("post_mode") == "DIRECT_POST" else [])
    return AUTHORIZE + "?" + urlencode({"client_key": secret("TIKTOK_CLIENT_KEY"), "response_type": "code",
                                        "scope": ",".join(scopes), "redirect_uri": redirect_uri(), "state": state,
                                        "code_challenge": challenge, "code_challenge_method": "S256"})


def _token_call(data: dict) -> httpx.Response:
    return httpx.post(_api("/v2/oauth/token/"), timeout=30,
                      data={"client_key": secret("TIKTOK_CLIENT_KEY"), "client_secret": secret("TIKTOK_CLIENT_SECRET"), **data})


def finish_oauth(code: str, state: str) -> None:
    saved = json.loads(secret("TIKTOK_PKCE") or "{}")
    if not saved or saved.get("state") != state or time.time() - saved.get("ts", 0) > 900:
        raise DefiniteFailure("invalid or expired OAuth state")
    r = _token_call({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                     "code_verifier": saved["verifier"]})
    if r.status_code >= 400 or "access_token" not in r.json():
        raise DefiniteFailure(f"tiktok token {r.status_code}: {r.text[:200]}")
    _store(r.json())
    set_status("tiktok", "connected")


def _store(tok: dict) -> None:
    _token.update(access=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 86400)) - 300)
    if tok.get("refresh_token"):
        write_rotating_secret("TIKTOK_REFRESH_TOKEN", tok["refresh_token"])


def _access() -> str:
    if _token.get("access") and _token["exp"] > time.time():
        return _token["access"]
    with _refresh_lock, db.tx() as c:
        c.execute("select pg_advisory_xact_lock(777004)")
        if _token.get("access") and _token["exp"] > time.time():
            return _token["access"]
        rt = secret("TIKTOK_REFRESH_TOKEN")
        if not rt:
            raise DefiniteFailure("TikTok nije povezan (nema refresh tokena)")
        try:
            r = _token_call({"grant_type": "refresh_token", "refresh_token": rt})
        except httpx.HTTPError as e:
            raise DefiniteFailure(f"tiktok refresh nije uspeo (mreža): {e}") from e
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code >= 400 or "access_token" not in body:
            if "invalid_grant" in r.text or r.status_code in (400, 401):
                connection_lost("tiktok", "TikTokom", r.text[:200])
                raise DefiniteFailure(f"tiktok refresh {r.status_code}: veza istekla")
            raise DefiniteFailure(f"tiktok refresh {r.status_code}: privremena greška")
        _store(body)
        set_status("tiktok", "connected")
        return _token["access"]


def _call(path: str, body: dict, *, sent: bool) -> dict:
    """sent=True: the request may create a post, so a lost answer is an unknown outcome, not a failure."""
    try:
        r = httpx.post(_api(path), json=body, timeout=get_settings().http_timeout,
                       headers={"Authorization": f"Bearer {_access()}", "Content-Type": "application/json; charset=UTF-8"})
    except (httpx.TimeoutException, httpx.TransportError) as e:
        if sent:
            raise UnknownOutcome(f"tiktok veza: {e}") from e
        raise DefiniteFailure(f"tiktok veza: {e}") from e
    if r.status_code >= 500:
        if sent:
            raise UnknownOutcome(f"tiktok {r.status_code}")
        raise DefiniteFailure(f"tiktok {r.status_code}")
    data = r.json() if r.content else {}
    err = (data.get("error") or {}).get("code", "ok")
    if r.status_code >= 400 or err != "ok":
        if err == "access_token_invalid":
            _token.clear()
        raise DefiniteFailure(f"tiktok {r.status_code} {err}: {(data.get('error') or {}).get('message', r.text)[:250]}")
    return data.get("data") or {}


def basic_profile() -> dict:
    """Draft-only connection check: no Direct Post permission required."""
    try:
        r = httpx.get(_api("/v2/user/info/"), params={"fields": "open_id,display_name"},
                      headers={"Authorization": f"Bearer {_access()}"}, timeout=get_settings().http_timeout)
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise DefiniteFailure("TikTok profile check failed") from e
    error = (body.get("error") or {}).get("code", "ok")
    user = (body.get("data") or {}).get("user") or {}
    if r.status_code >= 400 or error != "ok" or not user.get("open_id"):
        raise DefiniteFailure(f"TikTok profile check failed ({r.status_code}, {error})")
    return user


def creator_info() -> dict:
    return _call("/v2/post/publish/creator_info/query/", {}, sent=False)


# ------------------------------------------------------------------ publishing
def _fit(text: str, limit: int) -> str:
    """Cut to TikTok's limit counted in UTF-16 units (emoji count twice), at a word."""
    if len(text.encode("utf-16-le")) // 2 <= limit:
        return text
    out = text
    while len(out.encode("utf-16-le")) // 2 > limit - 1:
        out = out[: max(0, len(out) - 10)]
    return out.rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _description(payload: dict) -> str:
    tags = " ".join("#" + h.lstrip("#") for h in payload.get("hashtags", []))
    return _fit((payload.get("caption", "").replace("[TEST] ", "") + "\n\n" + tags).strip(), DESCRIPTION_MAX)


def _title(payload: dict) -> str:
    slides = payload.get("slides") or [{}]
    t = slides[0].get("post_title") or slides[0].get("title") or ""
    return _fit(t.replace("[TEST] ", ""), TITLE_MAX)


def _jpeg_url(path: str) -> str:
    """TikTok takes JPEG or WebP only: a JPEG copy next to the PNG, served by a signed link for 6 h."""
    jpg = path.rsplit(".", 1)[0] + ".tiktok.jpg"
    if not storage.resolve(jpg):
        im = Image.open(io.BytesIO(storage.read(path))).convert("RGB")
        if max(im.size) > 1920:
            im.thumbnail((1920, 1920))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=90)
        storage.save(jpg, buf.getvalue())
    return get_settings().public_base_url.rstrip("/") + media_url(jpg, hours=6)


def _result(publish_id: str, st: dict) -> PublishResult:
    ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
    url = f"https://www.tiktok.com/@{_cfg().get('username') or 'cliche.rs'}/photo/{ids[0]}" if ids else None
    return PublishResult(f"tiktok:{publish_id}", url, {"publish_id": publish_id, "status": st.get("status"),
                                                        "note": DONE.get(st.get("status") or "", "")})


def publish(job: dict, payload: dict) -> PublishResult:
    if job["mode"] == "simulated" or not is_live("tiktok"):
        fake = "sim-tiktok-" + hashlib.sha1(job["idempotency_key"].encode()).hexdigest()[:10]
        return PublishResult(fake, None, {"simulated": True, "channel": "tiktok", "title": _title(payload),
                                          "description_chars": len(_description(payload)),
                                          "photos": len(payload.get("assets", [])),
                                          "post_mode": _cfg().get("post_mode", "MEDIA_UPLOAD")})
    assets = payload.get("assets", [])[:PHOTOS_MAX]
    if not assets:
        raise DefiniteFailure("TikTok foto objava zahteva bar jednu sliku")
    cfg = _cfg()
    mode = cfg.get("post_mode", "MEDIA_UPLOAD")
    post_info = {"title": _title(payload), "description": _description(payload)}
    if mode == "DIRECT_POST":
        allowed = creator_info().get("privacy_level_options") or []
        privacy = cfg.get("privacy_level", "PUBLIC_TO_EVERYONE")
        if privacy not in allowed:
            raise DefiniteFailure(f"TikTok ne dozvoljava vidljivost {privacy} za ovaj nalog (dozvoljeno: {', '.join(allowed)}); "
                                  "aplikacija verovatno još nije prošla TikTok proveru")
        post_info.update(privacy_level=privacy, disable_comment=False, auto_add_music=bool(cfg.get("auto_add_music", True)))
    body = {"post_info": post_info, "post_mode": mode, "media_type": "PHOTO",
            "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": 0,
                            "photo_images": [_jpeg_url(a["path"]) for a in assets]}}
    publish_id = _call("/v2/post/publish/content/init/", body, sent=True)["publish_id"]
    progress = {**(job.get("progress") or {}), "publish_id": publish_id, "since": time.time()}
    db.exec("update publication_jobs set progress = %s, external_id = %s where id = %s",
            [progress, f"tiktok:{publish_id}", job["id"]])
    # accepted from here on: nothing below may turn the job into a definite failure (a retry would post twice)
    for _ in range(10):
        try:
            st = _status(publish_id)
        except DefiniteFailure as e:
            raise UnknownOutcome(f"TikTok je primio objavu, status nije proveren: {e}") from e
        if st.get("status") in DONE:
            return _result(publish_id, st)
        if st.get("status") == "FAILED":      # TikTok dropped the whole post: nothing is out, a retry is safe
            raise DefiniteFailure(f"TikTok: {st.get('fail_reason') or 'neuspelo'}")
        time.sleep(3)
    raise UnknownOutcome("TikTok još preuzima slike; proverite objavu kasnije")


def _status(publish_id: str) -> dict:
    return _call("/v2/post/publish/status/fetch/", {"publish_id": publish_id}, sent=False)


def reconcile(job: dict) -> PublishResult | None:
    """Ask TikTok about the stored publish_id. Without one, TikTok never accepted the post (init got no answer with
    an id), the same rule as an Instagram job without a container."""
    pid = (job.get("progress") or {}).get("publish_id")
    if not pid:
        raise DefiniteFailure("TikTok nije vratio publish_id: objava nije prihvaćena")
    st = _status(pid)
    if st.get("status") in DONE:
        return _result(pid, st)
    if st.get("status") == "FAILED":
        raise DefiniteFailure(f"TikTok: {st.get('fail_reason') or 'neuspelo'}")
    return None
