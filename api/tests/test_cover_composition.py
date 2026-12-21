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


# ------------------------------------------------------------------ rights: never confirmed from the library
def _source(host, brand, prefix="", status="nepoznato", rights=None) -> None:
    from app.services import brand_library
    from app.services import brand_store
    norm = brand_library.norm(brand)
    known = brand_store.resolve(brand)   # Nina's own searches in earlier tests may already have recorded the brand
    bid = known["id"] if known else db.val("insert into brands(name, norm_name) values (%s, %s) returning id", [brand, norm])
    db.exec("""insert into brand_sources(brand_id, host, path_prefix, url, rights_status, rights) values (%s, %s, %s, %s, %s, %s)
               on conflict (brand_id, host, path_prefix) do update set rights_status = excluded.rights_status, rights = excluded.rights""",
            [bid, host, prefix, f"https://{host}{prefix}", status, Jsonb(rights or {})])


CONFIRMED = {"license_type": "press", "scope": "urednicka", "evidence_url": "https://x.test/uslovi"}


def test_a_confirmed_source_never_confirms_the_photo_portal_or_composition():
    """Owner's review of PR 37, point 1: the library records rights of a SOURCE; no part is ever cleared by it."""
    assert cover.source_rights("https://nepoznat-izvor.test/p", "Nepoznat")["state"] == "nepotvrdjeno"
    _source("prava-ok.test", "Brend Ok", "/press", "potvrdjeno", CONFIRMED)
    _source("prava-ok.test", "Brend Ok", "", "u_proveri")
    r = cover.source_rights("https://prava-ok.test/press/a", "Brend Ok")
    assert r["state"] == "nepotvrdjeno" and "fotografiju, portal i kompoziciju" in r["label"]
    assert r["source_state"] == "potvrdjeno" and r["source_label"] == "izvor ima zabeležena prava"   # information only
    assert cover.source_rights("https://prava-ok.test/shop/a", "Brend Ok")["source_state"] == "u_proveri"   # longest path
    parts = [{"product": "A", "rights": r, "publisher": "A", "host": "a"},
             {"product": "B", "rights": cover.source_rights("https://prava-ok.test/press/b", "Brend Ok"), "publisher": "B", "host": "b"}]
    desc = cover.describe(parts, [{}, {}], "ivory")
    assert desc["rights_ok"] is False and desc["unconfirmed"] == ["A", "B"] and "nije odobrena za objavljivanje" in desc["rights_note"]


def test_several_brands_on_one_domain_never_share_rights():
    _source("zajednicki-shop.test", "Brend Jedan", "", "potvrdjeno", CONFIRMED)
    _source("zajednicki-shop.test", "Brend Dva", "", "odbijeno")
    one = cover.source_rights("https://zajednicki-shop.test/p/1", "Brend Jedan")
    two = cover.source_rights("https://zajednicki-shop.test/p/2", "Brend Dva")
    three = cover.source_rights("https://zajednicki-shop.test/p/3", "Brend Tri")
    assert one["source_state"] == "potvrdjeno" and one["state"] == "nepotvrdjeno" and one["other_brands_on_host"] == 1
    assert cover.eligible(one)[0] is True
    assert two["source_state"] == "odbijeno" and cover.eligible(two)[0] is False   # refused for ITS brand
    # a brand with no source of its own on that domain gets nothing from the others: neither confirmed nor refused
    assert three["source_state"] == "nepoznato" and three["source_id"] is None and three["other_brands_on_host"] == 2
    assert cover.eligible(three)[0] is True
    assert cover.source_rights("https://zajednicki-shop.test/p/4", "")["source_id"] is None   # no brand: nothing


