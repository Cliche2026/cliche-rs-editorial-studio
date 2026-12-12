"""Owner's request 2026-12-12: featured image + 1–3 photos in the text (fashion: up to 3), larger images, and photos
from a brand's own site / Instagram, always credited and marked as third-party for the owner."""
import io

import psycopg
from psycopg.types.json import Jsonb
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.adapters import wordpress as wp
from app.agents import handlers as h
from app.main import app
from app.seed import seed
from app.services import images, storage

BODY = """Uvod u leto na rivijeri.

## Laneni prsluk kao osnova

Prsluk od lana nosi se uz sve.

## Suknja sa printom keramike

Print italijanske keramike je hit sezone.

## Ceger od rafije

Ceger ide uz sve kombinacije."""

c = TestClient(app)


def _jpeg(w=1400, h=900, color=(200, 180, 150)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


def _article(category="moda", sources=None) -> str:
    cat = db.val("select id from categories where slug = %s", [category])
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', 'Mediteranski šik', %s, 'writing') returning id", [cat])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description, sources)
               values (%s, 0, 'agent', 'Mediteranski šik', %s, %s, 'SEO', 'Meta', %s)""",
            [a["id"], BODY, "sik-" + str(a["id"])[:8], Jsonb(sources or [])])
    return str(a["id"])   # stays in 'writing': the pipeline in later tests must not pick these up


def test_compose_places_photo_at_end_of_its_section():
    parts = images.compose(BODY, [{"id": 1, "placement": "Suknja sa printom keramike", "sort": 0},
                                  {"id": 2, "placement": "laneni prsluk kao osnova", "sort": 1}])
    kinds = ["img" if "asset" in p else "md" for p in parts]
    assert kinds == ["md", "img", "md", "img", "md"]
    assert parts[0]["md"].rstrip().endswith("uz sve.") and parts[1]["asset"]["id"] == 2
    assert parts[2]["md"].startswith("## Suknja") and parts[3]["asset"]["id"] == 1
    assert parts[4]["md"].startswith("## Ceger")


def test_compose_spreads_unknown_headings_and_handles_no_headings():
    parts = images.compose(BODY, [{"id": 1, "placement": "Nepostojeći naslov", "sort": 0}])
    assert sum(1 for p in parts if "asset" in p) == 1 and "asset" not in parts[0]
    plain = "Prvi pasus.\n\nDrugi pasus.\n\nTreći pasus.\n\nČetvrti pasus."
    parts = images.compose(plain, [{"id": 1, "placement": "", "sort": 0}, {"id": 2, "placement": "", "sort": 1}])
    assert ["asset" in p for p in parts] == [False, True, False, True, False]
    assert "".join(p.get("md", "") for p in parts).count("pasus") == 4


def test_designer_makes_inline_photos_in_test_mode():
    aid = _article("moda")
    out = h.design(aid, move_state=False)
    inline = db.all("select * from visual_assets where article_id = %s and active and format = 'web_inline' order by sort", [aid])
    assert len(inline) == 3, "moda: tri slike u tekstu"
    assert all(x["mime"] == "image/jpeg" and x["width"] >= images.MIN_WIDTH and not x["third_party"] for x in inline)
    assert [x["placement"] for x in inline][0] == "Laneni prsluk kao osnova"
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    assert (feat["width"], feat["height"]) == (1600, 900)
    assert out["inline_asset_ids"]
    # the approval hash covers the photos in the text
    vid = db.val("select current_version_id from articles where id = %s", [aid])
    before = db.val("select article_publish_hash(%s)", [vid])
    db.exec("update visual_assets set active = false where id = %s", [inline[0]["id"]])
    assert db.val("select article_publish_hash(%s)", [vid]) != before


def test_other_categories_get_fewer_photos():
    aid = _article("zdravlje" if db.val("select 1 from categories where slug = 'zdravlje'") else "lifestyle")
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 2


def test_brand_photos_are_credited_and_marked(monkeypatch):
    aid = _article("moda", [{"url": "https://press.example.com/kolekcija", "title": "Kolekcija"}])
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    pages = {
        "https://press.example.com/kolekcija": [
            {"kind": "image", "image_url": "https://press.example.com/a.jpg", "page_url": "https://press.example.com/kolekcija",
             "host": "press.example.com", "publisher": "Brend Press", "page_title": "Kolekcija", "alt": "", "width": 1600, "brand_page": False},
            {"kind": "instagram", "image_url": "https://www.instagram.com/p/ABCDE123/", "page_url": "https://press.example.com/kolekcija",
             "host": "press.example.com", "publisher": "Brend Press", "page_title": "Kolekcija", "alt": "", "width": 0, "brand_page": False}],
        "https://brend.example.com/": [
            {"kind": "image", "image_url": "https://brend.example.com/kampanja.jpg", "page_url": "https://brend.example.com/",
             "host": "brend.example.com", "publisher": "Brend", "page_title": "Brend", "alt": "Kampanja", "width": 2000, "brand_page": True}],
    }
    monkeypatch.setattr(images, "page_candidates", lambda url, brand=False: [dict(x) for x in pages[url]])
    monkeypatch.setattr(images, "download_image", lambda url: (_jpeg(), 1400, 900))

    def designer_output(ctx):
        return {"overlay_title": "Mediteranski šik", "kicker": "MODA", "alt_text": "x", "palette": "ivory", "use_ai_image": False,
                "featured_photo": {"source": "none"}, "brand_pages": ["https://brend.example.com/"],
                "body_images": [
                    {"after_heading": "Laneni prsluk kao osnova", "source": "brand", "alt_text": "Kampanja brenda", "caption": "Lan"},
                    {"after_heading": "Suknja sa printom keramike", "source": "candidate", "candidate_id": "c1", "alt_text": "Suknja"},
                    {"after_heading": "Ceger od rafije", "source": "instagram", "candidate_id": "c2", "alt_text": "Ceger"}]}
    from app.agents import mock
    monkeypatch.setitem(mock.GENERATORS, "designer", designer_output)
    h.design(aid, move_state=False)
    rows = db.all("select * from visual_assets where article_id = %s and active and not is_primary order by sort", [aid])
    assert [r["format"] for r in rows] == ["web_inline", "web_inline", "web_embed"]
    assert all(r["third_party"] for r in rows), [(r["origin"], r["credit"], r["placement"]) for r in rows]
    assert rows[0]["credit"] == "Foto: Brend" and rows[0]["source_url"] == "https://brend.example.com/kampanja.jpg"
    assert "Tuđa fotografija" in rows[0]["license"] and "zvanični sajt brenda" in rows[0]["license"]
    assert rows[1]["credit"] == "Foto: Brend Press" and rows[1]["source_page_url"] == "https://press.example.com/kolekcija"
    assert rows[2]["origin"] == "instagram_embed" and rows[2]["source_url"] == "https://www.instagram.com/p/ABCDE123/"
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    assert not feat["third_party"] and storage.resolve(f"assets/{aid}/photo.png") is not None
    spec = db.val("select design_spec from articles where id = %s", [aid])
    assert spec["third_party_images"] == 3 and spec["body_images_made"] == 3

    # featured photo from a candidate: marked in the card; social cards don't reuse a brand's photo
    def with_featured(ctx):
        return {**designer_output(ctx), "featured_photo": {"source": "candidate", "candidate_id": "c1"}}
    monkeypatch.setitem(mock.GENERATORS, "designer", with_featured)
    h.design(aid, move_state=False)
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    assert feat["third_party"] and feat["credit"] == "Foto: Brend Press" and feat["source_url"] == "https://press.example.com/a.jpg"
    assert storage.resolve(f"assets/{aid}/photo.png") is None
    rows = db.all("select * from visual_assets where article_id = %s and active and not is_primary order by sort", [aid])
    # c1 went to the featured card, so the second text photo can't repeat it (falls back to AI/test photo)
    assert rows[1]["source_url"] != "https://press.example.com/a.jpg"
    # source and caption can't change behind an approval
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update visual_assets set caption = 'drugo' where id = %s", [rows[0]["id"]])

    # what WordPress would receive: photos at the end of their sections, captions with a linked source, the embed
    assets = [{"id": str(r["id"]), "format": r["format"], "alt": r["alt_text"], "credit": r["credit"], "caption": r["caption"],
               "placement": r["placement"], "sort": r["sort"], "source_url": r["source_url"],
               "source_page_url": r["source_page_url"], "third_party": r["third_party"]} for r in rows]
    html = wp.compose_html(BODY, assets, {assets[0]["id"]: {"id": 11, "source_url": "https://cliche.rs/a.jpg"},
                                          assets[1]["id"]: {"id": 12, "source_url": "https://cliche.rs/b.jpg"}})
    assert html.index("https://cliche.rs/a.jpg") < html.index("Suknja sa printom") < html.index("https://cliche.rs/b.jpg") < html.index("Ceger od rafije")
    assert '<figcaption>Lan · <a href="https://brend.example.com/"' in html and "Foto: Brend</a>" in html
    assert "<p>https://www.instagram.com/p/ABCDE123/</p>" in html and html.rstrip().endswith("</p>")


def test_failed_download_falls_back_and_is_reported(monkeypatch):
    aid = _article("moda", [{"url": "https://press.example.com/x"}])
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(images, "page_candidates", lambda url, brand=False: [
        {"kind": "image", "image_url": "https://press.example.com/mala.jpg", "page_url": url, "host": "press.example.com",
         "publisher": "P", "page_title": "", "alt": "", "width": 900, "brand_page": False}])

    def bad(url):
        raise images.ImageRejected("slika je premala (300x200)")
    monkeypatch.setattr(images, "download_image", bad)
    monkeypatch.setattr(h, "_ai_ok", lambda level: False)
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 0
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    assert note and "nije napravljena" in note


def test_page_candidates_reads_share_image_large_photos_and_instagram(monkeypatch):
    page = b"""<html><head><title>Kolekcija</title><meta property="og:site_name" content="Brend">
    <meta property="og:image" content="/img/kampanja.jpg"></head><body>
    <img src="/logo.png" width="1200"><img src="/small.jpg" width="300">
    <img src="/x.jpg" srcset="/big-800.jpg 800w, /big-1600.jpg 1600w" alt="Haljina">
    <a href="https://www.instagram.com/brend/p/CXyz12345/">IG</a></body></html>"""
    monkeypatch.setattr(images, "_get", lambda url, accept, limit: (page, "text/html; charset=utf-8", url))
    cands = images.page_candidates("https://brend.example.com/kolekcija", brand=True)
    urls = [x["image_url"] for x in cands]
    assert urls[0] == "https://brend.example.com/img/kampanja.jpg"
    assert "https://brend.example.com/big-1600.jpg" in urls
    assert not any("logo" in u or "small" in u for u in urls)
    assert "https://www.instagram.com/p/CXyz12345/" in urls
    assert all(x["publisher"] == "Brend" and x["brand_page"] for x in cands)


def test_normalize_refuses_small_and_scales_large():
    with pytest.raises(images.ImageRejected):
        images.normalize(_jpeg(500, 400))
    data, w, hh = images.normalize(_jpeg(3000, 2000))
    assert (w, hh) == (2000, 1333) and data[:2] == b"\xff\xd8"


def test_seed_upgrades_designer_once():
    seed()
    seed()
    v = db.one("""select v.* from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    assert "body_images" in v["output_schema"]["properties"] and "Slike u tekstu" in v["instructions"]
    db.exec("""insert into agent_versions(agent_id, version_no, instructions, provider, model, output_schema, change_note)
               select a.id, 99, 'staro', v.provider, v.model, '{"type":"object"}', 'test: stara verzija'
               from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    db.exec("update agents set active_version_id = (select id from agent_versions where change_note = 'test: stara verzija') where key = 'designer'")
    seed()   # existing server with an old designer: upgraded once, model settings kept
    seed()
    v = db.one("""select v.* from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    assert "body_images" in v["output_schema"]["properties"] and v["version_no"] == 100
    assert db.val("""select count(*) from agent_versions v join agents a on a.id = v.agent_id
                     where a.key = 'designer' and v.change_note like 'Slike u tekstu%%'""") == 1


def test_owner_removes_a_photo_and_upload_keeps_text_photos():
    aid = _article("moda")
    h.design(aid, move_state=False)
    from app.security import hash_password
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-img@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"})
    hdr = {"Authorization": f"Bearer {r.json()['token']}"}
    d = c.get(f"/api/articles/{aid}", headers=hdr).json()
    assert sum(1 for p in d["body_parts"] if "asset" in p) == 3
    first = next(p["asset"] for p in d["body_parts"] if "asset" in p)
    assert c.post(f"/api/articles/{aid}/assets/{first['id']}/remove", headers=hdr).status_code == 200
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 2
    feat = db.val("select id from visual_assets where article_id = %s and active and is_primary", [aid])
    assert c.post(f"/api/articles/{aid}/assets/{feat}/remove", headers=hdr).status_code == 404   # featured is replaced, not removed
    up = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _jpeg(), "image/jpeg")})
    assert up.status_code == 200, up.text
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 2
