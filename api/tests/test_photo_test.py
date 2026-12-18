"""Owner 2026-12-17: "Testiraj pronalaženje fotografija" runs Nina's product photo search on one existing article and
changes nothing: no text, photo, visual or social post, no agent run, no AI call, no publication."""
import http.server
import io
import threading

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.main import app
from app.services import images, photo_test, webget

c = TestClient(app)


@pytest.fixture
def owner_headers():
    from app.security import hash_password
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-foto@test.rs', 'Vlasnica', %s, 'owner')
                  on conflict (email) do update set name = 'Vlasnica' returning *""", [hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"})
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _jpeg(w, h) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (90, 100, 110)).save(b, "JPEG")
    return b.getvalue()


def _logo_png() -> bytes:
    b = io.BytesIO()
    img = Image.new("RGBA", (1200, 300), (0, 0, 0, 0))
    from PIL import ImageDraw
    ImageDraw.Draw(img).rectangle((100, 100, 1100, 200), fill=(20, 40, 90, 255))
    img.save(b, "PNG")
    return b.getvalue()


PAGES = {
    "/xc90": (200, "text/html", b"""<html><head><title>Volvo XC90 Nordic Core</title>
      <meta property="og:image" content="/media/xc90-nordic-core-front.jpg"></head><body>
      <img src="/media/logo-volvo.png"><img src="/media/thumb.jpg" width="300">
      <img src="/media/xc90-interior.jpg" alt="XC90 enterijer" width="1600"></body></html>"""),
    "/media/xc90-nordic-core-front.jpg": (200, "image/jpeg", _jpeg(2400, 1350)),
    "/media/xc90-interior.jpg": (200, "image/jpeg", _jpeg(600, 400)),   # says 1600 on the page, is really 600 px
    "/media/logo-volvo.png": (200, "image/png", _logo_png()),         # a real standalone logo (PR 33: checked, not guessed)
    "/media/thumb.jpg": (200, "image/jpeg", _jpeg(300, 200)),
    "/q7": (403, "text/html", b"Access Denied"),
}


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        status, ctype, body = PAGES.get(self.path, (404, "text/html", b""))
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def site(monkeypatch):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(webget, "check_public_url", lambda url: "127.0.0.1")
    yield f"http://www.volvocars.test:{srv.server_address[1]}"
    srv.shutdown()


BODY = """Uvod.

## Volvo XC90 Nordic Core za porodicu

Tekst.

## Audi Q7 za duge vožnje

Tekst.

## Lexus NX za grad

Tekst."""


def _article(base: str) -> str:
    a = db.one("insert into articles(kind, title, state) values ('article', 'Porodični auto', 'awaiting_approval') returning id")
    extra = {"products": [
        {"brand": "Volvo", "name": "XC90 Nordic Core", "url": base + "/xc90", "link_ok": True},
        {"brand": "Audi", "name": "Q7", "url": base.replace("volvocars", "audi") + "/q7", "link_ok": True},
        {"brand": "Lexus", "name": "NX 350h", "link_ok": False},
    ]}
    vid = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title,
                    meta_description, sources, extra) values (%s, 0, 'agent', 'Porodični auto', %s, %s, 'SEO', 'Meta', '[]', %s)
                    returning id""", [a["id"], BODY, "auto-" + str(a["id"])[:8], Jsonb(extra)])
    db.exec("update articles set current_version_id = %s where id = %s", [vid, a["id"]])
    return str(a["id"])


def _state(aid: str) -> tuple:
    return (db.val("select count(*) from visual_assets where article_id = %s", [aid]),
            db.val("select count(*) from agent_runs"), db.val("select count(*) from social_posts where article_id = %s", [aid]),
            db.val("select current_version_id::text || state::text from articles where id = %s", [aid]),
            db.val("select count(*) from publication_jobs"))


def test_photo_test_reports_and_changes_nothing(site, owner_headers):
    aid = _article(site)
    before = _state(aid)
    r = c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert _state(aid) == before, "test ne sme ništa da promeni"

    s = rep["summary"]
    assert (s["products"], s["with_candidates"], s["candidates"], s["without"], s["confirmed_in_test"]) == (3, 1, 1, 2, 0)
    volvo, audi, lexus = rep["products"]
    cand = volvo["candidates"][0]
    assert cand["label"] == "Nepotvrđen kandidat" and (cand["width"], cand["height"]) == (2400, 1350)
    assert cand["preview"].startswith("data:image/jpeg;base64,") and cand["page_url"].endswith("/xc90")
    assert cand["name_match"] == "da"   # "xc90 nordic core" in the file name
    reasons = " | ".join(x["reason"] for x in volvo["rejected"])
    assert "samostalni logo" in reasons
    # PR 33: relevant photos under 800 px are leads with limited resolution, not candidates
    assert sorted((x["width"], x["height"]) for x in volvo["limited"]) == [(600, 400)]
    assert all("ograničena rezolucija" in x["reason"] for x in volvo["limited"])
    # PR 34: a thumbnail the page declares 300 px wide, without a larger version and without the product's name, is
    # not downloaded at all (it never takes the page's identity)
    assert "mala sličica (300×?) bez veće verzije" in reasons
    assert cand["match"] == "tacno" and cand["found_via"] == "og:image" and cand["image_host"] == "volvocars.test"
    assert volvo["counts"]["addresses"] == 4 and volvo["counts"]["downloaded"] == 3 and volvo["counts"]["usable"] == 1
    assert volvo["counts"]["avoided"] == 1 and volvo["counts"]["relevant"] == 1 and cand["relevant"] is True
    assert volvo["network"]["basic_search"] is True and volvo["network"]["status_code"] == "zavrsena_relevantni"
    assert rep["summary"]["basic_search_all"] is True and rep["cache_hits"] >= 0
    # Lexus has no link and no known brand site: "no known allowed source", not "not started" and not "finished"
    assert lexus["network"]["status_code"] == "nema_izvora" and rep["summary"]["no_source"] == 1
    assert volvo["heading"] == "Volvo XC90 Nordic Core za porodicu"
    # rights belong to the candidate's own page, in neutral words: where it was found, not who owns it
    assert cand["rights"]["kind"] == "pretpostavljeni zvanični sajt brenda" and cand["rights"]["page_url"] == cand["page_url"]
    assert "nisu automatski potvrđeni" in cand["rights"]["note"] and "pripada" not in cand["rights"]["note"]
    assert "403" in audi["reason"] and audi["pages"][0]["ok"] is False
    assert "nijednu adresu sajta ovog brenda" in lexus["reason"] and lexus["pages"][0]["role"] == "rezervna pretraga"
    assert lexus["heading"] == "Lexus NX za grad" and "placement_note" not in lexus
    assert rep["package"]["product_slots"] == 3 and rep["package"]["empty_product_slots"] == 3

    # the last test can be opened again without running it
    again = c.get(f"/api/articles/{aid}/photo-test", headers=owner_headers).json()
    assert again["summary"] == s and again["ran_at"] == rep["ran_at"]


