"""Owner 2026-12-25: photos in the text can be added, replaced and removed one by one, from the computer or straight
from Canva, for every article; spread evenly between the sections unless she picks one. Cover, text and SEO stay as
they are; no AI. Every Canva call is a mock."""
import io
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db
from app.agents import handlers as h
from app.main import app
from app.routers.content import body_parts
from app.services import publishing

c = TestClient(app)
SIGNS = ["Ovan", "Bik", "Blizanci", "Rak", "Lav", "Devica", "Vaga", "Škorpija", "Strelac", "Jarac", "Vodolija", "Ribe"]
_made: list[str] = []


def _img(w=1824, h_=2272, color=(70, 60, 50)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h_), color).save(b, "JPEG")
    return b.getvalue()


def _owner():
    from app.security import hash_password
    u = db.one("""insert into app_users(email, name, password_hash, role) values ('owner-inline@test.rs', 'V', %s, 'owner')
                  on conflict (email) do update set name = 'V' returning *""", [hash_password("Lozinka-123")])
    r = c.post("/api/auth/login", json={"email": u["email"], "password": "Lozinka-123"})
    return {"Authorization": f"Bearer {r.json()['token']}"}, u


def _article(state="awaiting_approval", body=None) -> str:
    body = body or "\n\n".join(f"## {s}\n\nTekst za znak {s}." for s in SIGNS)
    a = db.one("insert into articles(kind, title, state) values ('article', 'Horoskop', %s) returning id", [state])
    v = db.one("""insert into article_versions(article_id, version_no, author_kind, headline, intro, body_md, slug, seo_title,
                  meta_description) values (%s, 0, 'agent', 'Ko bira film', 'Uvod.', %s, %s, 'SEO naslov', 'SEO opis')
                  returning id""", [a["id"], body, "horoskop-" + str(a["id"])[:8]])
    db.exec("update articles set current_version_id = %s where id = %s", [v["id"], a["id"]])
    _made.append(str(a["id"]))
    return str(a["id"])


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    for aid in _made:
        db.exec("update articles set state = 'rejected' where id = %s and state not in ('published', 'publishing', 'rejected')", [aid])
    _made.clear()
    db.exec("delete from cost_events where provider = 'canva'")


def _add(hdr, aid, **form):
    files = {"file": ("f.jpg", form.pop("data", _img()), "image/jpeg")} if not form.get("canva") else None
    return c.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data=form, files=files)


def _inline(aid):
    return db.all("""select * from visual_assets where article_id = %s and active and social_post_id is null
                     and format = 'web_inline' order by sort""", [aid])


def test_three_photos_go_evenly_between_the_sections_and_nothing_else_changes():
    hdr, _ = _owner()
    aid = _article()
    before = db.one("select current_version_id, title from articles where id = %s", [aid])
    for n in range(3):
        r = _add(hdr, aid, alt=f"Fotografija {n}")
        assert r.status_code == 200, r.text
    photos = _inline(aid)
    assert len(photos) == 3 and all(p["mime"] == "image/jpeg" and p["origin"] == "owner_upload" for p in photos)
    assert [p["sort"] for p in photos] == [1, 2, 3] and all(p["placement"] == "" for p in photos)
    assert all(p["width"] <= 2000 for p in photos)                      # only scaled down
    v = db.one("select * from article_versions where id = %s", [before["current_version_id"]])
    parts = body_parts(v["body_md"], [dict(p) for p in photos])
    where = [i for i, p in enumerate(parts) if "asset" in p]
    texts = [p["md"] for p in parts if "md" in p]
    assert len(where) == 3 and len(texts) == 4                          # between sections, never two in a row
    # the sections before each photo: evenly spread over the 12 signs
    seen = [sum(p["md"].count("## ") for p in parts[:i] if "md" in p) for i in where]
    assert seen == [3, 7, 11], seen                                     # after Rak, Vaga, Vodolija
    after = db.one("select current_version_id, title from articles where id = %s", [aid])
    assert after == before                                              # no new version: text, SEO untouched
    assert not db.val("""select count(*) from visual_assets where article_id = %s and format = 'web_featured'""", [aid])


