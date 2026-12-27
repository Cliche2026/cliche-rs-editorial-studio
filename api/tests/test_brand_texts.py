"""Owner 2026-12-15: most texts promote brands and their products, with links to the products. The writer finds product
pages with web search; the Studio opens every outside link and removes the ones that do not work."""
import httpx
import pytest

from app import db
from app.agents import providers, runtime
from app.agents.schemas import ARTICLE, TREND
from app.services import checks, products


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data
        self.text = str(data)

    def json(self):
        return self._d


BODY = """Uvod.

## Tri balzama

### [Dior Addict Lip Glow](https://www.dior.com/sr_rs/lip-glow)
Opis.

### [Izmišljen balzam](https://shop.example.com/ne-postoji)
Opis.

### [Zaštićena prodavnica](https://zasticena.example.com/proizvod?utm_source=x)
Opis.

Više u [arhivi](https://cliche.rs/lepota/stari-tekst/) i na [Vogue](https://www.vogue.com/article/balm).
"""


def fake(url):
    if "dior.com" in url:
        return True, "200"
    if "ne-postoji" in url:
        return False, "404"
    return None, "403"


def test_verify_keeps_working_links_and_removes_dead_and_media_links():
    prods = [{"brand": "Dior", "name": "Addict Lip Glow", "url": "https://www.dior.com/sr_rs/lip-glow", "price": "4.990 RSD"},
             {"brand": "X", "name": "Izmišljen balzam", "url": "https://shop.example.com/ne-postoji"}]
    body, out, kept, notes = products.verify(BODY, prods, keep=set(), found={"https://zasticena.example.com/proizvod"},
                                             media={"vogue.com"}, checker=fake)
    assert "[Dior Addict Lip Glow](https://www.dior.com/sr_rs/lip-glow)" in body
    assert "### Izmišljen balzam" in body and "ne-postoji" not in body                 # 404: link removed, words stay
    assert "[Zaštićena prodavnica](https://zasticena" in body                         # shop refuses robots, but search found it
    assert "[arhivi](https://cliche.rs/lepota/stari-tekst/)" in body                  # own site never touched
    assert "vogue.com" not in body and "na Vogue." in body                            # media site is not a shop
    assert out[0]["link_ok"] is True and out[0]["price"] == "4.990 RSD"
    assert "url" not in out[1] and out[1]["link_ok"] is False
    assert len(notes) == 3 and "https://www.dior.com/sr_rs/lip-glow" in kept


def test_unknown_shop_page_not_found_by_search_is_removed():
    body, _, kept, notes = products.verify("[A](https://zasticena.example.com/b)", [], keep=set(), found=set(),
                                           media=set(), checker=fake)
    assert body == "A" and not kept and "pretraga je nije našla" in notes[0]


def test_qc_accepts_checked_product_links():
    v = {"body_md": "## H\n\n" + "reč " * 600 + "[Dior](https://www.dior.com/x)", "sources": [{"url": "https://a.rs/1"}],
         "extra": {"verified_links": ["https://www.dior.com/x"]}}
    unknown = next(c for c in checks.run(v, "article") if c["check"] == "unknown_links")
    assert unknown["ok"]
    v["extra"] = {}
    assert not next(c for c in checks.run(v, "article") if c["check"] == "unknown_links")["ok"]


def test_schemas_ask_for_products_and_brands():
    assert "products" in ARTICLE["required"]
    assert "brands" in TREND["properties"]["topics"]["items"]["properties"]