def test_no_ai_call_is_possible(site, monkeypatch, owner_headers):
    from app.agents import handlers as h
    monkeypatch.setattr(h, "run_agent", lambda *a, **k: pytest.fail("test fotografija ne sme da pozove AI"))
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("test fotografija ne sme da pravi AI sliku"))
    aid = _article(site)
    assert c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers).status_code == 200


def test_one_test_at_a_time_and_only_articles(site, owner_headers):
    aid = _article(site)
    photo_test._running.add(aid)
    try:
        assert c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers).status_code == 409
    finally:
        photo_test._running.discard(aid)
    hid = db.val("insert into articles(kind, title, state) values ('horoscope', 'H', 'awaiting_approval') returning id")
    assert c.post(f"/api/articles/{hid}/photo-test", headers=owner_headers).status_code == 409


def test_name_match_is_text_only():
    from app.services import product_match as pm
    ident = pm.Identity({"brand": "Lexus", "name": "NX 350h"})
    # the page title is shared by every photo of the page: on a category page it says nothing about one photo
    assert pm.judge(ident, "hero jpg", "", "Lexus NX 350h", product_page=False)["level"] == "nepoznato"
    # on the product's own page it is a partial match only, never full
    assert pm.judge(ident, "hero jpg", "", "Lexus NX 350h", product_page=True)["level"] == "delimicno"
    assert pm.judge(ident, "nx 350h white jpg")["level"] == "tacno"
    assert pm.judge(ident, "nx front jpg")["level"] == "delimicno"
    assert pm.judge(ident, "ux 300h jpg")["level"] == "pogresno"


def test_page_candidates_unchanged_by_refactor(monkeypatch):
    page = b"<html><head><meta property='og:image' content='/a.jpg'></head></html>"
    monkeypatch.setattr(images, "_get", lambda url, accept, limit: (page, "text/html", url))
    assert [x["image_url"] for x in images.page_candidates("https://b.test/p", brand=True)] == ["https://b.test/a.jpg"]


def test_limits_time_and_bytes(site, owner_headers, monkeypatch):
    aid = _article(site)
    monkeypatch.setattr(photo_test, "DEADLINE", -1)
    rep = c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers).json()
    assert all(not p["candidates"] and "ograničenje" in p["reason"] for p in rep["products"] if p.get("url"))
    monkeypatch.setattr(photo_test, "DEADLINE", 120)
    monkeypatch.setattr(photo_test, "MAX_TEST_BYTES", 2_000)   # the page fits; its photos are then skipped
    rep = c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers).json()
    volvo = rep["products"][0]
    assert volvo["pages"][0]["ok"] is True and not volvo["candidates"]
    assert any("MB preuzetih podataka" in r["reason"] for r in volvo["rejected"]) and rep["downloaded_mb"] <= 0.002


def test_one_test_on_the_whole_server_and_ids(site, owner_headers):
    aid, other = _article(site), _article(site)
    photo_test._running.add(other)
    try:
        r = c.post(f"/api/articles/{aid}/photo-test", headers=owner_headers)
        assert r.status_code == 409 and "jedan po jedan" in r.json()["detail"]
    finally:
        photo_test._running.discard(other)
    assert c.get("/api/articles/..%2F..%2Fcache/photo-test", headers=owner_headers).status_code in (404, 200)
    assert photo_test.last("../../cache/x") is None and not photo_test.valid_id("../x")
    assert c.post("/api/articles/not-a-uuid/photo-test", headers=owner_headers).status_code == 404


def test_large_photo_preview_is_light():
    b = io.BytesIO()
    Image.new("RGB", (6000, 4000), (10, 20, 30)).save(b, "JPEG", quality=80)
    w, h, prev = photo_test._measure_and_preview(b.getvalue())
    assert (w, h) == (6000, 4000) and prev.startswith("data:image/jpeg;base64,") and len(prev) < 40_000
    with pytest.raises(images.ImageRejected, match="premala"):
        photo_test._measure_and_preview(_jpeg(500, 300))
