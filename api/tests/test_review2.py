"""Regression tests for the second code review (2026-12-12). No network: WordPress, Meta, Canva and feeds are faked."""
import io
import struct
import threading
import uuid
import zlib
from datetime import datetime, timedelta, timezone

import pyotp
import pytest
from fastapi.testclient import TestClient

from app import db
from app.adapters import canva, meta, wordpress
from app.adapters.base import DefiniteFailure, UnknownOutcome
from app.main import app
from app.security import hash_password
from app.services import actions, publishing, rss
from test_gate import PAST, make_article
from test_review_publishing import graph, social_post, state  # noqa: F401  (fixture)

c = TestClient(app)


def _user(role: str, totp: str | None = None) -> dict:
    email = f"{role}-{uuid.uuid4().hex[:8]}@test.rs"
    return db.one("""insert into app_users(email, name, password_hash, role, totp_secret, totp_enabled)
                     values (%s, %s, %s, %s, %s, %s) returning *""",
                  [email, role, hash_password("Lozinka-123"), role, totp, bool(totp)])


def _login(u: dict, **extra) -> dict:
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123", **extra})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def owner2():
    return _user("owner")


@pytest.fixture
def admin2():
    return _user("admin")


# ------------------------------------------------------------------ 1 CSP
def test_csp_header_on_every_response():
    h = c.get("/api/health").headers["content-security-policy"]
    assert "script-src 'self'" in h and "object-src 'none'" in h and "frame-ancestors 'none'" in h
    assert "unsafe-inline" not in h.split("script-src")[1].split(";")[0]


# ------------------------------------------------------------------ 2 WordPress never claims someone else's post
class FakeWP:
    def __init__(self, by_key, by_slug):
        self.by_key, self.by_slug, self.created = by_key, by_slug, 0

    def __call__(self, *a, **k):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, params=None, **_):
        class R:
            status_code = 200
            def __init__(s, d): s._d = d
            def json(s): return s._d
        return R(self.by_key if "cliche_studio_key" in (params or {}) else self.by_slug)

    def post(self, *a, **k):
        self.created += 1
        raise AssertionError("must not create a post")


@pytest.fixture
def wp_live(monkeypatch):
    monkeypatch.setattr(wordpress, "is_live", lambda k: True)
    monkeypatch.setattr(wordpress, "_auth", lambda: {})


def test_wordpress_does_not_take_over_an_older_post_with_the_same_slug(wp_live, monkeypatch):
    old = {"id": 5, "link": "https://cliche.rs/stari-tekst/", "slug": "stari-tekst", "meta": {}}
    fake = FakeWP([], [old])
    monkeypatch.setattr(wordpress.httpx, "Client", fake)
    job = {"mode": "live", "idempotency_key": "website:x:y:live", "channel": "website", "payload": {"slug": "stari-tekst"}}
    with pytest.raises(DefiniteFailure, match="već postoji"):
        wordpress.publish(job, {"slug": "stari-tekst", "headline": "H", "body_md": "b"})
    assert fake.created == 0
    with pytest.raises(UnknownOutcome):                      # reconcile cannot claim it either
        wordpress.reconcile(job)
    # a post with exactly our key is ours
    mine = {"id": 9, "link": "https://cliche.rs/novi/", "slug": "novi", "meta": {"_cliche_studio_key": job["idempotency_key"]}}
    monkeypatch.setattr(wordpress.httpx, "Client", FakeWP([mine], []))
    assert wordpress.reconcile(job).external_id == "9"
    other_key = {**old, "meta": {"_cliche_studio_key": "website:drugi:live"}}
    monkeypatch.setattr(wordpress.httpx, "Client", FakeWP([], [other_key]))
    with pytest.raises(UnknownOutcome):
        wordpress.reconcile(job)


def test_qc_flags_slug_already_on_cliche_rs():
    from app.services import checks
    db.exec("""insert into wp_archive(wp_post_id, title, slug, url) values (987654, 'Stari', 'zauzet-slug', 'https://cliche.rs/zauzet-slug/')
               on conflict (wp_post_id) do nothing""")
    res = {x["check"]: x for x in checks.run({"slug": "zauzet-slug", "body_md": ""}, "article")}
    assert not res["slug_unique"]["ok"] and res["slug_unique"]["severity"] == "high"
    res = {x["check"]: x for x in checks.run({"slug": "slobodan-slug-123", "body_md": ""}, "article")}
    assert res["slug_unique"]["ok"]