def test_refused_expired_or_edit_limited_source_of_its_brand_stays_out():
    _source("odbijen.test", "Brend Odbijen", "", "odbijeno")
    assert cover.eligible(cover.source_rights("https://odbijen.test/x", "Brend Odbijen"))[0] is False
    _source("ograniceno.test", "Brend Ogranicen", "", "potvrdjeno", {**CONFIRMED, "edit_restrictions": "bez izmena i kolaža"})
    ok, why = cover.eligible(cover.source_rights("https://ograniceno.test/x", "Brend Ogranicen"))
    assert not ok and "ograničenja izmene" in why
    _source("isteklo.test", "Brend Istekao", "", "potvrdjeno", {**CONFIRMED, "valid_until": "2020-01-01"})
    assert cover.eligible(cover.source_rights("https://isteklo.test/x", "Brend Istekao"))[0] is False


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
        assert p["page_url"] and p["image_url"] and p["rights"]["state"] == "nepotvrdjeno"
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
    _source("volvocars.test", "Volvo", "", "odbijeno")
    try:
        aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
        h.design(aid, move_state=False)
        comp = _composed(aid)["composition"]
        assert comp and not any("Volvo" in p["product"] for p in comp["parts"])
        assert "Volvo" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    finally:
        db.exec("delete from brand_sources where host = 'volvocars.test'")


def test_a_fully_confirmed_library_still_needs_her_confirmation(web, monkeypatch):
    """Every source confirmed in the library: the cover is still not cleared and approval still asks her."""
    _research(monkeypatch)
    hosts = ["volvocars.test", "audi.test", "bmw.test", "mercedes-benz.test", "lexus.test"]
    for host, brand in zip(hosts, ["Volvo", "Audi", "BMW", "Mercedes-Benz", "Lexus"]):
        _source(host, brand, "", "potvrdjeno", CONFIRMED)
    try:
        aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
        h.design(aid, move_state=False)
        comp = _composed(aid)["composition"]
        assert comp["rights_ok"] is False and all(p["rights"]["state"] == "nepotvrdjeno" for p in comp["parts"])
        assert any(p["rights"]["source_state"] == "potvrdjeno" for p in comp["parts"])
        with pytest.raises(publishing.ApprovalError):
            publishing.approve_article(aid, _owner())
    finally:
        db.exec("delete from brand_sources where host = any(%s)", [hosts])


def test_approval_needs_her_confirmation_of_the_cover_rights(web, monkeypatch):
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    owner = _owner()
    with pytest.raises(publishing.ApprovalError, match="dozvola nije potvrđena"):
        publishing.approve_article(aid, owner)
    assert db.val("select state from articles where id = %s", [aid]) == "awaiting_approval"
    need = publishing.photos_needing_rights(aid)
    assert need[0]["composition"] and len(need) >= 2      # the composition and the brand photos in the text
    # a confirmation of only some of them is not enough
    with pytest.raises(publishing.ApprovalError):
        publishing.approve_article(aid, owner, confirm_photo_ids=[need[0]["id"]])
    publishing.approve_article(aid, owner, confirm_photo_ids=[x["id"] for x in need])
    assert db.val("select state from articles where id = %s", [aid]) == "approved"
    logged = db.val("""select details from audit_logs where action = 'article.approved' and entity_id = %s
                       order by created_at desc limit 1""", [aid])
    assert logged["confirmed_photo_rights"] == [x["id"] for x in need]


def test_her_confirmation_counts_only_for_the_photos_she_looked_at(web, monkeypatch):
    """A new cover (new visuals) is a new photo: the earlier confirmation does not name it."""
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    seen = [x["id"] for x in publishing.photos_needing_rights(aid)]
    h.design(aid, move_state=False)   # "Nove vizuale": new cover and photos
    assert set(x["id"] for x in publishing.photos_needing_rights(aid)).isdisjoint(seen)
    with pytest.raises(publishing.ApprovalError, match="dozvola nije potvrđena"):
        publishing.approve_article(aid, _owner(), confirm_photo_ids=seen)


def test_own_and_free_library_photos_need_no_rights_check():
    from app.services import photo_test as _pt  # noqa: F401
    a = db.one("insert into articles(kind, title, state) values ('article', 'Bez tuđih', 'awaiting_approval') returning id")
    for origin, page in (("template_render", None), ("stock_photo", "https://pixabay.com/photos/x-1/"), ("ai_generated", None)):
        db.exec("""insert into visual_assets(article_id, format, storage_path, origin, content_hash, third_party, source_page_url)
                   values (%s, 'web_inline', 'x.jpg', %s, %s, %s, %s)""", [a["id"], origin, origin, origin == "stock_photo", page])
    assert publishing.photos_needing_rights(str(a["id"])) == []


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
    assert "Članak se ne menja" in t["saved_note"] and "čuva se na serveru" in t["saved_note"]
    # nothing saved to the article, no AI call, no internal keys left in the report
    assert db.val("select count(*) from visual_assets where article_id = %s", [aid]) == assets
    assert db.val("select count(*) from agent_runs") == runs
    assert not any("_trial" in p for p in rep["products"])
    assert photo_test.last(aid)["cover_trial"]["made"]


