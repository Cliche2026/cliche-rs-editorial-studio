"""Connections (Canva, Google) stay connected: rotated tokens are kept, hiccups don't count as a lost sign-in,
and a really lost one is reported once. No network: the token endpoints are faked."""
import time

import httpx
import pytest

from app import db
from app.adapters import base, canva, google_oauth
from app.services import actions


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = str(body)

    def json(self):
        return self._body


@pytest.fixture
def canva_live(monkeypatch):
    monkeypatch.setenv("CANVA_CLIENT_ID", "cid")
    monkeypatch.setenv("CANVA_CLIENT_SECRET", "csec")
    old = db.one("select mode::text, status, last_error, live_authorized_at from integrations where key = 'canva'")
    db.exec("update integrations set mode = 'live', live_authorized_at = now(), status = 'connected', last_error = null where key = 'canva'")
    base.write_rotating_secret("CANVA_REFRESH_TOKEN", "rt-1")
    canva._token.clear()
    yield
    canva._token.clear()
    (base.secrets_dir() / "CANVA_REFRESH_TOKEN").unlink(missing_ok=True)
    db.exec("update integrations set mode = %s::integration_mode, status = %s, last_error = %s, live_authorized_at = %s where key = 'canva'",
            [old["mode"], old["status"], old["last_error"], old["live_authorized_at"]])


def _canva_status():
    return db.one("select status, last_error from integrations where key = 'canva'")


def test_saved_rotating_token_wins_over_an_old_copy_in_env(monkeypatch):
    base.write_rotating_secret("TEST_ROTATING", "novi")
    monkeypatch.setenv("TEST_ROTATING", "stari")
    assert base.secret("TEST_ROTATING") == "novi"
    monkeypatch.setenv("ONLY_ENV", "iz-env")
    assert base.secret("ONLY_ENV") == "iz-env"
    assert not list(base.secrets_dir().glob(".*.tmp"))       # written atomically, no half files left


def test_canva_refresh_rotates_and_keeps_newest_token(canva_live, monkeypatch):
    sent = []
    monkeypatch.setattr(canva.httpx, "post", lambda url, **k: sent.append(k["data"]["refresh_token"]) or
                        Resp(200, {"access_token": "a", "expires_in": 14400, "refresh_token": f"rt-{len(sent) + 1}"}))
    assert canva.keep_alive() == "ok"
    assert canva.keep_alive() == "ok"
    assert sent == ["rt-1", "rt-2"]                               # every refresh uses the token saved by the last one
    assert base.secret("CANVA_REFRESH_TOKEN") == "rt-3"
    assert _canva_status()["status"] == "connected"


@pytest.mark.parametrize("failure", ["network", "busy"])
def test_canva_hiccup_is_not_a_lost_connection(canva_live, monkeypatch, failure):
    def post(url, **k):
        if failure == "network":
            raise httpx.ConnectTimeout("timeout")
        return Resp(503, {"error": "unavailable"})
    monkeypatch.setattr(canva.httpx, "post", post)
    with pytest.raises(base.DefiniteFailure):
        canva.keep_alive()
    assert _canva_status()["status"] == "connected"
    assert base.secret("CANVA_REFRESH_TOKEN") == "rt-1"         # the saved sign-in is untouched


def test_canva_revoked_sign_in_is_reported_once(canva_live, monkeypatch):
    monkeypatch.setattr(canva.httpx, "post", lambda url, **k: Resp(400, {"error": "invalid_grant"}))
    before = db.val("select count(*) from notifications where title = 'Veza sa Canvom je prekinuta'")
    for _ in range(3):
        with pytest.raises(base.DefiniteFailure):
            canva.keep_alive()
    st = _canva_status()
    assert st["status"] == "error" and "veza istekla" in st["last_error"]
    assert db.val("select count(*) from notifications where title = 'Veza sa Canvom je prekinuta'") == before + 1


def test_google_seven_day_expiry_explains_testing_mode(monkeypatch):
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "g")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "s")
    base.write_rotating_secret("GOOGLE_OAUTH_REFRESH_TOKEN", "g-rt")
    base.write_rotating_secret("GOOGLE_OAUTH_CONNECTED_AT", str(int(time.time() - 7 * 86400)))
    old = db.all("select key, status, last_error from integrations where key in ('ga4', 'gsc')")
    google_oauth._token.clear()
    monkeypatch.setattr(google_oauth.httpx, "post", lambda url, **k: Resp(400, {"error": "invalid_grant"}))
    try:
        with pytest.raises(base.DefiniteFailure) as e:
            google_oauth.access_token()
        assert "Testing" in str(e.value)
        assert db.val("select last_error from integrations where key = 'ga4'").startswith("veza istekla")
    finally:
        for r in old:
            db.exec("update integrations set status = %s, last_error = %s where key = %s", [r["status"], r["last_error"], r["key"]])
        for n in ("GOOGLE_OAUTH_REFRESH_TOKEN", "GOOGLE_OAUTH_CONNECTED_AT"):
            (base.secrets_dir() / n).unlink(missing_ok=True)


def test_hourly_check_renews_connections_and_never_breaks(canva_live, monkeypatch):
    calls = []
    monkeypatch.setattr(canva.httpx, "post", lambda url, **k: calls.append(1) or
                        Resp(200, {"access_token": "a", "expires_in": 14400, "refresh_token": "rt-2"}))
    assert actions.keep_connections_alive() == {"canva": "ok", "google": "skip", "wordpress": "skip"}
    assert calls == [1]
    monkeypatch.setattr(canva, "keep_alive", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert actions.keep_connections_alive()["canva"].startswith("greška")
    actions.budget_check()                                        # still completes
