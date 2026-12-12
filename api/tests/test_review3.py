"""Regression tests for the third code review (2026-12-12). No network: WordPress, Meta and feeds are faked."""
import http.server
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import db
from app.adapters import meta
from app.agents import runtime
from app.main import app
from app.routers import auth
from app.services import actions, publishing, rss
from test_budget_reservation import AGENT, live  # noqa: F401  (fixture)
from test_gate import PAST, make_article
from test_review2 import _user, wp_restore  # noqa: F401  (fixture)
from test_review_publishing import graph  # noqa: F401  (fixture)

c = TestClient(app)
LONG_AGO = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _waiting_social(aid: str, owner, at: datetime) -> str:
    slug = db.val("select slug from article_versions where article_id = %s", [aid])
    sp = db.one("""insert into social_posts(article_id, channel, caption, link_url, state)
                   values (%s,'facebook','Čeka članak',%s,'awaiting_approval') returning id""", [aid, f"https://cliche.rs/{slug}/"])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    jid = str(db.val("select id from publication_jobs where social_post_id = %s", [sp["id"]]))
    db.exec("update publication_jobs set scheduled_for = %s where id = %s", [at, jid])
    return jid


def _standalone_social(owner, at: datetime | None = None, link: str | None = None) -> tuple[str, str]:
    sp = db.one("""insert into social_posts(article_id, channel, caption, link_url, state)
                   values (null,'facebook','Samostalna objava',%s,'awaiting_approval') returning id""", [link])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    jid = str(db.val("select id from publication_jobs where social_post_id = %s", [sp["id"]]))
    if at:
        db.exec("update publication_jobs set scheduled_for = %s where id = %s", [at, jid])
    return str(sp["id"]), jid


def _job(jid):
    return db.one("select state::text, last_error from publication_jobs where id = %s", [jid])


# ------------------------------------------------------------------ 1 the queue never stalls behind waiting posts
def test_posts_waiting_for_their_article_do_not_hold_back_the_queue(owner):
    waiting = []
    for i in range(5):                       # 5 unpublished articles x 4 approved posts = 20 waiting jobs, all older
        aid = make_article(f"Još nije objavljen {i}")
        waiting += [_waiting_social(aid, owner, LONG_AGO + timedelta(seconds=i * 4 + k)) for k in range(4)]
    _, good = _standalone_social(owner, at=LONG_AGO + timedelta(minutes=5))
    done = {r["job_id"]: r for r in publishing.process_due(limit=20)}
    assert done[good]["ok"]
    assert not set(waiting) & set(done)                 # the waiting ones were not even taken
    assert all(_job(j)["state"] == "pending" for j in waiting)


def test_rejected_article_cancels_its_social_posts(owner):
    aid = make_article("Biće odbijen")
    jid = _waiting_social(aid, owner, LONG_AGO)
    publishing.reject_article(aid, owner, "ne")
    publishing.process_due(limit=5)
    j = _job(jid)
    assert j["state"] == "cancelled" and "odbijen" in j["last_error"]


def test_social_post_in_other_mode_than_the_site_is_cancelled(owner, graph):
    # Meta is live (graph fixture) while WordPress is still in test: the live post would wait forever
    aid = make_article("Sajt u testu")
    jid = _waiting_social(aid, owner, LONG_AGO)
    assert db.val("select mode from publication_jobs where id = %s", [jid]) == "live"
    assert publishing.cancel_orphan_social_jobs() >= 1
    j = _job(jid)
    assert j["state"] == "cancelled" and "režimu" in j["last_error"]
    assert db.val("select count(*) from notifications where title like 'Otkazano %% objava za mreže'") >= 1


def test_waiting_post_with_article_coming_is_kept(owner):
    aid = make_article("Uskoro na sajtu")
    jid = _waiting_social(aid, owner, LONG_AGO)
    publishing.approve_article(aid, owner, scheduled_for=datetime.now(timezone.utc) + timedelta(hours=3))
    publishing.process_due(limit=5)
    assert _job(jid)["state"] == "pending"


# ------------------------------------------------------------------ 3 Facebook posts link to the article
def test_facebook_post_with_link_is_a_link_post(owner, graph, monkeypatch):
    calls = []

    def fake(method, path, **p):
        calls.append((method, path, p))
        return {"id": "p1_123"}
    monkeypatch.setattr(meta, "_call", fake)
    _, jid = _standalone_social(owner, link="https://cliche.rs/neki-tekst/")
    assert publishing.process_job(jid)["ok"]
    assert calls == [("POST", "p1/feed", {"message": "Samostalna objava", "link": "https://cliche.rs/neki-tekst/"})]


# ------------------------------------------------------------------ 2 a stranger cannot lock the owner out
def _try(email, password, ip):
    return c.post("/api/auth/login", json={"email": email, "password": password}, headers={"X-Forwarded-For": ip}).status_code


def test_wrong_passwords_lock_only_that_address_for_the_account():
    u = _user("viewer")
    bad_ip = f"198.51.100.{uuid.uuid4().int % 250}"
    for _ in range(10):
        assert _try(u["email"], "pogresna", bad_ip) == 401
    assert _try(u["email"], "Lozinka-123", bad_ip) == 429           # the guessing address is locked
    assert _try(u["email"], "Lozinka-123", "192.0.2.77") == 200     # the owner, from his own connection, is not


