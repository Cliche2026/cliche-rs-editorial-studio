"""Independent review of PR 65 (2026-12-29, round 1 on e5bc299): regression tests for the eight findings, all
SIMULATED (stand-in OpenAI answers, no network, no credit). Mascara and perfume cases as in the owner's brief."""
import io
import threading
import time

import pytest
from PIL import Image, ImageDraw, ImageFilter

from photo_fixtures import scene_jpeg
from app import db
from app.agents import handlers as h, providers
from app.services import cover, editorial_edit, photo_edits, publishing, storage

from tests.test_nina_inline_editorial import (BODY_M, MASCARAS, _article, _asset, _cand, _edit_all, _found, _inline,  # noqa: F401
                                              _owner, no_daily_limits, packshot)
from tests.test_nina_v12 import mascara_with_wand, _mascara_text


class _Prov:
    """A stand-in OpenAI: counts the paid calls; f decides the answer."""
    calls = 0

    def __init__(self, f):
        self.f = f

    def edit_image(self, img, prompt, **k):
        _Prov.calls += 1
        return self.f(img, prompt, **k)


def _live(mp, f):
    """As in production (not simulated): prices apply, costs are real numbers."""
    _Prov.calls = 0
    mp.setattr(h, "resolve_provider", lambda *a, **k: ("openai", False))
    mp.setattr(h, "_quota_probe", lambda p: None)
    mp.setattr(h, "_quota_recovered", lambda lease: None)
    mp.setattr(h, "get_provider", lambda p: _Prov(f))


def _ok(img, prompt, mask_png=None, usage=None, **k):
    usage.update({"input_tokens": 1200, "output_tokens": 4000, "input_tokens_details": {"text_tokens": 200, "image_tokens": 1000}})
    return providers.MockProvider().edit_image(img, prompt, mask_png=mask_png)


def _rows(aid):
    return db.all("select * from photo_edits where article_id = %s order by target, created_at", [aid])


def _uniq(seed):
    """A different catalogue photo each time, one that Nina can cut cleanly (so it can be processed)."""
    from app.services import cover_art
    for k in range(40):
        c = seed * 7 + k
        data = packshot(color=(110 + c * 3 % 90, 20 + c * 5 % 40, 40 + c * 2 % 30))
        if cover_art.prepare(data, "Lumina Volume Noir maskara").cut is not None:
            return data
    raise AssertionError("no cut")


def _edit_events():
    return db.one("select count(*) n, coalesce(sum(cost_eur), 0) s from cost_events where units->>'edit' = 'true'")


# ======================================================================================== 1. an approved cover stays
def test_an_approved_text_is_not_processed_and_an_ai_cover_she_approved_once_stays(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(1))
    h.design(aid, move_state=False)
    db.exec("update visual_assets set active = false where article_id = %s and format = 'web_featured'", [aid])
    cid = _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    u = _owner()
    publishing.approve_article(aid, {**u, "id": str(u["id"])}, confirm_link_review=True)
    assert db.val("select state from articles where id = %s", [aid]) == "approved"
    _live(monkeypatch, _ok)
    with pytest.raises(h.EditRunError) as e:
        _edit_all(aid)
    assert "odobren" in str(e.value) and _Prov.calls == 0
    # the approval is later invalidated (another change): her once-approved AI cover is still not replaced, unpaid
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    r = _edit_all(aid)
    cov = db.one("""select id from visual_assets where article_id = %s and active and is_primary and format = 'web_featured'
                    and social_post_id is null""", [aid])
    assert str(cov["id"]) == cid
    assert any("odobrila" in d["why"] for d in r["dropped"])
    assert [x["state"] for x in _rows(aid) if x["target"] == "naslovna"] == ["odbaceno"]


# ======================================================================================== 2. the place still needs it
def test_her_own_photo_put_there_after_planning_drops_the_processing_unpaid(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(2))
    h.design(aid, move_state=False)
    mine = _asset(aid, "Lumina Volume Noir maskara", scene_jpeg(1500, 1000, (1, 99, 40)), origin="owner_upload",
                  placement="Volume Noir maskara")
    _live(monkeypatch, _ok)
    r = _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"])
    assert _Prov.calls == 0 and not r["done"] and r["dropped"]
    assert [str(x["id"]) for x in _inline(aid)] == [mine], "uz njenu fotografiju ne dodaje se druga istog proizvoda"


