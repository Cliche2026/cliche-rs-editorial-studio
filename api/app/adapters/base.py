"""Common adapter plumbing: integration mode, config, secrets, outcome classification."""
from dataclasses import dataclass, field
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


def secret(name: str) -> str | None:
    """Env first; then a file in STUDIO_SECRETS_DIR (used for tokens that rotate, e.g. Canva refresh tokens)."""
    v = get_settings().secret(name)
    if v:
        return v
    d = Path(get_settings().storage_dir).parent / "secrets"
    p = d / name
    return p.read_text().strip() if p.exists() else None


def write_rotating_secret(name: str, value: str) -> None:
    d = Path(get_settings().storage_dir).parent / "secrets"
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    p = d / name
    p.write_text(value)
    p.chmod(0o600)


def missing_secrets(key: str) -> list[str]:
    if key in ("ga4", "gsc"):  # either a service account or the owner's Google sign-in
        from .google_oauth import missing
        return missing()
    return [n for n in integration(key)["secret_names"] if not secret(n)]


def set_status(key: str, status: str, error: str | None = None) -> None:
    db.exec("update integrations set status = %s, last_error = %s, last_check_at = now() where key = %s", [status, error, key])
