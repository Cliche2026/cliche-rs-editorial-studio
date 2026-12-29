"""AI provider adapters. Each returns parsed JSON plus token usage.

Which provider actually runs is decided by the 'openai' / 'anthropic' integration mode:
  live  -> real API call (paid, needs API key in the environment)
  test  -> the deterministic MockProvider; output is clearly labelled [TEST] and costs nothing
The model configured on the agent version is kept, so switching to live needs no other change.
"""
import base64
import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .. import db
from ..config import get_settings


class ProviderError(Exception):
    def __init__(self, msg: str, retryable: bool = False, input_tokens: int = 0, output_tokens: int = 0,
                 billed_unknown: bool = False):
        super().__init__(msg)
        self.retryable = retryable
        # tokens the provider billed although the answer is unusable (incomplete, not JSON)
        self.input_tokens, self.output_tokens = input_tokens, output_tokens
        # the request may have been processed but we never saw usage (network error / timeout)
        self.billed_unknown = billed_unknown


class QuotaExhausted(ProviderError):
    """The provider account has no credits left (OpenAI 429 insufficient_quota). Not a fault of the job: work waits and
    goes on by itself once the owner tops up the account (2026-12-16, every call failed from 08:31 with 'no credits')."""


@dataclass
class Completion:
    data: dict
    text: str
    input_tokens: int
    output_tokens: int
    provider: str
    model: str
    simulated: bool = False
    raw: dict = field(default_factory=dict)


def integration_mode(key: str) -> str:
    return db.val("select mode::text from integrations where key = %s", [key]) or "disabled"


def resolve_provider(provider: str) -> tuple[str, bool]:
    """Returns (provider_to_use, simulated)."""
    if provider in ("mock", "none"):
        return "mock", True
    mode = integration_mode(provider)
    if mode == "live" and get_settings().secret("OPENAI_API_KEY" if provider == "openai" else "ANTHROPIC_API_KEY"):
        return provider, False
    return "mock", True


def _extract_json(text: str) -> dict:
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("{"):]
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < 0:
        raise ProviderError("model did not return JSON")
    return json.loads(t[start:end + 1])


REASONING_HEADROOM = 8000


def _is_reasoning_model(model: str) -> bool:
    """GPT-5/6 families and o-series are reasoning models: no temperature, they take reasoning.effort."""
    m = model.lower()
    return m.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))


def max_billable_output(provider: str, model: str, max_tokens: int) -> int:
    """The most output tokens one call can be billed for: exactly what the adapter sends as its limit.
    The budget reservation uses this, so it always covers the worst case (review finding N02)."""
    if provider == "openai" and _is_reasoning_model(model):
        return max_tokens + REASONING_HEADROOM
    return max_tokens