def test_photo_test_with_one_product_explains_why_no_trial_cover(web):
    aid, _ = _article(web, _all_products(web)[:1])
    t = photo_test.run(aid)["cover_trial"]
    assert not t["made"] and "bar 2" in t["reason"]


# ------------------------------------------------------------------ migration 028 (owner's review of PR 37, point 2)
def _guard_body(sql: str) -> str:
    start = sql.index("create or replace function visual_assets_guard()")
    body = sql[start:sql.index("end $$;", start) + len("end $$;")]
    return " ".join(body.split())


def test_028_guard_is_the_previous_guard_plus_composition():
    """The guard in force before 028 is the one of 013 (002's was replaced by it; nothing later redefines it).
    028 keeps every condition of it word for word and only adds the composition."""
    from app.migrate import MIG_DIR
    defs = {f.name: _guard_body(f.read_text()) for f in sorted(MIG_DIR.glob("*.sql")) if "function visual_assets_guard()" in f.read_text()}
    assert list(defs) == ["002_rules.sql", "013_body_images.sql", "028_cover_composition.sql"]
    before, after = defs["013_body_images.sql"], defs["028_cover_composition.sql"]
    added = " or new.composition is distinct from old.composition"
    assert after == before.replace(" or new.third_party is distinct from old.third_party then",
                                   " or new.third_party is distinct from old.third_party" + added + " then")
    assert after != before
    # every condition of 002 is still there too
    for cond in ("new.storage_path <> old.storage_path", "new.content_hash <> old.content_hash", "new.format <> old.format",
                 "new.article_id is distinct from old.article_id", "if tg_op = 'DELETE'"):
        assert cond in after
    live = " ".join(db.val("select pg_get_functiondef('visual_assets_guard'::regproc)").split())
    for cond in ("storage_path", "content_hash", "format", "article_id", "placement", "sort", "caption", "credit",
                 "source_url", "third_party", "composition", "DELETE"):
        assert cond in live


def _asset(aid: str) -> dict:
    return db.one("""insert into visual_assets(article_id, format, storage_path, origin, content_hash, is_primary)
                     values (%s, 'web_featured', 'assets/x.png', 'template_render', 'h1', true) returning *""", [aid])


@pytest.mark.parametrize("col,val", [("storage_path", "'drugo.png'"), ("content_hash", "'h2'"), ("format", "'web_inline'"),
                                     ("placement", "'X'"), ("sort", "9"), ("caption", "'X'"), ("credit", "'X'"),
                                     ("source_url", "'https://x.test/a.jpg'"), ("third_party", "true"),
                                     ("composition", "'{\"parts\": []}'::jsonb")])
def test_every_protected_field_of_an_approved_visual_still_refuses_change(web, col, val):
    aid, _ = _article(web, _all_products(web)[:1])
    a = _asset(aid)
    publishing.approve_article(aid, _owner())
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec(f"update visual_assets set {col} = {val} where id = %s", [a["id"]])
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("delete from visual_assets where id = %s", [a["id"]])
    assert db.val("select count(*) from approvals where article_id = %s and valid", [aid]) == 1   # approval untouched


def test_rollback_to_the_previous_app_is_safe(web):
    """After going back to v2026.12.19-1 the column stays: the old code never names it, and what it writes and changes
    still works. 028 can run again without harm."""
    from app.migrate import MIG_DIR
    with db.tx() as c:
        c.execute((MIG_DIR / "028_cover_composition.sql").read_text())   # idempotent
    aid, _ = _article(web, _all_products(web)[:1])
    # the old code's own insert (e8d6ab3, _render_asset): no composition column named
    old = db.one("""insert into visual_assets(article_id, social_post_id, template_id, format, width, height, storage_path, origin,
                    license, credit, alt_text, content_hash, is_primary, run_id, source_url, source_page_url, third_party)
                    values (%s,null,null,'web_featured',1600,900,'assets/o.png','template_render','L','C','A','h3',true,null,null,null,false)
                    returning *""", [aid])
    assert old["composition"] is None
    # what the old code changes on a visual is still allowed: switching it off, its alt text, its licence text
    db.exec("update visual_assets set alt_text = 'novo', license = 'L2' where id = %s", [old["id"]])
    db.exec("update visual_assets set active = false where id = %s", [old["id"]])


