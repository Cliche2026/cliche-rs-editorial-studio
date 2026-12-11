"""OpenAI Responses request shape (no network)."""
import httpx
import pytest

from app.agents import providers


class R:
    def __init__(self, code, data):
        self.status_code, self._d = code, data
        self.text = str(data)

    def json(self):
        return self._d


def test_reasoning_model_gets_no_temperature_and_readable_errors(monkeypatch):
    sent = []
    ok = {"status": "completed", "output_text": '{"a": 1}', "usage": {"input_tokens": 5, "output_tokens": 3}}
    monkeypatch.setattr(httpx, "post", lambda url, json, **k: (sent.append(json), R(200, ok))[1])
    c = providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-6.1-terra", 0.7, 4000)
    assert c.data == {"a": 1}
    assert "temperature" not in sent[0] and sent[0]["reasoning"]["effort"] == "low"
    assert sent[0]["max_output_tokens"] == 4000 + providers.REASONING_HEADROOM

    providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "gpt-4.1", 0.7, 4000)
    assert sent[-1]["temperature"] == 0.7 and "reasoning" not in sent[-1]

    # an unclassified model that rejects temperature is retried once without it
    calls = []
    def post(url, json, **k):
        calls.append(dict(json))
        if "temperature" in json:
            return R(400, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}})
        return R(200, ok)
    monkeypatch.setattr(httpx, "post", post)
    providers.OpenAIProvider().complete("s", "u", {"type": "object"}, "future-model", 0.5, 100)
    assert len(calls) == 2 and "temperature" not in calls[1]

    monkeypatch.setattr(httpx, "post", lambda url, json, **k: R(400, {"error": {"message": "Invalid model\\nx"}}))
    with pytest.raises(providers.ProviderError, match=r"openai 400: Invalid model"):
        providers.OpenAIProvider().complete("s", "u", {}, "nope", None, 10)