def test_openai_request_with_web_search_and_sources(monkeypatch):
    sent = []
    data = {"status": "completed", "usage": {"input_tokens": 50, "output_tokens": 30},
            "output": [{"type": "web_search_call", "action": {"sources": [{"type": "url", "url": "https://www.dior.com/x"}]}},
                       {"type": "web_search_call", "action": {}},
                       {"type": "message", "content": [{"type": "output_text", "text": '{"a": 1}',
                                                        "annotations": [{"type": "url_citation", "url": "https://shop.rs/y"}]}]}]}
    monkeypatch.setattr(httpx, "post", lambda url, json, **k: (sent.append(json), R(200, data))[1])
    c = providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-6.2-sol", None, 4000,
                                            web_search={"max_calls": 4, "country": "RS"})
    body = sent[0]
    assert body["tools"][0]["type"] == "web_search" and body["tools"][0]["user_location"]["country"] == "RS"
    assert body["max_tool_calls"] == 4 and body["include"] == ["web_search_call.action.sources"]
    assert c.raw["web_search_calls"] == 2 and c.raw["web_sources"] == ["https://www.dior.com/x", "https://shop.rs/y"]

    # a model without web search: retried once without the tool, the text is still written
    calls = []

    def post(url, json, **k):
        calls.append(dict(json))
        if "tools" in json:
            return R(400, {"error": {"message": "Tool 'web_search' is not supported with this model."}})
        return R(200, {"status": "completed", "output_text": '{"a": 1}', "usage": {}})
    monkeypatch.setattr(httpx, "post", post)
    providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-6.2-sol", None, 100, web_search={"max_calls": 2})
    assert len(calls) == 2 and "tools" not in calls[1] and "include" not in calls[1]


def test_web_search_cost_is_counted():
    assert runtime.web_search_usd(5) == pytest.approx(0.05)
    db.exec("update settings set value = value || '{\"web_search_usd_per_call\": 0.02}'::jsonb where key = 'budget'")
    try:
        assert runtime.web_search_usd(3) == pytest.approx(0.06)
    finally:
        db.exec("update settings set value = value - 'web_search_usd_per_call' where key = 'budget'")


def test_writer_settings_and_budget_defaults():
    prod = db.setting("production", {})
    assert prod.get("writer_web_search") is True and int(prod.get("writer_max_searches")) == 8
    assert float(db.val("select monthly_budget_eur from agents where key = 'content_writer'")) == 11   # owner 2026-12-15: limit stays 11 EUR


def test_writer_checks_links_and_keeps_products(monkeypatch):
    from app.agents import handlers as h
    out = {"headline": "Tri balzama za zimu", "subtitle": "s", "intro": "i", "body_md": BODY, "tags": [],
           "seo_title": "t", "meta_description": "m", "slug": "tri-balzama", "visual_brief": "v", "social_angle": "a",
           "sources": [{"url": "https://www.dior.com/sr_rs/lip-glow", "title": "Dior"}, {"url": "https://izmisljeno.rs"}],
           "products": [{"brand": "Dior", "name": "Addict Lip Glow", "url": "https://www.dior.com/sr_rs/lip-glow"}],
           "_web": {"searches": 3, "sources": ["https://www.dior.com/sr_rs/lip-glow", "https://zasticena.example.com/proizvod"]}}
    seen = {}
    a = db.one("select id, active_version_id from agents where key = 'content_writer'")
    run_id = str(db.one("""insert into agent_runs(agent_id, version_id, trigger, status, provider, model)
                           values (%s, %s, 'test', 'succeeded', 'openai', 'gpt-6.2-sol') returning id""",
                        [a["id"], a["active_version_id"]])["id"])

    def fake_run(key, **kw):
        seen.update(kw)
        return runtime.RunResult(run_id, out, False, 0.1, "openai", "gpt-6.2-sol")
    monkeypatch.setattr(h, "run_agent", fake_run)
    # links are opened through products.open_link (it also gives the page to read); same answers as before
    monkeypatch.setattr(products, "open_link", lambda url, limit=0, stats=None, **kw: products._as_result(fake(url), url))
    monkeypatch.setattr(h.images, "media_hosts", lambda: {"vogue.com"})
    tk = db.one("""insert into tasks(agent_key, kind, brief, priority, assigned_by, due_at)
                   values ('content_writer', 'article', '{"brief": "balzami"}', 1, 'owner', now()) returning id""")
    r = h.write_article(str(tk["id"]))
    assert seen["web_search"]["max_calls"] == 8 and seen["task"]["web_search"] is True
    v = db.one("""select body_md, sources, extra from article_versions where article_id = %s""", [r["article_id"]])
    assert "ne-postoji" not in v["body_md"] and "vogue.com" not in v["body_md"]
    assert [s["url"] for s in v["sources"]] == ["https://www.dior.com/sr_rs/lip-glow"]   # found by search; invented one dropped
    assert v["extra"]["products"][0]["link_ok"] is True and v["extra"]["web_searches"] == 3
    assert "https://www.dior.com/sr_rs/lip-glow" in v["extra"]["verified_links"]


