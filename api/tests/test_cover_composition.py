"""Owner 2026-12-21 / 2026-12-22: Nina's clean portal cover from original photos (Pillow, no AI, no new service):
an editorial photo, or P1 / P2 / P3 from the text's product photos.

SIMULATED like test_product_sources: brand sites are a local web server; no test opens the real internet."""
import io

import psycopg
import pytest
from PIL import Image, ImageDraw
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.services import cover, cover_art, images, photo_test, publishing, storage
from test_product_sources import _all_products, _article, _research, SOURCES, web  # noqa: F401 - the shared simulated web


def _img(w, h, color=(30, 90, 160), mode="RGB", fmt="JPEG") -> bytes:
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, fmt)
    return b.getvalue()


def _owner() -> dict:
    db.exec("""insert into app_users(email, name, password_hash, role) values ('owner-cover@test.rs', 'V', 'x', 'owner')
               on conflict (email) do nothing""")
    return db.one("select * from app_users where email = 'owner-cover@test.rs'")


# ------------------------------------------------------------------ the cover itself (services/cover_art)
def _packshot(w=1000, h=1000, color=(40, 90, 200), box=(380, 180, 620, 860), bg=(255, 255, 255), badge=False,
              cap=None) -> bytes:
    """A product photographed on a plain background: a bottle, optionally a separate badge beside it or a cap of the
    background's own colour (an outline that can't be told from the background)."""
    im = Image.new("RGB", (w, h), bg)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(box, 30, fill=color)
    d.rectangle((box[0] + 60, box[1] + 200, box[2] - 60, box[1] + 420), fill=(250, 250, 250))   # a white label inside
    if badge:
        d.ellipse((680, 700, 800, 820), fill=(60, 160, 230))
    if cap:
        d.rectangle((box[0] + 40, box[1] - 160, box[2] - 40, box[1]), fill=cap)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def _scene(w=1600, h=900, seed=1) -> bytes:
    im = Image.new("RGB", (w, h), (30 + seed * 20, 120, 60))
    d = ImageDraw.Draw(im)
    for i in range(0, w, 37):
        d.line((i, 0, (i * 3) % w, h), fill=((i * seed) % 255, 200, 90), width=9)
    b = io.BytesIO()
    im.save(b, "JPEG", quality=92)
    return b.getvalue()


