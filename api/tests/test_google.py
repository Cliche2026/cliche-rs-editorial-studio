"""Google access for GA4 / Search Console: service account or the owner's read-only Google sign-in."""
import base64
import json
from urllib.parse import parse_qs, urlparse

from app.adapters import analytics, google_oauth
from app.adapters.base import missing_secrets

SA = {"type": "service_account", "client_email": "x@p.iam.gserviceaccount.com", "private_key": "k"}


def test_missing_accepts_either_service_account_or_oauth(monkeypatch, tmp_path):
    for n in ["GOOGLE_SERVICE_ACCOUNT_JSON", *google_oauth.OAUTH_SECRETS]:
        monkeypatch.delenv(n, raising=False)
    monkeypatch.setattr("app.adapters.base.write_rotating_secret", lambda *a: None)
    assert missing_secrets("ga4") == ["GOOGLE_SERVICE_ACCOUNT_JSON"]
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    assert set(missing_secrets("gsc")) == {"GOOGLE_OAUTH_CLIENT_SECRET", "GOOGLE_OAUTH_REFRESH_TOKEN"}
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "cs")
    monkeypatch.setenv("GOOGLE_OAUTH_REFRESH_TOKEN", "rt")
    assert missing_secrets("ga4") == [] and missing_secrets("gsc") == []
    for n in google_oauth.OAUTH_SECRETS:
        monkeypatch.delenv(n)
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", base64.b64encode(json.dumps(SA).encode()).decode())
    assert missing_secrets("ga4") == []
    assert analytics.service_account()["client_email"] == SA["client_email"]
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_JSON", json.dumps(SA))  # raw JSON still accepted
    assert analytics.service_account()["client_email"] == SA["client_email"]


def test_google_sign_in_is_read_only_and_offline(monkeypatch):
    stored = {}
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_OAUTH_CLIENT_SECRET", "cs")
    monkeypatch.setattr(google_oauth, "write_rotating_secret", lambda n, v: stored.__setitem__(n, v))
    q = parse_qs(urlparse(google_oauth.start_oauth()).query)
    assert q["scope"][0].split() == ["https://www.googleapis.com/auth/analytics.readonly",
                                     "https://www.googleapis.com/auth/webmasters.readonly"]
    assert q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
    assert q["redirect_uri"][0].endswith("/api/integrations/google/callback")
    assert json.loads(stored["GOOGLE_OAUTH_PKCE"])["state"] == q["state"][0]
