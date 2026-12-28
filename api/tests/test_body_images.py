"""Owner's request 2026-12-12: featured image + 1–3 photos in the text (fashion: up to 3), larger images, and photos
from a brand's own site / Instagram, always credited and marked as third-party for the owner."""
import io

import psycopg
from psycopg.types.json import Jsonb
import pytest
from photo_fixtures import scene_jpeg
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
    return scene_jpeg(w, h, color)   # a photograph, not a flat packshot background (Nina V10)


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


def test_other_categories_get_at_least_three_photos_in_all():
    aid = _article("zdravlje" if db.val("select 1 from categories where slug = 'zdravlje'") else "lifestyle")
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 2
    assert db.val("select count(*) from visual_assets where article_id = %s and active and is_primary", [aid]) == 1


def _brand_setup(monkeypatch, pages: dict, plan: dict):
    from app.agents import mock
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(images, "page_candidates", lambda url, brand=False, follow=None: [dict(x) for x in pages.get(url, [])])
    monkeypatch.setattr(images, "download_image", lambda url: (_jpeg(), 1400, 900))
    orig = mock.GENERATORS["designer"]
    monkeypatch.setitem(mock.GENERATORS, "designer", lambda ctx: orig(ctx) if ctx.get("pick") else plan)


def _c(url, page, publisher, kind="image"):
    return {"kind": kind, "image_url": url, "page_url": page, "host": page.split("/")[2], "publisher": publisher,
            "page_title": "", "alt": "", "width": 1600, "brand_page": True}


PLAN = {"overlay_title": "Mediteranski šik", "kicker": "MODA", "alt_text": "x", "palette": "ivory", "use_ai_image": False,
        "featured_photo": {"source": "brand"}, "brand_pages": ["https://brend.example.com/press", "https://www.vogue.com/x"],
        "body_images": [
            {"after_heading": "Laneni prsluk kao osnova", "source": "brand", "alt_text": "Kampanja brenda", "caption": "Lan"},
            {"after_heading": "Suknja sa printom keramike", "source": "brand", "alt_text": "Suknja"},
            {"after_heading": "Ceger od rafije", "source": "instagram", "alt_text": "Ceger"}]}


def test_brand_photos_are_credited_marked_and_previewed(monkeypatch):
    aid = _article("moda", [{"url": "https://www.elle.com/clanak", "title": "Izvor"}])
    page = "https://brend.example.com/press"
    _brand_setup(monkeypatch, {page: [_c("https://brend.example.com/a.jpg", page, "Brend"),
                                      _c("https://brend.example.com/b.jpg", page, "Brend"),
                                      _c("https://cdn.gettyimages.com/c.jpg", page, "Brend"),
                                      _c("https://www.instagram.com/p/ABCDE123/", page, "Brend", "instagram")],
                               "https://www.vogue.com/x": [_c("https://www.vogue.com/v.jpg", "https://www.vogue.com/x", "Vogue")]}, PLAN)
    out = h.design(aid, move_state=False)
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    rows = db.all("select * from visual_assets where article_id = %s and active and not is_primary order by sort", [aid])
    assert feat["third_party"] and feat["credit"] == "Foto: Brend" and feat["source_url"] == "https://brend.example.com/a.jpg"
    assert [r["format"] for r in rows] == ["web_inline", "web_inline", "web_embed"]
    assert rows[0]["source_url"] == "https://brend.example.com/b.jpg" and rows[0]["origin"] == "source_image"
    assert rows[0]["credit"] == "Foto: Brend" and "Tuđa fotografija" in rows[0]["license"]
    # no media site, no agency photo: Vogue's page and the Getty-hosted photo were never used; the second brand slot
    # found nothing else, so it fell back to AI (test photo)
    used = {r["source_url"] for r in rows} | {feat["source_url"]}
    assert not any(u and ("vogue" in u or "getty" in u) for u in used)
    assert not rows[1]["third_party"]
    assert rows[2]["origin"] == "instagram_embed" and rows[2]["source_url"] == "https://www.instagram.com/p/ABCDE123/"
    assert storage.resolve(f"assets/{aid}/photo.png") is None   # a brand photo is not reused on social cards
    spec = db.val("select design_spec from articles where id = %s", [aid])
    assert any("vogue.com" in p for p in spec["image_research_problems"])
    # the Designer looked at previews in a second call (plan + pick)
    assert db.val("""select count(*) from agent_runs where input->'task'->>'korak' = 'izbor_fotografija'
                     and created_at > now() - interval '1 minute'""") >= 1
    with pytest.raises(psycopg.errors.RaiseException):
        db.exec("update visual_assets set caption = 'drugo' where id = %s", [rows[0]["id"]])
    assert out["inline_asset_ids"]

    # what WordPress receives: photos at the end of their sections, linked source, Instagram's embed markup
    assets = [{"id": str(r["id"]), "format": r["format"], "alt": r["alt_text"], "credit": r["credit"], "caption": r["caption"],
               "placement": r["placement"], "sort": r["sort"], "source_url": r["source_url"],
               "source_page_url": r["source_page_url"], "third_party": r["third_party"]} for r in rows]
    html = wp.compose_html(BODY, assets, {assets[0]["id"]: {"id": 11, "source_url": "https://cliche.rs/a.jpg"},
                                          assets[1]["id"]: {"id": 12, "source_url": "https://cliche.rs/b.jpg"}})
    assert html.index("https://cliche.rs/a.jpg") < html.index("Suknja sa printom") < html.index("https://cliche.rs/b.jpg") < html.index("Ceger od rafije")
    assert '<figcaption>Lan · <a href="https://brend.example.com/press"' in html and "Foto: Brend</a>" in html
    assert 'class="instagram-media" data-instgrm-permalink="https://www.instagram.com/p/ABCDE123/"' in html
    assert "<script" not in html


