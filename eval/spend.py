"""The spend guard for live evaluations: prices, a ledger and a metered client.

A request is sent only if its worst case still fits the budget. The worst case is
one token per byte of the request, plus a margin for what the provider adds, plus
the whole output limit. The request itself holds OpenRouter to those prices and
to providers that respect the limit.
"""
from __future__ import annotations

import http.client
import json
import math
import os
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.llm import LLMError, OpenRouterLLM
from eval.run_eval import RunStopped

MODELS_URL = "https://openrouter.ai/api/v1/models"
_LIST_LIMIT_BYTES = 20_000_000
_EXTRA_PROMPT_TOKENS = 500
# Refused before a model ran. All but a rate limit would happen again.
_REFUSED = {400, 401, 402, 403, 404, 413, 422, 429}
_RATE_LIMITED = 429
_NEVER_SENT = (socket.gaierror, ConnectionRefusedError, ssl.SSLCertVerificationError)


class BudgetExceeded(RunStopped):
    """The next call might not fit the budget, so it was not sent."""


class ModelStopped(RunStopped):
    """More calls to this model would fail the same way, or cost more than they should."""


@dataclass(frozen=True)
class Model:
    """A model and what it charges, in USD per token."""

    id: str
    prompt: float
    completion: float
    cache_write: float = 0.0
    request: float = 0.0
    effort: str | None = None

    def options(self) -> dict:
        """What every request adds to the app's own fields."""
        provider = {
            # A provider that can't limit the output would otherwise ignore the limit.
            "require_parameters": True,
            "max_price": {"prompt": per_million(self.prompt), "completion": per_million(self.completion),
                          "request": self.request},
        }
        return {"provider": provider, **({"reasoning": {"effort": self.effort}} if self.effort else {})}

    def cost(self, prompt_tokens: float, completion_tokens: float) -> float:
        return prompt_tokens * self.prompt + completion_tokens * self.completion + self.request

    def worst_case(self, request_bytes: int, max_tokens: int) -> float:
        # A provider can charge its cache-write price for a prompt it chooses to cache.
        return ((request_bytes + _EXTRA_PROMPT_TOKENS) * max(self.prompt, self.cache_write)
                + max_tokens * self.completion + self.request)


def per_million(price: float) -> float:
    return round(price * 1e6, 6)


def _pinned(name: str, prompt: float, completion: float, cache_write: float, effort: str | None) -> Model:
    return Model(name, prompt / 1e6, completion / 1e6, cache_write / 1e6, effort=effort)


DEFAULT_MODELS = ("anthropic/claude-sonnet-5.6", "google/gemini-helium", "openai/gpt-6.2-sol")
BASELINE = "anthropic/claude-haiku-4.5"
# From OpenRouter's model list on this day, for when the list can't be read.
PINNED_ON = "Dec 29, 2026"
PINNED = {model.id: model for model in (
    _pinned("anthropic/claude-sonnet-5.6", 2, 10, 2.5, "low"),
    _pinned("google/gemini-helium", 1.5, 7.5, 0, "low"),
    _pinned("openai/gpt-6.2-sol", 2, 10, 2.5, "low"),
    _pinned(BASELINE, 1, 5, 1.25, None))}