class OpenAIProvider:
    name = "openai"

    def __init__(self) -> None:
        self.key = get_settings().secret("OPENAI_API_KEY")
        cfg = db.val("select config from integrations where key = 'openai'") or {}
        from ..adapters.base import EndpointNotAllowed, check_endpoint
        try:  # the API key is only ever sent to an allowed host
            self.base = check_endpoint(cfg.get("base_url", "https://api.openai.com/v1")).rstrip("/")
        except EndpointNotAllowed as e:
            raise ProviderError(f"openai: {e}") from e

    def _post(self, path: str, body: dict) -> dict:
        return self._post_raw(path, body).json()

    def _post_raw(self, path: str, body: dict) -> httpx.Response:
        try:
            # long articles from a reasoning model can take a few minutes
            r = httpx.post(f"{self.base}{path}", json=body, timeout=max(get_settings().http_timeout * 5, 300),
                           headers={"Authorization": f"Bearer {self.key}"})
        except httpx.HTTPError as e:
            raise ProviderError(f"openai network error: {e}", retryable=True, billed_unknown=True) from e
        if r.status_code >= 400:
            try:  # one readable line for the dashboard banner instead of a raw JSON dump
                msg = r.json()["error"]["message"]
            except Exception:
                msg = " ".join(r.text.split())
            try:
                code = (r.json().get("error") or {}).get("code") or ""
            except Exception:
                code = ""
            if r.status_code == 429 and (code == "insufficient_quota" or "credits" in msg.lower() or "quota" in msg.lower()):
                raise QuotaExhausted(f"openai {r.status_code}: {msg[:400]}")
            raise ProviderError(f"openai {r.status_code}: {msg[:400]}", retryable=r.status_code in (429, 500, 502, 503))
        return r

    def complete(self, system: str, user: str, schema: dict, model: str, temperature: float | None,
                 max_tokens: int, images: list[tuple[str, bytes]] | None = None, web_search: dict | None = None,
                 **_: Any) -> Completion:
        reasoning = _is_reasoning_model(model)
        content: Any = user
        if images:  # small previews the model looks at (Designer picking photos); low detail keeps it cheap
            content = [{"type": "input_text", "text": user}]
            for label, data in images:
                content += [{"type": "input_text", "text": f"Slika {label}:"},
                            {"type": "input_image", "image_url": "data:image/jpeg;base64," + base64.b64encode(data).decode(),
                             "detail": "low"}]
        body: dict = {"model": model,
                      # reasoning models count their hidden reasoning in max_output_tokens: leave headroom for it
                      "max_output_tokens": max_billable_output("openai", model, max_tokens),
                      "input": [{"role": "system", "content": system}, {"role": "user", "content": content}],
                      "text": {"format": {"type": "json_schema", "name": "studio_output", "schema": schema, "strict": False}}}
        if web_search:  # owner 2026-12-15: the writer looks up real product pages (links, prices) on the web
            tool: dict = {"type": "web_search", "search_context_size": web_search.get("context", "low")}
            if web_search.get("country"):
                tool["user_location"] = {"type": "approximate", "country": web_search["country"],
                                         "timezone": web_search.get("timezone", "Europe/Belgrade")}
            body["tools"] = [tool]
            body["max_tool_calls"] = int(web_search.get("max_calls", 5))
            body["include"] = ["web_search_call.action.sources"]
        if reasoning:
            cfg = db.val("select config from integrations where key = 'openai'") or {}
            body["reasoning"] = {"effort": cfg.get("reasoning_effort", "low")}
        elif temperature is not None:  # reasoning models reject temperature with a 400
            body["temperature"] = float(temperature)
        try:
            data = self._post("/responses", body)
        except ProviderError as e:  # a model we did not classify: retry once without the rejected parameter
            bad = next((p for p in ("temperature", "reasoning") if p in body and f"'{p}'" in str(e)), None)
            if not bad and "tools" in body and any(w in str(e) for w in ("web_search", "tools", "max_tool_calls", "include")):
                bad = "tools"   # a model without web search still writes, the links are then checked on our side only
            if not bad:
                raise
            body.pop(bad)
            if bad == "tools":
                body.pop("max_tool_calls", None)
                body.pop("include", None)
            data = self._post("/responses", body)
        usage = data.get("usage") or {}
        in_tok, out_tok = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        if data.get("status") == "incomplete":  # billed even though unusable: carry the usage to the cost record
            raise ProviderError(f"openai incomplete: {(data.get('incomplete_details') or {}).get('reason', 'unknown')}",
                                retryable=False, input_tokens=in_tok, output_tokens=out_tok)
        text = data.get("output_text") or "".join(
            c.get("text", "") for o in data.get("output", []) for c in (o.get("content") or []) if c.get("type") in ("output_text", "text"))
        try:
            parsed = _extract_json(text)
        except (ProviderError, ValueError) as e:
            raise ProviderError(f"openai: model did not return valid JSON ({e})", input_tokens=in_tok,
                                output_tokens=out_tok) from e
        searches = [o for o in data.get("output", []) if o.get("type") == "web_search_call"]
        found: list[str] = []
        for o in searches:
            for src in ((o.get("action") or {}).get("sources") or []):
                if isinstance(src, dict) and src.get("url") and src["url"] not in found:
                    found.append(src["url"])
        for o in data.get("output", []):   # links the model cited in its answer
            for c in (o.get("content") or []):
                for an in (c.get("annotations") or []):
                    if an.get("type") == "url_citation" and an.get("url") and an["url"] not in found:
                        found.append(an["url"])
        return Completion(parsed, text, in_tok, out_tok, "openai", model,
                          raw={"id": data.get("id"), "web_search_calls": len(searches), "web_sources": found[:200]})

    def image(self, prompt: str, size: str = "1536x1024", model: str = "gpt-image-2.6-flare", quality: str = "medium",
              usage: dict | None = None) -> bytes:
        data = self._post("/images/generations", {"model": model, "prompt": prompt, "size": size, "quality": quality, "n": 1})
        if usage is not None:  # billed tokens, so the Budget records what OpenAI really charged
            usage.update(data.get("usage") or {})
        return base64.b64decode(data["data"][0]["b64_json"])

    def edit_image(self, image_png: bytes, prompt: str, *, mask_png: bytes | None = None, size: str = "1536x1024",
                   model: str = "gpt-image-2.6-sunburst", quality: str = "medium", usage: dict | None = None) -> bytes:
        """Owner 2026-12-29 (V12): processing of an EXISTING photo, POST /v1/images/edits (OpenAI API reference, Images →
        Create image edit): the original as the image input, Nina's prompt, an optional mask (transparent = may be
        painted), one output (n=1), not stored at OpenAI (store=false). Usage tokens go to the Budget like a generation."""
        b64 = lambda b: "data:image/png;base64," + base64.b64encode(b).decode()  # noqa: E731
        body = {"model": model, "prompt": prompt, "images": [{"image_url": b64(image_png)}], "size": size,
                "quality": quality, "n": 1, "output_format": "jpeg", "store": False}
        if mask_png is not None:
            body["mask"] = {"image_url": b64(mask_png)}
        r = self._post_raw("/images/edits", body)
        try:   # an answer 200 is billed even when it carries no picture: never treated as an unpaid call
            data = r.json()
            if usage is not None:
                usage.update(data.get("usage") or {})
            return base64.b64decode(data["data"][0]["b64_json"], validate=True)
        except Exception as e:  # noqa: BLE001
            raise ProviderError(f"openai images/edits: odgovor bez slike ({type(e).__name__})", billed_unknown=True) from e

    def embed(self, texts: list[str], model: str = "text-embedding-3-small") -> tuple[list[list[float]], int]:
        data = self._post("/embeddings", {"model": model, "input": texts})
        return [d["embedding"] for d in data["data"]], data.get("usage", {}).get("total_tokens", 0)