# ------------------------------------------------------------------ 3 Instagram: published means published
def test_permalink_error_after_publish_is_still_success(owner, graph):
    _, jid = social_post(owner, "instagram_feed")
    real = graph.call

    def call(method, path, **p):
        if p.get("fields") == "permalink":
            raise DefiniteFailure("meta 400: permalink")
        return real(method, path, **p)
    meta._call = call  # graph fixture already monkeypatched _call; this replaces it for this test
    r = publishing.process_job(jid)
    assert r["ok"] and state(jid) == ("succeeded", "published")
    assert len(graph.published_images) == 1


# ------------------------------------------------------------------ 4 endpoints and live settings
@pytest.fixture
def wp_restore():
    old = db.one("select mode::text, config, live_authorized_at, live_authorized_by from integrations where key = 'wordpress'")
    yield
    db.exec("""update integrations set mode = %s::integration_mode, config = %s, live_authorized_at = %s, live_authorized_by = %s
               where key = 'wordpress'""", [old["mode"], old["config"], old["live_authorized_at"], old["live_authorized_by"]])


def test_admin_cannot_point_keys_to_another_server(admin2, owner2, wp_restore):
    adm, own = _login(admin2), _login(owner2)
    for url in ("https://evil.example", "http://cliche.rs", "https://user:pw@cliche.rs", "https://cliche.rs.evil.example"):
        r = c.put("/api/integrations/wordpress", headers=adm, json={"config": {"base_url": url}})
        assert r.status_code == 400 and "endpoint_not_allowed" in r.text, url
        r = c.put("/api/integrations/openai", headers=own, json={"config": {"base_url": url}})
        assert r.status_code == 400, url
    assert c.put("/api/integrations/wordpress", headers=adm, json={"config": {"base_url": "https://cliche.rs"}}).status_code == 200
    # a live integration: only the owner changes settings; a new address needs a new go-live
    db.exec("update integrations set mode = 'live', live_authorized_at = now() - interval '1 day' where key = 'wordpress'")
    assert c.put("/api/integrations/wordpress", headers=adm, json={"config": {"post_status_on_publish": "draft"}}).status_code == 403
    before = db.val("select live_authorized_at from integrations where key = 'wordpress'")
    assert c.put("/api/integrations/wordpress", headers=own, json={"config": {"post_status_on_publish": "draft"}}).status_code == 200
    i = db.one("select mode::text, live_authorized_at, live_authorized_by from integrations where key = 'wordpress'")
    assert i["mode"] == "live" and i["live_authorized_at"] > before and str(i["live_authorized_by"]) == str(owner2["id"])
    assert c.put("/api/integrations/wordpress", headers=own, json={"config": {"base_url": "https://www.cliche.rs"}}).status_code == 200
    i = db.one("select mode::text, live_authorized_at from integrations where key = 'wordpress'")
    assert i["mode"] == "test" and i["live_authorized_at"] is None


def test_stored_bad_endpoint_is_refused_at_use_time(wp_restore):
    from app.adapters.base import EndpointNotAllowed
    db.exec("""update integrations set config = config || '{"base_url": "https://evil.example"}'::jsonb where key = 'wordpress'""")
    with pytest.raises(EndpointNotAllowed):
        wordpress._base()


# ------------------------------------------------------------------ 5 prices are budget
def test_admin_cannot_change_model_prices(admin2, owner2):
    body = {"provider": "openai", "model": "gpt-6-luna", "input_per_m_usd": 0, "output_per_m_usd": 0}
    assert c.put("/api/budget/prices", headers=_login(admin2), json=body).status_code == 403
    p = db.one("select * from model_prices where provider = 'openai' and model = 'gpt-6-luna'")
    assert float(p["output_per_m_usd"]) > 0


# ------------------------------------------------------------------ 6 login protection
def test_account_and_address_pair_locks_after_ten_failures_even_with_right_password():
    # review 3 changed this: the lock is per account+address, so only the guessing address is shut out
    u = _user("viewer")
    ip = f"10.9.{uuid.uuid4().int % 250}.1"
    for _ in range(10):
        r = c.post("/api/auth/login", json={"email": u["email"], "password": "pogresna"}, headers={"X-Forwarded-For": ip})
        assert r.status_code == 401
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"}, headers={"X-Forwarded-For": ip})
    assert r.status_code == 429
    assert c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"},
                  headers={"X-Forwarded-For": "10.8.8.8"}).status_code == 200


