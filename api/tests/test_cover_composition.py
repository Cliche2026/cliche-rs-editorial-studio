"""Owner 2026-12-21: Nina's cover from 2–5 original product photos (Pillow, no AI, no new service).

SIMULATED like test_product_sources: brand sites are a local web server; no test opens the real internet."""
import io

import psycopg
import pytest
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.services import cover, images, photo_test, publishing, storage
from test_product_sources import _all_products, _article, _research, SOURCES, web  # noqa: F401 - the shared simulated web


def _img(w, h, color=(30, 90, 160), mode="RGB", fmt="JPEG") -> bytes:
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, fmt)
    return b.getvalue()


def _owner() -> dict:
    db.exec("""insert into app_users(email, name, password_hash, role) values ('owner-cover@test.rs', 'V', 'x', 'owner')
               on conflict (email) do nothing""")
    return db.one("select * from app_users where email = 'owner-cover@test.rs'")


# ------------------------------------------------------------------ the composition itself
@pytest.mark.parametrize("n,rows", [(2, [2]), (3, [3]), (4, [2, 2]), (5, [3, 2])])
def test_two_to_five_parts_only_ever_made_smaller(n, rows):
    photos = [_img(1600, 2400), _img(900, 900), _img(2400, 1200), _img(1000, 1500), _img(820, 1200)][:n]
    img, proc = cover.compose(photos, "blush")
    assert cover.rows_for(n) == rows
    out = Image.open(io.BytesIO(img))
    assert out.size == (cover.SIZE, cover.SIZE)
    for p, src in zip(proc, photos):
        ow, oh = Image.open(io.BytesIO(src)).size
        assert p["original_size"] == [ow, oh] and p["scale"] <= 1 and not p["enlarged"] and not p["cropped"] and not p["retouched"]
        # the whole photo, its proportions kept (only rounding)
        assert abs(p["placed_size"][0] / p["placed_size"][1] - ow / oh) < 0.02
        x, y = p["position"]
        m = int(cover.SIZE * cover.MARGIN)
        assert x >= m and y >= m and x + p["placed_size"][0] <= cover.SIZE - m and y + p["placed_size"][1] <= cover.SIZE - m


def test_a_photo_smaller_than_its_place_is_not_enlarged():
    _, proc = cover.compose([_img(400, 300), _img(400, 300)])   # (photos under 800 px never reach production anyway)
    assert all(p["placed_size"] == [400, 300] and p["scale"] == 1.0 for p in proc)


def test_white_background_stays_white_and_is_never_taken_for_transparent():
    white_bottle = Image.new("RGB", (900, 1400), (255, 255, 255))
    white_bottle.paste((40, 60, 200), (350, 300, 550, 1100))
    b = io.BytesIO()
    white_bottle.save(b, "PNG")
    img, proc = cover.compose([b.getvalue(), _img(900, 1400)], "noir")
    out = Image.open(io.BytesIO(img)).convert("RGB")
    x, y = proc[0]["position"]
    assert out.getpixel((x + 3, y + 3)) == (255, 255, 255)      # the photo's own white, not the dark palette
    assert out.getpixel((x - 5, y + 3)) == (17, 17, 17)          # outside it: the palette mat
    assert proc[0]["background"].startswith("originalna pozadina")


def test_real_transparency_becomes_white_not_black():
    """A PNG packshot with a transparent background: only the file's own alpha is used; opaque pixels are unchanged."""
    im = Image.new("RGBA", (1000, 1000), (0, 0, 0, 0))
    im.paste((200, 30, 30, 255), (300, 300, 700, 700))
    b = io.BytesIO()
    im.save(b, "PNG")
    data, w, h = images.normalize(b.getvalue())
    out = Image.open(io.BytesIO(data)).convert("RGB")
    assert out.getpixel((10, 10))[0] > 245 and out.getpixel((10, 10))[2] > 245     # was black before
    r, g, bl = out.getpixel((500, 500))
    assert abs(r - 200) < 6 and abs(g - 30) < 6 and abs(bl - 30) < 6


def test_one_or_six_photos_are_not_a_composition():
    with pytest.raises(ValueError):
        cover.compose([_img(900, 900)])
    with pytest.raises(ValueError):
        cover.compose([_img(900, 900)] * 6)


# ------------------------------------------------------------------ rights from the brand library
def _source(host, prefix="", status="nepoznato", rights=None) -> None:
    norm = "cov" + host.replace(".", "")
    bid = db.val("""insert into brands(name, norm_name) values (%s, %s) on conflict (norm_name) do update set name = excluded.name
                    returning id""", [norm, norm])
    db.exec("""insert into brand_sources(brand_id, host, path_prefix, url, rights_status, rights) values (%s, %s, %s, %s, %s, %s)""",
            [bid, host, prefix, f"https://{host}{prefix}", status, Jsonb(rights or {})])


