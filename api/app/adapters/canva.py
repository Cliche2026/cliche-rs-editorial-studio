"""Canva Connect API adapter (Designer agent).

Checked 2026-12-10 on canva.dev: Autofill and brand templates are available on Canva Pro, Teams and Enterprise
(the account needs MFA). Flow used here:
  master design (owner's folder "CLICHÉ — Social Media Templates"; IDs only in services/canva_masters.py;
  data fields IMAGE, TITLE, KICKER, …) -> POST /autofills type create_from_design (a NEW design; the master is
  never changed) -> POST /exports (PNG pages or MP4) -> download and store as a visual asset.
  The older brand templates (folder "Cliché Studio šabloni") are no longer used (owner 2026-12-24).
Images are uploaded first with POST /asset-uploads. Capabilities are read from GET /users/me/capabilities.
OAuth uses authorization code + PKCE; refresh tokens rotate on every use, so the newest one is written to the
Studio's secrets directory (never to the database).

Test mode: no Canva call; the internal template renderer produces the asset and it is labelled as such.
"""
import base64
import hashlib
import json
import secrets as pysecrets
import threading
import time
from urllib.parse import urlencode

import httpx

from .. import db
from ..config import get_settings
from .base import DefiniteFailure, connection_lost, integration, is_live, secret, set_status, write_rotating_secret

API = "https://api.canva.com/rest/v1"
AUTHORIZE = "https://www.canva.com/api/oauth/authorize"
SCOPES = ["design:content:read", "design:content:write", "design:meta:read", "asset:read", "asset:write",
          "brandtemplate:meta:read", "brandtemplate:content:read", "profile:read"]  # least privilege: no folder access
_token: dict = {}


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + "/api/integrations/canva/callback"


def start_oauth() -> str:
    verifier = pysecrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(24)
    write_rotating_secret("CANVA_PKCE", json.dumps({"verifier": verifier, "state": state, "ts": time.time()}))
    return AUTHORIZE + "?" + urlencode({"response_type": "code", "client_id": secret("CANVA_CLIENT_ID"),
                                        "redirect_uri": redirect_uri(), "scope": " ".join(SCOPES), "state": state,
                                        "code_challenge": challenge, "code_challenge_method": "S256"})


def _basic() -> str:
    return base64.b64encode(f"{secret('CANVA_CLIENT_ID')}:{secret('CANVA_CLIENT_SECRET')}".encode()).decode()


def finish_oauth(code: str, state: str) -> None:
    saved = json.loads(secret("CANVA_PKCE") or "{}")
    if not saved or saved.get("state") != state or time.time() - saved.get("ts", 0) > 900:
        raise DefiniteFailure("invalid or expired OAuth state")
    r = httpx.post(f"{API}/oauth/token", headers={"Authorization": f"Basic {_basic()}"},
                   data={"grant_type": "authorization_code", "code": code, "code_verifier": saved["verifier"],
                         "redirect_uri": redirect_uri()}, timeout=30)
    if r.status_code >= 400:
        raise DefiniteFailure(f"canva token {r.status_code}: {r.text[:200]}")
    _store(r.json())
    set_status("canva", "connected")


def _store(tok: dict) -> None:
    _token.update(access=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 3600)) - 60)
    if tok.get("refresh_token"):
        write_rotating_secret("CANVA_REFRESH_TOKEN", tok["refresh_token"])


_refresh_lock = threading.Lock()


