"""Owner 2026-12-22: „Postavi gotovu naslovnu“ — a finished clean cover she chose (the P2 for the 5-serum text), with every
product's source page; free, never on the social cards, never to Canva, rights unconfirmed until she confirms them.
SIMULATED: local web server and test database only."""
import io
import json

import pytest
from PIL import Image

from app import db
from app.agents import handlers as h
from app.services import images, publishing, storage
from test_cover_composition import _composed, _owner, _prepared, _snapshot, _source, CONFIRMED  # noqa: F401
from test_product_sources import web  # noqa: F401,F811

PARTS = [{"brand": "La Roche-Posay", "product": "Hyalu B5 serum", "page_url": "https://www.laroche-posay.rs/hyalu-b5"},
         {"brand": "Vichy", "product": "Minéral 89", "page_url": "https://www.vichy.rs/mineral-89?token=tajna123"},
         {"brand": "Clarins", "product": "Hydra-Essentiel", "page_url": "https://ae.clarins.com/hydra-essentiel"}]
NOTE = "pozadina uklonjena, bedž odsečen, dodata senka"


@pytest.fixture(autouse=True)
def _keep_daily_limits():
    """Nina's runs made here must not use up today's limit of the tests that follow (as in test_newsroom)."""
    start = db.val("select now()")
    yield
    db.exec("update agent_runs set created_at = created_at - interval '1 day' where created_at >= %s", [start])


def _jpg(w=1600, h=900) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (120, 170, 200)).save(b, "JPEG")
    return b.getvalue()


