"""Owner 2026-12-14: social visuals in the look of his template review (burgundy/ivory, Playfair Display, real logo)."""
import io

from PIL import Image

from app import db, seed
from app.services import cliche_look, renderer


def _tpl(key: str) -> dict:
    return db.one("select * from design_templates where key = %s", [key])


def _photo(color=(110, 130, 150)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (1200, 1500), color).save(b, "PNG")
    return b.getvalue()


def _near(px, hex_):
    return all(abs(a - b) <= 6 for a, b in zip(px, cliche_look._rgb(hex_)))


def test_social_templates_use_the_new_look_drawn_by_the_studio():
    for key in seed.CLICHE_LOOK_KEYS:
        t = _tpl(key)
        assert t["layout"]["look"] == "cliche" and t["engine"] == "internal", key
    assert _tpl("web_featured")["layout"].get("look") is None   # the website photo is not a social card


def test_every_format_renders_at_its_size_without_overflow():
    cases = [
        ("ig_post", {"category": "Lepota", "title": "Kako da izabereš crveni ruž"}, True),
        ("sponsored_ig", {"category": "Lepota", "title": "X"}, True),
        ("ig_story", {"category": "Beograd", "title": "Nedelja u Skadarliji"}, True),
        ("ig_story", {"category": "Lifestyle", "title": "Dan bez plana", "body": "Ostavi telefon u torbi."}, False),
        ("ig_reel_cover", {"category": "Beograd", "title": "Pre gradske gužve"}, True),
        ("tiktok_photo", {"kicker": "LEPOTA", "title": "Crveni ruž na dva načina", "page": 1}, True),
        ("tiktok_photo", {"title": "Meka ivica", "body": "Utapkaj malo boje prstom na sredinu usana.", "page": 2}, True),
        ("fb_post", {"kicker": "MODA", "title": "Jedna haljina, tri izlaska"}, True),
        ("horoscope_ig", {"kicker": "HOROSKOP", "title": "Nedeljni horoskop", "page": 1, "total": 7}, False),
        ("horoscope_ig", {"kicker": "HOROSKOP", "title": "Ovan · Bik", "signs": ["ovan", "bik"],
                          "body": "OVAN: Jedan iskren razgovor.\n\nBIK: Daj sebi prostor.", "page": 2, "total": 7}, False),
        ("horoscope_story", {"category": "Horoskop", "title": "Mesečni horoskop za decembar"}, False),
    ]
    for key, content, with_photo in cases:
        t, report = _tpl(key), {}
        im = Image.open(io.BytesIO(renderer.render(t, content, _photo() if with_photo else None, report))).convert("RGB")
        assert im.size == (t["width"], t["height"]) and not report.get("overflow"), (key, content)


def test_panels_are_burgundy_and_ivory_and_feed_keeps_the_owners_rule():
    story = Image.open(io.BytesIO(renderer.render(_tpl("ig_story"), {"category": "Moda", "title": "Pet kaputa"}, _photo())))
    assert _near(story.convert("RGB").getpixel((40, int(story.height * 0.8))), cliche_look.IVORY)
    fb = Image.open(io.BytesIO(renderer.render(_tpl("fb_post"), {"kicker": "MODA", "title": "Haljina"}, _photo()))).convert("RGB")
    assert _near(fb.getpixel((10, 10)), cliche_look.BURGUNDY) and fb.getpixel((fb.width - 10, 300)) == (110, 130, 150)
    # a frame without a photo is a burgundy text card, never an empty photo frame
    q = Image.open(io.BytesIO(renderer.render(_tpl("ig_reel_cover"), {"title": "Bez fotografije"}, None))).convert("RGB")
    assert _near(q.getpixel((10, q.height // 2)), cliche_look.BURGUNDY)
    # feed: nothing over the middle of the photo (title goes in the caption)
    feed = Image.open(io.BytesIO(renderer.render(_tpl("ig_post"), {"category": "Moda", "title": "Ne ide na sliku"},
                                                 _photo((90, 110, 130))))).convert("L")
    assert max(feed.getpixel((x, y)) for x in range(0, 1080, 4) for y in range(400, 1000, 4)) < 140


def test_long_title_is_shrunk_and_reported_only_when_it_cannot_fit():
    report: dict = {}
    renderer.render(_tpl("ig_story"), {"category": "Moda", "title": "Pet kaputa koje nosimo ove zime i još pet koje ostavljamo"},
                    _photo(), report)
    assert not report.get("overflow")
    report = {}
    renderer.render(_tpl("ig_story"), {"category": "Moda", "title": " ".join(["predugačak naslov"] * 20)}, _photo(), report)
    assert report.get("overflow")


def test_old_layouts_on_a_server_are_switched_once_and_canva_ids_kept():
    old = _tpl("ig_story")
    db.exec("update design_templates set layout = '{\"style\": \"ig\", \"bottom\": \"story\"}', engine = 'canva' where key = 'ig_story'")
    with db.tx() as c:
        seed._upgrade_cliche_look(c)
    t = _tpl("ig_story")
    assert t["layout"]["look"] == "cliche" and t["engine"] == "internal" and t["canva_brand_template_id"] == old["canva_brand_template_id"]
    v = t["version"]
    db.exec("update design_templates set engine = 'canva' where key = 'ig_story'")   # owner switches it back by hand
    with db.tx() as c:
        seed._upgrade_cliche_look(c)
    assert _tpl("ig_story")["engine"] == "canva" and _tpl("ig_story")["version"] == v   # once only
    db.exec("update design_templates set engine = 'internal' where key = 'ig_story'")