def test_unreadable_photos_are_skipped_and_missing_ones_reported(monkeypatch):
    aid = _article("moda")
    page = "https://brend.example.com/press"
    _brand_setup(monkeypatch, {page: [_c("https://brend.example.com/mala.jpg", page, "Brend")]},
                 {**PLAN, "featured_photo": {"source": "none"}, "brand_pages": [page]})

    def bad(url):
        raise images.ImageRejected("slika je premala (300x200)")
    monkeypatch.setattr(images, "download_image", bad)
    monkeypatch.setattr(h, "_ai_ok", lambda level: False)
    h.design(aid, move_state=False)
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 0
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    assert note and "nije napravljena" in note


def test_free_library_photos_credit_the_author(monkeypatch):
    aid = _article("moda")
    plan = {**PLAN, "featured_photo": {"source": "stock", "stock_query": "wet street shoes"}, "brand_pages": [],
            "body_images": [{"after_heading": "Laneni prsluk kao osnova", "source": "stock", "stock_query": "linen vest",
                             "alt_text": "Lan", "image_prompt": "linen"}]}
    _brand_setup(monkeypatch, {}, plan)
    monkeypatch.setattr(h, "_stock", lambda: ("pixabay", "kljuc"))
    calls = []

    def search(provider, q, key):
        calls.append((provider, q))
        return [{"kind": "image", "stock": "pixabay", "image_url": f"https://pixabay.com/get/{q}-{i}_1280.jpg",
                 "preview_url": f"https://pixabay.com/get/{q}-{i}_640.jpg", "page_url": f"https://pixabay.com/photos/{q}-{i}/",
                 "host": "pixabay.com", "publisher": "ana_foto / Pixabay", "alt": "", "width": 4000, "brand_page": False}
                for i in range(2)]
    monkeypatch.setattr(images, "stock_search", search)
    monkeypatch.setattr(images, "fetch_preview", lambda url: images.thumbnail(_jpeg()))
    h.design(aid, move_state=False)
    assert calls == [("pixabay", "wet street shoes"), ("pixabay", "linen vest")]
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    row, added = db.all("select * from visual_assets where article_id = %s and active and format = 'web_inline' order by sort", [aid])
    assert added["placement"] == "Suknja sa printom keramike" and not added["third_party"]   # 2nd photo added (owner 2026-12-14)
    assert feat["credit"] == "Foto: ana_foto / Pixabay" and feat["source_page_url"] == "https://pixabay.com/photos/wet street shoes-0/"
    assert row["origin"] == "stock_photo" and row["credit"] == "Foto: ana_foto / Pixabay"
    assert "Pixabay licenca" in row["license"] and "preuzeta na naš server" in row["license"]
    assert storage.read(row["storage_path"])[:2] == b"\xff\xd8"   # our own copy, never a hotlink


def test_pixabay_search_is_cached_24h_and_uses_large_images(monkeypatch):
    import httpx
    hits = {"hits": [{"largeImageURL": "https://pixabay.com/get/a_1280.jpg", "webformatURL": "https://pixabay.com/get/a_640.jpg",
                      "pageURL": "https://pixabay.com/photos/a-1/", "user": "marko", "user_id": 7, "imageWidth": 5000, "tags": "street, rain"},
                     {"largeImageURL": "https://pixabay.com/get/b_1280.jpg", "pageURL": "https://pixabay.com/photos/b-2/",
                      "user": "x", "user_id": 8, "imageWidth": 600}]}
    n = []

    class R:
        status_code = 200
        def json(self):
            return hits
    monkeypatch.setattr(httpx, "get", lambda url, params, **k: (n.append(params), R())[1])
    q = f"rain street {id(n)}"
    a = images.pixabay_search(q, "kljuc")
    b = images.pixabay_search(q, "kljuc")
    assert len(n) == 1 and n[0]["key"] == "kljuc" and n[0]["safesearch"] == "true"   # second search served from cache
    assert a == b and len(a) == 1   # the 600 px photo is too small
    assert a[0]["image_url"].endswith("_1280.jpg") and a[0]["publisher"] == "marko / Pixabay"


