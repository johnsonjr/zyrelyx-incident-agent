"""The spending limit, and a live run against a local stand-in for OpenRouter.

The tests that run HolmesGPT itself are skipped where it isn't installed, as in
CI. docs/HOLMES.md shows how to run them.
"""
import json
import random
import threading
from importlib.util import find_spec
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.integrations.holmes import budget, evidence, recording
from scripts import run_holmes_verified as runner

MODEL = "openrouter/anthropic/claude-sonnet-5.6"
KEY = "offline-test-value"
PRICES = {"anthropic/claude-sonnet-5.6": {"prompt": "0.000002", "completion": "0.00001",
                                          "input_cache_write": "0.0000025"},
          "tiered/model": {"prompt": "0.000001", "completion": "0.000004",
                           "overrides": [{"min_prompt_tokens": 100000, "prompt": "0.000003", "completion": "0.000009"}]},
          "openrouter/auto": {"prompt": "-1", "completion": "-1"}}
# What OpenRouter lists as supported by this model, and the fields that are its own.
ACCEPTED = {"model", "messages", "stream", "usage", "provider", "max_tokens", "reasoning", "tools", "tool_choice"}


@pytest.fixture
def openrouter(monkeypatch):
    """Serves the price list, then one scripted reply per model call."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self._reply(200, {"data": [{"id": name, "pricing": price} for name, price in PRICES.items()]})

        def do_POST(self):
            server.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self._reply(*server.replies.pop(0))

        def _reply(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.requests, server.replies = [], []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENROUTER_API_BASE", f"http://127.0.0.1:{server.server_port}/api/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    yield server
    server.shutdown()
    server.server_close()


def _says(content=None, reads=(), finish="stop", cost=0.02):
    message = {"role": "assistant", "content": content}
    if reads:
        finish = "tool_calls"
        message["tool_calls"] = [
            {"id": f"call-{oid}", "type": "function",
             "function": {"name": evidence.TOOL, "arguments": json.dumps({"evidence_id": oid})}} for oid in reads]
    return 200, {"id": "x", "object": "chat.completion", "created": 1, "model": "m",
                 "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20, "cost": cost}}


# ---------------------------------------------------------------- the limit

def test_the_dearest_published_price_counts(openrouter):
    assert budget.published_prices(MODEL) == (2e-6, 2.5e-6, 1e-5)
    assert budget.published_prices("openrouter/tiered/model") == (3e-6, 0, 9e-6)
    assert budget.published_prices(MODEL).ceiling() == {"prompt": 2, "completion": 10}


@pytest.mark.parametrize("model", ["openrouter/not/listed", "openrouter/openrouter/auto", "anthropic/claude-sonnet-5.6"])
def test_a_model_without_a_known_price_is_refused(openrouter, model):
    with pytest.raises(budget.BudgetError, match="can't be limited"):
        budget.published_prices(model)


def test_a_missing_price_list_stops_the_run(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/api/v1")
    with pytest.raises(budget.BudgetError, match="can't be limited"):
        budget.published_prices(MODEL)


def test_spending_never_passes_the_limit():
    rng = random.Random(7)
    for _ in range(200):
        run = budget.Budget(rng.uniform(0.05, 1), budget.Prices(2e-6, 2.5e-6, 1e-5), 6000)
        paid = 0.0
        with pytest.raises(budget.BudgetError, match="was not made"):
            while True:
                reserved = run.reserve("x" * rng.randrange(40_000))
                cost = rng.uniform(0, reserved)
                paid += cost
                run.settle(reserved, rng.choice([cost, None]))  # None: OpenRouter reported no cost
        assert paid <= run.spent + 1e-9 and run.spent <= run.limit


# ---------------------------------------------------------------- HolmesGPT itself

needs_holmes = pytest.mark.skipif(find_spec("holmes") is None, reason="HolmesGPT is not installed")


@needs_holmes
def test_holmes_investigates_with_one_tool_and_the_verifier_decides(openrouter, tmp_path, capsys):
    sample = recording.load(recording.SAMPLE)
    opened = sample["evidence_opened"]
    openrouter.replies = [_says(reads=opened[:4]), _says(reads=[*opened[4:], "metrics:database"]),
                          _says(sample["answer"], cost=0.031)]
    assert runner.main(["--live", "--model", MODEL, "--max-cost-usd", "0.30", "--out", str(tmp_path)]) == 0
    for request in openrouter.requests:
        assert request.keys() <= ACCEPTED
        assert [tool["function"]["name"] for tool in request["tools"]] == [evidence.TOOL]
        assert request["max_tokens"] == 6000
        assert request["provider"] == {"require_parameters": True, "max_price": {"prompt": 2, "completion": 10}}
    [saved] = tmp_path.glob("*/recording.json")
    result = recording.load(saved)
    assert result["label"] == recording.LIVE and result["answer"] == sample["answer"]
    assert set(result["evidence_opened"]) == set(opened)
    assert result["run"]["model_calls"] == 3 and result["run"]["cost_usd"] == 0.071
    assert (saved.parent / "verdicts.md").exists()
    printed = capsys.readouterr()
    assert "7 shipped, 5 rejected" in printed.out and KEY not in printed.out + printed.err + saved.read_text()


@needs_holmes
@pytest.mark.parametrize("replies, calls, problem", [
    ([_says(reads=["metrics:pool"], cost=0.12), _says(reads=["metrics:http"], cost=0.12)], 2, "it was not made"),
    ([(401, {"error": {"message": f"no user for key {KEY}", "code": 401}})], 1, "no user for key [redacted]"),
    ([_says('{"claims": [', finish="length")], 1, "incomplete (finish reason: length)"),
    ([_says("")], 1, "gave no answer"),
])
def test_a_run_that_fails_stops_at_once_and_writes_no_verdicts(openrouter, tmp_path, capsys, replies, calls, problem):
    openrouter.replies = list(replies)
    assert runner.main(["--live", "--model", MODEL, "--out", str(tmp_path)]) == 1
    printed = capsys.readouterr()
    assert problem in printed.err and KEY not in printed.out + printed.err
    assert len(openrouter.requests) == calls and not list(tmp_path.glob("*/verdicts.*"))


@needs_holmes
def test_a_dry_run_calls_no_model(openrouter, capsys):
    assert runner.main(["--live", "--dry-run"]) == 0
    assert not openrouter.requests and "The first model call costs at most $0.0" in capsys.readouterr().out