class AnthropicProvider:
    name = "anthropic"

    def __init__(self) -> None:
        self.key = get_settings().secret("ANTHROPIC_API_KEY")

    def complete(self, system: str, user: str, schema: dict, model: str, temperature: float | None,
                 max_tokens: int, images: list[tuple[str, bytes]] | None = None, **_: Any) -> Completion:
        content: Any = user
        if images:
            content = [{"type": "text", "text": user}]
            for label, data in images:
                content += [{"type": "text", "text": f"Slika {label}:"},
                            {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                         "data": base64.b64encode(data).decode()}}]
        body = {"model": model, "max_tokens": max_tokens, "system": system,
                "messages": [{"role": "user", "content": content}],
                "tools": [{"name": "studio_output", "description": "Return the result", "input_schema": schema}],
                "tool_choice": {"type": "tool", "name": "studio_output"}}
        if temperature is not None:
            body["temperature"] = float(temperature)
        try:
            r = httpx.post("https://api.anthropic.com/v1/messages", json=body, timeout=get_settings().http_timeout * 3,
                           headers={"x-api-key": self.key or "", "anthropic-version": "2023-06-01"})
        except httpx.HTTPError as e:
            raise ProviderError(f"anthropic network error: {e}", retryable=True, billed_unknown=True) from e
        if r.status_code >= 400:
            raise ProviderError(f"anthropic {r.status_code}: {r.text[:500]}", retryable=r.status_code in (429, 500, 529))
        d = r.json()
        block = next((b for b in d.get("content", []) if b.get("type") == "tool_use"), None)
        u = d.get("usage") or {}
        if not block:
            raise ProviderError("anthropic returned no structured output", input_tokens=u.get("input_tokens", 0),
                                output_tokens=u.get("output_tokens", 0))
        return Completion(block["input"], json.dumps(block["input"], ensure_ascii=False), u.get("input_tokens", 0),
                          u.get("output_tokens", 0), "anthropic", model)