def _access() -> str:
    if _token.get("access") and _token["exp"] > time.time():
        return _token["access"]
    # Canva refresh tokens are single-use: one refresh at a time, across threads (lock) and processes (advisory lock),
    # and the token is re-read after waiting, because the other refresh already rotated it (review 2, finding 12)
    with _refresh_lock, db.tx() as c:
        c.execute("select pg_advisory_xact_lock(777003)")
        if _token.get("access") and _token["exp"] > time.time():
            return _token["access"]
        rt = secret("CANVA_REFRESH_TOKEN")
        if not rt:
            raise DefiniteFailure("Canva nije povezan (nema refresh tokena)")
        try:
            r = httpx.post(f"{API}/oauth/token", headers={"Authorization": f"Basic {_basic()}"},
                           data={"grant_type": "refresh_token", "refresh_token": rt}, timeout=30)
        except httpx.HTTPError as e:      # network hiccup: the saved token is untouched, the connection is fine
            raise DefiniteFailure(f"canva refresh nije uspeo (mreža): {e}") from e
        if r.status_code in (400, 401) and "invalid_grant" in r.text:
            connection_lost("canva", "Canvom", r.text[:200])     # revoked/expired: only a new sign-in helps
            raise DefiniteFailure(f"canva refresh {r.status_code}: veza istekla")
        if r.status_code >= 400:          # Canva busy or down (429/5xx): try again later, do not call it disconnected
            raise DefiniteFailure(f"canva refresh {r.status_code}: privremena greška")
        _store(r.json())
        set_status("canva", "connected")
        return _token["access"]


def keep_alive() -> str:
    """Called hourly: renews the access token before Canva needs it, so a broken sign-in is found and reported
    right away instead of in the middle of a design."""
    if not is_live("canva") or not secret("CANVA_REFRESH_TOKEN"):
        return "skip"
    _token.clear()
    _access()
    return "ok"


def _req(method: str, path: str, **kw) -> dict:
    r = httpx.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {_access()}", **kw.pop("headers", {})},
                      timeout=get_settings().http_timeout, **kw)
    if r.status_code >= 400:
        raise DefiniteFailure(f"canva {path} {r.status_code}: {r.text[:300]}")
    return r.json() if r.content else {}


def _poll(path: str, key: str = "job", tries: int = 30) -> dict:
    for _ in range(tries):
        job = _req("GET", path)[key]
        if job["status"] == "success":
            return job
        if job["status"] == "failed":
            raise DefiniteFailure(f"canva job failed: {job.get('error')}")
        time.sleep(2)
    raise DefiniteFailure("canva job timeout")


def capabilities() -> dict:
    """Evaluates what this Canva account allows. Returns a report shown in Settings → Integrations."""
    if not is_live("canva"):
        return {"mode": integration("canva")["mode"], "simulated": True,
                "note": "Test režim. Po dokumentaciji (canva.dev, dec 2026) Canva Pro ima Autofill i brend šablone; "
                        "stvarna provera se radi kad povežeš nalog."}
    caps = _req("GET", "/users/me/capabilities").get("capabilities", [])
    templates = _req("GET", "/brand-templates", params={"limit": 50}).get("items", [])
    report = {"simulated": False, "capabilities": caps, "brand_templates": [
        {"id": t["id"], "title": t.get("title"), "view_url": t.get("view_url")} for t in templates],
        "autofill_possible": bool(templates), "resize_available": "resize" in caps}
    db.exec("update integrations set config = config || %s where key = 'canva'", [{"last_capabilities": report}])
    set_status("canva", "connected")
    return report


# Owner's decision (2026-12-10): only the Art Director & Designer agent may use Canva. Enforced here, so no other
# agent can reach Canva even through a code change elsewhere. People (owner/admin) use it only via Settings/Visuals.
ALLOWED_AGENTS = frozenset({"designer"})


class CanvaNotAllowed(PermissionError):
    pass


def _require_agent(agent: str) -> None:
    if agent not in ALLOWED_AGENTS:
        raise CanvaNotAllowed(f"canva_not_allowed_for_agent:{agent}")


def upload_asset(name: str, data: bytes, *, agent: str) -> str:
    _require_agent(agent)
    meta = json.dumps({"name_base64": base64.b64encode(name.encode()).decode()})
    job = _req("POST", "/asset-uploads", content=data,
               headers={"Content-Type": "application/octet-stream", "Asset-Upload-Metadata": meta})["job"]
    done = _poll(f"/asset-uploads/{job['id']}")
    return done["asset"]["id"]