def test_ip_locks_after_many_failures_across_accounts():
    ip = f"203.0.113.{uuid.uuid4().int % 250}"
    for i in range(30):
        c.post("/api/auth/login", json={"email": f"nepostoji{i}@test.rs", "password": "x"}, headers={"X-Forwarded-For": ip})
    u = _user("viewer")
    assert c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"},
                  headers={"X-Forwarded-For": ip}).status_code == 429
    # a spoofed first entry does not dodge the lock: the last entry is the one the proxy added
    assert c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"},
                  headers={"X-Forwarded-For": f"1.2.3.4, {ip}"}).status_code == 429
    db.exec("delete from login_attempts where key = %s", [f"ip:{ip}"])


def test_totp_code_is_accepted_only_once():
    secret = pyotp.random_base32()
    u = _user("viewer", totp=secret)
    code = pyotp.TOTP(secret).now()
    _login(u, code=code)
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123", "code": code})
    assert r.status_code == 401 and r.json()["detail"] == "invalid_code"


def test_editor_never_approves_even_with_the_old_setting():
    # owner 14.12.: only the owner approves; the old "editors_can_approve" setting no longer does anything
    db.set_setting("editors_can_approve", True)
    try:
        ed = _user("editor")
        aid = make_article("Urednik ne odobrava")
        r = c.post(f"/api/articles/{aid}/approve", headers=_login(ed), json={})
        assert r.status_code == 403 and "permission_required:approve" in r.text
    finally:
        db.exec("delete from settings where key = 'editors_can_approve'")


# ------------------------------------------------------------------ 7 social waits for its article, with its current link
def test_social_post_waits_for_article_and_uses_its_real_link(owner):
    aid = make_article("Članak pre mreža")
    sp = db.one("""insert into social_posts(article_id, channel, caption, link_url, state)
                   values (%s,'facebook','Pročitajte',%s,'awaiting_approval') returning id""",
                [aid, "https://cliche.rs/" + db.val("select slug from article_versions where article_id = %s", [aid]) + "/"])
    sid = str(sp["id"])
    publishing.approve_social(sid, owner, scheduled_for=PAST())
    job = db.one("select id from publication_jobs where social_post_id = %s", [sid])
    r = publishing.process_job(str(job["id"]))
    assert r == {"ok": False, "reason": "waiting_for_article"}
    j = db.one("select state::text, last_error from publication_jobs where id = %s", [job["id"]])
    assert j["state"] == "pending" and "čeka" in j["last_error"]       # waiting, not failed
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    aj = db.val("select id from publication_jobs where article_id = %s and content_type = 'article'", [aid])
    assert publishing.process_job(str(aj))["ok"]
    r = publishing.process_job(str(job["id"]))
    assert r["ok"]
    real = db.val("select external_url from publications where content_key = %s and channel = 'website'", [aid])
    assert db.one("select payload from publication_jobs where id = %s", [job["id"]])["payload"]["link_url"] == real


def test_new_slug_updates_social_link_and_needs_new_approval(owner):
    aid = make_article("Promena sluga")
    slug = db.val("select slug from article_versions where article_id = %s", [aid])
    sp = db.one("""insert into social_posts(article_id, channel, caption, link_url, state)
                   values (%s,'facebook','Tekst',%s,'awaiting_approval') returning id""", [aid, f"https://cliche.rs/{slug}/"])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=2))
    publishing.edit_article(aid, owner, {"slug": "potpuno-novi-slug"})
    s = db.one("select * from social_posts where id = %s", [sp["id"]])
    assert s["link_url"] == "https://cliche.rs/potpuno-novi-slug/" and s["state"] == "awaiting_approval"
    assert db.val("select count(*) from approvals where social_post_id = %s and valid", [sp["id"]]) == 0
    assert db.val("select state::text from publication_jobs where social_post_id = %s", [sp["id"]]) == "cancelled"


# ------------------------------------------------------------------ 8 test jobs do not silently stay simulated
def test_going_live_cancels_jobs_scheduled_in_test_mode(owner):
    aid = make_article("Zakazano u testu")
    publishing.approve_article(aid, owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=5))
    assert db.val("select mode from publication_jobs where article_id = %s", [aid]) == "simulated"
    n = publishing.cancel_test_jobs_on_go_live("wordpress", owner)
    assert n >= 1
    assert db.val("select state::text from publication_jobs where article_id = %s", [aid]) == "cancelled"
    assert db.val("select state::text from articles where id = %s", [aid]) == "approved"
    assert db.val("select count(*) from notifications where title like 'Otkazano %% test objava'") >= 1