def test_a_section_can_be_chosen_and_a_replaced_photo_keeps_its_place():
    hdr, _ = _owner()
    aid = _article()
    r = _add(hdr, aid, placement="Lav", alt="Lav")
    first = r.json()["asset_id"]
    _add(hdr, aid, alt="druga")
    r = _add(hdr, aid, replace_id=first, alt="nova")
    assert r.status_code == 200
    now = _inline(aid)
    new = next(p for p in now if str(p["id"]) == r.json()["asset_id"])
    assert str(first) not in [str(p["id"]) for p in now] and new["placement"] == "Lav" and new["sort"] == 1
    assert new["render_report"]["input"]["replaces"] == first
    assert _add(hdr, aid, replace_id=first).status_code == 404          # the old one is no longer in the text
    rm = c.post(f"/api/articles/{aid}/assets/{new['id']}/remove", headers=hdr)
    assert rm.status_code == 200 and len(_inline(aid)) == 1


def test_an_approved_text_goes_back_to_approval():
    hdr, owner = _owner()
    aid = _article()
    h.save_social_photo(aid, _img(1920, 1080), "test")
    c.post(f"/api/articles/{aid}/assets", headers=hdr, files={"file": ("x.jpg", _img(1920, 1080), "image/jpeg")})
    publishing.approve_article(aid, owner)
    assert db.val("select state::text from articles where id = %s", [aid]) == "approved"
    r = _add(hdr, aid)
    assert r.status_code == 200 and r.json()["back_to_approval"]
    assert db.val("select state::text from articles where id = %s", [aid]) == "awaiting_approval"
    assert not db.val("select count(*) from approvals where article_id = %s and valid", [aid])


def test_someone_elses_photo_needs_its_source_and_her_confirmation():
    hdr, _ = _owner()
    aid = _article()
    assert _add(hdr, aid, ownership="third_party").status_code == 400
    r = _add(hdr, aid, ownership="third_party", source_page="https://brend.test/kolekcija", credit="Foto: Brend")
    assert r.status_code == 200
    need = publishing.photos_needing_rights(aid)
    assert [x["id"] for x in need] == [r.json()["asset_id"]]


def test_refusals():
    hdr, _ = _owner()
    aid = _article()
    assert _add(hdr, aid, data=_img(600, 800)).status_code == 400                         # too small, never enlarged
    assert c.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data={"canva": "DAHeqTu52qE"},
                  files={"file": ("f.jpg", _img(), "image/jpeg")}).status_code == 400      # one source only
    assert c.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data={}).status_code == 400
    pub = _article("published")
    assert _add(hdr, pub).status_code == 409


@pytest.fixture
def canva(monkeypatch):
    calls = []
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    monkeypatch.setattr(h.canva_ad, "design_from_image", lambda asset, title, agent: calls.append(("design", asset)) or "DNEWDESIGN1")
    monkeypatch.setattr(h.canva_ad, "export_design",
                        lambda did, kind, agent, page=None, **k: calls.append(("export", did, kind, page)) or [_img(1824, 2272)])
    return calls


def test_straight_from_canva_a_design_link_or_an_image_id(canva):
    hdr, _ = _owner()
    aid = _article()
    r = _add(hdr, aid, canva="https://www.canva.com/design/DAHerPpusEM/abc/edit", canva_page="3")
    assert r.status_code == 200, r.text
    assert canva[-1] == ("export", "DAHerPpusEM", "jpg", 3)
    r = _add(hdr, aid, canva="MAHeqTu52qE")
    assert r.status_code == 200 and canva[-2:] == [("design", "MAHeqTu52qE"), ("export", "DNEWDESIGN1", "jpg", 1)]
    p = _inline(aid)[-1]
    assert p["origin"] == "canva" and p["render_report"]["input"] == {"from": "canva", "canva_design": "DNEWDESIGN1"}
    assert db.val("select count(*) from cost_events where provider = 'canva' and kind = 'tool'") == 2   # counted, 0 EUR
    assert _add(hdr, aid, canva="https://canva.link/abc").status_code == 400                # short links can't be opened
    assert _add(hdr, aid, canva="nešto").status_code == 400


