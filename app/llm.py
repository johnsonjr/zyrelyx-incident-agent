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
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from . import stub


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0  # includes any reasoning
    cost_usd: float = 0.0

    def add(self, other: "Usage"):
        self.prompt_tokens += other.prompt_tokens
        self.completion_tokens += other.completion_tokens
        self.cost_usd += other.cost_usd


class LLMError(Exception):
    """A step that failed. `usage` is what it cost, or None if the provider did not say."""

    def __init__(self, message: str, usage: Usage | None = None):
        super().__init__(message)
        self.usage = usage


def parse_json(text: str) -> dict:
    if not isinstance(text, str):
        raise LLMError("provider content must be a string")
    t = re.sub(r"^```(?:json)?\s*", "", text.strip())
    t = re.sub(r"\s*```$", "", t)
    try:
        data = json.loads(t)
    except (ValueError, RecursionError) as e:
        raise LLMError("invalid JSON in provider reply") from e
    if not isinstance(data, dict):
        raise LLMError("provider reply must be a JSON object")
    return data


def _response_body(req: urllib.request.Request, provider: str, timeout: float) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            body = response.read(1_048_577)
        if len(body) > 1_048_576:
            raise LLMError("provider response exceeded size limit")
        return parse_json(body.decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise LLMError(f"{provider} refused or failed the request (HTTP {e.code})") from e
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
    timeout = 8.0  # seconds for one call

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        raise NotImplementedError


# ---------------------------------------------------------------- stub

class StubLLM(LLMClient):
    """Deterministic provider for tests, CI and the free demo. See stub.py."""

    name = "stub"
    model = "stub-deterministic"

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        return (stub.triage(json.loads(user)) if "TRIAGE" in system else stub.draft(user)), Usage()


# ---------------------------------------------------------------- openrouter

class OpenRouterLLM(LLMClient):
    name = "openrouter"

    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("LLM_MODEL", "anthropic/claude-haiku-4.5")
        self.key = os.environ.get("OPENROUTER_API_KEY", "")
        self.request_options: dict = {}  # extra fields for the request body
        if not self.key:
            raise LLMError("OPENROUTER_API_KEY is not set")

    def complete_json(self, system: str, user: str, max_tokens: int = 1500) -> tuple[dict, Usage]:
        d = self._send({
            "model": self.model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "max_tokens": max_tokens,
            **self.request_options,
        })
        usage = None
        try:
            if u := d.get("usage"):
                usage = _usage(u.get("prompt_tokens", 0), u.get("completion_tokens", 0), u.get("cost", 0.0))
            choice = d["choices"][0]
            if choice.get("finish_reason") == "length":
                raise LLMError(f"reply was cut off at the limit of {max_tokens} tokens")
            return parse_json(choice["message"]["content"]), usage or Usage()
        except LLMError as e:
            raise LLMError(str(e), usage) from e
        except (AttributeError, KeyError, IndexError, TypeError) as e:
            raise LLMError("invalid OpenRouter response envelope", usage) from e

    def _send(self, body: dict) -> dict:
        """Every request goes through here. The live evaluation meters it (eval/spend.py)."""
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}",
                     "Content-Type": "application/json"})
        return _response_body(req, self.name, self.timeout)


# ---------------------------------------------------------------- anthropic

_HAIKU_RATES = (0.10, 0.50)  # USD per 1M tokens in/out, prompts <=100K


class AnthropicLLM(LLMClient):
    name = "anthropic"

    def __init__(self, model: str | None = None):
        self.model = model or os.environ.get("LLM_MODEL", "claude-haiku-5-5")
        self.key = os.environ.get("ANTHROPIC_API_KEY", "")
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
        d = _response_body(req, self.name, self.timeout)
        usage = None
        try:
            if u := d.get("usage"):
                pin, pout = u.get("input_tokens", 0), u.get("output_tokens", 0)
                usage = _usage(pin, pout, 0.0)
                usage.cost_usd = pin / 1e6 * _HAIKU_RATES[0] + pout / 1e6 * _HAIKU_RATES[1]
            if d.get("stop_reason") == "max_tokens":
                raise LLMError(f"reply was cut off at the limit of {max_tokens} tokens")
            text = "".join(b["text"] for b in d["content"] if b.get("type") == "text")
            return parse_json(text), usage or Usage()
        except LLMError as e:
            raise LLMError(str(e), usage) from e
        except (AttributeError, KeyError, IndexError, TypeError) as e:
            raise LLMError("invalid Anthropic response envelope", usage) from e


def get_client(provider: str | None = None) -> LLMClient:
    p = (provider or os.environ.get("LLM_PROVIDER", "stub")).lower()
    if p == "openrouter":
        return OpenRouterLLM()
    if p == "anthropic":
        return AnthropicLLM()
    if p == "stub":
        return StubLLM()
    raise LLMError(f"unknown LLM provider: {p}")