def test_ready_cover_replaces_only_the_cover_with_sources_per_product(web, monkeypatch):
    aid = _prepared(web, monkeypatch)
    old, before = _composed(aid), _snapshot(aid)
    storage.save(f"assets/{aid}/photo.png", _jpg(10, 10))     # an own photo kept for the social cards
    monkeypatch.setattr(h, "run_agent", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no agent may run")))
    monkeypatch.setattr(images, "download_image", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing downloaded")))
    r = h.ready_cover(aid, _jpg(3200, 1800), PARTS, NOTE)
    new = _composed(aid)
    assert new["id"] != old["id"] and not db.val("select active from visual_assets where id = %s", [old["id"]])
    assert (new["width"], new["height"], new["third_party"], new["origin"]) == (1600, 900, True, "source_image")
    assert Image.open(storage.resolve(new["storage_path"])).size == (1600, 900)
    c = new["composition"]
    assert c["clean"] and c["rights_ok"] is False and c["unconfirmed"] == [p["product"] for p in PARTS] and r["parts"] == 3
    assert [p["publisher"] for p in c["parts"]] == ["La Roche-Posay", "Vichy", "Clarins"]
    assert [p["processing"]["part_index"] for p in c["parts"]] == [0, 1, 2] and NOTE in c["processing_note"]
    assert "tajna123" not in json.dumps(c) and "tajna123" not in new["license"]              # secrets masked
    assert "Vichy" in new["credit"] and "vichy.rs" in new["license"]
    assert _snapshot(aid) == before                          # text, photos in the text, social posts, AI runs, costs: same
    # Astra's review of PR 40, point 2: Cliché's own photo for the social cards stays, the brand cover never goes there
    assert storage.read(f"assets/{aid}/photo.png") == _jpg(10, 10)
    assert "nije odobrena" in db.val("select meta->>'cover_note' from articles where id = %s", [aid])
    assert db.val("select count(*) from audit_logs where action = 'cover.ready' and entity_id = %s", [aid]) == 1


def test_ready_cover_needs_her_confirmation_and_is_refused_after_publishing(web, monkeypatch):
    aid = _prepared(web, monkeypatch)
    owner = _owner()
    h.ready_cover(aid, _jpg(), PARTS, NOTE)
    assert str(_composed(aid)["id"]) in [str(x["id"]) for x in publishing.photos_needing_rights(aid)]
    publishing.approve_article(aid, owner, confirm_photo_ids=[x["id"] for x in publishing.photos_needing_rights(aid)])
    db.exec("update articles set state = 'publishing' where id = %s", [aid])
    with pytest.raises(PermissionError):
        h.ready_cover(aid, _jpg(), PARTS, NOTE)


@pytest.mark.parametrize("data,parts,note,msg", [
    (_jpg(1200, 675), PARTS, NOTE, "najmanje"),                     # never enlarged
    (_jpg(1600, 1000), PARTS, NOTE, "16:9"),                        # never cropped or stretched
    (b"nije slika", PARTS, NOTE, "nije ispravna slika"),
    (_jpg(), PARTS, "  ", "Napiši šta je urađeno"),                 # the processing must be said
    (_jpg(), [], NOTE, "proizvoda"),
    (_jpg(), [{"brand": "Vichy", "product": "Minéral 89", "page_url": "vichy.rs"}], NOTE, "adresa"),
    (_jpg(), [{"brand": "Vichy", "product": "", "page_url": "https://www.vichy.rs/x"}], NOTE, "naziv"),
    (_jpg(), [{"brand": "", "product": "Minéral 89", "page_url": "https://www.vichy.rs/x"}], NOTE, "brend"),   # PR 40, point 1
    (_jpg(), [{"product": "Minéral 89", "page_url": "https://www.vichy.rs/x"}], NOTE, "brend"),
    (_jpg(), [{"brand": "  ", "product": "Minéral 89", "page_url": "https://www.vichy.rs/x"}], NOTE, "brend"),
])
def test_ready_cover_refuses_bad_input_and_changes_nothing(web, monkeypatch, data, parts, note, msg):
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    with pytest.raises(ValueError, match=msg):
        h.ready_cover(aid, data, parts, note)
    assert _composed(aid)["id"] == old["id"]


@pytest.mark.parametrize("state,extra", [("odbijeno", {}), ("potvrdjeno", {"edit_restrictions": "bez izmena"}),
                                         ("potvrdjeno", {"valid_until": "2020-01-01"})])
def test_ready_cover_refuses_a_refused_expired_or_edit_limited_source(web, monkeypatch, state, extra):
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    _source("vichy.rs", "Vichy", "", state, {**CONFIRMED, **extra} if extra else None)
    try:
        with pytest.raises(PermissionError, match="Minéral 89"):
            h.ready_cover(aid, _jpg(), PARTS, NOTE)
        assert _composed(aid)["id"] == old["id"]
    finally:
        db.exec("delete from brand_sources where host = 'vichy.rs'")


def test_a_failed_ready_cover_leaves_the_old_one_active(web, monkeypatch):
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    real = h._save_cover

    def broken(*a, **k):
        real(*a, **k)
        raise RuntimeError("disk full")
    monkeypatch.setattr(h, "_save_cover", broken)
    with pytest.raises(RuntimeError):
        h.ready_cover(aid, _jpg(), PARTS, NOTE)
    assert _composed(aid)["id"] == old["id"]
    assert not db.val("select count(*) from audit_logs where action = 'cover.ready' and entity_id = %s", [aid])


def test_ready_cover_endpoint(web, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.security import hash_password
    aid = _prepared(web, monkeypatch)
    c = TestClient(app)
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-ready@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    hdr = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"}).json()["token"]}
    files = {"file": ("p2.jpg", _jpg(), "image/jpeg")}
    form = {"parts": json.dumps(PARTS), "processing": NOTE}
    r = c.post(f"/api/articles/{aid}/ready-cover", files=files, data=form, headers=hdr)
    assert r.status_code == 200 and r.json()["parts"] == 3
    assert c.post(f"/api/articles/{aid}/ready-cover", files=files, data={**form, "parts": "x"}, headers=hdr).status_code == 400
    assert c.post(f"/api/articles/{aid}/ready-cover", files=files, data=form).status_code == 401


@pytest.mark.parametrize("brand", ["Vichi", "L'Oréal", "Nepoznat"])
@pytest.mark.parametrize("state,extra", [("odbijeno", {}), ("potvrdjeno", {"edit_restrictions": "bez izmena"})])
def test_a_differently_typed_brand_never_skips_a_recorded_limit(web, monkeypatch, brand, state, extra):
    """Astra's review of PR 40, point 1: rights are looked up by brand, so a wrong brand name must not skip the limit."""
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    _source("vichy.rs", "Vichy", "", state, {**CONFIRMED, **extra} if extra else None)
    try:
        rows = [{**PARTS[1], "brand": brand}]
        with pytest.raises(PermissionError, match="ograničenje"):
            h.ready_cover(aid, _jpg(), rows, NOTE)
        assert _composed(aid)["id"] == old["id"]
        h.ready_cover(aid, _jpg(), [PARTS[0], PARTS[2]], NOTE)   # other brands' pages are not affected
    finally:
        db.exec("delete from brand_sources where host = 'vichy.rs'")


def test_a_limit_on_another_path_of_the_host_does_not_refuse_this_page(web, monkeypatch):
    aid = _prepared(web, monkeypatch)
    _source("vichy.rs", "Vichy", "/Kosa/", "odbijeno")
    try:
        assert h.ready_cover(aid, _jpg(), [{**PARTS[1], "brand": "Vichi"}], NOTE)["parts"] == 1
    finally:
        db.exec("delete from brand_sources where host = 'vichy.rs'")


def test_new_cover_keeps_the_own_photo_for_social_cards(web, monkeypatch):
    """Astra's review of PR 40, point 2, for „Napravi novu naslovnu“ too."""
    aid = _prepared(web, monkeypatch)
    storage.save(f"assets/{aid}/photo.png", _jpg(10, 10))
    h.new_cover(aid, "p3")
    assert storage.read(f"assets/{aid}/photo.png") == _jpg(10, 10)
