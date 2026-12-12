"""Common adapter plumbing: integration mode, config, secrets, outcome classification."""
from dataclasses import dataclass, field
import os
from pathlib import Path

from .. import db
from ..config import get_settings


class DefiniteFailure(Exception):
    """The channel certainly did not publish (validation/auth error before acceptance). Safe to retry."""


class UnknownOutcome(Exception):
    """The request may have been accepted (timeout, dropped connection, 5xx after send). Must be reconciled."""


@dataclass
class PublishResult:
    external_id: str
    url: str | None
    response: dict = field(default_factory=dict)


class EndpointNotAllowed(Exception):
    pass


def check_endpoint(url: str) -> str:
    """Integration URLs carry passwords and API keys: https only, host on the server's allow-list
    (STUDIO_ALLOWED_HOSTS in .env). Review 2, finding 4."""
    from urllib.parse import urlsplit
    u = urlsplit(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or host not in get_settings().allowed_hosts:
        raise EndpointNotAllowed(f"adresa {url!r} nije dozvoljena (samo https i hostovi iz STUDIO_ALLOWED_HOSTS na serveru)")
    return url


def integration(key: str) -> dict:
    r = db.one("select * from integrations where key = %s", [key])
    if not r:
        raise RuntimeError(f"integration {key} not registered")
    return r


def is_live(key: str) -> bool:
    i = integration(key)
    return i["mode"] == "live" and (not i["is_publishing"] or i["live_authorized_at"] is not None)


def secrets_dir() -> Path:
    return Path(get_settings().storage_dir).parent / "secrets"


def secret(name: str) -> str | None:
    """A rotating token saved by the Studio (file in the secrets volume) wins over the environment: an older copy
    in .env must never replace a token that has already been rotated (that would end the connection). Then env."""
    p = secrets_dir() / name
    if p.exists():
        v = p.read_text().strip()
        if v:
            return v
    return get_settings().secret(name)


def write_rotating_secret(name: str, value: str) -> None:
    """Atomic and durable: write a temp file, flush it to disk, then rename. A crash or a full disk mid-write can
    never leave a half-written refresh token (a lost refresh token means reconnecting by hand)."""
    d = secrets_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = d / f".{name}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, value.encode())
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, d / name)


def connection_lost(key: str, label: str, detail: str) -> None:
    """The saved sign-in no longer works (revoked or expired): mark it and tell the owner once, with what to do."""
    was = db.val("select status from integrations where key = %s", [key])
    set_status(key, "error", f"veza istekla: {detail}"[:300])
    if was != "error":
        notify_owner(f"Veza sa {label} je prekinuta",
                     f"{label} više ne prihvata sačuvanu prijavu ({detail[:120]}). "
                     "Podešavanja → Integracije → poveži ponovo.", "error", "/settings")


def notify_owner(title: str, body: str, level: str, link: str | None) -> None:
    from . import notify
    try:
        notify.send(title, body, level, link)
    except Exception:  # noqa: BLE001
        pass


def missing_secrets(key: str) -> list[str]:
    if key in ("ga4", "gsc"):  # either a service account or the owner's Google sign-in
        from .google_oauth import missing
        return missing()
    return [n for n in integration(key)["secret_names"] if not secret(n)]


def set_status(key: str, status: str, error: str | None = None) -> None:
    db.exec("update integrations set status = %s, last_error = %s, last_check_at = now() where key = %s", [status, error, key])
