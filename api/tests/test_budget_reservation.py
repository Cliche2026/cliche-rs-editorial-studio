"""Review finding N02: every paid call is reserved at its real maximum before it reaches the provider.
A fake live provider stands in for OpenAI; nothing goes to the network."""
import threading

import pytest

from app import db
from app.agents import providers, runtime
from app.services import budget

AGENT = "quality_control"           # gpt-6.1-terra, 4000 max output tokens, reasoning model
MODEL = "gpt-6.1-terra"


class FakeProvider:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    def complete(self, system, user, schema, model, temperature, max_tokens, **_):
        self.calls.append(max_tokens)
        out = self.outputs.pop(0)
        if isinstance(out, Exception):
            raise out
        return providers.Completion(out, "{}", 1000, 2000, "openai", model)


@pytest.fixture
def live(monkeypatch):
    """Pretend the OpenAI integration is live; remove the non-test costs and reservations afterwards."""
    monkeypatch.setattr(runtime, "resolve_provider", lambda p: ("openai", False))
    before = db.val("select coalesce(max(created_at), now()) from cost_events")
    cfg = db.setting("budget", {})
    agent_cap = db.val("select monthly_budget_eur from agents where key = %s", [AGENT])
    holder = {}

    def use(outputs, remaining_eur=None, valid=None):
        fake = FakeProvider(outputs)
        monkeypatch.setattr(runtime, "get_provider", lambda name: fake)
        if valid is not None:
            seq = list(valid)
            monkeypatch.setattr(runtime, "_validate", lambda o, s: [] if seq.pop(0) else ["x: required"])
        if remaining_eur is not None:
            st = budget.status()
            db.exec("update settings set value = %s where key = 'budget'",
                    [{**cfg, "monthly_limit_eur": st["committed_eur"] + remaining_eur,
                      "economy_from_eur": 10_000, "critical_from_eur": 10_000}])
        holder["fake"] = fake
        return fake
    yield use
    db.exec("update settings set value = %s where key = 'budget'", [cfg])
    db.exec("update agents set monthly_budget_eur = %s where key = %s", [agent_cap, AGENT])
    db.exec("delete from cost_events where agent_key = %s and created_at > %s", [AGENT, before])
    db.exec("update budget_reservations set status = 'released' where agent_key = %s and status = 'held'", [AGENT])


def _max_cost():
    version = db.one("select v.* from agents a join agent_versions v on v.id = a.active_version_id where a.key = %s", [AGENT])
    price = budget.price_for("openai", MODEL)
    return version, price, budget.estimate_text_cost(price, 0, version["max_output_tokens"] + providers.REASONING_HEADROOM)


def test_reservation_covers_full_output_including_reasoning_headroom(live, monkeypatch):
    version, price, max_out_cost = _max_cost()
    assert providers.max_billable_output("openai", MODEL, 4000) == 4000 + providers.REASONING_HEADROOM
    assert providers.max_billable_output("openai", "gpt-4.1", 4000) == 4000
    held = []
    real = budget.reserve
    monkeypatch.setattr(budget, "reserve", lambda a, amt, *x: (held.append(amt), real(a, amt, *x))[1])
    live([{"ok": 1}], valid=[True])
    runtime.run_agent(AGENT, task={"t": 1}, trigger="test")
    assert held and held[0] >= max_out_cost          # the old 60 % estimate was below this
    assert held[0] > budget.estimate_text_cost(price, 0, int(version["max_output_tokens"] * 0.6))


def test_remaining_budget_below_max_request_blocks_before_provider(live):
    _, _, max_out_cost = _max_cost()
    fake = live([{"ok": 1}], remaining_eur=max_out_cost * 0.7)   # enough for the old 60 % estimate, not for the maximum
    with pytest.raises(budget.BudgetBlocked):
        runtime.run_agent(AGENT, task={"t": 2}, trigger="test")
    assert fake.calls == []
    run = db.one("select a.status from agent_runs a join agents g on g.id = a.agent_id where g.key = %s order by a.created_at desc limit 1", [AGENT])
    assert run["status"] == "blocked"