def _amount(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _listed(entry: dict) -> Model:
    # A model needs these two. The others are listed only where they apply.
    prices = {"prompt": entry["pricing"]["prompt"], "completion": entry["pricing"]["completion"],
              **{name: entry["pricing"].get(name) or 0
                 for name in ("internal_reasoning", "input_cache_write", "request")}}
    prices = {name: float(value) for name, value in prices.items()}
    if not all(map(_amount, prices.values())):  # -1 stands for a price that varies
        raise ValueError("no fixed price")
    efforts = (entry.get("reasoning") or {}).get("supported_efforts") or []
    return Model(entry["id"], prices["prompt"], max(prices["completion"], prices["internal_reasoning"]),
                 prices["input_cache_write"], prices["request"], "low" if "low" in efforts else None)


def price_list(timeout: float = 20.0) -> dict[str, Model] | None:
    """OpenRouter's public model list, or None if it can't be read. Sends no key."""
    try:
        with urllib.request.urlopen(MODELS_URL, timeout=timeout) as response:
            entries = json.loads(response.read(_LIST_LIMIT_BYTES))["data"]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return None
    models = {}
    for entry in entries if isinstance(entries, list) else []:
        try:
            model = _listed(entry)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        models[model.id] = model
    return models or None


class Ledger:
    """Every paid call in one results folder, in an append-only file.

    A call counts at its worst case from just before it is sent until its cost is
    known. A crash, a timeout or an unreadable reply leaves it there, so a total
    can be too high but not too low.
    """

    def __init__(self, path: Path, budget: float):
        if not _amount(budget) or not budget:
            raise ValueError("the budget must be a positive number")
        self.path, self.budget = path, budget
        self._calls: dict[int, dict] = {}
        self._open: set[int] = set()
        self._changed = threading.Condition()
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        for number, line in enumerate(lines, 1):
            try:
                entry = json.loads(line)
                if type(entry["call"]) is not int or not _amount(entry["counted_usd"]):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                raise ValueError(f"{path} is damaged at line {number}, so what was spent is not known") from None
            self._calls.setdefault(entry["call"], {}).update(entry)

    @property
    def spent(self) -> float:
        with self._changed:
            return self._total()

    @property
    def last(self) -> int:
        with self._changed:
            return max(self._calls, default=0)

    def since(self, number: int) -> list[dict]:
        """The calls made after call `number`."""
        with self._changed:
            return [dict(call) for key, call in sorted(self._calls.items()) if key > number]

    def reserve(self, worst: float, **details) -> int:
        """Record a call that is about to be sent, or refuse it."""
        with self._changed:
            spent = self._total()
            if not spent + worst <= self.budget:
                raise BudgetExceeded(f"${spent:.4f} of ${self.budget:.2f} is used and the next call "
                                     f"could cost up to ${worst:.4f}, so it was not sent")
            number = max(self._calls, default=0) + 1
            self._write({"call": number, "event": "sent", **details, "counted_usd": worst})
            self._open.add(number)
            return number

    def settle(self, number: int, **result) -> None:
        with self._changed:
            self._write({"call": number, "event": "settled", **result})
            self._open.discard(number)
            self._changed.notify_all()

    def wait(self, seconds: float) -> bool:
        """Wait for calls the pipeline gave up on, so that no two overlap."""
        with self._changed:
            return self._changed.wait_for(lambda: not self._open, seconds)

    def _total(self) -> float:
        return math.fsum(call["counted_usd"] for call in self._calls.values())

    def _write(self, entry: dict) -> None:
        entry["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(entry) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._calls.setdefault(entry["call"], {}).update(entry)


class MeteredOpenRouter(OpenRouterLLM):
    """The app's OpenRouter client with the ledger in front of every request."""

    def __init__(self, model: Model, ledger: Ledger, timeout: float):
        super().__init__(model.id)
        self.key = self.key.strip()
        self.charges, self.ledger, self.timeout = model, ledger, timeout
        self.request_options = model.options()
        self.scenario = ""

    def _send(self, body: dict) -> dict:
        request_bytes = len(json.dumps(body).encode())
        worst = self.charges.worst_case(request_bytes, body["max_tokens"])
        call = self.ledger.reserve(
            worst, model=self.model, scenario=self.scenario, step=step(body["messages"][0]["content"]),
            request_bytes=request_bytes, max_tokens=body["max_tokens"])
        result = {"counted_usd": worst, "basis": "cost not known, counted at its worst case"}
        started = time.monotonic()
        try:
            reply = super()._send(body)
            result.update(self._charged(reply))
            if error := reply.get("error"):
                message = error.get("message") if isinstance(error, dict) else error
                raise LLMError(f"openrouter reported an error: {self._clean(message)}")
            if result["counted_usd"] > worst:
                raise ModelStopped(f"a call cost ${result['counted_usd']:.4f}, more than its worst case of "
                                   f"${worst:.4f}, so the prices can't be relied on")
            return reply
        except LLMError as error:
            cause, status, turned_away = error.__cause__, None, False
            result["problem"] = str(error)
            if isinstance(cause, urllib.error.HTTPError):
                status, turned_away = cause.code, cause.code in _REFUSED
                result["problem"] += f": {self._explanation(cause)}"
            elif isinstance(cause, urllib.error.URLError):
                turned_away = isinstance(cause.reason, _NEVER_SENT)
                result["problem"] += f": {self._clean(cause.reason)}"
            elif isinstance(cause, OSError):
                result["problem"] += f": {self._clean(cause)}"
            if turned_away:
                result.update(counted_usd=0.0, basis="no model ran, not billed")
                if status != _RATE_LIMITED:
                    raise ModelStopped(result["problem"]) from None
            raise
        finally:
            self.ledger.settle(call, seconds=round(time.monotonic() - started, 2), **result)

    def _charged(self, reply: dict) -> dict:
        """What a reply cost, and the counts it is based on."""
        usage = reply.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        details = usage.get("completion_tokens_details")
        found = {"generation": reply.get("id"), "provider": reply.get("provider"),
                 "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
                 "reasoning_tokens": details.get("reasoning_tokens") if isinstance(details, dict) else None}
        cost = usage.get("cost")
        if usage.get("is_byok") and _amount(cost):
            # With the account's own provider key, `cost` is only OpenRouter's fee.
            split = usage.get("cost_details")
            upstream = split.get("upstream_inference_cost") if isinstance(split, dict) else None
            cost = cost + upstream if _amount(upstream) else None
        if _amount(cost):
            return {**found, "counted_usd": cost, "basis": "reported by OpenRouter"}
        return found

    def _explanation(self, error: urllib.error.HTTPError) -> str:
        try:
            return self._clean(json.loads(error.read(20_000))["error"]["message"])
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
            return self._clean(error.reason)

    def _clean(self, text) -> str:
        return " ".join(str(text).replace(self.key, "[key removed]").split())[:300]


def step(system: str) -> str:
    """The pipeline step a system prompt belongs to: triage or draft."""
    return system.split(maxsplit=1)[0].lower()
