"""Owner's request 2026-12-14: the weekly horoscope is humorous, themed on what is current on cliche.rs, with humorous
AI visuals (animals, illustrations or people, rotated); social posts use the approved Cliché masters."""
import io
import itertools
from datetime import date, timedelta

import pytest
from PIL import Image
from psycopg.types.json import Jsonb

from app import db
from app.agents import handlers as h
from app.services import checks, renderer, storage

_week = itertools.count()


def _monday() -> date:
    """A day in the coming week (site topics are read relative to it); produce_horoscope is called with force=True."""
    return date.today() + timedelta(days=1 + next(_week) % 6)


@pytest.fixture(scope="module", autouse=True)
def _leave_no_trace():
    """Horoscopes made here leave the pipeline and their runs don't use up today's limits of the tests that follow."""
    start = db.val("select now()")
    yield
    db.exec("""update articles set state = 'rejected' where kind = 'horoscope' and created_at >= %s
               and state in ('writing', 'qc_review', 'revision', 'visuals', 'social_prep', 'awaiting_approval')""", [start])
    db.exec("update agent_runs set created_at = created_at - interval '1 day' where created_at >= %s", [start])


@pytest.fixture(autouse=True)
def _limits():
    """Many horoscopes in one day: lift the daily AI and task limits, then put them back."""
    before = db.setting("production", {})
    limits = db.all("select key, daily_task_limit from agents")
    db.exec("update settings set value = value || '{\"ai_images_per_day\": 1000}'::jsonb where key = 'production'")
    db.exec("update agents set daily_task_limit = 1000")
    yield
    db.exec("update settings set value = %s where key = 'production'", [Jsonb(before)])
    for r in limits:
        db.exec("update agents set daily_task_limit = %s where key = %s", [r["daily_task_limit"], r["key"]])


@pytest.fixture
def site_post():
    url = f"https://cliche.rs/prvi-sastanak-{next(_week)}/"
    db.exec("""insert into wp_archive(title, url, categories, published_at, is_simulated)
               values ('Prvi sastanak: šta obući', %s, '{lifestyle}', now(), false)""", [url])
    db.exec("""insert into analytics_metrics(source, metric, dimension, dimension_value, date, value, is_simulated)
               values ('ga4', 'pageviews', 'page', %s, current_date, 900, false)
               on conflict do nothing""", [url.removeprefix("https://cliche.rs")])
    yield url
    db.exec("delete from analytics_metrics where dimension_value = %s", [url.removeprefix("https://cliche.rs")])
    db.exec("delete from wp_archive where url = %s", [url])


def _version(aid: str) -> dict:
    return db.one("select v.* from articles a join article_versions v on v.id = a.current_version_id where a.id = %s", [aid])


def test_weekly_is_humorous_themed_on_site_topics(site_post):
    day = _monday()
    out = h.produce_horoscope("weekly", day, force=True)
    v = _version(out["article_id"])
    th = v["extra"]["theme"]
    # the theme plays on what is read on cliche.rs, and links to it
    assert th["format"] == "spotlight" and th["site_topic"] == "Prvi sastanak: šta obući" and th["related_url"] == site_post
    run = db.one("select input from agent_runs where id = %s", [out["run_id"]])
    assert run["input"]["task"]["format"].startswith("šaljivi") and run["input"]["external_count"] >= 2
    body = v["body_md"]
    assert "## Novo upoznavanje" in body and "### Ovan: Neko novi u kadru" in body and "## Svih 12 znakova ove nedelje" in body
    assert body.count("**Novo upoznavanje:**") == 12 and f"]({site_post})" in body
    assert v["headline"].endswith("Ova tri znaka ove nedelje čeka novo upoznavanje")
    by = {c["check"]: c for c in checks.run({**v, "sources": []}, "horoscope")}
    assert by["all_signs"]["ok"] and by["disclaimer"]["ok"] and by["risky_advice"]["ok"]
    # daily keeps the elegant format
    d = h.produce_horoscope("daily", day, force=True)
    dv = _version(d["article_id"])
    assert "theme" not in dv["extra"] and "**Ljubav:**" in dv["body_md"]


def test_visual_style_rotates_week_to_week():
    first = h.produce_horoscope("weekly", _monday(), force=True)
    assert _version(first["article_id"])["extra"]["visual_style"] == "zivotinje"
    second = h.produce_horoscope("weekly", _monday(), force=True)
    task = db.one("select input from agent_runs where id = %s", [second["run_id"]])["input"]["task"]
    assert task["visual_style_suggestion"] == "ilustracija" and task["recent_weekly"][0]["style"] == "zivotinje"