def test_rights_unknown_confirmed_refused_and_edit_limits():
    assert cover.source_rights("https://nepoznat-izvor.test/p")["state"] == "nepoznato"
    _source("prava-ok.test", "/press", "potvrdjeno", {"license_type": "press", "scope": "urednicka"})
    _source("prava-ok.test", "", "u_proveri")
    assert cover.source_rights("https://prava-ok.test/press/a")["state"] == "potvrdjeno"      # the longest matching path
    assert cover.source_rights("https://prava-ok.test/shop/a")["state"] == "u_proveri"
    _source("odbijen.test", "", "odbijeno")
    assert cover.eligible(cover.source_rights("https://odbijen.test/x"))[0] is False
    _source("ograniceno.test", "", "potvrdjeno", {"edit_restrictions": "bez izmena i kolaža"})
    ok, why = cover.eligible(cover.source_rights("https://ograniceno.test/x"))
    assert not ok and "ograničenja izmene" in why
    _source("isteklo.test", "", "potvrdjeno", {"valid_until": "2020-01-01"})
    assert cover.eligible(cover.source_rights("https://isteklo.test/x"))[0] is False
    desc = cover.describe([{"product": "A", "rights": cover.source_rights("https://prava-ok.test/press/a"), "publisher": "A", "host": "a"},
                           {"product": "B", "rights": cover.source_rights("https://nepoznat-izvor.test/p"), "publisher": "B", "host": "b"}],
                          [{}, {}], "ivory")
    assert not desc["rights_ok"] and desc["unconfirmed"] == ["B"] and "nije odobrena za objavljivanje" in desc["rights_note"]


# ------------------------------------------------------------------ production: the cover of a product text
def _composed(aid):
    return db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])


def test_product_text_cover_is_a_composition_with_every_part_recorded(web, monkeypatch):
    ai = _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    feat = _composed(aid)
    comp = feat["composition"]
    assert comp and 2 <= len(comp["parts"]) <= 5 and not ai
    assert feat["third_party"] and feat["origin"] != "ai_generated"
    assert feat["credit"].startswith("Foto: ") and feat["credit"].endswith("kompozicija Cliché")
    assert "bez isecanja, uvećanja, retuša, AI-ja i uklanjanja pozadine" in feat["license"]
    for p in comp["parts"]:
        assert p["page_url"] and p["image_url"] and p["rights"]["state"] == "nepoznato"
        assert p["processing"]["scale"] <= 1 and not p["processing"]["cropped"]
    # nothing confirmed: never shown as cleared
    assert comp["rights_ok"] is False and len(comp["unconfirmed"]) == len(comp["parts"])
    assert "nije odobrena za objavljivanje" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    # a brand composition is never reused on social cards
    assert storage.resolve(f"assets/{aid}/photo.png") is None
    # the cover's record can't change behind an approval
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update visual_assets set composition = '{}'::jsonb where id = %s", [feat["id"]])


def test_switch_off_or_one_product_keeps_the_single_photo(web, monkeypatch):
    _research(monkeypatch)
    before = db.setting("production", {})
    db.exec("update settings set value = value || '{\"cover_composition\": false}'::jsonb where key = 'production'")
    try:
        aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
        h.design(aid, move_state=False)
        assert _composed(aid)["composition"] is None and _composed(aid)["source_url"]
    finally:
        db.exec("update settings set value = %s where key = 'production'", [Jsonb(before)])
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    assert _composed(aid)["composition"] is None and _composed(aid)["third_party"]


def test_refused_source_stays_out_of_the_cover(web, monkeypatch):
    _research(monkeypatch)
    _source("volvocars.test", "", "odbijeno")
    try:
        aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
        h.design(aid, move_state=False)
        comp = _composed(aid)["composition"]
        assert comp and not any("Volvo" in p["product"] for p in comp["parts"])
        assert "Volvo" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    finally:
        db.exec("delete from brand_sources where host = 'volvocars.test'")


def test_approval_needs_her_confirmation_of_the_cover_rights(web, monkeypatch):
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    owner = _owner()
    with pytest.raises(publishing.ApprovalError, match="kompozicija tuđih fotografija"):
        publishing.approve_article(aid, owner)
    assert db.val("select state from articles where id = %s", [aid]) == "awaiting_approval"
    publishing.approve_article(aid, owner, confirm_cover_rights=True)
    assert db.val("select state from articles where id = %s", [aid]) == "approved"
    logged = db.val("""select details from audit_logs where action = 'article.approved' and entity_id = %s
                       order by created_at desc limit 1""", [aid])
    assert logged["confirmed_cover_rights"]


# ------------------------------------------------------------------ the free trial in the photo test
def test_photo_test_shows_a_trial_cover_and_changes_nothing(web):
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    assets = db.val("select count(*) from visual_assets where article_id = %s", [aid])
    runs = db.val("select count(*) from agent_runs")
    rep = photo_test.run(aid)
    t = rep["cover_trial"]
    assert t["made"] and 2 <= len(t["parts"]) <= 5
    assert t["composition"].startswith("data:image/jpeg;base64,") and t["card"].startswith("data:image/jpeg;base64,")
    assert t["rights_ok"] is False and "nepotvrđenih kandidata" in t["candidates_note"]
    assert all(p["relevance"] in ("relevantan", "potencijalni") for p in t["parts"])
    assert "featured image" in t["clean_note"]
    # nothing saved to the article, no AI call, no internal keys left in the report
    assert db.val("select count(*) from visual_assets where article_id = %s", [aid]) == assets
    assert db.val("select count(*) from agent_runs") == runs
    assert not any("_trial" in p for p in rep["products"])
    assert photo_test.last(aid)["cover_trial"]["made"]


def test_photo_test_with_one_product_explains_why_no_trial_cover(web):
    aid, _ = _article(web, _all_products(web)[:1])
    t = photo_test.run(aid)["cover_trial"]
    assert not t["made"] and "bar 2" in t["reason"]