def test_ai_quality_low_in_text_medium_featured_and_cost_per_quality(monkeypatch):
    from app.agents import providers
    seen, models, prompts = [], [], []

    class Img(providers.MockProvider):
        def image(self, prompt, size="1024x1536", quality="medium", usage=None, model=None, **_):
            seen.append((size, quality))
            models.append(model)
            prompts.append(prompt)
            if usage is not None:
                usage.update({"input_tokens": 100, "output_tokens": 300})
            return super().image(prompt, size)
    monkeypatch.setattr(h, "resolve_provider", lambda p: ("openai", False))
    monkeypatch.setattr(h, "get_provider", lambda name: Img())
    monkeypatch.setattr(h, "_ai_ok", lambda level: True)
    monkeypatch.setattr(h, "_research_enabled", lambda: False)
    monkeypatch.setattr(h.budget, "reserve", lambda *a, **k: None)
    monkeypatch.setattr(h.budget, "settle", lambda *a, **k: None)
    ev = []   # captured, not written: no real-looking cost may stay in the shared test database
    monkeypatch.setattr(h.budget, "record_cost", lambda **k: ev.append(k) if k.get("kind") == "image" else None)
    aid = _article("moda")
    h.design(aid, move_state=False)
    # owner 2026-12-24: the portal cover is the photo over the whole 16:9 frame, so the AI cover is landscape
    assert seen[0] == ("1536x1024", "medium") and set(seen[1:]) == {("1536x1024", "low")}
    assert {e["model"] for e in ev} == {"gpt-image-2.6-sunburst:medium", "gpt-image-2.6-flare:low"}
    low = next(e for e in ev if e["model"] == "gpt-image-2.6-flare:low")
    # charged at the tokens OpenAI reported (100 in x $5 + 300 out x $30 per 1M), not at the per-image estimate
    assert 0 < low["cost"] < low["est"] and low["units"]["output_tokens"] == 300
    assert models[0] == "gpt-image-2.6-sunburst" and set(models[1:]) == {"gpt-image-2.6-flare"}
    # the Designer's scene plus the Cliché look: palette light, framing for the card, no text or logos
    assert "Square composition" in prompts[0] and "Landscape composition" in prompts[1]
    assert all("no text" in p and "Cliché" in p for p in prompts)


def test_media_pages_are_never_used():
    assert images.is_media("https://www.vogue.com/article/x") and images.is_media("https://zena.blic.rs/x")
    assert not images.is_media("https://www.zara.com/rs/press")
    cands, problems = images.gather_candidates(["https://www.elle.com/a", "https://www.instagram.com/brend/"])
    assert cands == [] and len(problems) == 2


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
    assert "body_images" in v["output_schema"]["properties"] and "3–4 slike" in v["instructions"]
    assert "visual_style" in v["output_schema"]["properties"]["featured_photo"]["properties"]
    db.exec("""insert into agent_versions(agent_id, version_no, instructions, provider, model, output_schema, change_note)
               select a.id, 99, 'staro', v.provider, v.model, '{"type":"object"}', 'test: stara verzija'
               from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    db.exec("update agents set active_version_id = (select id from agent_versions where change_note = 'test: stara verzija') where key = 'designer'")
    # an existing server that never had these upgrades: none of them is recorded as applied there
    db.exec("delete from settings where key = 'agent_upgrades_applied'")
    seed()   # existing server with an old designer: upgraded once, model settings kept
    seed()
    v = db.one("""select v.* from agents a join agent_versions v on v.id = a.active_version_id where a.key = 'designer'""")
    assert "body_images" in v["output_schema"]["properties"] and v["version_no"] == 100 and "image_prompt" in v["instructions"]
    # PR "linkovi proizvoda" (owner 2026-12-19): the one new version carries the note of the LATEST designer upgrade (the
    # file it was made from); the older entries are recorded as applied without a version of their own
    from app.seed import AGENT_UPGRADES
    last = [n for k, n in AGENT_UPGRADES if k == "designer"][-1]
    assert db.val("""select count(*) from agent_versions v join agents a on a.id = v.agent_id
                     where a.key = 'designer' and v.change_note = %s""", [last]) == 1
    assert db.val("""select count(*) from agent_versions v join agents a on a.id = v.agent_id
                     where a.key = 'designer' and v.version_no > 99""") == 1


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
    up = c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _jpeg(1600, 900), "image/jpeg")})
    assert up.status_code == 200, up.text
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 2
