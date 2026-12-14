"""Owner's request 2026-12-14: professional photos, 3–4 per text. The Designer makes a photo itself (AI, Cliché house style)
when no fitting brand or free photo is found; brand photos also come from the brand's press, lookbook and campaign pages."""
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.agents import mock
from app.services import images

BODY = """Uvod.

## Prvi deo

Tekst.

## Drugi deo

Tekst.

## Treći deo

Tekst."""


@pytest.fixture(autouse=True)
def _production_settings():
    before = db.setting("production", {})
    yield
    db.exec("update settings set value = %s where key = 'production'", [Jsonb(before)])


def _article(category="moda") -> str:
    cat = db.val("select id from categories where slug = %s", [category])
    a = db.one("insert into articles(kind, title, category_id, state) values ('article', 'Test slike', %s, 'writing') returning id", [cat])
    db.exec("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title, meta_description, sources)
               values (%s, 0, 'agent', 'Test slike', %s, %s, 'SEO', 'Meta', '[]')""", [a["id"], BODY, "slike-" + str(a["id"])[:8]])
    return str(a["id"])


def _page(monkeypatch, pages: dict[str, bytes]):
    def get(url, accept, limit):
        if url not in pages:
            raise images.ImageRejected("404")
        return pages[url], "text/html", url
    monkeypatch.setattr(images, "_get", get)


def test_structured_data_and_picture_sources_are_read(monkeypatch):
    page = b"""<html><head><meta property="og:site_name" content="Brend">
    <script type="application/ld+json">{"@context": "https://schema.org", "@type": "Product", "name": "Haljina",
      "brand": {"@type": "Brand", "logo": "https://brend.example.com/logo-brand.png"},
      "image": ["https://cdn.brend.example.com/haljina-2000.jpg", {"@type": "ImageObject", "url": "/kampanja-2400.jpg"}]}</script>
    </head><body><picture><source type="image/webp" srcset="/look-1000.webp 1000w, /look-2000.webp 2000w">
    <img src="/look-400.jpg"></picture></body></html>"""
    _page(monkeypatch, {"https://brend.example.com/haljina": page})
    urls = [c["image_url"] for c in images.page_candidates("https://brend.example.com/haljina", brand=True)]
    assert "https://cdn.brend.example.com/haljina-2000.jpg" in urls and "https://brend.example.com/kampanja-2400.jpg" in urls
    assert "https://brend.example.com/look-2000.webp" in urls
    assert not any("logo" in u or "look-400" in u for u in urls)


def test_press_and_lookbook_pages_on_the_same_site_are_followed(monkeypatch):
    home = b"""<html><head><meta property="og:image" content="https://brend.example.com/home.jpg"></head><body>
    <a href="/sr/press/">Press</a> <a href="https://press.brend.example.com/lookbook-ss27">Lookbook</a>
    <a href="https://www.vogue.com/lookbook">Vogue</a> <a href="https://drugi.example.com/press">Drugi sajt</a>
    <a href="/press/katalog.pdf">PDF</a> <a href="/o-nama">O nama</a></body></html>"""
    press = b"""<html><head><meta property="og:image" content="https://brend.example.com/kampanja.jpg"></head></html>"""
    look = b"""<html><head><meta property="og:image" content="https://press.brend.example.com/look1.jpg"></head></html>"""
    _page(monkeypatch, {"https://brend.example.com/": home, "https://brend.example.com/sr/press/": press,
                        "https://press.brend.example.com/lookbook-ss27": look})
    cands, problems = images.gather_candidates(["https://brend.example.com/"])
    urls = [c["image_url"] for c in cands]
    assert urls == ["https://brend.example.com/home.jpg", "https://brend.example.com/kampanja.jpg",
                    "https://press.brend.example.com/look1.jpg"]
    assert [c["id"] for c in cands] == ["b1", "b2", "b3"] and problems == []


def test_press_links_stay_on_the_brand_site():
    links = ["/en/newsroom", "https://shop.brend.example.com/collections/leto", "https://elle.com/press",
             "/kolekcija-leto-2027", "/cart", "/press/media-kit.zip"]
    assert images.press_links(links, "https://www.brend.example.com/", limit=5) == [
        "https://www.brend.example.com/en/newsroom", "https://shop.brend.example.com/collections/leto",
        "https://www.brend.example.com/kolekcija-leto-2027"]


def test_ai_prompt_adds_the_cliche_look():
    p = images.ai_prompt("A linen waistcoat on a rattan chair, terrace in Kotor", palette="sage", style="still_life", role="featured")
    assert p.startswith("A linen waistcoat on a rattan chair, terrace in Kotor. Look:")
    assert "sage green" in p and "still-life" in p and "Square composition" in p
    assert "no text" in p and "logos" in p and "real person" in p
    # unknown palette/style fall back to the house default instead of failing
    assert "ivory" in images.ai_prompt("", palette="neon", style="3d")


def test_text_with_one_planned_photo_still_gets_two_in_the_text(monkeypatch):
    aid = _article("moda")
    orig = mock.GENERATORS["designer"]

    def plan(ctx):
        out = orig(ctx)
        if not ctx.get("pick"):
            out["body_images"] = out["body_images"][:1]
        return out
    monkeypatch.setitem(mock.GENERATORS, "designer", plan)
    h.design(aid, move_state=False)
    rows = db.all("select * from visual_assets where article_id = %s and active and format = 'web_inline' order by sort", [aid])
    assert [r["placement"] for r in rows] == ["Prvi deo", "Drugi deo"]   # the added photo closes a section that had none
    note = db.val("select meta->>'visual_note' from articles where id = %s", [aid])
    assert "dodato još 1" in note


def test_economy_budget_still_makes_photos_at_low_quality(monkeypatch):
    from app.agents import providers
    seen = []

    class Img(providers.MockProvider):
        def image(self, prompt, size="1536x1024", quality="medium", usage=None, model=None, **_):
            seen.append((model, quality))
            return super().image(prompt, size)
    real_status = h.budget.status
    monkeypatch.setattr(h.budget, "status", lambda conn=None: {**real_status(conn), "level": "economy"})
    monkeypatch.setattr(h, "get_provider", lambda name: Img())
    aid = _article("moda")
    h.design(aid, move_state=False)
    assert len(seen) == 4 and {q for _, q in seen} == {"low"}
    assert db.val("select count(*) from visual_assets where article_id = %s and active and format = 'web_inline'", [aid]) == 3
    assert h._ai_ok("critical") and h._ai_ok("economy") and not h._ai_ok("blocked")   # only a blocked budget stops AI (017)


def test_a_temporary_provider_error_is_retried_once(monkeypatch):
    from app.agents import providers
    calls = []

    class Flaky(providers.MockProvider):
        def image(self, prompt, size="1536x1024", **_):
            calls.append(1)
            if len(calls) == 1:
                raise providers.ProviderError("openai 503: busy", retryable=True)
            return super().image(prompt, size)
    monkeypatch.setattr(h, "get_provider", lambda name: Flaky())
    monkeypatch.setattr(h.time, "sleep", lambda s: None)
    monkeypatch.setattr(h.budget, "record_cost", lambda **k: None)
    data, _ = h._ai_image("scene", "00000000-0000-0000-0000-000000000000", model="gpt-image-2.6-flare", quality="low")
    assert data and len(calls) == 2


def test_migration_adds_prices_and_models():
    sql = (Path(__file__).resolve().parents[2] / "db" / "migrations" / "018_pro_images.sql").read_text()
    db.exec("update settings set value = value - 'ai_model_featured' - 'ai_model_inline' where key = 'production'")
    db.exec(sql)   # every statement in it can run twice
    p = db.setting("production", {})
    assert p["ai_model_featured"] == "gpt-image-2.6-sunburst" and p["ai_model_inline"] == "gpt-image-2.6-flare"
    assert "ai_images_per_day" not in p   # no daily cap since migration 017
    db.exec("update settings set value = value || '{\"ai_model_inline\": \"gpt-image-2.6-sunburst\"}'::jsonb where key = 'production'")
    db.exec(sql)
    p = db.setting("production", {})
    assert p["ai_model_inline"] == "gpt-image-2.6-sunburst"   # the owner's own value stays
    old = db.one("select daily_task_limit, monthly_budget_eur from agents where key = 'designer'")
    db.exec("update agents set daily_task_limit = 24, monthly_budget_eur = 4 where key = 'designer'")
    db.exec(sql)
    assert db.one("select daily_task_limit, monthly_budget_eur from agents where key = 'designer'") == {"daily_task_limit": 60, "monthly_budget_eur": 12}
    db.exec("update agents set daily_task_limit = 30, monthly_budget_eur = 6 where key = 'designer'")
    db.exec(sql)   # values the owner set stay
    assert db.one("select daily_task_limit, monthly_budget_eur from agents where key = 'designer'") == {"daily_task_limit": 30, "monthly_budget_eur": 6}
    db.exec("update agents set daily_task_limit = %s, monthly_budget_eur = %s where key = 'designer'", [old["daily_task_limit"], old["monthly_budget_eur"]])
    for m in ("gpt-image-2.6-sunburst", "gpt-image-2.6-flare"):
        assert all(db.val("select per_image_usd from model_prices where model = %s", [f"{m}:{q}"]) for q in ("low", "medium", "high"))
        assert db.val("select output_per_m_usd from model_prices where model = %s", [m]) == 30
    assert h._ai_model("inline") == "gpt-image-2.6-sunburst"
    db.exec("update settings set value = value || '{\"ai_model_inline\": \"dall-e-3\"}'::jsonb where key = 'production'")
    assert h._ai_model("inline") == "gpt-image-2.6-flare"   # only gpt-image models are accepted
