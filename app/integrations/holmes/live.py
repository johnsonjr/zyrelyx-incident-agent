"""Runs HolmesGPT over the captured evidence. The only module that imports it.

HolmesGPT is third-party and optional. It needs its own virtualenv, because it
pins other versions of FastAPI, uvicorn and httpx than this app does.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from importlib import metadata

from . import claims, recording
from .budget import Budget, published_prices
from .evidence import TOOL, Reader, describe


# Parts of HolmesGPT's own prompt that don't apply to a replay: questions to the user, its other
# toolsets, access errors, how to phrase a chat reply, and today's date. Its investigation method stays.
_PROMPT_PARTS_OFF = ("ask_user", "toolset_instructions", "permission_errors", "style_guide", "time_skills")


class HolmesError(RuntimeError):
    """HolmesGPT is not installed, not configured, or did not finish."""


class Investigation:
    """One HolmesGPT run that can only read this incident and can't pass its spending limit."""

    def __init__(self, model: str, limit: float, max_steps: int, max_output_tokens: int):
        os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"  # or importing LiteLLM downloads a price list
        logging.getLogger().addHandler(logging.NullHandler())  # run() reports a failure once, without its traceback
        try:
            import litellm
            from holmes.core.prompt import PromptComponent, build_initial_ask_messages
            from holmes.core.tool_calling_llm import ToolCallingLLM
            from holmes.core.tools_utils.tool_executor import ToolExecutor
        except ImportError as e:
            raise HolmesError(f"HolmesGPT can't be imported ({e}). Install it in its own virtualenv: "
                              "pip install -r requirements-holmes.txt") from e
        litellm.suppress_debug_info = True
        if not os.environ.get("OPENROUTER_API_KEY"):
            raise HolmesError("OPENROUTER_API_KEY is not set.")
        prices = published_prices(model)
        self.model, self.version = model, metadata.version("holmesgpt")
        self.budget = Budget(limit, prices, max_output_tokens)
        self.reader = Reader()
        # Built directly, so none of HolmesGPT's own tools (shell, Kubernetes, web) are loaded.
        executor = ToolExecutor([_toolset(self.reader)])
        self.messages = build_initial_ask_messages(
            claims.QUESTION, None, executor, system_prompt_additions=claims.instructions(),
            prompt_component_overrides={PromptComponent(part): False for part in _PROMPT_PARTS_OFF})
        self.first_request = json.dumps([self.messages, executor.get_all_tools_openai_format()])
        self.llm = _guarded_llm(model, self.budget, {
            "max_tokens": max_output_tokens,
            "extra_body": {"provider": {"require_parameters": True, "max_price": prices.ceiling()},
                           "reasoning": {"effort": "low"}}})
        self.agent = ToolCallingLLM(tool_executor=executor, max_steps=max_steps, llm=self.llm, tool_results_dir=None)

    def run(self) -> dict:
        """The finished run as a recording."""
        started = datetime.now(timezone.utc)
        try:
            self.agent.call(self.messages)
        except Exception as e:  # HolmesGPT raises many types, some of them plain Exception
            raise HolmesError(f"HolmesGPT did not finish: {e}\n"
                              f"This run cost at most ${self.budget.spent:.4f}.") from e
        last = self.llm.last_choice
        return recording.new(last.message.content or "", list(self.reader.opened), {
            "holmes_version": self.version, "model": self.model,
            "recorded_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"), "model_calls": self.budget.calls,
            "cost_usd": round(self.budget.spent, 6), "finish_reason": last.finish_reason,
            "instructions": claims.instructions()})


def _toolset(reader: Reader):
    """The only tool HolmesGPT gets. It reads one captured output and can't change anything."""
    from holmes.core.tools import (StructuredToolResult, StructuredToolResultStatus, Tool, ToolParameter, Toolset,
                                   ToolsetTag)

    class ReadEvidence(Tool):
        def _invoke(self, params, context):
            try:
                data = reader.read(params.get("evidence_id"))
            except LookupError as e:
                return StructuredToolResult(status=StructuredToolResultStatus.ERROR, error=str(e), params=params)
            return StructuredToolResult(status=StructuredToolResultStatus.SUCCESS, data=data, params=params)

        def get_parameterized_one_liner(self, params):
            return f"Read {params.get('evidence_id')}"

    tool = ReadEvidence(name=TOOL, description=describe(reader.outputs), parameters={
        "evidence_id": ToolParameter(type="string", description="Which output to read", required=True,
                                     enum=list(reader.outputs))})
    toolset = Toolset(name="incident/evidence", description="The captured telemetry of one past incident, read-only",
                      enabled=True, tools=[tool], tags=[ToolsetTag.CORE])
    toolset.check_prerequisites()  # a toolset stays off until this has run
    return toolset


def _guarded_llm(model: str, budget: Budget, options: dict):
    from holmes.core.llm import DefaultLLM

    class GuardedLLM(DefaultLLM):
        """HolmesGPT makes every model call through this method, so none can skip the budget."""
        last_choice = None

        def completion(self, messages, tools=None, **kwargs):
            kwargs["temperature"] = None  # current Claude models on OpenRouter don't take one
            reserved = budget.reserve(json.dumps([messages, tools], default=str))
            response = super().completion(messages, tools, **kwargs)
            budget.settle(reserved, getattr(response.usage, "cost", None))
            self.last_choice = response.choices[0]
            print(f"Model call {budget.calls} done, ${budget.spent:.4f} so far", file=sys.stderr)
            return response

    return GuardedLLM(model=model, args=options)
