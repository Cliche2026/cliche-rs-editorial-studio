"""Owner's decision 2026-12-14: a Story links to the article with an Instagram Link sticker ("cliche.rs"), which the
API cannot add. The Studio hands the frames and the article link to the owner instead of posting the Story."""
import io

from PIL import Image

from app import db
from app.adapters import meta
from app.services import publishing, renderer
from test_gate import PAST, make_article


def _story_for_article(owner, aid: str, n: int = 2) -> tuple[str, str]:
    sp = db.one("""insert into social_posts(article_id, channel, caption, state, link_url)
                   values (%s,'instagram_story','','draft','https://cliche.rs/predlog/') returning id""", [aid])
    ids = [str(db.one("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                         values (%s,%s,'ig_story',%s,'template_render',%s) returning id""",
                      [aid, sp["id"], f"assets/{aid}/story{i + 1}.png", f"hs{i}"])["id"]) for i in range(n)]
    db.exec("update social_posts set asset_ids = %s::uuid[], state = 'awaiting_approval' where id = %s", [ids, sp["id"]])
    publishing.approve_article(aid, owner, scheduled_for=PAST())
    assert publishing.process_job(str(db.val("select id from publication_jobs where article_id = %s and content_type = 'article'", [aid])))["ok"]
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    return str(sp["id"]), str(db.val("select id from publication_jobs where social_post_id = %s", [sp["id"]]))


def test_article_story_is_handed_to_owner_with_link_never_posted(owner, monkeypatch):
    monkeypatch.setattr(meta, "publish", lambda *a, **k: (_ for _ in ()).throw(AssertionError("Story must not be posted by the API")))
    aid = make_article("Story sa linkom")
    sid, jid = _story_for_article(owner, aid, 2)
    r = publishing.process_job(jid)
    assert r["ok"], r
    url = db.val("select external_url from publications where content_type = 'article' and content_key = %s", [aid])
    h = db.one("select * from story_handoffs where social_post_id = %s", [sid])
    assert h and h["article_url"] == url and h["sticker_text"] == "cliche.rs" and len(h["frames"]) == 2
    assert h["posted_at"] is None
    assert db.val("select response from publications where job_id = %s", [jid])["manual"] is True
    assert db.one("select 1 from notifications where title like 'Story čeka tebe%%' and body like %s", [f"%{url}%"])
    assert [x["id"] for x in publishing.story_handoffs()].count(h["id"]) == 1
    publishing.mark_story_posted(str(h["id"]), owner)
    assert db.val("select posted_at from story_handoffs where id = %s", [h["id"]]) is not None
    assert h["id"] not in [x["id"] for x in publishing.story_handoffs()]


def test_story_waits_for_the_article(owner):
    aid = make_article("Story čeka tekst")
    sp = db.one("insert into social_posts(article_id, channel, caption, state) values (%s,'instagram_story','','awaiting_approval') returning id", [aid])
    a = db.one("""insert into visual_assets(article_id, social_post_id, format, storage_path, origin, content_hash)
                  values (%s,%s,'ig_story','x.png','template_render','hw') returning id""", [aid, sp["id"]])
    db.exec("update social_posts set asset_ids = %s::uuid[] where id = %s", [[str(a["id"])], sp["id"]])
    publishing.approve_social(str(sp["id"]), owner, scheduled_for=PAST())
    publishing.process_due()
    assert not db.one("select 1 from story_handoffs where social_post_id = %s", [sp["id"]])


def test_story_image_keeps_space_for_link_sticker_and_has_no_bio_text():
    tpl = db.one("select * from design_templates where key = 'ig_story'")
    b = io.BytesIO()
    Image.new("RGB", (1200, 1500), (60, 60, 70)).save(b, "PNG")
    png = renderer.render(tpl, {"category": "Moda", "title": "Pet kaputa"}, b.getvalue())
    im = Image.open(io.BytesIO(png)).convert("L")
    W, H = im.size
    safe_bottom = tpl["layout"]["safe"][1]
    lo, hi = int(H * (safe_bottom - renderer.STORY_STICKER_SPACE + 0.015)), int(H * safe_bottom)  # glyph overhang
    # the sticker zone under the title is empty: one even colour (the ivory panel of the owner's new look), no text
    ground = im.getpixel((W // 2, lo))
    ink = [y for y in range(lo, hi) if any(abs(im.getpixel((x, y)) - ground) > 24 for x in range(0, W, 3))]
    assert not ink
    assert not hasattr(renderer, "STORY_BIO")