# ------------------------------------------------------------------ Canva (owner 2026-12-21, third question)
def _canva_live(monkeypatch) -> list:
    """Canva 'live' with every call to it recorded (nothing leaves this machine)."""
    from app.adapters import canva as canva_ad
    sent = []
    real = h.is_live
    monkeypatch.setattr(h, "is_live", lambda key: True if key == "canva" else real(key))

    def autofill(tid, fields, title, image=None, w=0, h_=0, agent=""):
        sent.append({"template": tid, "image": image})
        return _img(1600, 900, fmt="PNG")
    monkeypatch.setattr(canva_ad, "autofill_and_export", autofill)
    monkeypatch.setattr(canva_ad, "upload_asset", lambda *a, **k: sent.append({"upload": a}) or "asset-x")
    return sent


def test_unconfirmed_composition_is_drawn_locally_and_never_sent_to_canva(web, monkeypatch):
    _research(monkeypatch)
    sent = _canva_live(monkeypatch)
    assert db.val("select engine from design_templates where key = 'web_featured'") == "canva"
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    feat = _composed(aid)
    assert feat["composition"] and feat["origin"] == "template_render" and not sent
    assert "Canvi nije poslato" in feat["composition"]["rendered_by"]
    # no other step of the package sends a part of it either: social cards get no brand photo, and a Canva call they
    # make carries no image at all
    h.prepare_social(aid)
    assert db.val("select count(*) from social_posts where article_id = %s", [aid]) > 0
    assert all(x.get("image") is None for x in sent if "image" in x) and not any("upload" in x for x in sent)


def test_a_single_brand_photo_is_not_sent_to_canva_either(web, monkeypatch):
    """Owner 2026-12-21: a photo of someone else without a confirmed permission never goes to Canva, alone or composed."""
    _research(monkeypatch)
    sent = _canva_live(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    feat = _composed(aid)
    assert feat["composition"] is None and feat["third_party"] and feat["origin"] == "template_render" and not sent


def test_own_photo_cover_keeps_its_canva_path(monkeypatch):
    """Unchanged: a cover with Cliché's own (here the test-mode) photo still goes through Canva when it is live."""
    sent = _canva_live(monkeypatch)
    a = db.one("insert into articles(kind, title, state) values ('article', 'Zima u gradu', 'writing') returning id")
    vid = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description)
                    values (%s, 0, 'agent', 'Zima u gradu', 'Uvod.\n\n## Prvi deo\n\nTekst.', %s, 'S', 'M') returning id""",
                 [a["id"], "zima-grad-" + str(a["id"])[:8]])
    db.exec("update articles set current_version_id = %s where id = %s", [vid, a["id"]])
    h.design(str(a["id"]), move_state=False)
    feat = _composed(str(a["id"]))
    assert not feat["third_party"] and feat["origin"] == "canva" and sent and sent[0]["image"]


def test_refused_source_of_the_brand_is_never_the_single_cover_or_a_text_photo(web, monkeypatch):
    """Rights she recorded hold for the single photo and the photos in the text too, not only for a composition; a
    source of ANOTHER brand on the same domain changes nothing."""
    _research(monkeypatch)
    _source("volvocars.test", "Neki Drugi Brend", "", "odbijeno")
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    assert _composed(aid)["third_party"]          # another brand's refusal on the same domain: Volvo's photo still used
    _source("volvocars.test", "Volvo", "", "odbijeno")
    try:
        aid2, _ = _article(web, _all_products(web)[:1])
        h.design(aid2, move_state=False)
        assert db.val("select count(*) from visual_assets where article_id = %s and active and third_party", [aid2]) == 0
        spec = db.val("select design_spec from articles where id = %s", [aid2])
        assert any("izvor je odbijen" in p for p in spec["image_research_problems"])
    finally:
        db.exec("delete from brand_sources where host = 'volvocars.test'")


def test_trial_collage_stays_local_even_with_canva_live(web, monkeypatch):
    sent = _canva_live(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    assert photo_test.run(aid)["cover_trial"]["made"] and not sent
