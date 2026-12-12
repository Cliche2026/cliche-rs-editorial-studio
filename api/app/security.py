"""Authentication (password + TOTP), JWT sessions, roles and permissions, n8n service-token signing."""
import hashlib
import hmac
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

import bcrypt
import jwt
import pyotp
from fastapi import Depends, Header, HTTPException, Request

from . import db
from .config import get_settings

# Client Owner = editorial authority. Technical Administrator = system configuration.
# The two are deliberately separated: an admin cannot approve or publish content.
PERMISSIONS: dict[str, set[str]] = {
    "owner": {"read", "edit_content", "approve", "schedule", "publish_control", "budget", "agents", "agents_run",
              "kb", "sources", "settings", "users", "integrations_view", "go_live", "feedback"},
    "admin": {"read", "agents", "agents_run", "kb", "sources", "settings", "integrations", "integrations_view",
              "users", "feedback"},
    "editor": {"read", "edit_content", "agents_run", "kb", "sources", "feedback"},
    "viewer": {"read"},
}


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(rounds=12)).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except ValueError:
        return False


def make_token(user: dict, purpose: str = "access", minutes: int | None = None) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + (timedelta(minutes=minutes) if minutes else timedelta(hours=s.access_token_hours))
    return jwt.encode({"sub": str(user["id"]), "role": user["role"], "tv": user["token_version"],
                       "purpose": purpose, "exp": exp}, s.jwt_secret, algorithm="HS256")


def decode_token(token: str, purpose: str = "access") -> dict:
    try:
        data = jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError as e:
        raise HTTPException(401, "invalid_token") from e
    if data.get("purpose") != purpose:
        raise HTTPException(401, "invalid_token")
    return data


def totp_verify(secret: str, code: str) -> bool:
    return totp_step(secret, code) is not None


def totp_step(secret: str, code: str, now: float | None = None) -> int | None:
    """The 30-second step a code belongs to (current one +/- 1), or None. Used to refuse a code a second time."""
    if not secret or not code:
        return None
    code = code.strip().replace(" ", "")
    t = pyotp.TOTP(secret)
    now = time.time() if now is None else now
    for off in (0, -1, 1):
        at = now + off * t.interval
        if hmac.compare_digest(t.at(at), code):
            return int(at // t.interval)
    return None


def new_totp_secret() -> str:
    return pyotp.random_base32()


def totp_uri(secret: str, email: str) -> str:
    return pyotp.TOTP(secret).provisioning_uri(name=email, issuer_name="Cliché Editorial Studio")


def current_user(authorization: str = Header(default="")) -> dict:
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "not_authenticated")
    data = decode_token(authorization[7:])
    user = db.one("select id, email, name, role, locale, totp_enabled, token_version, active from app_users where id = %s",
                  [data["sub"]])
    if not user or not user["active"] or user["token_version"] != data.get("tv"):
        raise HTTPException(401, "session_expired")
    user["permissions"] = sorted(PERMISSIONS[user["role"]])
    return user


def require(perm: str) -> Callable:
    def dep(user: dict = Depends(current_user)) -> dict:
        if perm not in PERMISSIONS[user["role"]]:
            if perm == "approve" and user["role"] == "editor" and db.setting("editors_can_approve", False):
                if get_settings().require_owner_2fa and not user["totp_enabled"]:  # approving always needs 2FA
                    raise HTTPException(403, "editor_2fa_required")
                return user
            raise HTTPException(403, f"permission_required:{perm}")
        if perm in ("approve", "go_live", "budget") and user["role"] == "owner" \
                and get_settings().require_owner_2fa and not user["totp_enabled"]:
            raise HTTPException(403, "owner_2fa_required")
        return user
    return dep


# ---------------------------------------------------------------- n8n / service requests
def sign_service(body: bytes, ts: int | None = None, secret: str | None = None) -> tuple[str, str]:
    ts = ts or int(time.time())
    key = (secret or get_settings().service_token).encode()
    sig = hmac.new(key, f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
    return str(ts), sig


async def service_auth(request: Request, x_studio_timestamp: str = Header(default=""),
                       x_studio_signature: str = Header(default=""), authorization: str = Header(default="")) -> dict:
    """n8n authenticates with its encrypted credential (Bearer service token, works for late retries too; the
    idempotency key stops repeats). The older HMAC over timestamp + body (5 minute window) is still accepted."""
    if authorization.lower().startswith("bearer ") and not x_studio_signature:
        tok = authorization[7:].strip()
        if tok and hmac.compare_digest(tok.encode(), get_settings().service_token.encode()):
            return {"id": None, "role": "service", "name": "n8n"}
        raise HTTPException(401, "bad_service_token")
    body = await request.body()
    try:
        ts = int(x_studio_timestamp)
    except ValueError:
        raise HTTPException(401, "bad_timestamp")
    if abs(time.time() - ts) > 300:
        raise HTTPException(401, "stale_request")
    _, expected = sign_service(body, ts)
    if not hmac.compare_digest(expected, x_studio_signature):
        raise HTTPException(401, "bad_signature")
    return {"id": None, "role": "service", "name": "n8n"}


def media_sig(path: str, exp: int) -> str:
    return hmac.new(get_settings().media_secret.encode(), f"{path}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def media_url(path: str, hours: int = 12) -> str:
    exp = int(time.time()) + hours * 3600
    return f"/media/{path}?exp={exp}&sig={media_sig(path, exp)}"