def test_a_product_no_longer_in_the_text_is_not_processed(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(3))
    h.design(aid, move_state=False)
    db.one("""insert into article_versions(article_id, version_no, author_kind, headline, body_md, slug, seo_title,
              meta_description, sources, extra) values (%s, 9, 'agent', 'Drugo', 'Uvod.\n\n### Sasvim drugo\n\nTekst', %s,
              'S', 'M', '[]', '{"products": []}') returning id""", [aid, "d" + aid[:8]])
    _live(monkeypatch, _ok)
    r = _edit_all(aid)
    assert _Prov.calls == 0 and not r["done"] and all("nije u tekstu" in d["why"] for d in r["dropped"])


# ======================================================================================== 3. paid is never lost
def test_an_answer_without_a_picture_counts_as_paid_and_is_not_paid_again(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(4))
    h.design(aid, move_state=False)
    ids = [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"]
    before = _edit_events()

    class Resp:
        status_code = 200

        def json(self):
            return {"data": [{}], "usage": {}}
    prov = providers.OpenAIProvider.__new__(providers.OpenAIProvider)
    prov.key, prov.base = "k", "https://api.openai.com/v1"
    monkeypatch.setattr(prov, "_post_raw", lambda path, body: Resp())
    _live(monkeypatch, lambda img, prompt, **k: prov.edit_image(img, prompt, **k))
    r = _edit_all(aid, ids)
    assert r["failed"] and r["failed"][0]["paid"] and "nije vratio" in r["failed"][0]["why"]
    e = db.one("select * from photo_edits where id = %s", [ids[0]])
    assert e["state"] == "neuspelo" and float(e["cost_eur"]) > 0
    after = _edit_events()
    assert after["n"] == before["n"] + 1 and float(after["s"]) > float(before["s"]), "trošak je u mesečnom budžetu"
    with pytest.raises(h.EditRunError):
        _edit_all(aid, ids)
    assert _Prov.calls == 1


def test_a_lost_connection_is_booked_at_the_estimate(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(5))
    h.design(aid, move_state=False)
    before = _edit_events()

    def lost(*a, **k):
        raise providers.ProviderError("openai network error", retryable=True, billed_unknown=True)
    _live(monkeypatch, lost)
    r = _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"])
    assert r["failed"][0]["paid"] and "plaćen po proceni" in r["failed"][0]["why"]
    assert "nije pokrenuta" not in r["failed"][0]["why"]
    assert _edit_events()["n"] == before["n"] + 1


def test_a_failure_after_the_paid_call_keeps_the_cost_and_the_result(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(6))
    h.design(aid, move_state=False)
    ids = [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"]
    _live(monkeypatch, _ok)

    def broken(*a, **k):
        raise RuntimeError("db pukla")
    monkeypatch.setattr(h, "_place_edit", broken)
    r = _edit_all(aid, ids)
    e = db.one("select * from photo_edits where id = %s", [ids[0]])
    assert r["failed"][0]["paid"] and e["state"] == "neuspelo" and e["cost_eur"] is not None and e["result_path"]
    assert storage.read(e["result_path"])


def test_a_processing_left_in_progress_by_a_restart_becomes_failed_not_waiting(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(7))
    h.design(aid, move_state=False)
    eid = [x["id"] for x in _rows(aid) if x["target"] == "u_tekstu"][0]
    db.exec("update photo_edits set state = 'u_obradi', updated_at = now() - interval '5 hours' where id = %s", [eid])
    photo_edits.listed(aid)
    e = db.one("select * from photo_edits where id = %s", [eid])
    assert e["state"] == "neuspelo" and "prekinuta" in e["qc"]["why"][0] and e["cost_eur"] is not None


# ======================================================================================== 4. one paid try per photo
def test_the_same_photo_under_two_names_is_paid_once_per_place(monkeypatch):
    d = _uniq(8)
    calls = []
    for nm in ("Noir Xq maskara", "Noir Xq Mascara"):
        aid = _article([{"brand": "Lumina", "name": nm, "url": "https://lumina.example.com/xq"}],
                       f"Uvod.\n\n### {nm}\n\nT.\n\n### Kraj\n\nK.", "Maskare")
        _found(monkeypatch, {nm: [_cand("a", nm, d, page="https://lumina.example.com/xq")]})
        h.design(aid, move_state=False)
        with monkeypatch.context() as m:
            _live(m, _ok)
            try:
                _edit_all(aid)
            except h.EditRunError:
                pass
            calls.append(_Prov.calls)
    assert sum(calls) <= 2, f"tekst i naslovna su najviše dva poziva za istu fotografiju: {calls}"
    assert calls[1] == 0, "drugi naziv iste fotografije ne plaća se ponovo"


# ======================================================================================== 5. the article maximum holds
def test_two_runs_at_once_never_pass_the_article_maximum(monkeypatch):
    aid = _article(MASCARAS, BODY_M, "5 maskara za zimske večeri")
    _found(monkeypatch, {"Volume Noir maskara": [_cand("a", "Volume Noir maskara", _uniq(9))],
                         "Curl Lift maskara": [_cand("b", "Curl Lift maskara", _uniq(10), page="https://lumina.example.com/curl-lift")]})
    h.design(aid, move_state=False)
    ids = [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"]
    assert len(ids) == 2
    one = photo_edits.estimate_eur("gpt-image-2.6-sunburst", "medium")

    def slow(img, prompt, **k):
        time.sleep(0.5)
        return _ok(img, prompt, **k)
    _live(monkeypatch, slow)
    db.set_setting("photo_edit", {"article_max_eur": one * 1.5}, None)
    errs = []

    def run(i):
        try:
            h.run_photo_edits(aid, [i], confirm_eur=1)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    try:
        ts = [threading.Thread(target=run, args=(i,)) for i in ids]
        [t.start() for t in ts]
        [t.join() for t in ts]
    finally:
        db.set_setting("photo_edit", {}, None)
    assert _Prov.calls == 1, "maksimum za jednu obradu = jedan plaćeni poziv"


# ======================================================================================== 6. rights before paying
def _refused(page_url, brand="", conn=None):
    return {"state": "nepotvrdjeno", "source_state": "odbijeno", "source_label": "vlasnica je odbila ovaj izvor",
            "edit_restrictions": "", "source_id": None}


def test_a_source_refused_after_planning_is_not_paid_for(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(11))
    h.design(aid, move_state=False)
    monkeypatch.setattr(cover, "source_rights", _refused)
    _live(monkeypatch, _ok)
    r = _edit_all(aid)
    assert _Prov.calls == 0 and not r["done"] and all("ne dozvoljava" in d["why"] for d in r["dropped"])


def test_a_processed_photo_of_a_refused_source_is_not_reused(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(12))
    h.design(aid, move_state=False)
    _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"])
    done = db.one("select * from photo_edits where article_id = %s and state = 'obradjeno'", [aid])
    assert done
    monkeypatch.setattr(cover, "source_rights", _refused)
    assert h._reuse_edit(done) is None


# ======================================================================================== 7. what the check must see
def _shot(bg, *, rim=False, copy=False, ignore_mask=False):
    def editor(img, mask, prompt, size):
        src = Image.open(io.BytesIO(img)).convert("RGB")
        out = Image.open(io.BytesIO(scene_jpeg(src.width, src.height, bg))).convert("RGB")
        keep = Image.open(io.BytesIO(mask)).getchannel("A")
        if not ignore_mask:
            out.paste(src, (0, 0), keep)
        if rim:   # the old white backdrop left around the product, and a white strip under it
            box = keep.getbbox()
            d = ImageDraw.Draw(out)
            d.rectangle([box[0] - 14, box[1] - 14, box[2] + 14, box[3] + 14], outline=(255, 255, 255), width=12)
        if copy:   # an invented second copy of the product beside it
            box = keep.getbbox()
            piece = src.crop(box)
            x = 40 if box[0] > src.width / 2 else src.width - piece.width - 40
            out.paste(piece, (x, box[1]), keep.crop(box))
        b = io.BytesIO()
        out.save(b, "JPEG", quality=92)
        return b.getvalue()
    return editor


def test_a_clean_processing_passes():
    r = editorial_edit.edit(packshot(color=(150, 30, 40)), "Lumina serum", editor=_shot((60, 40, 50)), key="g")
    assert r["ok"], r.get("why")


def test_a_white_rim_of_the_old_backdrop_fails_the_check():
    r = editorial_edit.edit(packshot(color=(150, 30, 40)), "Lumina serum", editor=_shot((25, 20, 30), rim=True), key="g")
    assert not r["ok"] and "beli rub" in r["why"]


def test_a_second_invented_copy_of_the_product_fails_the_check():
    r = editorial_edit.edit(mascara_with_wand(), "Lumina Volume Noir maskara", editor=_shot((150, 110, 90), copy=True), key="g")
    assert not r["ok"] and "još jednom" in r["why"]


def test_a_model_that_ignored_the_mask_fails_the_check():
    r = editorial_edit.edit(packshot(color=(150, 30, 40)), "Lumina serum", editor=_shot((25, 20, 30), ignore_mask=True), key="g")
    assert not r["ok"] and "masku" in r["why"]
    assert r["composition"]["model_drift_inside_product"] > editorial_edit.MAX_MODEL_DRIFT


def test_the_parts_are_compared_with_the_original_photo():
    p = editorial_edit.cover_art.prepare(mascara_with_wand(), "Lumina Volume Noir maskara")
    base, alpha, _ = editorial_edit.build(p, editorial_edit.INLINE_SIZE, 3)
    one_piece = alpha.copy()
    ImageDraw.Draw(one_piece).rectangle([alpha.width // 2, 0, alpha.width, alpha.height], fill=0)   # the wand left out
    res = editorial_edit.compare(base, one_piece, base, 2)
    assert res["checks"]["all_parts_kept"] is False


# ======================================================================================== 8. auto without a price
def test_auto_without_a_price_leaves_a_note_and_never_breaks_the_design(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(13))
    _live(monkeypatch, _ok)
    monkeypatch.setattr(photo_edits, "estimate_eur", lambda *a, **k: None)
    db.set_setting("photo_edit", {"auto": True, "model": "gpt-image-2.5-flare"}, None)
    try:
        out = h.design(aid, move_state=False)
    finally:
        db.set_setting("photo_edit", {}, None)
    assert "Cena" in out["edits"]["note"] and _Prov.calls == 0


# ======================================================================================== minor: the category
def test_the_products_own_name_decides_the_look():
    assert editorial_edit.family("", "Samsung TV", "negativne kritike") == "lifestyle"
    assert editorial_edit.family("tehnika", "Bose slušalice", "kose") == "lifestyle"
    assert editorial_edit.family("", "Tom Ford torba", "mirisni poklon") == "fashion"
    assert editorial_edit.family("beauty", "Clinique High Impact maskara", "") == "beauty"
    assert editorial_edit.family("parfem", "Massimo Dutti 1985", "") == "parfem"


# ======================================================================================== review round 2 (f1ccff2)
def test_a_product_named_with_its_shade_is_still_in_the_text(monkeypatch):
    nm = "High Impact Mascara 01 Black"
    aid = _article([{"brand": "Lumina", "name": nm, "url": "https://lumina.example.com/high"}],
                   "Uvod.\n\n### Lumina High Impact\n\nTekst o maskari.\n\n### Kraj\n\nK.", "Maskare")
    _found(monkeypatch, {nm: [_cand("a", nm, _uniq(14), page="https://lumina.example.com/high")]})
    h.design(aid, move_state=False)
    _live(monkeypatch, _ok)
    r = _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"])
    assert r["done"] and _Prov.calls == 1 and not r["dropped"]


def test_a_revision_request_is_not_an_approval_of_the_ai_cover(monkeypatch):
    from app.services import revision
    aid = _mascara_text(monkeypatch, data=_uniq(15))
    h.design(aid, move_state=False)
    _asset(aid, "Naslovna", scene_jpeg(1800, 1200, (90, 40, 50)), fmt="web_featured", origin="ai_generated")
    revision.request(aid, _owner(), "", "inline")
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    assert not h._ever_approved(aid)
    _live(monkeypatch, _ok)
    r = _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "naslovna"])
    assert r["done"] and not r["dropped"], "nikad odobrena AI naslovna sme da se zameni obradom"


@pytest.mark.parametrize("placement", ["", "Kraj"])
def test_her_photo_of_the_product_anywhere_in_the_text_drops_the_processing(monkeypatch, placement):
    aid = _mascara_text(monkeypatch, data=_uniq(16 if placement else 17))
    h.design(aid, move_state=False)
    mine = _asset(aid, "Lumina Volume Noir maskara", scene_jpeg(1500, 1000, (1, 99, 40)), origin="owner_upload",
                  placement=placement)
    _live(monkeypatch, _ok)
    r = _edit_all(aid, [str(x["id"]) for x in _rows(aid) if x["target"] == "u_tekstu"])
    assert _Prov.calls == 0 and r["dropped"] and [str(x["id"]) for x in _inline(aid)] == [mine]


def _white_rows_under(fin, alpha):
    box = alpha.getbbox()
    rows = []
    for y in range(box[3] - 6, min(fin.height, box[3] + 4)):
        px = [fin.getpixel((x, y)) for x in range(box[0], box[2])]
        rows.append(sum(1 for p in px if min(p) > 222) / len(px))
    return max(rows)


def test_no_white_strip_of_the_old_backdrop_stays_under_the_product():
    d, label = packshot(color=(150, 30, 40)), "Lumina serum"
    p = editorial_edit.cover_art.prepare(d, label)
    base, alpha, _ = editorial_edit.build(p, editorial_edit.INLINE_SIZE, 7)
    fin, _ = editorial_edit.composite(_shot((60, 40, 30))(editorial_edit._png(base), editorial_edit.mask_png(alpha), "", ""),
                                      base, alpha)
    assert _white_rows_under(fin, alpha) < 0.2, "ivica isecanja je očišćena od boje stare pozadine"
    r = editorial_edit.edit(d, label, editor=_shot((60, 40, 30)), key="g")
    assert r["ok"] and r["composition"]["white_rim"] == 0.0


def test_a_white_strip_under_the_product_fails_the_check():
    def strip(img, mask, prompt, size):
        out = Image.open(io.BytesIO(_shot((60, 40, 30))(img, mask, prompt, size))).convert("RGB")
        box = Image.open(io.BytesIO(mask)).getchannel("A").getbbox()
        ImageDraw.Draw(out).rectangle([box[0] - 4, box[3] + 1, box[2] + 4, box[3] + 3], fill=(254, 254, 254))
        b = io.BytesIO()
        out.save(b, "JPEG", quality=92)
        return b.getvalue()
    r = editorial_edit.edit(packshot(color=(150, 30, 40)), "Lumina serum", editor=strip, key="g")
    assert not r["ok"] and "beli rub" in r["why"]


def test_a_white_product_is_not_mistaken_for_a_rim():
    r = editorial_edit.edit(packshot(color=(245, 245, 245)), "Lumina krema", editor=_shot((90, 70, 60)), key="g")
    assert r["composition"]["checks"]["no_white_rim"], r.get("why")


def test_a_plain_dark_product_on_a_dark_scene_is_not_a_second_copy():
    r = editorial_edit.edit(packshot(), "Lumina parfem", editor=_shot((30, 25, 30)), key="g")
    assert r["composition"]["checks"]["no_second_copy"], r.get("why")


def test_a_processing_left_in_progress_is_booked_in_the_monthly_budget(monkeypatch):
    aid = _mascara_text(monkeypatch, data=_uniq(18))
    h.design(aid, move_state=False)
    eid = [x["id"] for x in _rows(aid) if x["target"] == "u_tekstu"][0]
    db.exec("update photo_edits set state = 'u_obradi', updated_at = now() - interval '5 hours' where id = %s", [eid])
    before = _edit_events()
    assert photo_edits.recover_stale() >= 1
    assert _edit_events()["n"] == before["n"] + 1
    photo_edits.recover_stale()
    assert _edit_events()["n"] == before["n"] + 1, "jednom, ne pri svakom čitanju"


# ======================================================================================== review round 3 (8216512)
def _white_product(kind):
    im = Image.new("RGB", (1600, 1600), (255, 255, 255))
    q = ImageDraw.Draw(im)
    if kind == "tuba":     # a white tube, barely darker than the backdrop, shaded only at its sides
        for x in range(650, 950):
            k = 1 - (70 / 255) * (abs((x - 650) / 300 - .5) * 2) ** 3
            q.line([(x, 260), (x, 1340)], fill=tuple(int(v * k) for v in (240, 239, 236)))
        q.rectangle([720, 600, 880, 640], fill=(40, 40, 40))
    else:                  # a white jar under a dark lid
        q.rectangle([500, 800, 1100, 950], fill=(30, 30, 30))
        for x in range(520, 1080):
            k = 1 - (70 / 255) * (abs((x - 520) / 560 - .5) * 2) ** 3
            q.line([(x, 950), (x, 1300)], fill=tuple(int(v * k) for v in (243, 242, 240)))
    im = im.filter(ImageFilter.GaussianBlur(.8))
    b = io.BytesIO()
    im.save(b, "JPEG", quality=95)
    return b.getvalue()


@pytest.mark.parametrize("kind", ["tuba", "tegla"])
def test_a_really_white_product_keeps_its_whole_outline(kind):
    p = editorial_edit.cover_art.prepare(_white_product(kind), "Lumina krema")
    assert p.cut is not None, p.cut_refused
    before = p.cut.getchannel("A").point(lambda v: 255 if v > 127 else 0)
    after = editorial_edit.clean_edge(p.cut, p.plain).getchannel("A").point(lambda v: 255 if v > 127 else 0)
    assert before.getbbox() == after.getbbox(), "ravno dno i vrh ostaju"
    assert sum(after.histogram()[128:]) / sum(before.histogram()[128:]) > 0.995, "bez zareza u belom proizvodu"


def test_the_white_strip_under_a_coloured_bottle_is_still_cleaned():
    p = editorial_edit.cover_art.prepare(packshot(color=(150, 30, 40)), "Lumina serum")
    before = p.cut.getchannel("A").point(lambda v: 255 if v > 127 else 0).getbbox()
    after = editorial_edit.clean_edge(p.cut, p.plain).getchannel("A").point(lambda v: 255 if v > 127 else 0).getbbox()
    assert after[3] < before[3]
