from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import db
from ..security import (PERMISSIONS, current_user, hash_password, make_token, new_totp_secret, require, totp_uri,
                        totp_step, totp_verify, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Login(BaseModel):
    email: str
    password: str
    code: str | None = None


# brute-force protection (review 2, finding 6)
ACCOUNT_MAX, IP_MAX = 10, 30          # failures allowed per window
WINDOW_MIN, LOCK_MIN = 15, 15


def _client_ip(request: Request) -> str:
    # behind Caddy the real client is the LAST X-Forwarded-For entry (the one Caddy appended); earlier ones are client-set
    xff = request.headers.get("x-forwarded-for", "")
    return (xff.split(",")[-1].strip() if xff else "") or (request.client.host if request.client else "unknown")


def _locked(keys: list[str]) -> bool:
    return bool(db.val("select exists(select 1 from login_attempts where key = any(%s) and locked_until > now())", [keys]))


def _fail(keys: list[tuple[str, int]]) -> None:
    for key, limit in keys:
        db.exec("""insert into login_attempts(key, failures, window_start) values (%s, 1, now())
                   on conflict (key) do update set
                     failures = case when login_attempts.window_start < now() - make_interval(mins => %s) then 1
                                     else login_attempts.failures + 1 end,
                     window_start = case when login_attempts.window_start < now() - make_interval(mins => %s) then now()
                                         else login_attempts.window_start end""", [key, WINDOW_MIN, WINDOW_MIN])
        db.exec("""update login_attempts set locked_until = now() + make_interval(mins => %s), failures = 0, window_start = now()
                   where key = %s and failures >= %s""", [LOCK_MIN, key, limit])


@router.post("/login")
def login(body: Login, request: Request):
    email = body.email.strip().lower()
    acct, ip = f"acct:{email[:120]}", f"ip:{_client_ip(request)}"
    if _locked([acct, ip]):
        db.audit("system", None, "auth.locked", "user", None, {"email": email[:80], "ip": ip})
        raise HTTPException(429, "too_many_attempts")
    u = db.one("select * from app_users where email = %s and active", [email])
    if not u or not verify_password(body.password, u["password_hash"]):
        _fail([(acct, ACCOUNT_MAX), (ip, IP_MAX)])
        db.audit("system", None, "auth.failed", "user", None, {"email": body.email[:80]})
        raise HTTPException(401, "invalid_credentials")
    if u["totp_enabled"]:
        if not body.code:
            return {"needs_totp": True}
        step = totp_step(u["totp_secret"], body.code)
        # a code is valid once: the step must be newer than the last one used (atomic, so two parallel logins can't share it)
        if step is None or not db.val("""update app_users set totp_last_step = %s where id = %s
                                          and (totp_last_step is null or totp_last_step < %s) returning true""",
                                       [step, u["id"], step]):
            _fail([(acct, ACCOUNT_MAX), (ip, IP_MAX)])
            db.audit("system", None, "auth.failed_code", "user", str(u["id"]), {})
            raise HTTPException(401, "invalid_code")
    db.exec("delete from login_attempts where key = %s", [acct])
    db.exec("update app_users set last_login_at = now() where id = %s", [u["id"]])
    db.audit("user", str(u["id"]), "auth.login")
    return {"token": make_token(u), "user": _public(u)}


def _public(u: dict) -> dict:
    return {"id": str(u["id"]), "email": u["email"], "name": u["name"], "role": u["role"], "locale": u["locale"],
            "totp_enabled": u["totp_enabled"], "permissions": sorted(PERMISSIONS[u["role"]])}


@router.get("/me")
def me(user: dict = Depends(current_user)):
    return {**_public(user), "permissions": user["permissions"]}


@router.post("/logout")
def logout(user: dict = Depends(current_user)):
    db.exec("update app_users set token_version = token_version + 1 where id = %s", [user["id"]])
    return {"ok": True}


@router.post("/totp/setup")
def totp_setup(user: dict = Depends(current_user)):
    if user["totp_enabled"]:
        raise HTTPException(400, "already_enabled")
    s = new_totp_secret()
    db.exec("update app_users set totp_secret = %s where id = %s", [s, user["id"]])
    return {"secret": s, "uri": totp_uri(s, user["email"])}


class Code(BaseModel):
    code: str


@router.post("/totp/enable")
def totp_enable(body: Code, user: dict = Depends(current_user)):
    u = db.one("select totp_secret from app_users where id = %s", [user["id"]])
    if not u["totp_secret"] or not totp_verify(u["totp_secret"], body.code):
        raise HTTPException(400, "invalid_code")
    db.exec("update app_users set totp_enabled = true where id = %s", [user["id"]])
    db.audit("user", str(user["id"]), "auth.totp_enabled")
    return {"ok": True}


class PasswordChange(BaseModel):
    current: str
    new: str


@router.post("/password")
def change_password(body: PasswordChange, user: dict = Depends(current_user)):
    u = db.one("select password_hash from app_users where id = %s", [user["id"]])
    if not verify_password(body.current, u["password_hash"]):
        raise HTTPException(400, "invalid_password")
    if len(body.new) < 10:
        raise HTTPException(400, "password_too_short")
    db.exec("update app_users set password_hash = %s, token_version = token_version + 1 where id = %s",
            [hash_password(body.new), user["id"]])
    return {"ok": True}


class Locale(BaseModel):
    locale: str


@router.post("/locale")
def set_locale(body: Locale, user: dict = Depends(current_user)):
    if body.locale not in ("sr", "en"):
        raise HTTPException(400, "bad_locale")
    db.exec("update app_users set locale = %s where id = %s", [body.locale, user["id"]])
    return {"ok": True}


# ------------------------------------------------------------------ users (owner / admin)
users = APIRouter(prefix="/api/users", tags=["users"])


@users.get("")
def list_users(user: dict = Depends(require("users"))):
    return db.all("select id, email, name, role, active, totp_enabled, last_login_at, created_at from app_users order by created_at")


class NewUser(BaseModel):
    email: str
    name: str
    role: str
    password: str


@users.post("")
def create_user(body: NewUser, user: dict = Depends(require("users"))):
    if body.role not in PERMISSIONS:
        raise HTTPException(400, "bad_role")
    if body.role == "owner" and user["role"] != "owner":
        raise HTTPException(403, "only_owner_can_create_owner")
    if len(body.password) < 10:
        raise HTTPException(400, "password_too_short")
    r = db.one("""insert into app_users(email, name, password_hash, role) values (%s,%s,%s,%s)
                  on conflict (email) do nothing returning id""", [body.email.lower(), body.name, hash_password(body.password), body.role])
    if not r:
        raise HTTPException(409, "email_exists")
    db.audit("user", str(user["id"]), "user.created", "user", str(r["id"]), {"role": body.role})
    return {"id": str(r["id"])}


class UserPatch(BaseModel):
    role: str | None = None
    active: bool | None = None
    name: str | None = None


@users.patch("/{uid}")
def patch_user(uid: str, body: UserPatch, user: dict = Depends(require("users"))):
    target = db.one("select * from app_users where id = %s", [uid])
    if not target:
        raise HTTPException(404)
    if (target["role"] == "owner" or body.role == "owner") and user["role"] != "owner":
        raise HTTPException(403, "only_owner_can_change_owner")
    if str(target["id"]) == str(user["id"]) and (body.active is False or (body.role and body.role != user["role"])):
        raise HTTPException(400, "cannot_demote_self")
    db.exec("""update app_users set role = coalesce(%s::user_role, role), active = coalesce(%s, active), name = coalesce(%s, name),
               token_version = token_version + 1 where id = %s""", [body.role, body.active, body.name, uid])
    db.audit("user", str(user["id"]), "user.updated", "user", uid, body.model_dump(exclude_none=True))
    return {"ok": True}
