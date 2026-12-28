"""ONE LLM client interface, provider-swappable via env.

Providers:
  LLM_PROVIDER=stub       deterministic offline provider (tests, CI)
  LLM_PROVIDER=openrouter live route via OpenRouter (key: OPENROUTER_API_KEY)
  LLM_PROVIDER=anthropic  direct Anthropic API (key: ANTHROPIC_API_KEY)

Every call returns (parsed_json_dict, Usage). Agent prompts ask for JSON
only; parsing tolerates markdown code fences.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import urllib.request
from dataclasses import dataclass

from . import settings


class LLMError(Exception):
    pass


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, other: "Usage"):
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.cost_usd += other.cost_usd


def _reject_constant(value: str):
    raise ValueError(f"invalid JSON constant {value}")


def _finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("number is not finite")
    return result


def strict_loads(text: str | bytes):
    """json.loads that only accepts values the API can send back out: finite
    numbers, encodable text and modest nesting. Raises ValueError otherwise."""
    try:
        data = json.loads(text, parse_constant=_reject_constant, parse_float=_finite_float)
    except RecursionError as e:
        raise ValueError("JSON is nested too deeply") from e
    level = [data]
    for _ in range(20):
        level = [v for node in level if isinstance(node, (dict, list))
                 for v in (node.values() if isinstance(node, dict) else node)]
        if not level:
            break
    else:
        raise ValueError("JSON is nested too deeply")
    json.dumps(data, ensure_ascii=False).encode("utf-8")
    return data


def parse_json(text: str) -> dict:
    if not isinstance(text, str):
        raise LLMError("provider content must be a string")
    t = re.sub(r"^```(?:json)?\s*", "", text.strip())
    t = re.sub(r"\s*```$", "", t)
    try:
        data = strict_loads(t)
    except ValueError as e:
        raise LLMError("invalid JSON in provider reply") from e
    if not isinstance(data, dict):
        raise LLMError("provider reply must be a JSON object")
    return data


def _response_body(req: urllib.request.Request, provider: str) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=8) as response:
            body = response.read(1_048_577)
        if len(body) > 1_048_576:
            raise LLMError("provider response exceeded size limit")
        return parse_json(body.decode("utf-8"))
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise LLMError(f"{provider} transport failed") from e


def _usage(prompt, completion, cost) -> Usage:
    if (type(prompt) is not int or type(completion) is not int
            or not 0 <= prompt <= 1_000_000_000 or not 0 <= completion <= 1_000_000_000
            or type(cost) not in (float, int) or not 0 <= cost <= 1_000_000):
        raise LLMError("invalid provider usage")
    return Usage(prompt, completion, float(cost))


class LLMClient:
    name = "base"
    model = ""

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        raise NotImplementedError


# ---------------------------------------------------------------- stub

_STUB_TRIAGE = {
    "severity": "SEV1",
    "service": "payments-api",
    "summary": "Elevated 5xx and latency on /charge; DB pool saturation suspected.",
    "suspected_area": "db_connection_pool",
}

_STUB_CLAIMS = [
    {"text": "checkout-api v2.14.0 was deployed at 02:07:41 UTC.", "kind": "deploy",
     "citations": ["events:deploys"], "facts": {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"}},
    {"text": "The deploy shipped retry_policy with backoff_ms=0 (max_retries=5).", "kind": "config",
     "citations": ["logs:checkout-api"], "facts": {"service": "checkout-api", "setting": "backoff_ms", "value": "0"}},
    {"text": "checkout-api retry attempts rose from ~40/min to ~3,900/min starting 02:08.", "kind": "metric_change",
     "citations": ["metrics:clients"], "facts": {"metric": "retry_attempts_per_min", "from": 40, "to": 3900}},
    {"text": "The payments-api DB connection pool saturated at 40/40 with a wait queue of 137.", "kind": "metric_change",
     "citations": ["metrics:pool"], "facts": {"metric": "pool_active", "from": 12, "to": 40}},
    {"text": "payments-api logged connection acquire timeouts (pool=40/40) from 02:12.", "kind": "log_pattern",
     "citations": ["logs:payments-api"], "facts": {"service": "payments-api", "pattern": "connection acquire timeout", "from_time": "02:12"}},
    {"text": "p99 latency on /charge rose from ~210ms to ~4,800ms and the 5xx rate from 0.1% to 18%.", "kind": "metric_change",
     "citations": ["metrics:http"], "facts": {"metric": "p99_ms", "from": 210, "to": 4800}},
    {"text": "checkout-api stayed healthy (HTTP 200) for the whole incident.", "kind": "health",
     "citations": ["health:checkout-api"], "facts": {"service": "checkout-api", "status_summary": "healthy_throughout"}},
    {"text": "payments-api health degraded from ~02:12, returning intermittent 503 db_pool exhausted.", "kind": "health",
     "citations": ["health:payments-api"], "facts": {"service": "payments-api", "status_summary": "degraded"}},
    {"text": "The outage was caused by the payments-db TLS certificate expiring.", "kind": "root_cause",
     "citations": ["logs:payments-api"], "facts": {"cause": "tls_expiry"}},
    {"text": "payments-db crashed and restarted at 02:12.", "kind": "root_cause",
     "citations": ["metrics:pool"], "facts": {"cause": "db_crash"}},
    {"text": "A surge in end-user traffic caused the overload.", "kind": "root_cause",
     "citations": ["metrics:http"], "facts": {"cause": "traffic_surge"}},
    {"text": "Root cause: the v2.14.0 retry storm (backoff_ms=0) saturated the payments-api DB connection pool.", "kind": "root_cause",
     "citations": ["events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"],
     "facts": {"cause": "retry_storm_pool_saturation"}},
]


class StubLLM(LLMClient):
    """Deterministic provider: fixed triage + a draft that deliberately
    includes the three planted false claims, so the verifier's rejections
    are exercised identically in every offline run."""

    name = "stub"
    model = "stub-deterministic"

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        if "TRIAGE" in system:
            return dict(_STUB_TRIAGE), Usage()
        if "DRAFT" in system:
            return {"claims": [dict(c) for c in _STUB_CLAIMS]}, Usage()
        return {}, Usage()


# ---------------------------------------------------------------- openrouter

class OpenRouterLLM(LLMClient):
    name = "openrouter"

    def __init__(self, model: str | None = None):
        self.model = model or settings.text("LLM_MODEL", "anthropic/claude-haiku-4.5")
        self.key = settings.text("OPENROUTER_API_KEY")
        if not self.key:
            raise LLMError("OPENROUTER_API_KEY is not set")

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "usage": {"include": True},
        }).encode()
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions", data=body,
            headers={"Authorization": f"Bearer {self.key}",
                     "Content-Type": "application/json"})
        d = _response_body(req, self.name)
        try:
            u = d.get("usage") or {}
            usage = _usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0),
                           u.get("cost", 0.0))
            return parse_json(d["choices"][0]["message"]["content"]), usage
        except (AttributeError, KeyError, IndexError, TypeError) as e:
            raise LLMError("invalid OpenRouter response envelope") from e


# ---------------------------------------------------------------- anthropic

_HAIKU_RATES = (0.10, 0.50)  # USD per 1M tokens in/out, prompts <=100K


class AnthropicLLM(LLMClient):
    name = "anthropic"

    def __init__(self, model: str | None = None):
        self.model = model or settings.text("LLM_MODEL", "claude-haiku-5-5")
        self.key = settings.text("ANTHROPIC_API_KEY")
        if not self.key:
            raise LLMError("ANTHROPIC_API_KEY is not set")

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        body = json.dumps({
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "thinking": {"type": "disabled"},
            "messages": [{"role": "user", "content": user}],
        }).encode()
        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages", data=body,
            headers={"x-api-key": self.key, "anthropic-version": "2023-06-01",
                     "Content-Type": "application/json"})
        d = _response_body(req, self.name)
        try:
            u = d.get("usage") or {}
            pin, pout = u.get("input_tokens", 0), u.get("output_tokens", 0)
            usage = _usage(pin, pout, 0.0)
            usage.cost_usd = pin / 1e6 * _HAIKU_RATES[0] + pout / 1e6 * _HAIKU_RATES[1]
            text = "".join(b["text"] for b in d["content"] if b.get("type") == "text")
            return parse_json(text), usage
        except (AttributeError, KeyError, IndexError, TypeError) as e:
            raise LLMError("invalid Anthropic response envelope") from e


def get_client(provider: str | None = None) -> LLMClient:
    p = (provider or settings.provider()).lower()
    if p == "openrouter":
        return OpenRouterLLM()
    if p == "anthropic":
        return AnthropicLLM()
    if p == "stub":
        return StubLLM()
    raise LLMError(f"unknown LLM provider: {p}")