class MockProvider:
    """Deterministic test-mode provider. Never calls the network, costs nothing, output marked [TEST]."""
    name = "mock"

    def complete(self, system: str, user: str, schema: dict, model: str, temperature: float | None,
                 max_tokens: int, agent_key: str = "", context: dict | None = None, **_: Any) -> Completion:
        from .mock import generate
        t0 = time.time()
        text = json.dumps(generate(agent_key, context or {}, schema), ensure_ascii=False, default=str)
        data = json.loads(text)
        _ = t0
        return Completion(data, text, max(1, len(system + user) // 4), max(1, len(text) // 4), "mock", model, simulated=True)

    def image(self, prompt: str, size: str = "1024x1536", **_: Any) -> bytes:
        from ..services.renderer import placeholder_photo
        w, h = (int(x) for x in size.split("x"))
        return placeholder_photo(prompt, w, h)

    def edit_image(self, image_png: bytes, prompt: str, *, mask_png: bytes | None = None, size: str = "1536x1024",
                   **_: Any) -> bytes:
        """Test stand-in of an image edit: paints a deterministic textured scene where the mask allows, keeps the rest.
        No network, no cost."""
        import hashlib
        import io as _io
        from PIL import Image, ImageDraw, ImageFilter
        src = Image.open(_io.BytesIO(image_png)).convert("RGB")
        w, h = src.size
        seed = int(hashlib.md5(prompt.encode()).hexdigest()[:6], 16)
        top, bot = ((seed >> 16) & 255, 120 + (seed >> 8) % 80, 90 + seed % 90), (60 + seed % 60, 45, 40)
        scene = Image.new("RGB", (w, h))
        d = ImageDraw.Draw(scene)
        for y in range(h):
            t = y / max(1, h - 1)
            d.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))
        for i in range(60):   # surfaces and soft shapes: a scene, not a plain backdrop
            x0, y0 = (seed * (i + 3) * 7919) % w, (seed * (i + 5) * 104729) % h
            d.ellipse([x0, y0, x0 + 40 + i * 9, y0 + 30 + i * 5], fill=((i * 37) % 255, (i * 59) % 255, (i * 83) % 255))
        scene = scene.filter(ImageFilter.GaussianBlur(3))
        if mask_png is not None:
            keep = Image.open(_io.BytesIO(mask_png)).convert("RGBA").getchannel("A")
            scene.paste(src, (0, 0), keep)
        buf = _io.BytesIO()
        scene.save(buf, "JPEG", quality=90)
        return buf.getvalue()

    def embed(self, texts: list[str], **_: Any) -> tuple[list[list[float]], int]:
        import hashlib
        out = []
        for t in texts:
            vec = [0.0] * 1536
            for word in t.lower().split():
                h = int(hashlib.md5(word.encode()).hexdigest(), 16)
                vec[h % 1536] += 1.0
            norm = sum(v * v for v in vec) ** 0.5 or 1.0
            out.append([v / norm for v in vec])
        return out, 0


def get_provider(name: str):
    return {"openai": OpenAIProvider, "anthropic": AnthropicProvider}.get(name, MockProvider)()