def test_repair_without_budget_is_not_called_and_reason_is_shown(live):
    _, _, max_out_cost = _max_cost()
    fake = live([{"bad": 1}, {"ok": 1}], remaining_eur=max_out_cost * 1.5, valid=[False, True])
    with pytest.raises(budget.BudgetBlocked, match="ponovni pokušaj nema budžeta"):
        runtime.run_agent(AGENT, task={"t": 3}, trigger="test")
    assert len(fake.calls) == 1                       # the repair never reached the provider
    run = db.one("""select r.* from agent_runs r join agents g on g.id = r.agent_id where g.key = %s
                    order by r.created_at desc limit 1""", [AGENT])
    assert run["status"] == "blocked" and "nema budžeta" in run["error"]
    # the first call was paid and is recorded; nothing stays held
    assert float(db.val("select sum(cost_eur) from cost_events where run_id = %s and not is_test", [run["id"]])) > 0
    assert db.val("select count(*) from budget_reservations where run_id = %s and status = 'held'", [run["id"]]) == 0


def test_repair_with_budget_gets_its_own_reservation(live):
    fake = live([{"bad": 1}, {"ok": 1}], valid=[False, True])
    r = runtime.run_agent(AGENT, task={"t": 4}, trigger="test")
    assert len(fake.calls) == 2 and r.output == {"ok": 1}
    assert db.val("select count(*) from budget_reservations where run_id = %s", [r.run_id]) == 2
    assert db.val("select count(*) from budget_reservations where run_id = %s and status = 'held'", [r.run_id]) == 0


def test_incomplete_and_invalid_answers_are_still_charged(live):
    fake = live([providers.ProviderError("openai incomplete: max_output_tokens", input_tokens=3000, output_tokens=12000)])
    with pytest.raises(providers.ProviderError):
        runtime.run_agent(AGENT, task={"t": 5}, trigger="test")
    run = db.one("""select r.* from agent_runs r join agents g on g.id = r.agent_id where g.key = %s
                    order by r.created_at desc limit 1""", [AGENT])
    assert run["output_tokens"] == 12000 and float(run["actual_cost_eur"]) > 0
    assert fake.calls


def test_openai_adapter_reports_usage_of_unusable_answers(monkeypatch):
    import httpx

    class R:
        status_code = 200
        def __init__(self, d): self._d, self.text = d, str(d)
        def json(self): return self._d
    monkeypatch.setattr(httpx, "post", lambda *a, **k: R({"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                                                          "usage": {"input_tokens": 10, "output_tokens": 20}}))
    with pytest.raises(providers.ProviderError) as e:
        providers.OpenAIProvider().complete("s", "u", {}, MODEL, None, 10)
    assert (e.value.input_tokens, e.value.output_tokens) == (10, 20)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: R({"status": "completed", "output_text": "nije json",
                                                          "usage": {"input_tokens": 7, "output_tokens": 9}}))
    with pytest.raises(providers.ProviderError) as e:
        providers.OpenAIProvider().complete("s", "u", {}, MODEL, None, 10)
    assert (e.value.input_tokens, e.value.output_tokens) == (7, 9)


def test_agent_cap_counts_its_own_held_reservations(live):
    agent = db.one("select * from agents where key = %s", [AGENT])
    spent = budget.agent_month_spend(AGENT) + budget.agent_held(AGENT)
    db.exec("update agents set monthly_budget_eur = %s where key = %s", [spent + 1.5, AGENT])
    agent = db.one("select * from agents where key = %s", [AGENT])
    results = []

    def take():
        try:
            results.append(budget.reserve(agent, 1.0, "qc", 3, None))
        except budget.BudgetBlocked as e:
            results.append(e)
    threads = [threading.Thread(target=take) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ok = [r for r in results if isinstance(r, str)]
    blocked = [r for r in results if isinstance(r, budget.BudgetBlocked)]
    assert len(ok) == 1 and len(blocked) == 1 and "mesečni budžet" in str(blocked[0])
    for r in ok:
        budget.release(r)
