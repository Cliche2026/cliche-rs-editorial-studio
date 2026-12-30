"""PR 66 (owner 2026-12-30): the whole path of "Samo fotografije u tekstu" without n8n: her click → the durable
revision → Nina's worker → Nina prepares the product photo for editorial processing (GPT Image 2.6 Sunburst) and
nothing is paid until she confirms the estimate. Simulated: no OpenAI call, no network."""
import pytest

from app import db
from app.agents import handlers as h
from app.services import photo_edits, pipeline, revision

from tests.test_nina_inline_editorial import _inline, _owner, no_daily_limits  # noqa: F401
from tests.test_nina_v12 import _mascara_text
from tests.test_pr65_review import _uniq


def test_her_click_reaches_nina_who_prepares_the_photo_and_pays_nothing(monkeypatch):
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("nema plaćene obrade pre njene potvrde"))
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("nema AI zamene za proizvod"))
    monkeypatch.setattr(h, "prepare_social", lambda *a, **k: pytest.fail("Teodora se ne pokreće"))
    aid = _mascara_text(monkeypatch, data=_uniq(30))
    h.design(aid, move_state=False)
    db.exec("update photo_edits set state = 'odbaceno' where article_id = %s", [aid])   # a clean start for the revision
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    revision.request(aid, _owner(), "", "inline")
    assert db.val("select state::text from articles where id = %s", [aid]) == "visuals"
    pipeline.advance_inline_revisions(limit=50)
    a = db.one("select state::text state, meta from articles where id = %s", [aid])
    assert a["state"] == "awaiting_approval" and a["meta"]["revision"]["status"] == "done"
    rows = db.all("select * from photo_edits where article_id = %s and state = 'ceka' and target = 'u_tekstu'", [aid])
    assert len(rows) == 1, "originalna fotografija čeka obradu"
    e = rows[0]
    assert e["model"] == "gpt-image-2.6-sunburst" and e["quality"] == "medium" and e["cost_eur"] is None
    assert e["page_url"] and e["original_path"] and "Editorial photograph" in e["prompt"]
    assert not _inline(aid), "kataloška fotografija ne ide u tekst kao gotova"
    pipeline.advance_inline_revisions(limit=50)   # nothing runs twice
    assert db.val("select count(*) from photo_edits where article_id = %s and state <> 'odbaceno'", [aid]) == 1
    assert photo_edits.listed(aid)["estimate_one_eur"] > 0, "procena je vidljiva pre pokretanja"
