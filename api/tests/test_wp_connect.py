"""Connecting cliche.rs (owner 2026-12-15): categories carry the site's IDs and "Proveri vezu" says what is missing."""
import httpx

from app import db
from app.adapters import wordpress

SITE_CATS = [{"id": 5, "name": "Moda"}, {"id": 10, "name": "Lepota"}, {"id": 19, "name": "Lifestyle"},
             {"id": 15, "name": "Horoskop"}, {"id": 14, "name": "Zabava"}, {"id": 26, "name": "Man&#8217;s World"},
             {"id": 25, "name": "Zdravlje"}]


def _client(helper: bool):
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/posts"):
            return httpx.Response(200, json=[{"id": 1, "meta": {"_cliche_studio_key": ""} if helper else {}}])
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
    assert res["ok"] and res["helper_plugin"] is True
    assert res["categories"]["Man's World"] == "Man’s World"
    assert len(res["notes"]) == 1 and res["notes"][0].startswith("Sve spremno")


def test_missing_rights_and_plugin_are_reported():
    me = {"name": "x", "roles": ["contributor"], "capabilities": {"edit_posts": True}}
    res = wordpress.readiness(me, _client(helper=False))
    assert not res["ok"] and res["helper_plugin"] is False
    assert any("objavljivanje tekstova" in n for n in res["notes"])
    assert any("Cliché Studio Helper" in n for n in res["notes"])


def test_credentials_also_travel_in_studio_header(monkeypatch):
    # cliche.rs drops Authorization before PHP (401 rest_not_logged_in, 2026-12-15); the helper plugin reads this copy
    monkeypatch.setattr(wordpress, "secret", lambda n: {"WP_USERNAME": "cliche-studio ", "WP_APP_PASSWORD": "abcd efgh\n"}[n])
    h = wordpress._auth()
    assert h["Authorization"] == h["X-Cliche-Studio-Auth"]
    import base64
    assert base64.b64decode(h["Authorization"].split()[1]).decode() == "cliche-studio:abcd efgh"