def test_clean_weekly_keeps_known_links_and_at_most_three_sign_images():
    signs = {k: {} for k in ("ovan", "bik", "rak", "lav", "vaga")}
    o = {"theme": {"title": "T", "format": "all_signs", "site_topic": "x", "related_url": "https://zla.example.com/"},
         "signs": signs, "visual_style": "nepoznat",
         "spotlight": [{"sign": "ovan", "title": "a", "text": "b"}, {"sign": "zmaj", "title": "a", "text": "b"}],
         "visuals": [{"slot": "sign", "sign": k, "image_prompt": "p", "caption": "c", "alt_text": "a"} for k in
                     ("ovan", "ovan", "bik", "rak", "lav", "vaga")]}
    c = h._clean_weekly(o, [{"url": "https://cliche.rs/a/"}])
    assert "related_url" not in c["theme"] and [s["sign"] for s in c["spotlight"]] == ["ovan"]
    assert c["visuals"][0]["slot"] == "cover" and [x["sign"] for x in c["visuals"][1:]] == ["bik", "rak"]
    assert len(c["visuals"]) == 3 and c["visual_style"] == "zivotinje"


def test_weekly_visuals_web_and_cliche_carousel():
    out = h.produce_horoscope("weekly", _monday(), force=True)
    aid = out["article_id"]
    h.design(aid, move_state=False)
    feat = db.one("select * from visual_assets where article_id = %s and active and is_primary", [aid])
    inline = db.all("select * from visual_assets where article_id = %s and active and format = 'web_inline' order by sort", [aid])
    assert feat and len(inline) == 3
    # each sign image closes that sign's spotlight section, with its meme caption under it
    assert [r["placement"] for r in inline] == ["Ovan: Neko novi u kadru", "Vaga: Neko novi u kadru", "Ribe: Neko novi u kadru"]
    assert all("prvom sastanku" in r["caption"] for r in inline)
    assert all(storage.resolve(f"assets/{aid}/sign-{k}.png") for k in ("ovan", "vaga", "ribe"))
    # The simulated Nina output is a test placeholder, not a publishable photo.
    # Install two distinct stored photo fixtures, as after an owner upload.
    for i, fmt in enumerate(("web_featured", "web_inline")):
        buf = io.BytesIO()
        Image.new("RGB", (1600, 1000), (20 + i * 80, 80, 150)).save(buf, "JPEG")
        path, digest = storage.save(f"assets/{aid}/approved-{i}.jpg", buf.getvalue())
        if i == 0:
            db.exec("update visual_assets set active = false where article_id = %s and format = 'web_featured'", [aid])
            h.save_social_photo(aid, buf.getvalue(), "owner_upload")
        db.exec("""insert into visual_assets(article_id, format, width, height, storage_path, mime, origin,
                   credit, content_hash, is_primary) values (%s,%s,1600,1000,%s,'image/jpeg','ai_generated','Cliché',%s,%s)""",
                [aid, fmt, path, digest, i == 0])
    for s in ("qc_review", "visuals", "social_prep"):
        db.exec("update articles set state = %s where id = %s", [s, aid])
    h.prepare_social(aid)
    sp = db.one("select * from social_posts where article_id = %s and channel = 'instagram_carousel' and state = 'awaiting_approval'", [aid])
    assets = db.all("select a.* from unnest(%s::uuid[]) with ordinality u(id, ord) join visual_assets a on a.id = u.id order by u.ord",
                    [sp["asset_ids"]])
    assert len(assets) == len(sp["slides"]) == 3
    assert all(a["format"] == "ig_carousel" for a in assets)
    assert sp["slides"][0]["title"] == _version(aid)["headline"].replace("[TEST] ", "")
    story = db.one("select * from social_posts where article_id = %s and channel = 'instagram_story' and state = 'awaiting_approval'", [aid])
    assert len(story["asset_ids"]) == len(story["slides"]) == 1
    visual = db.one("select * from visual_assets where id = %s", [story["asset_ids"][0]])
    assert visual["render_report"]["input"]["template"] == "ig_story"
    assert visual["render_report"]["input"]["photos"]["IMAGE"]
    run = db.one("select input from agent_runs where id = %s", [sp["run_id"]])
    assert run["input"]["task"]["article"]["ton"].startswith("šaljiv")


def test_meme_card_puts_the_caption_above_the_photo():
    tpl = db.one("select * from design_templates where key = 'horoscope_meme'")
    photo = io.BytesIO()
    Image.new("RGB", (1024, 1024), (20, 120, 200)).save(photo, "PNG")
    png = renderer.render(tpl, {"kicker": "OVAN", "title": "Ovan na prvom sastanku: savršen, kasni 40 minuta", "palette": "blush"},
                          photo.getvalue())
    img = Image.open(io.BytesIO(png)).convert("RGB")
    assert img.size == (1080, 1350)
    assert img.getpixel((10, 10)) == renderer._hex(renderer.PALETTES["blush"]["bg"])   # text panel on top
    assert img.getpixel((540, 1200)) == (20, 120, 200)                                  # photo below


def test_revised_weekly_keeps_the_humorous_format():
    out = h.produce_horoscope("weekly", _monday(), force=True)
    aid = out["article_id"]
    for s in ("qc_review", "revision"):
        db.exec("update articles set state = %s where id = %s", [s, aid])
    h.revise_horoscope(aid)
    v = _version(aid)
    assert v["change_note"] == "Revizija" and v["extra"]["theme"]["title"] == "Novo upoznavanje"
    assert "## Svih 12 znakova ove nedelje" in v["body_md"] and len(v["extra"]["visuals"]) == 4
