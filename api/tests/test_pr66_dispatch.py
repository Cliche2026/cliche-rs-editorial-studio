"""PR 66 (owner 2026-12-30): the whole path of "Samo fotografije u tekstu" without n8n: her click → the durable
revision → Nina's worker → Nina prepares the product photo for editorial processing (GPT Image 2.6 Sunburst) and
nothing is paid until she confirms the estimate. Simulated: no OpenAI call, no network."""
import pytest

from app import db
from app.agents import handlers as h
from app.services import budget, photo_edits, pipeline, revision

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


def _start(monkeypatch, n):
    monkeypatch.setattr(h, "_ai_edit", lambda *a, **k: pytest.fail("nema plaćene obrade pre njene potvrde"))
    monkeypatch.setattr(h, "_ai_image", lambda *a, **k: pytest.fail("nema AI zamene za proizvod"))
    monkeypatch.setattr(h, "prepare_social", lambda *a, **k: pytest.fail("Teodora se ne pokreće"))
    aid = _mascara_text(monkeypatch, data=_uniq(n))
    h.design(aid, move_state=False)
    db.exec("update photo_edits set state = 'odbaceno' where article_id = %s", [aid])
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    revision.request(aid, _owner(), "", "inline")
    return aid


def _runs():
    return db.val("select count(*) from agent_runs r join agents a on a.id = r.agent_id where a.key = 'designer'")


def _later(aid):
    db.exec("""update articles set meta = jsonb_set(meta, '{revision,retry_after}', to_jsonb((now() - interval '1 minute')::text))
               where id = %s""", [aid])


def test_paused_nina_waits_quietly_and_starts_when_she_may(monkeypatch):
    """Review PR 66/67: a pause closed the product text as "done" with nothing done. Through the real design."""
    aid = _start(monkeypatch, 31)
    runs = _runs()
    db.set_setting("agents_paused", True)
    try:
        pipeline.advance_inline_revisions(limit=50)
        pipeline.advance_inline_revisions(limit=50)
        a = db.one("select state::text state, meta from articles where id = %s", [aid])
        assert a["state"] == "visuals" and a["meta"]["revision"]["status"] == "running"
        assert "paused" in a["meta"]["revision"]["waiting"] and "design_started_at" not in a["meta"]["revision"]
        assert _runs() == runs, "nijedan poziv agenta dok je pauza"
        assert db.val("select count(*) from notifications where title like 'Agent čeka: all agents are paused%%'"
                      " and created_at > date_trunc('day', now())") == 1
        _later(aid)
        pipeline.advance_inline_revisions(limit=50)
        assert db.val("select state::text from articles where id = %s", [aid]) == "visuals", "pauza i dalje važi"
    finally:
        db.set_setting("agents_paused", False)
    _later(aid)
    pipeline.advance_inline_revisions(limit=50)
    a = db.one("select state::text state, meta from articles where id = %s", [aid])
    assert a["state"] == "awaiting_approval" and a["meta"]["revision"]["status"] == "done"
    assert db.val("select count(*) from photo_edits where article_id = %s and state = 'ceka'", [aid]) == 1


def test_a_budget_limit_in_the_photo_choice_waits_and_is_not_asked_every_minute(monkeypatch):
    """Review PR 66/67: _pick swallowed BudgetBlocked ("no photo found") and the worker asked again every minute."""
    aid = _start(monkeypatch, 32)
    calls = []

    def blocked(*a, **k):
        calls.append(1)
        raise budget.BudgetBlocked("Mesečni budžet je iskorišćen")
    monkeypatch.setattr(budget, "reserve", blocked)
    pipeline.advance_inline_revisions(limit=50)
    a = db.one("select state::text state, meta from articles where id = %s", [aid])
    assert calls and a["state"] == "visuals" and a["meta"]["revision"]["status"] == "running"
    assert "budžet" in a["meta"]["revision"]["waiting"] and "design_started_at" not in a["meta"]["revision"]
    assert not db.val("select count(*) from photo_edits where article_id = %s and state = 'ceka'", [aid])
    n = len(calls)
    for _ in range(3):
        pipeline.advance_inline_revisions(limit=50)
        pipeline.advance_articles(limit=50)
    assert len(calls) == n, "ne pokušava svakog minuta"
    assert db.val("select count(*) from notifications where title = 'Agent zaustavljen budžetom'"
                  " and created_at > now() - interval '1 minute'") <= n


def test_other_callers_of_the_photo_choice_go_on_as_before(monkeypatch):
    """Review PR 66/67 round 2: only her photo revision waits on a limit in the choice. Regular production pays for
    one plan and goes on, it never repeats the plan every round."""
    aid = _mascara_text(monkeypatch, data=_uniq(43))
    db.exec("update articles set state = 'visuals' where id = %s", [aid])
    real, calls = h.run_agent, []

    def run(key, **k):
        if (k.get("mock_context") or {}).get("pick"):
            calls.append("pick")
            raise budget.BudgetBlocked("nema")
        calls.append(key)
        return real(key, **k)
    monkeypatch.setattr(h, "run_agent", run)
    monkeypatch.setattr(h, "prepare_social", lambda *a, **k: {})
    for _ in range(4):
        pipeline.advance_articles(limit=50)
    assert calls.count("pick") == 1, calls
    assert db.val("select state::text from articles where id = %s", [aid]) != "visuals"


def test_social_only_with_nina_off_still_finishes_the_package(monkeypatch):
    from tests.test_revision import _package
    aid = _package()
    db.exec("update articles set state = 'awaiting_approval' where id = %s", [aid])
    revision.request(aid, _owner(), "", "social")
    monkeypatch.setattr(h, "_networks_without_photo", lambda l: ["instagram"])
    monkeypatch.setattr(h, "_research_enabled", lambda: True)
    monkeypatch.setattr(h, "_stocks", lambda: [("pixabay", "k")])
    monkeypatch.setattr(h.images, "stock_search", lambda n, q, k: [
        {"image_url": "https://x/%d.jpg" % i, "preview_url": "https://x/p", "kind": "image", "alt": "a",
         "publisher": "Pixabay", "page_url": "https://x", "stock": True} for i in range(4)])
    monkeypatch.setattr(h.images, "fetch_preview", lambda u: b"x")
    monkeypatch.setattr(h, "_is_product_text", lambda v: False)
    db.exec("update agents set status = 'disabled' where key = 'designer'")
    try:
        for _ in range(3):
            pipeline.advance_articles(limit=50)
    finally:
        db.exec("update agents set status = 'enabled' where key = 'designer'")
    a = db.one("select state::text state, meta from articles where id = %s", [aid])
    assert a["state"] == "awaiting_approval" and a["meta"]["revision"]["status"] == "done"