def test_canva_must_be_live_and_within_the_daily_limit(monkeypatch):
    hdr, _ = _owner()
    aid = _article()
    real = h.is_live
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: False if k == "canva" else real(k))
    assert _add(hdr, aid, canva="DAHerPpusEM").status_code == 409
    monkeypatch.setattr("app.adapters.base.is_live", lambda k: True if k == "canva" else real(k))
    db.set_setting("canva_limits", {"daily_autofills": 0})
    try:
        assert _add(hdr, aid, canva="DAHerPpusEM").status_code == 429
    finally:
        db.exec("delete from settings where key = 'canva_limits'")
        db.exec("delete from notifications where title = 'Dnevni limit za Canvu je dostignut'")


# ------------------------------------------------------------------ review of PR 42
def test_canva_never_stops_the_studio(canva, monkeypatch):
    import asyncio
    import time
    import httpx
    hdr, _ = _owner()
    aid = _article()
    monkeypatch.setattr(h.canva_ad, "export_design", lambda *a, **k: (time.sleep(1.5), [_img()])[1])

    async def main():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as cl:
            slow = asyncio.create_task(cl.post(f"/api/articles/{aid}/inline-photos", headers=hdr, data={"canva": "DAHerPpusEM"}))
            await asyncio.sleep(0.2)
            t0 = time.monotonic()
            r = await cl.get("/api/health")
            took = time.monotonic() - t0
            return r.status_code, took, (await slow).status_code
    health, took, added = asyncio.run(main())
    assert health == 200 and took < 1.0 and added == 200, (health, took, added)


def test_a_phone_photo_stands_the_way_it_was_taken():
    from app.services import storage
    hdr, _ = _owner()
    aid = _article()
    im = Image.new("RGB", (2000, 1000), (200, 0, 0))
    ex = Image.Exif()
    ex[274] = 6                       # "rotate 90°": the camera was held upright
    b = io.BytesIO()
    im.save(b, "JPEG", exif=ex.tobytes())
    assert _add(hdr, aid, data=b.getvalue()).status_code == 200
    out = Image.open(io.BytesIO(storage.read(_inline(aid)[0]["storage_path"])))
    assert out.size == (1000, 2000)


def test_one_section_one_photo_unless_replaced():
    hdr, _ = _owner()
    aid = _article()
    first = _add(hdr, aid, placement="Lav").json()["asset_id"]
    r = _add(hdr, aid, placement="Lav")
    assert r.status_code == 409 and "Lav" in r.json()["detail"]
    assert _add(hdr, aid, replace_id=first).status_code == 200        # replacing it in that section is fine


def test_posts_made_with_a_photo_of_the_text_are_withdrawn_when_it_is_replaced_or_removed():
    hdr, _ = _owner()
    aid = _article("social_prep")
    a = _add(hdr, aid).json()["asset_id"]
    path = db.val("select storage_path from visual_assets where id = %s", [a])

    def post_with(p):
        va = db.one("""insert into visual_assets(article_id, format, width, height, storage_path, origin, license, content_hash,
                       render_report) values (%s, 'ig_carousel', 1080, 1350, 'assets/k.png', 'canva', 'Cliché', 'h', %s)
                       returning id""", [aid, json.dumps({"input": {"photos": {"IMAGE2": p}}})])
        return db.one("""insert into social_posts(article_id, channel, caption, asset_ids, state)
                         values (%s, 'instagram_carousel', 'K', %s::uuid[], 'awaiting_approval') returning id""",
                      [aid, [va["id"]]])["id"]
    sp, other = post_with(path), post_with("assets/druga.png")
    r = _add(hdr, aid, replace_id=a)
    assert r.status_code == 200 and r.json()["withdrawn_posts"] == 1
    assert db.val("select state::text from social_posts where id = %s", [sp]) == "rejected"
    assert db.val("select state::text from social_posts where id = %s", [other]) == "awaiting_approval"
    b = r.json()["asset_id"]
    sp2 = post_with(db.val("select storage_path from visual_assets where id = %s", [b]))
    rm = c.post(f"/api/articles/{aid}/assets/{b}/remove", headers=hdr)
    assert rm.status_code == 200 and rm.json()["withdrawn_posts"] == 1
    assert db.val("select state::text from social_posts where id = %s", [sp2]) == "rejected"


def test_new_visuals_keep_the_photos_she_put_into_the_text():
    hdr, _ = _owner()
    aid = _article("awaiting_approval")
    mine = _add(hdr, aid, alt="MOJA").json()["asset_id"]
    h.design(aid, trigger="manual", move_state=False)
    assert mine in [str(p["id"]) for p in _inline(aid)]
