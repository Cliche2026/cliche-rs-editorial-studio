"""Google sign-in for read-only GA4 + Search Console, as an alternative to a service account.

Used when Google refuses to add the service-account e-mail to GA4 / Search Console (e.g. a Google Workspace policy).
The owner clicks "Poveži Google nalog" in Settings → Integrations and signs in with an account that already has
access to the GA4 property and the Search Console property. Scopes are read-only. Authorization code + PKCE;
the refresh token is written to the Studio's secrets directory (never to the database or the frontend).
The service account, when present, is preferred.
"""
import base64
import hashlib
import secrets as pysecrets
import time
import json
from urllib.parse import urlencode

import httpx

from ..config import get_settings
from .base import DefiniteFailure, secret, set_status, write_rotating_secret

AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ["https://www.googleapis.com/auth/analytics.readonly", "https://www.googleapis.com/auth/webmasters.readonly"]
OAUTH_SECRETS = ["GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN"]
_token: dict = {}


def redirect_uri() -> str:
    return get_settings().public_base_url.rstrip("/") + "/api/integrations/google/callback"


def configured() -> bool:
    return all(secret(n) for n in OAUTH_SECRETS)


def missing() -> list[str]:
    """What GA4/GSC still need: nothing if a service account or a completed Google sign-in exists."""
    if secret("GOOGLE_SERVICE_ACCOUNT_JSON") or configured():
        return []
    have_oauth = [n for n in OAUTH_SECRETS if secret(n)]
    return [n for n in OAUTH_SECRETS if not secret(n)] if have_oauth else ["GOOGLE_SERVICE_ACCOUNT_JSON"]


def start_oauth() -> str:
    if not (secret("GOOGLE_OAUTH_CLIENT_ID") and secret("GOOGLE_OAUTH_CLIENT_SECRET")):
        raise DefiniteFailure("missing_secrets:GOOGLE_OAUTH_CLIENT_ID,GOOGLE_OAUTH_CLIENT_SECRET")
    verifier = pysecrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(24)
    write_rotating_secret("GOOGLE_OAUTH_PKCE", json.dumps({"verifier": verifier, "state": state, "ts": time.time()}))
    return AUTHORIZE + "?" + urlencode({
        "response_type": "code", "client_id": secret("GOOGLE_OAUTH_CLIENT_ID"), "redirect_uri": redirect_uri(),
        "scope": " ".join(SCOPES), "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "false"})


def finish_oauth(code: str, state: str) -> None:
    saved = json.loads(secret("GOOGLE_OAUTH_PKCE") or "{}")
    if not saved or saved.get("state") != state or time.time() - saved.get("ts", 0) > 900:
        raise DefiniteFailure("invalid or expired OAuth state")
    r = httpx.post(TOKEN_URL, data={
        "grant_type": "authorization_code", "code": code, "code_verifier": saved["verifier"],
        "redirect_uri": redirect_uri(), "client_id": secret("GOOGLE_OAUTH_CLIENT_ID"),
        "client_secret": secret("GOOGLE_OAUTH_CLIENT_SECRET")}, timeout=30)
    if r.status_code >= 400:
        raise DefiniteFailure(f"google token {r.status_code}: {r.text[:200]}")
    tok = r.json()
    if not tok.get("refresh_token"):
        raise DefiniteFailure("Google did not return a refresh token; remove the app's access in your Google account and connect again")
    granted = set(tok.get("scope", "").split())
    write_rotating_secret("GOOGLE_OAUTH_REFRESH_TOKEN", tok["refresh_token"])
    _token.update(access=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 3600)) - 60)
    for key, scope in (("ga4", SCOPES[0]), ("gsc", SCOPES[1])):
        set_status(key, "connected" if scope in granted else "error", None if scope in granted else "scope not granted")


def access_token() -> str:
    if _token.get("access") and _token.get("exp", 0) > time.time():
        return _token["access"]
    r = httpx.post(TOKEN_URL, data={
        "grant_type": "refresh_token", "refresh_token": secret("GOOGLE_OAUTH_REFRESH_TOKEN"),
        "client_id": secret("GOOGLE_OAUTH_CLIENT_ID"), "client_secret": secret("GOOGLE_OAUTH_CLIENT_SECRET")}, timeout=30)
    if r.status_code >= 400:
        raise DefiniteFailure(f"google refresh {r.status_code}: {r.text[:200]}")
    tok = r.json()
    _token.update(access=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 3600)) - 60)
    return _token["access"]
