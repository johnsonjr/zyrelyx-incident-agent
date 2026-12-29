"""A hard dollar limit for one live run, checked before every model call.

HolmesGPT can limit steps and tokens, but not dollars.
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import NamedTuple

PREFIX = "openrouter/"
API = "https://openrouter.ai/api/v1"
_TOOL_PROMPT_TOKENS = 500  # what a provider may add to a request that offers tools


class BudgetError(RuntimeError):
    """The run can't start, or can't go on, without risking more than its limit."""


class Prices(NamedTuple):
    """Dollars per token, at the model's highest published rate."""
    prompt: float
    cache_write: float
    output: float

    def ceiling(self) -> dict:
        """OpenRouter's max_price, in dollars per million, so that no dearer provider is picked."""
        return {"prompt": round(self.prompt * 1e6, 6), "completion": round(self.output * 1e6, 6)}


def published_prices(model: str) -> Prices:
    """The model's prices from OpenRouter's public list, which needs no key."""
    if not model.startswith(PREFIX):
        raise BudgetError(f"The cost of {model} can't be limited. Use a model that starts with {PREFIX}.")
    base = os.environ.get("OPENROUTER_API_BASE") or API
    try:
        with urllib.request.urlopen(f"{base}/models", timeout=20) as response:
            listed = {entry["id"]: entry["pricing"] for entry in json.load(response)["data"]}
        pricing = listed[model.removeprefix(PREFIX)]
        rates = [pricing, *pricing.get("overrides", [])]
        prices = Prices(*(max(float(rate.get(key, 0)) for rate in rates)
                          for key in ("prompt", "input_cache_write", "completion")))
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise BudgetError(f"OpenRouter's price list has no usable price for {model} ({type(e).__name__}), "
                          "so its cost can't be limited.") from e
    if not (prices.prompt > 0 and prices.output > 0):  # -1 means that the price varies
        raise BudgetError(f"{model} has no fixed price, so its cost can't be limited.")
    return prices


class Budget:
    """Counts each call at its worst case until OpenRouter reports what it cost."""

    def __init__(self, limit: float, prices: Prices, max_output_tokens: int):
        self.limit, self.prices, self.max_output_tokens = limit, prices, max_output_tokens
        self.spent = 0.0
        self.calls = 0

    def worst_case(self, request: str) -> float:
        """No token is shorter than one byte, so the bytes bound the input."""
        return ((len(request.encode()) + _TOOL_PROMPT_TOKENS) * max(self.prices.prompt, self.prices.cache_write)
                + self.max_output_tokens * self.prices.output)

    def reserve(self, request: str) -> float:
        cost = self.worst_case(request)
        if self.spent + cost > self.limit:
            raise BudgetError(f"The next model call could cost up to ${cost:.4f}. With ${self.spent:.4f} already "
                              f"spent, that could pass the ${self.limit:.2f} limit, so it was not made.")
        self.spent += cost
        self.calls += 1
        return cost

    def settle(self, reserved: float, reported: float | None) -> None:
        """Without a reported cost, the worst case stands."""
        if reported:
            self.spent += reported - reserved
