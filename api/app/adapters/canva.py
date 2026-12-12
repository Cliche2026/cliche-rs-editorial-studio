"""Canva Connect API adapter (Designer agent).

Checked 2026-12-10 on canva.dev: Autofill and brand templates are available on Canva Pro, Teams and Enterprise
(the account needs MFA). Flow used here:
  brand template (in the owner's Canva folder "Cliché Studio šabloni"; IDs in seed.CANVA_BRAND_TEMPLATES;
  data fields KICKER, TITLE, IMAGE and, on text-heavy formats, BODY)
  -> POST /autofills (fills the fields)  -> POST /exports (PNG)  -> download and store as a visual asset.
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


def template_fields(brand_template_id: str, *, agent: str) -> dict:
    _require_agent(agent)
    return _req("GET", f"/brand-templates/{brand_template_id}/dataset").get("dataset", {})


def upload_asset(name: str, data: bytes, *, agent: str) -> str:
    _require_agent(agent)
    meta = json.dumps({"name_base64": base64.b64encode(name.encode()).decode()})
    job = _req("POST", "/asset-uploads", content=data,
               headers={"Content-Type": "application/octet-stream", "Asset-Upload-Metadata": meta})["job"]
    done = _poll(f"/asset-uploads/{job['id']}")
    return done["asset"]["id"]


def autofill_and_export(brand_template_id: str, fields: dict, title: str, image: bytes | None = None,
                        width: int | None = None, height: int | None = None, *, agent: str) -> bytes:
    """fields: {DATA_FIELD_NAME: text}. If the template has an image field named IMAGE, `image` fills it."""
    _require_agent(agent)
    # Send only the fields this template has: Canva rejects unknown data fields (e.g. BODY on a title-only layout).
    available = template_fields(brand_template_id, agent=agent)
    data = {k: {"type": "text", "text": v} for k, v in fields.items()
            if v and (not available or available.get(k, {}).get("type") == "text")}
    if image is not None and (not available or "IMAGE" in available):
        data["IMAGE"] = {"type": "image", "asset_id": upload_asset(f"{title[:40]}.png", image, agent=agent)}
    job = _req("POST", "/autofills", json={"brand_template_id": brand_template_id, "title": title[:250], "data": data})["job"]
    done = _poll(f"/autofills/{job['id']}")
    design_id = done["result"]["design"]["id"]
    fmt: dict = {"type": "png"}
    if width and height:
        fmt.update(width=width, height=height)
    ex = _req("POST", "/exports", json={"design_id": design_id, "format": fmt})["job"]
    exd = _poll(f"/exports/{ex['id']}")
    url = exd["urls"][0]
    img = httpx.get(url, timeout=60)
    img.raise_for_status()
    return img.content