def test_each_product_gets_its_own_photo_place():
    from app.agents import handlers as h
    v = {"extra": {"products": [
        {"brand": "Lancôme", "name": "Lash Idôle", "url": "https://www.lancome.rs/lash-idole", "link_ok": True},
        {"brand": "Dior", "name": "Diorshow Iconic Overcurl", "url": "https://www.dior.com/overcurl", "link_ok": True},
        {"brand": "Chanel", "name": "Le Volume", "url": "https://www.chanel.com/le-volume", "link_ok": False},
        {"brand": "YSL", "name": "Lash Clash"}]}}
    heads = ["Zašto maskara", "Lancôme Lash Idôle", "Dior Diorshow Iconic Overcurl", "Chanel Le Volume", "YSL Lash Clash"]
    slots = h._product_slots(v, heads)
    # owner 2026-12-17: a product without a working link keeps its place; Nina looks for official fallbacks
    assert [(s["after_heading"], s["page"]) for s in slots] == [
        ("Lancôme Lash Idôle", "https://www.lancome.rs/lash-idole"), ("Dior Diorshow Iconic Overcurl", "https://www.dior.com/overcurl"),
        ("Chanel Le Volume", "https://www.chanel.com/le-volume"), ("YSL Lash Clash", None)]
    assert all(s["source"] == "product" for s in slots)


def test_product_photos_never_from_media_sites():
    from app.services import images
    found, problems = images.product_candidates("https://www.vogue.com/article/x")
    assert found == [] and "medijski" in problems[0]


def test_text_length_follows_style_guide_400_550_words():
    def length(n, link=""):
        v = {"body_md": "## H\n\n" + "reč " * n + link, "sources": [{"url": "https://a.rs/1"}]}
        return next(c for c in checks.run(v, "article") if c["check"] == "length")["ok"]
    assert length(450) and not length(250) and not length(750)
    # a long product link must not count as words
    assert length(540, "[Dior](https://www.dior.com/sr_rs/products/very-long-product-path-with-many-words-in-it)")


def test_no_credits_makes_work_wait_not_fail(monkeypatch):
    """OpenAI 429 'no credits': the task stays in the queue and one clear notice is sent (owner 2026-12-16)."""
    from app.agents import handlers as h
    from app.services import pipeline

    def no_credits(*a, **k):
        raise providers.QuotaExhausted("openai 429: You have no credits remaining.")
    monkeypatch.setattr(providers.MockProvider, "complete", no_credits)
    tk = db.one("""insert into tasks(agent_key, kind, brief, priority, assigned_by, due_at)
                   values ('content_writer', 'article', '{"brief": "x"}', 1, 'owner', now() - interval '30 days') returning id""")
    out = pipeline.run_tasks(limit=1)
    assert out[0].get("skipped") and "kredita" in out[0]["skipped"]
    t = db.one("select status, attempts from tasks where id = %s", [tk["id"]])
    assert t["status"] == "pending" and t["attempts"] == 0
    assert db.val("select count(*) from notifications where title = 'OpenAI nalog nema kredita'") == 1
    pipeline.run_tasks(limit=1)
    assert db.val("select count(*) from notifications where title = 'OpenAI nalog nema kredita'") == 1   # once, not per call
    db.exec("update tasks set status = 'cancelled' where id = %s", [tk["id"]])


