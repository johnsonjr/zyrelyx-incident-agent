"""The spend guard for live evaluations: prices, a ledger and a metered client.

A request is sent only if its worst case still fits the budget. The worst case is
one token per byte of the request, plus a margin for what the provider adds, plus
the whole output limit, each at the highest price listed for it. The request itself
holds OpenRouter to providers that respect the limit and list no higher price.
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
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from app.llm import LLMError, OpenRouterLLM
from eval.run_eval import RunStopped

MODELS_URL = "https://openrouter.ai/api/v1/models"
_LIST_LIMIT_BYTES = 20_000_000
_EXTRA_PROMPT_TOKENS = 500
_LONGEST_PROMPT = 30_000  # tokens; prices that start above it are left out, so a longer one is never sent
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
    prompt_at_most: float  # a provider may cache a prompt unasked, and charge more for that
    request: float = 0.0
    effort: str | None = None
    endpoints: tuple[str, ...] = ()  # the only ones that may answer
    ignored: tuple[str, ...] = ()

    def options(self) -> dict:
        """What every request adds to the app's own fields."""
        provider = {
            # A provider that can't limit the output would otherwise ignore the limit.
            "require_parameters": True,
            "max_price": {"prompt": per_million(self.prompt), "completion": per_million(self.completion),
                          "request": self.request},
            "only": list(self.endpoints), **({"ignore": list(self.ignored)} if self.ignored else {}),
        }
        return {"provider": provider, **({"reasoning": {"effort": self.effort}} if self.effort else {})}

    def cost(self, prompt_tokens: float, completion_tokens: float) -> float:
        return prompt_tokens * self.prompt + completion_tokens * self.completion + self.request

    def worst_case(self, request_bytes: int, max_tokens: int) -> float:
        prompt = request_bytes + _EXTRA_PROMPT_TOKENS
        if prompt > _LONGEST_PROMPT:
            return math.inf
        return prompt * self.prompt_at_most + max_tokens * self.completion + self.request


def per_million(price: float) -> float:
    return round(price * 1e6, 6)


def _pinned(name: str, prompt: float, completion: float, prompt_at_most: float, effort: str | None) -> Model:
    return Model(name, prompt / 1e6, completion / 1e6, prompt_at_most / 1e6, effort=effort)


DEFAULT_MODELS = ("anthropic/claude-sonnet-5.6", "google/gemini-helium", "openai/gpt-6.2-sol")
BASELINE = "anthropic/claude-haiku-4.5"
# From OpenRouter's model list on this day, for when the list can't be read.
PINNED_ON = "Dec 29, 2026"
PINNED = {model.id: model for model in (
    _pinned("anthropic/claude-sonnet-5.6", 2, 10, 4, "low"),
    _pinned("google/gemini-helium", 1.5, 7.5, 1.5, "low"),
    _pinned("openai/gpt-6.2-sol", 2, 10, 2.5, "low"),
    _pinned(BASELINE, 1, 5, 2, None))}


def _amount(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _charges(pricing: dict) -> dict[str, float]:
    """The highest price listed for each thing a request can be billed for. These
    requests are text without tools, so images, audio and searches are left out."""
    tables = [{"request": 0, **pricing}, *(entry for entry in pricing.get("overrides") or []
                                           if not entry.get("min_prompt_tokens", 0) >= _LONGEST_PROMPT)]

    def highest(*names: str) -> float:
        prices = [float(table[name]) for table in tables for name in names if name in table]
        if not all(map(_amount, prices)):  # -1 stands for a price that varies
            raise ValueError("no fixed price")
        return max(prices)

    cached = {name for table in tables for name in table if name.startswith("input_cache")}
    return {"prompt": highest("prompt"), "prompt_at_most": highest("prompt", *cached),
            "completion": highest("completion", "internal_reasoning"), "request": highest("request")}


def _read(path: str = "", timeout: float = 20.0):
    """One of OpenRouter's public lists, or None if it can't be read. Sends no key."""
    try:
        with urllib.request.urlopen(MODELS_URL + path, timeout=timeout) as response:
            return json.loads(response.read(_LIST_LIMIT_BYTES))["data"]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return None


def price_list() -> dict[str, Model] | None:
    """Every model with a fixed price, or None if OpenRouter's list can't be read."""
    entries, models = _read(), {}
    for entry in entries if isinstance(entries, list) else []:
        try:
            efforts = (entry.get("reasoning") or {}).get("supported_efforts") or []
            models[entry["id"]] = Model(entry["id"], **_charges(entry["pricing"]),
                                        effort="low" if "low" in efforts else None)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return models or None


def on_known_endpoints(model: Model) -> Model:
    """The model, held to the endpoints that list no price above its own. A request can
    limit what a prompt, a reply and a call cost, but not what writing a cache costs."""
    def fits(endpoint: dict) -> bool:
        try:
            prices = _charges(endpoint["pricing"])
        except (AttributeError, KeyError, TypeError, ValueError):
            return False
        # Naming a faster or slower tier would opt in to it, and time something else.
        return not endpoint.get("service_tier") and all(prices[name] <= getattr(model, name) for name in prices)

    listed = _read(f"/{model.id}/endpoints")
    try:
        found = [(endpoint["tag"], fits(endpoint)) for endpoint in listed["endpoints"]]
    except (KeyError, TypeError):
        raise ModelStopped("OpenRouter's list of its providers could not be read, "
                           "so what a call could cost is not known") from None
    others = {tag for tag, good in found if not good}
    known = {tag for tag, _ in found} - others
    if not known:
        raise ModelStopped("none of its providers lists prices within what is set aside for a call")
    # A provider's name also stands for its variants and regions, so the ones that don't fit are named.
    return replace(model, endpoints=tuple(sorted(known)),
                   ignored=tuple(sorted(tag for tag in others if any(tag.startswith(f"{name}/") for name in known))))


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
        if not model.endpoints:
            raise ValueError(f"{model.id} was not held to known endpoints, so what a call could cost is not known")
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
