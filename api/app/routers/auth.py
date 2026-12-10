from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .. import db
from ..security import (PERMISSIONS, current_user, hash_password, make_token, new_totp_secret, require, totp_uri,
                        totp_verify, verify_password)

router = APIRouter(prefix="/api/auth", tags=["auth"])


class Login(BaseModel):
    email: str
    password: str
    code: str | None = None


@router.post("/login")
def login(body: Login):
    u = db.one("select * from app_users where email = %s and active", [body.email.strip().lower()])
    if not u or not verify_password(body.password, u["password_hash"]):
        db.audit("system", None, "auth.failed", "user", None, {"email": body.email[:80]})
        raise HTTPException(401, "invalid_credentials")
    if u["totp_enabled"]:
        if not body.code:
            return {"needs_totp": True}
        if not totp_verify(u["totp_secret"], body.code):
            raise HTTPException(401, "invalid_code")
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