def test_openai_429_without_credits_is_recognised(monkeypatch):
    monkeypatch.setattr(httpx, "post", lambda url, json, **k: R(429, {"error": {
        "message": "You have no credits remaining. Add credits to continue.", "code": "insufficient_quota"}}))
    with pytest.raises(providers.QuotaExhausted):
        providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-6.2-sol", None, 100)
    monkeypatch.setattr(httpx, "post", lambda url, json, **k: R(429, {"error": {"message": "Rate limit reached"}}))
    with pytest.raises(providers.ProviderError) as e:
        providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-6.2-sol", None, 100)
    assert not isinstance(e.value, providers.QuotaExhausted)


def test_quota_cooldown_blocks_all_live_openai_agents_until_single_probe():
    from datetime import datetime, timedelta, timezone
    from app.agents import runtime
    db.exec("delete from settings where key = %s", [runtime.QUOTA_SETTING])
    try:
        assert runtime._quota_probe("openai") is None
        runtime._quota_exhausted()
        with pytest.raises(runtime.NoCredits):
            runtime._quota_probe("openai")
        assert runtime._quota_probe("mock") is None
        assert runtime._quota_probe("anthropic") is None
        db.set_setting(runtime.QUOTA_SETTING, (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
        lease = runtime._quota_probe("openai")
        assert lease
        with pytest.raises(runtime.NoCredits):
            runtime._quota_probe("openai")
        runtime._quota_recovered(lease)
        assert runtime._quota_probe("openai") is None
    finally:
        db.exec("delete from settings where key = %s", [runtime.QUOTA_SETTING])


def test_paused_horoscope_and_blocked_task_do_not_monopolize_batch(monkeypatch):
    from app.agents import handlers as h, runtime
    from app.services import pipeline
    ag = db.one("select status from agents where key = 'horoscope'")
    task_ids = []
    calls = []
    def no_credits(period, day, *, task_id, **kwargs):
        calls.append(task_id)
        raise runtime.NoCredits("OpenAI nalog nema kredita")
    monkeypatch.setattr(h, "produce_horoscope", no_credits)
    try:
        db.exec("update agents set status = 'enabled' where key = 'horoscope'")
        for day in ("2040-01-02", "2040-01-09"):
            task_ids.append(str(db.val("""insert into tasks(agent_key, kind, brief, priority, due_at)
                values ('horoscope', 'horoscope_weekly', %s, 1, '1900-01-01') returning id""",
                [{"date": day}])))
        pipeline.run_tasks(limit=2, kinds=("horoscope_weekly",))
        assert set(calls) == set(task_ids)
        assert len(calls) == 2
        for tid in task_ids:
            assert db.one("select status, attempts from tasks where id = %s", [tid]) == {"status": "pending", "attempts": 0}
        calls.clear()
        db.exec("update agents set status = 'paused' where key = 'horoscope'")
        pipeline.run_tasks(limit=6, kinds=("horoscope_weekly",))
        assert not calls
    finally:
        db.exec("update agents set status = %s where key = 'horoscope'", [ag["status"]])
        db.exec("update tasks set status = 'cancelled' where id = any(%s::uuid[])", [task_ids])


def test_ai_image_uses_same_openai_credit_cooldown(monkeypatch):
    from app.agents import handlers as h, runtime
    from app.services import budget
    try:
        runtime._quota_exhausted()
        monkeypatch.setattr(h, "resolve_provider", lambda provider: ("openai", False))
        def should_not_reserve(*args, **kwargs):
            pytest.fail("A blocked image must not reach pricing, reservation, or the provider")
        monkeypatch.setattr(budget, "price_for", should_not_reserve)
        assert h._ai_image("test", "not-a-run") == (None, None)
    finally:
        db.exec("delete from settings where key = %s", [runtime.QUOTA_SETTING])