# ------------------------------------------------------------------ 11 the scheduler window is taken once
def test_overlapping_dispatch_runs_each_schedule_once(monkeypatch):
    ran = []
    monkeypatch.setattr(actions.scheduler, "due_entries", lambda a, b: [{"agent": "trend_intelligence", "task": "scan"}])
    monkeypatch.setattr(actions, "run", lambda action, **k: ran.append(action) or {})
    db.set_setting("scheduler_last", (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat())
    now = datetime.now(timezone.utc)
    ts = [threading.Thread(target=actions.dispatch, kwargs={"now": now}) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(ran) == 1


# ------------------------------------------------------------------ 12 one Canva refresh at a time
def test_canva_refresh_token_used_once_under_concurrency(monkeypatch):
    from app.adapters.base import write_rotating_secret
    write_rotating_secret("CANVA_REFRESH_TOKEN", "rt-1")
    canva._token.clear()
    used = []

    class R:
        status_code = 200
        def __init__(s, d): s._d = d
        def json(s): return s._d

    def post(url, data=None, **k):
        used.append(data["refresh_token"])
        import time
        time.sleep(0.05)
        return R({"access_token": f"at-{len(used)}", "expires_in": 3600, "refresh_token": f"rt-{len(used) + 1}"})
    monkeypatch.setattr(canva.httpx, "post", post)
    monkeypatch.setattr(canva, "_basic", lambda: "x")
    ts = [threading.Thread(target=canva._access) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert used == ["rt-1"]
    canva._token.clear()


# ------------------------------------------------------------------ minor items
@pytest.mark.parametrize("url", ["http://127.0.0.1/feed", "https://10.0.0.5/rss", "http://169.254.169.254/latest",
                                 "https://localhost/feed", "http://[::1]/x"])
def test_feeds_cannot_reach_private_addresses(url):
    with pytest.raises(rss.UnsafeUrl):
        rss.check_public_url(url)


def test_feed_redirect_to_private_address_is_refused(monkeypatch):
    monkeypatch.undo()   # use the real _http_get (conftest makes feeds offline)
    from app.services import rss as r2
    monkeypatch.setattr(r2, "check_public_url",
                        lambda u: (_ for _ in ()).throw(r2.UnsafeUrl("privatno")) if "n8n" in u else "93.184.216.34")

    class Resp:
        is_redirect = True
        headers = {"location": "http://n8n:5678/webhook"}
    monkeypatch.setattr(r2.httpx.Client, "get", lambda self, *a, **k: Resp())
    with pytest.raises(r2.UnsafeUrl):
        r2._http_get("https://feed.example/rss")


def test_add_source_refuses_private_ip(owner2):
    r = c.post("/api/sources", headers=_login(owner2), json={"name": "x", "url": "https://127.0.0.1/feed"})
    assert r.status_code == 400


def test_unknown_ids_are_404(owner2):
    own = _login(owner2)
    rid = str(uuid.uuid4())
    assert c.post(f"/api/articles/{rid}/approve", headers=own, json={}).status_code == 404
    assert c.post(f"/api/topics/{rid}/decision", headers=own, json={"status": "selected"}).status_code == 404
    assert c.post(f"/api/articles/{rid}/regenerate-visuals", headers=own).status_code == 404
    assert c.post(f"/api/sources/{rid}/test", headers=own).status_code == 404
    soft = TestClient(app, raise_server_exceptions=False)   # goes through the app's own error handler
    assert soft.post("/api/articles/nije-uuid/approve", headers=own, json={}).status_code == 404
    png = _png(10, 10)
    assert c.post(f"/api/articles/{rid}/assets", headers=own, files={"file": ("a.png", png, "image/png")}).status_code == 404


def _png(w: int, h: int) -> bytes:
    """A tiny file whose header claims w x h pixels (no memory needed to build it)."""
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"\x00" * 4)) + chunk(b"IEND", b"")


def test_huge_image_upload_is_refused_before_decoding(owner2):
    aid = make_article("Velika slika")
    for w, h in ((20000, 20000), (8000, 6000)):   # above PIL's own bomb limit, and above ours (40 MP)
        r = c.post(f"/api/articles/{aid}/assets", headers=_login(owner2), files={"file": ("a.png", _png(w, h), "image/png")})
        assert r.status_code == 400 and "image_too_large" in r.text, (w, h)


def test_ai_image_without_price_is_not_generated(monkeypatch):
    from app.agents import handlers
    monkeypatch.setattr(handlers, "resolve_provider", lambda p: ("openai", False))
    monkeypatch.setattr(handlers.budget, "price_for", lambda p, m: {"per_image_usd": None})
    monkeypatch.setattr(handlers, "get_provider", lambda n: (_ for _ in ()).throw(AssertionError("no paid call")))
    assert handlers._ai_image("prompt", None) == (None, None)
