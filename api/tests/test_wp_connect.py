"""Connecting cliche.rs (owner 2026-12-15): categories carry the site's IDs and "Proveri vezu" says what is missing."""
import httpx

from app import db
from app.adapters import wordpress

SITE_CATS = [{"id": 5, "name": "Moda"}, {"id": 10, "name": "Lepota"}, {"id": 19, "name": "Lifestyle"},
             {"id": 15, "name": "Horoskop"}, {"id": 14, "name": "Zabava"}, {"id": 26, "name": "Man&#8217;s World"},
             {"id": 25, "name": "Zdravlje"}]


def _client(helper: bool):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/cliche-studio/v1/diag"):
            return httpx.Response(200, json={"helper_version": "1.5.0"}) if helper else httpx.Response(404, json={})
        if req.url.path.endswith("/categories"):
            return httpx.Response(200, json=SITE_CATS)
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_studio_categories_point_at_cliche_rs_categories():
    rows = {r["slug"]: r["wp_category_id"] for r in db.all("select slug, wp_category_id from categories where kind = 'category'")}
    assert rows == {"moda": 5, "lepota": 10, "lifestyle": 19, "horoskop": 15, "zabava": 14, "mans-world": 26, "zdravlje": 25}


def test_ready_author_with_helper_plugin():
    me = {"name": "Cliché Studio", "roles": ["author"], "capabilities": {"publish_posts": True, "upload_files": True}}
    res = wordpress.readiness(me, _client(helper=True))
    assert res["ok"] and res["helper_plugin"] == "1.5.0"
    assert res["categories"]["Man's World"] == "Man’s World"
    assert len(res["notes"]) == 1 and res["notes"][0].startswith("Sve spremno")


def test_missing_rights_and_plugin_are_reported():
    me = {"name": "x", "roles": ["contributor"], "capabilities": {"edit_posts": True}}
    res = wordpress.readiness(me, _client(helper=False))
    assert not res["ok"] and not res["helper_plugin"]
    assert any("objavljivanje tekstova" in n for n in res["notes"])
    assert any("Cliché Studio Helper" in n for n in res["notes"])


def test_credentials_also_travel_in_studio_header(monkeypatch):
    # cliche.rs drops Authorization before PHP (401 rest_not_logged_in, 2026-12-15); the helper plugin reads this copy
    monkeypatch.setattr(wordpress, "secret", lambda n: {"WP_USERNAME": "cliche-studio ", "WP_APP_PASSWORD": "abcd efgh\n"}[n])
    h = wordpress._auth()
    assert h["Authorization"] == h["X-Cliche-Studio-Auth"]
    import base64
    assert base64.b64decode(h["Authorization"].split()[1]).decode() == "cliche-studio:abcd efgh"


def test_keep_alive_reports_a_refused_login_once_and_never_switches_off(monkeypatch):
    db.exec("update integrations set mode = 'live', live_authorized_at = now() where key = 'wordpress'")
    monkeypatch.setattr(wordpress, "secret", lambda n: "x")
    sent = []
    from app.adapters import notify
    monkeypatch.setattr(notify, "send", lambda title, *a, **k: sent.append(title))
    answers = iter([401, 401, 200])
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(next(answers), json={}))
    try:
        assert [wordpress.keep_alive() for _ in range(3)] == ["refused", "refused", "ok"]
        assert sent == ["WordPress veza je prekinuta", "WordPress veza ponovo radi"]
        assert db.one("select mode from integrations where key = 'wordpress'")["mode"] == "live"
        monkeypatch.setattr(httpx, "get", lambda *a, **k: (_ for _ in ()).throw(httpx.ConnectError("down")))
        assert wordpress.keep_alive() == "network" and sent[-1] == "WordPress veza ponovo radi"
    finally:
        db.exec("update integrations set mode = 'test', live_authorized_at = null where key = 'wordpress'")