def export_design(design_id: str, kind: str = "png", width: int | None = None, height: int | None = None, *,
                  agent: str, page: int | None = None) -> list[bytes]:
    """Exports a design: one file per page (PNG), or one MP4 for a video design."""
    _require_agent(agent)
    fmt: dict = {"type": kind}
    if kind == "mp4":
        fmt["quality"] = "vertical_1080p" if (height or 0) > (width or 0) else "horizontal_1080p"
    if kind == "jpg":
        fmt["quality"] = 92          # required by the Export API for JPG
    if page:
        fmt["pages"] = [page]
    if kind != "mp4" and width and height:
        fmt.update(width=width, height=height)
    ex = _req("POST", "/exports", json={"design_id": design_id, "format": fmt})["job"]
    exd = _poll(f"/exports/{ex['id']}", tries=90 if kind == "mp4" else 30)
    out = []
    for url in exd["urls"]:
        r = httpx.get(url, timeout=120)
        r.raise_for_status()
        out.append(r.content)
    return out


def design_from_image(asset_id: str, title: str, *, agent: str) -> str:
    """A new design holding one image the owner has in Canva (Create design API with asset_id: "a single flat
    image"); returns its id, so the image can be exported as JPG. Nothing is generated, no AI is used."""
    _require_agent(agent)
    d = _req("POST", "/designs", json={"asset_id": asset_id, "title": title[:255] or "Cliché"})
    return d["design"]["id"]


def design_dataset(design_id: str, *, agent: str) -> dict:
    """The autofill data fields of an existing design (Get design dataset API, GA since 2026-08-25)."""
    _require_agent(agent)
    return _req("GET", f"/designs/{design_id}/dataset").get("dataset", {})


def fill_master(design_id: str, texts: dict, media: dict, title: str, *, export: str = "png", width: int | None = None,
                height: int | None = None, agent: str, required_texts: tuple | list = (), pages: int | None = None
                ) -> tuple[list[bytes], str]:
    """Owner 2026-12-24: a NEW design from a master (autofill "create_from_design"); the master itself is never
    changed. texts: {FIELD: text}; media: {FIELD: (bytes, "image"|"video", name)}. Only fields the master really has
    are sent; a missing photo/video field is an error, never silently dropped. Returns the exported files and the new
    design's ID."""
    _require_agent(agent)
    available = design_dataset(design_id, agent=agent)
    missing = [k for k in media if available.get(k, {}).get("type") != "image"]
    if missing:
        raise DefiniteFailure(f"canva master {design_id} nema polje za fotografiju/video: {', '.join(missing)}")
    # control of PR 41 (round 2): a required text field missing from the master is an error, never a sample text left
    no_text = [k for k in required_texts if available.get(k, {}).get("type") != "text"]
    if no_text:
        raise DefiniteFailure(f"canva master {design_id} nema obavezno tekstualno polje: {', '.join(no_text)}")
    data: dict = {k: {"type": "text", "text": v} for k, v in texts.items() if v and available.get(k, {}).get("type") == "text"}
    for k, (blob, kind, name) in media.items():
        data[k] = {"type": kind, "asset_id": upload_asset(name, blob, agent=agent)}
    job = _req("POST", "/autofills", json={"type": "create_from_design", "design_id": design_id, "title": title[:250],
                                          "data": data})["job"]
    done = _poll(f"/autofills/{job['id']}", tries=60)
    new_id = done["result"]["design"]["id"]
    files = export_design(new_id, export, width, height, agent=agent)
    if pages and export == "png":   # e.g. the carousel: exactly its pages, and each one different
        import hashlib
        if len(files) != pages or len({hashlib.sha256(f).hexdigest() for f in files}) != pages:
            raise DefiniteFailure(f"canva kopija {new_id}: očekivano {pages} različitih strana, dobijeno {len(files)}")
    return files, new_id