def test_many_addresses_trip_only_the_mild_account_limit_and_warn(monkeypatch):
    monkeypatch.setitem(auth.LIMITS, "acct", (5, 60, 5))
    u = _user("viewer")
    for i in range(5):
        assert _try(u["email"], "pogresna", f"10.77.{uuid.uuid4().int % 250}.{i}") == 401
    assert _try(u["email"], "Lozinka-123", "192.0.2.78") == 429
    row = db.one("select locked_until from login_attempts where key = %s", [f"acct:{u['email']}"])
    assert row["locked_until"] < datetime.now(timezone.utc) + timedelta(minutes=6)   # short pause, not 15 minutes
    assert db.val("select count(*) from notifications where title = 'Mnogo pogrešnih prijava' and body like %s",
                  [f"%{u['email']}%"]) == 1


def test_old_login_counters_are_cleaned_up():
    old, fresh, locked = (f"pair:test-{uuid.uuid4().hex[:6]}|1.1.1.1" for _ in range(3))
    db.exec("insert into login_attempts(key, failures, window_start) values (%s, 3, now() - interval '3 days')", [old])
    db.exec("insert into login_attempts(key, failures, window_start) values (%s, 3, now())", [fresh])
    db.exec("""insert into login_attempts(key, failures, window_start, locked_until)
               values (%s, 0, now() - interval '3 days', now() + interval '5 minutes')""", [locked])
    actions.budget_check()
    left = {r["key"] for r in db.all("select key from login_attempts where key = any(%s)", [[old, fresh, locked]])}
    assert left == {fresh, locked}


# ------------------------------------------------------------------ minor: config problems fail before "sent"
def test_bad_site_address_fails_definitely_before_submit(owner, wp_restore):
    db.exec("""update integrations set mode = 'live', live_authorized_at = now(), live_authorized_by = %s,
               config = config || '{"base_url": "https://evil.example"}'::jsonb where key = 'wordpress'""", [owner["id"]])
    aid = make_article("Loša adresa")
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    jid = db.val("select id from publication_jobs where article_id = %s and state = 'pending'", [aid])
    r = publishing.process_job(str(jid))
    assert r["reason"] == "failed"
    j = _job(jid)
    assert j["state"] == "failed" and "adresa sajta" in j["last_error"]        # retryable, not "unknown"


# ------------------------------------------------------------------ minor: a provider that can't be built still settles
def test_provider_setup_error_settles_run_and_reservation(live, monkeypatch):
    live([])
    monkeypatch.setattr(runtime, "get_provider", lambda name: (_ for _ in ()).throw(RuntimeError("nema ključa")))
    with pytest.raises(RuntimeError):
        runtime.run_agent(AGENT, task={"t": "provider"}, trigger="test")
    run = db.one("""select r.* from agent_runs r join agents a on a.id = r.agent_id
                     where a.key = %s and r.error like '%%nema ključa%%' order by r.created_at desc limit 1""", [AGENT])
    assert run and run["status"] == "failed"
    assert db.val("select count(*) from budget_reservations where run_id = %s and status = 'held'", [run["id"]]) == 0


# ------------------------------------------------------------------ minor: error ids, CSP, login message
def test_unexpected_error_has_an_id_that_is_in_the_log(caplog, monkeypatch):
    import app.main as main

    def boom(*a, **k):
        raise RuntimeError("kvar")
    monkeypatch.setattr(main.db, "val", boom)        # /api/health hits an unexpected error
    client = TestClient(app, raise_server_exceptions=False)
    with caplog.at_level(logging.ERROR, logger="studio"):
        r = client.get("/api/health")
    assert r.status_code == 500
    eid = r.json()["error_id"]
    assert len(eid) == 8 and any(f"[{eid}]" in rec.getMessage() for rec in caplog.records)


def test_csp_allows_only_own_images():
    h = c.get("/api/health").headers["content-security-policy"]
    img = h.split("img-src")[1].split(";")[0].split()
    assert img == ["'self'", "data:", "blob:"]


def test_login_page_explains_lockout_in_serbian():
    src = open("../web/src/pages/Login.tsx", encoding="utf-8").read()
    assert "too_many_attempts" in src and "Previše neuspešnih pokušaja" in src


# ------------------------------------------------------------------ minor: RSS goes to the address it checked
class _Handler(http.server.BaseHTTPRequestHandler):
    seen: list = []

    def do_GET(self):  # noqa: N802
        _Handler.seen.append(self.headers.get("Host"))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"<rss></rss>")

    def log_message(self, *a):
        pass


def test_feed_request_uses_the_checked_ip(monkeypatch):
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    lookups = []

    def check(url):  # the name is resolved ONCE; a second (rebinding) answer is never asked for
        lookups.append(url)
        return "127.0.0.1"
    monkeypatch.setattr(rss, "check_public_url", check)
    real_get = _original_http_get()
    try:
        r = real_get(f"http://feed.example:{srv.server_port}/rss")
    finally:
        srv.shutdown()
    assert r.status_code == 200 and lookups == [f"http://feed.example:{srv.server_port}/rss"]
    assert _Handler.seen == [f"feed.example:{srv.server_port}"]


def test_pinned_https_keeps_name_for_tls():
    url, host, ext = rss._pinned("https://feeds.example.com/rss?x=1", "93.184.216.34")
    assert url == "https://93.184.216.34/rss?x=1" and host == {"Host": "feeds.example.com"}
    assert ext == {"sni_hostname": "feeds.example.com"}
    url, _, _ = rss._pinned("https://feeds.example.com:8443/rss", "2001:db8::1")
    assert url == "https://[2001:db8::1]:8443/rss"


def _original_http_get():
    import importlib.util
    spec = importlib.util.find_spec("app.services.rss")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)          # a fresh copy, not patched by the offline fixture
    mod.check_public_url = rss.check_public_url
    return mod._http_get