def test_a_clean_packshot_is_cut_and_its_label_inside_stays():
    p = cover_art.prepare(_packshot(), "Bočica")
    assert p.plain == (255, 255, 255) and p.cut is not None and not p.cut_refused
    assert p.cut.size[0] < 300                                # the bottle (240 px wide) and nothing else
    # the white label INSIDE the product is never taken for background (only what the frame reaches is removed)
    lab = p.cut.getpixel((p.cut.width // 2, 300))
    assert lab[3] == 255 and lab[:3] == (250, 250, 250)


def _with(piece) -> bytes:
    im = Image.open(io.BytesIO(_packshot())).convert("RGB")
    piece(ImageDraw.Draw(im))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


@pytest.mark.parametrize("what,piece", [
    ("bedž", lambda d: d.ellipse((680, 700, 800, 820), fill=(60, 160, 230))),
    ("aplikator", lambda d: d.rectangle((700, 300, 712, 800), fill=(90, 90, 90))),
    ("vodeni žig", lambda d: d.text((40, 950), "(c) Foto Autor 2026", fill=(150, 150, 150))),
    ("deo proizvoda", lambda d: d.rectangle((700, 760, 860, 860), fill=(40, 90, 200)))])
def test_a_separate_piece_beside_the_product_is_never_removed(what, piece):
    """Astra's review of PR 39, point 3: a badge, an applicator, a watermark or a part of the product can't be told
    apart, so the photo stays whole: no cut, and the cover shows it untouched (P3), the piece included."""
    p = cover_art.prepare(_with(piece), what)
    assert p.cut is None and "odvojen element" in p.cut_refused, what
    img, recs, info = cover_art.render([p, cover_art.prepare(_packshot(color=(200, 60, 60)), "Druga")], requested="p2")
    assert info["used"] == [1] and what in info["why"]                       # asked P2: shown only where it is whole
    img, recs, info = cover_art.render([p], requested="p2")
    assert info["style"] == "p3" and not recs[0]["background_removed"] and recs[0]["product_changed"] is False


def test_a_cut_that_would_damage_the_packaging_is_refused():
    """A cap of the background's own colour: the outline is ambiguous, so no cut-out (P3 keeps the photo whole)."""
    p = cover_art.prepare(_packshot(cap=(252, 252, 252)), "Bela kapica")
    assert p.cut is None and "oštetilo ambalažu" in p.cut_refused
    edge = cover_art.prepare(_packshot(box=(435, 300, 565, 1000)), "Odsečen")   # the photo itself cuts the product
    assert edge.cut is None and "ivicu fotografije" in edge.cut_refused
    assert cover_art.prepare(_scene(), "Ambijent").cut_refused == "fotografija nema jednobojnu pozadinu"


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("style", ["p1", "p2"])
def test_studio_styles_never_enlarge_overlap_or_recolour_a_product(n, style):
    colors = [(40, 90, 200), (200, 60, 60), (30, 140, 90), (120, 70, 160), (220, 160, 40)]
    parts = [cover_art.prepare(_packshot(color=c), f"P{i}") for i, c in enumerate(colors[:n])]
    img, recs, info = cover_art.render(parts, theme="Serumi za hidrataciju", requested=style, key=f"k{n}")
    out = Image.open(io.BytesIO(img)).convert("RGB")
    assert out.size == (1600, 900) and info["style"] == style and len(recs) == n
    boxes = []
    for r in recs:
        assert r["scale"] <= 1 and not r["enlarged"] and not r["retouched"] and not r["product_changed"]
        assert r["background_removed"] and r["shadow"]
        x, y = r["position"]
        w, h_ = r["placed_size"]
        assert 0 <= x and x + w <= 1600 and 0 <= y and y + h_ <= 900          # never cut by the frame
        boxes.append((x, y, x + w, y + h_))
    for i, a in enumerate(boxes):                                            # products never overlap
        for b in boxes[i + 1:]:
            assert a[2] <= b[0] or b[2] <= a[0]
    if n == 1:   # the product's own colour is untouched (at scale 1 the middle of the bottle is the original pixel)
        r = recs[0]
        x, y = r["position"]
        w, h_ = r["placed_size"]
        assert r["scale"] == 1.0 and max(abs(a - b) for a, b in zip(out.getpixel((x + w // 2, y + h_ - 60)), colors[0])) <= 6


def test_asked_studio_style_never_shows_a_damaged_cut():
    """Asked P2: the cleanly cut products make it and the one that can't be cut is left out and named; when none can
    be cut, the mosaic keeps every photo whole. Automatic: the mosaic as soon as one photo can't join."""
    good, bad = cover_art.prepare(_packshot(), "Dobra"), cover_art.prepare(_packshot(cap=(252, 252, 252)), "Bela kapica")
    img, recs, info = cover_art.render([good, bad], requested="p2")
    assert info["style"] == "p2" and info["used"] == [0] and len(recs) == 1 and "Bela kapica" in info["why"]
    assert Image.open(io.BytesIO(img)).size == (1600, 900)
    img, recs, info = cover_art.render([bad], requested="p2")
    assert info["style"] == "p3" and "nije moguć" in info["why"] and not recs[0]["background_removed"]
    img, recs, info = cover_art.render([good, bad])
    assert info["style"] == "p3" and recs[0]["background_removed"] and not recs[1]["background_removed"]


def test_mosaic_keeps_scenes_and_uncuttable_packshots_whole_and_never_enlarges():
    parts = [cover_art.prepare(_scene(1200, 1200), "Ambijent"), cover_art.prepare(_packshot(cap=(252, 252, 252)), "Bočica"),
             cover_art.prepare(_scene(900, 1200, 2), "Drugi ambijent")]
    img, recs, info = cover_art.render(parts)
    assert info["style"] == "p3" and Image.open(io.BytesIO(img)).size == (1600, 900)
    for r in recs:
        assert r["scale"] <= 1 and not r["enlarged"] and not r["background_removed"] and not r["retouched"]
    assert recs[1]["margin_trimmed"] and "originalna pozadina" in recs[1]["background"]


def test_a_good_editorial_photo_wins_and_a_small_one_does_not():
    prods = [cover_art.prepare(_packshot(), "A")]
    big = cover_art.prepare(_scene(2000, 1125), "Kampanja", cut=False)
    img, recs, info = cover_art.render(prods, editorial=big)
    assert info["style"] == "foto" and recs[0]["scale"] <= 1 and not recs[0]["cropped"]   # 2000×1125 is exactly 16:9
    assert Image.open(io.BytesIO(img)).size == (1600, 900) and not recs[0]["enlarged"]
    small = cover_art.prepare(_scene(1200, 1200), "Mala kampanja", cut=False)
    assert cover_art.render(prods, editorial=small)[2]["style"] != "foto"         # it would have to be enlarged
    assert cover_art.render(prods, editorial=big, requested="p1")[2]["style"] == "p1"   # her choice wins


def test_style_follows_the_topic_and_category():
    parts = [cover_art.prepare(_packshot(), "A"), cover_art.prepare(_packshot(color=(200, 60, 60)), "B")]
    assert cover_art.choose(parts, "Pet seruma za zimsku hidrataciju", "Lepota")[:1] == ("p2",)
    assert cover_art.choose(parts, "Idealan porodični automobil", "Auto")[0] == "p1"
    a = cover_art.render(parts, theme="Pet seruma za hidrataciju", key="x")[2]
    b = cover_art.render(parts, theme="Pet maskara za jesen", key="x")[2]
    assert a["palette"] != b["palette"]                                        # colours follow the topic


def test_the_record_says_exactly_what_was_done():
    parts = [cover_art.prepare(_packshot(), "A")]
    _, recs, _ = cover_art.render(parts, requested="p2")
    note = cover_art.processing_summary(recs)
    assert "pozadina uklonjena" in note and "senka i odraz" in note and "nijedna uvećana" in note and "bez AI-ja" in note
    _, recs, _ = cover_art.render(parts, requested="p3")
    assert "odraz" not in cover_art.processing_summary(recs)


def _hero_key(n: int) -> str:
    return next(k for k in (f"k{i}" for i in range(200)) if ["linija", "stepenasto", "heroj"][cover_art._seed(k) % 3] == "heroj")


def test_hero_arrangement_keeps_every_record_with_its_own_product():
    """Astra's review of PR 39, point 2: the hero (the product that can stand tallest) moves to the middle; each
    product's record of what was done still belongs to that product, and so do its source and rights."""
    sizes = [(800, 800, (380, 300, 620, 700)), (1000, 1000, (380, 100, 620, 900)), (900, 900, (380, 250, 620, 700))]
    data = [_packshot(w, h_, color=c, box=b) for (w, h_, b), c in zip(sizes, [(40, 90, 200), (200, 60, 60), (30, 140, 90)])]
    entries = [(d, {"product": f"Proizvod {i}", "page_url": f"https://p{i}.test/", "image_url": "", "host": f"p{i}.test",
                    "publisher": "", "credit": "", "rights": {"label": f"prava {i}", "source_label": "x"}}) for i, d in enumerate(data)]
    key = _hero_key(3)
    parts = [cover_art.prepare(d, f"Proizvod {i}") for i, d in enumerate(data)]
    _, recs, info = cover_art.render(parts, key=key, requested="p2")
    assert info["arrangement"] == "heroj"
    xs = [r["position"][0] for r in recs]
    assert xs.index(sorted(xs)[1]) == 1                      # the hero, part 1, stands in the middle …
    assert [r["part_index"] for r in recs] == [0, 1, 2]       # … and the records are still in the parts' order
    for r, p in zip(recs, parts):
        assert r["original_size"] == p.info["original_size"]
        assert abs(r["placed_size"][1] / r["placed_size"][0] - p.cut.height / p.cut.width) < 0.02   # its own shape
    _, desc = cover.build(entries, key=key, requested="p2")
    for i, part in enumerate(desc["parts"]):
        assert part["product"] == f"Proizvod {i}" and part["page_url"] == f"https://p{i}.test/" and part["rights"]["label"] == f"prava {i}"
        assert part["processing"]["original_size"] == [sizes[i][0], sizes[i][1]] and part["processing"]["part_index"] == i


def test_a_record_that_does_not_match_its_part_is_refused():
    with pytest.raises(ValueError, match="ne odgovara"):
        cover.describe([{"product": "A"}, {"product": "B"}], [{"part_index": 1}, {"part_index": 0}], {"style": "p2", "style_label": "P2"})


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


def test_no_photo_is_no_cover():
    with pytest.raises(ValueError):
        cover_art.render([])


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
    assert r["state"] == "nepotvrdjeno" and "fotografiju, portal i ovu obradu" in r["label"]
    assert r["source_state"] == "potvrdjeno" and r["source_label"] == "izvor ima zabeležena prava"   # information only
    assert cover.source_rights("https://prava-ok.test/shop/a", "Brend Ok")["source_state"] == "u_proveri"   # longest path
    parts = [{"product": "A", "rights": r, "publisher": "A", "host": "a"},
             {"product": "B", "rights": cover.source_rights("https://prava-ok.test/press/b", "Brend Ok"), "publisher": "B", "host": "b"}]
    desc = cover.describe(parts, [{}, {}], {"style": "p2", "style_label": "P2"})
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


@pytest.fixture
def products_only(monkeypatch):
    """The simulated brand photos are 16:9 scenes, so Nina's featured pick would be used whole as an editorial photo;
    these tests look at the composition of the products."""
    # Production now deliberately uses a single editorial scene; legacy rendering tests above
    # still exercise explicitly requested P1/P2/P3 independently.
    pass


def test_product_text_cover_is_a_composition_with_every_part_recorded(web, monkeypatch, products_only):
    ai = _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    feat = _composed(aid)
    comp = feat["composition"]
    assert comp and len(comp["parts"]) == 1 and not ai
    # owner 2026-12-22: a clean photo 1600 × 900, no title or category on it (no template card)
    assert comp["clean"] and comp["style"] == "foto" and (feat["width"], feat["height"]) == (1600, 900)
    assert feat["mime"] == "image/jpeg" and Image.open(io.BytesIO(storage.read(feat["storage_path"]))).size == (1600, 900)
    assert feat["third_party"] and feat["origin"] == "source_image"
    assert feat["credit"].startswith("Foto: ") and not feat["credit"].endswith("kompozicija Cliché")
    assert "Proizvodi nisu menjani" in feat["license"] and "bez AI-ja" in feat["license"]
    assert comp["style_label"] in db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    for p in comp["parts"]:
        assert p["page_url"] and p["image_url"] and p["rights"]["state"] == "nepotvrdjeno"
        assert p["processing"]["scale"] <= 1 and not p["processing"]["enlarged"] and not p["processing"]["product_changed"]
    # nothing confirmed: never shown as cleared
    assert comp["rights_ok"] is False and len(comp["unconfirmed"]) == len(comp["parts"])
    assert "nije odobrena za objavljivanje" in db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    # a brand composition is never reused on social cards
    assert storage.resolve(f"assets/{aid}/photo.png") is None
    # the cover's record can't change behind an approval
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update visual_assets set composition = '{}'::jsonb where id = %s", [feat["id"]])


def test_switch_off_keeps_the_old_card_and_one_product_is_one_dominant_photo(web, monkeypatch, products_only):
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
    comp = _composed(aid)["composition"]
    assert comp and len(comp["parts"]) == 1 and comp["clean"] and _composed(aid)["third_party"]


def test_a_good_editorial_photo_of_the_topic_is_the_cover(web, monkeypatch):
    """Owner 2026-12-22, order 1: Nina's featured pick, a 16:9 brand photo of 1600 × 900, is used whole."""
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    comp = _composed(aid)["composition"]
    assert comp["style"] == "foto" and len(comp["parts"]) == 1 and not _composed(aid)["credit"].endswith("kompozicija Cliché")
    assert comp["parts"][0]["processing"]["scale"] <= 1 and comp["rights_ok"] is False


def test_refused_source_stays_out_of_the_cover(web, monkeypatch, products_only):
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


def test_a_fully_confirmed_library_still_needs_her_confirmation(web, monkeypatch, products_only):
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


def test_approval_needs_her_confirmation_of_the_cover_rights(web, monkeypatch, products_only):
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
    h.design(aid, trigger="manual", move_state=False)   # "Nove vizuale": new cover and photos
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
    assert t["made"] and 2 <= len(t["parts"]) <= 5 and "card" not in t
    assert t["composition"].startswith("data:image/jpeg;base64,") and t["style"] in ("p1", "p2", "p3")
    assert all(o["image"].startswith("data:image/jpeg;base64,") and o["style"] != t["style"] for o in t["others"])
    assert t["rights_ok"] is False and "nepotvrđenih kandidata" in t["candidates_note"]
    assert all(p["relevance"] in ("relevantan", "potencijalni") for p in t["parts"])
    assert "bez naslova" in t["clean_note"]
    assert "Članak se ne menja" in t["saved_note"] and "čuva se na serveru" in t["saved_note"]
    # nothing saved to the article, no AI call, no internal keys left in the report
    assert db.val("select count(*) from visual_assets where article_id = %s", [aid]) == assets
    assert db.val("select count(*) from agent_runs") == runs
    assert not any("_trial" in p for p in rep["products"])
    assert photo_test.last(aid)["cover_trial"]["made"]


def test_photo_test_with_one_product_makes_a_one_product_trial_cover(web):
    aid, _ = _article(web, _all_products(web)[:1])
    t = photo_test.run(aid)["cover_trial"]
    assert t["made"] and len(t["parts"]) == 1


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

    def fill(design_id, texts, media, title, *, export="png", width=None, height=None, agent="", **k):
        sent.append({"template": design_id, "image": media.get("IMAGE"), "texts": texts})
        return [_img(width or 1080, height or 1350, fmt="PNG")], "DCOPY000001"
    monkeypatch.setattr(canva_ad, "fill_master", fill)
    monkeypatch.setattr(canva_ad, "upload_asset", lambda *a, **k: sent.append({"upload": a}) or "asset-x")
    return sent


def test_unconfirmed_composition_is_drawn_locally_and_never_sent_to_canva(web, monkeypatch, products_only):
    _research(monkeypatch)
    sent = _canva_live(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:5], sources=SOURCES(web))
    h.design(aid, move_state=False)
    feat = _composed(aid)
    assert feat["composition"] and feat["origin"] == "source_image" and not sent
    assert "Canvi nije poslato" in feat["composition"]["rendered_by"]
    # no other step of the package sends a part of it either: social cards get no brand photo, so nothing goes to Canva
    h.prepare_social(aid)
    assert db.val("select count(*) from social_posts where article_id = %s", [aid]) > 0
    assert not sent


def test_a_single_brand_photo_is_not_sent_to_canva_either(web, monkeypatch):
    """Owner 2026-12-21: a photo of someone else without a confirmed permission never goes to Canva, alone or composed."""
    _research(monkeypatch)
    sent = _canva_live(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:1])
    h.design(aid, move_state=False)
    feat = _composed(aid)
    assert len(feat["composition"]["parts"]) == 1 and feat["third_party"] and feat["origin"] == "source_image" and not sent


def test_own_photo_cover_is_clean_and_its_social_cards_use_the_canva_master(monkeypatch):
    """Owner 2026-12-24: the portal cover is the photo alone (no Canva, no panel); Cliché's own photo still goes to the
    social cards through a NEW copy of her CLICHÉ master when Canva is live."""
    sent = _canva_live(monkeypatch)
    monkeypatch.setattr(h.canva_masters, "reserve", lambda *a, **k: True)
    a = db.one("insert into articles(kind, title, state) values ('article', 'Zima u gradu', 'social_prep') returning id")
    vid = db.val("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description)
                    values (%s, 0, 'agent', 'Zima u gradu', 'Uvod.\n\n## Prvi deo\n\nTekst.', %s, 'S', 'M') returning id""",
                 [a["id"], "zima-grad-" + str(a["id"])[:8]])
    db.exec("update articles set current_version_id = %s where id = %s", [vid, a["id"]])
    h.design(str(a["id"]), move_state=False)
    feat = _composed(str(a["id"]))
    assert not feat["third_party"] and feat["origin"] != "canva" and feat["mime"] == "image/jpeg" and not sent
    h.prepare_social(str(a["id"]))
    assert sent and sent[0]["template"] == "DAHerL2_MB0" and sent[0]["image"][1] == "image"
    db.exec("update articles set state = 'rejected' where id = %s", [a["id"]])   # out of the pipeline of later tests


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


# ------------------------------------------------------------------ „Napravi novu naslovnu“ (owner 2026-12-22)
def _prepared(web, monkeypatch, n=5):
    _research(monkeypatch)
    aid, _ = _article(web, _all_products(web)[:n], sources=SOURCES(web))
    h.design(aid, move_state=False)
    return aid


def _snapshot(aid):
    return {"version": db.val("select current_version_id from articles where id = %s", [aid]),
            "inline": db.all("""select id, active from visual_assets where article_id = %s and format <> 'web_featured'
                                order by id""", [aid]),
            "social": db.val("select count(*) from social_posts where article_id = %s", [aid]),
            "runs": db.val("select count(*) from agent_runs"), "costs": db.val("select count(*) from cost_events")}


@pytest.mark.parametrize("style", ["auto", "p1", "p2", "p3"])
def test_new_cover_is_free_and_changes_only_the_cover(web, monkeypatch, style):
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    before = _snapshot(aid)
    monkeypatch.setattr(h, "run_agent", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no agent may run")))
    monkeypatch.setattr(images, "download_image", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing downloaded")))
    r = h.new_cover(aid, style)
    new = _composed(aid)
    assert new["id"] != old["id"] and not db.val("select active from visual_assets where id = %s", [old["id"]])
    assert new["composition"]["clean"] and (new["width"], new["height"]) == (1600, 900) and r["style"] == new["composition"]["style"]
    if style != "auto" and r["style"] != style:
        assert style in ("p1", "p2") and r["style"] == "p3" and "nije moguć" in r["why"]   # a damaging cut is never used
    assert _snapshot(aid) == before                          # text, photos in the text, social posts, AI runs, costs: same
    assert new["composition"]["rights_ok"] is False and "nije odobrena" in db.val(
        "select meta->>'cover_note' from articles where id = %s", [aid])
    assert db.val("select details from audit_logs where action = 'cover.new' and entity_id = %s order by created_at desc limit 1",
                  [aid])["style"] == style


def test_new_cover_needs_a_new_confirmation_and_is_refused_after_publishing(web, monkeypatch):
    aid = _prepared(web, monkeypatch)
    owner = _owner()
    publishing.approve_article(aid, owner, confirm_photo_ids=[x["id"] for x in publishing.photos_needing_rights(aid)])
    assert db.val("select count(*) from approvals where article_id = %s and valid", [aid]) == 1
    h.new_cover(aid, "p3")
    assert db.val("select count(*) from approvals where article_id = %s and valid", [aid]) == 0   # trigger: approval gone
    with pytest.raises(ValueError):
        h.new_cover(aid, "p9")
    publishing.approve_article(aid, owner, confirm_photo_ids=[x["id"] for x in publishing.photos_needing_rights(aid)])
    db.exec("update articles set state = 'publishing' where id = %s", [aid])
    with pytest.raises(PermissionError):
        h.new_cover(aid, "auto")


def test_a_failed_new_cover_leaves_the_old_one_active(web, monkeypatch):
    """Astra's review of PR 39, point 1: switching the old cover off and recording the new one is one transaction."""
    aid = _prepared(web, monkeypatch)
    old = _composed(aid)
    files = {p.name for p in storage.resolve(old["storage_path"]).parent.iterdir()}
    real = h._save_cover

    def broken(*a, **k):
        real(*a, **k)                       # the new row is written inside the transaction …
        raise RuntimeError("disk full")     # … and then something fails
    monkeypatch.setattr(h, "_save_cover", broken)
    with pytest.raises(RuntimeError):
        h.new_cover(aid, "p3")
    assert _composed(aid)["id"] == old["id"]                                  # the old cover is still the active one
    assert db.val("""select count(*) from visual_assets where article_id = %s and format = 'web_featured' and active""", [aid]) == 1
    assert db.val("select meta->>'cover_note' from articles where id = %s", [aid]) is None
    assert not db.val("select count(*) from audit_logs where action = 'cover.new' and entity_id = %s", [aid])
    assert {p.name for p in storage.resolve(old["storage_path"]).parent.iterdir()} == files   # no stray file


def test_new_cover_respects_refused_sources_and_reports_no_photos(web, monkeypatch):
    aid = _prepared(web, monkeypatch, n=1)
    _source("volvocars.test", "Volvo", "", "odbijeno")
    try:
        with pytest.raises(LookupError, match="nema sačuvane fotografije"):
            h.new_cover(aid, "auto")
    finally:
        db.exec("delete from brand_sources where host = 'volvocars.test'")


def test_new_cover_endpoint(web, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.security import hash_password
    aid = _prepared(web, monkeypatch)
    c = TestClient(app)
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-newcover@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    hdr = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"}).json()["token"]}
    r = c.post(f"/api/articles/{aid}/new-cover", json={"style": "p3"}, headers=hdr)
    assert r.status_code == 200 and r.json()["style"] == "p3"
    assert c.post(f"/api/articles/{aid}/new-cover", json={"style": "x"}, headers=hdr).status_code == 400
    assert c.post(f"/api/articles/{aid}/new-cover", json={"style": "p3"}).status_code == 401


@pytest.mark.parametrize("headline", ["Maskara za dugo veče", "Parfem na poklon"])
def test_product_roundup_cover_is_atmospheric(headline):
    # V12 (owner 2026-12-29): no generic AI cover for a product text unless she turns it on
    assert h._atmosphere_cover({"headline": headline}) is None
    old = db.setting("production", {}) or {}
    db.set_setting("production", {**old, "atmosphere_cover": True}, None)
    try:
        query, prompt = h._atmosphere_cover({"headline": headline})
    finally:
        db.set_setting("production", old, None)
    assert query and "collage" in prompt and "logos" in prompt
    assert h._atmosphere_cover({"headline": "Pet porodičnih SUV-ova"}) is None


def test_automatic_cover_never_uses_packshots_as_mosaic():
    assert h._single_editorial([(_packshot(), {}), (_packshot(color=(200, 60, 60)), {})]) is None
    scene = (_scene(2000, 1125), {})
    assert h._single_editorial([(_packshot(), {}), scene]) == scene
