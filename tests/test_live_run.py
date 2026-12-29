"""The live evaluation must never pass its budget, leak the key or credit a model with
the stub's work. OpenRouter is faked here: these tests send nothing."""
import io
import json
import random
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.error

import pytest

from app import agents, stub
from eval import live_run, spend

KEY = "sk-or-v1-0123456789abcdef-not-a-real-key"
SONNET, GEMINI, SOL = spend.DEFAULT_MODELS


def endpoint(tag, prompt, completion, tier=None, **others):
    """One entry of a model's endpoint list, from prices in USD per million tokens."""
    pricing = {name: f"{price / 1e6:.12f}" for name, price in {"prompt": prompt, "completion": completion, **others}.items()}
    return {"tag": tag, "service_tier": tier, "pricing": pricing}


def _endpoints():
    """Lists shaped like OpenRouter's, with the prices it had on Dec 29, 2026."""
    hosts = ("google-vertex/global", "azure/global", "amazon-bedrock/global", "anthropic")
    listed = {
        SONNET: [endpoint(tag, 2, 10, input_cache_read=0.1, input_cache_write=2.5, input_cache_write_1h=4) for tag in hosts],
        GEMINI: [endpoint(tag, prompt, 5 * prompt, tier, internal_reasoning=5 * prompt, input_cache_read=prompt / 20)
                 for tag, prompt, tier in (("google-vertex/global", 1.5, None), ("google-ai-studio", 1.5, None),
                                           ("google-ai-studio/flex", 0.75, "flex"), ("google-ai-studio/priority", 2.7, "priority"))],
        SOL: [endpoint(tag, prompt, 5 * prompt, tier, input_cache_read=prompt / 20, input_cache_write=1.25 * prompt)
              for tag, prompt, tier in (("google-vertex/global", 2, None), ("openai", 2, None), ("openai/fast", 4, "priority"))],
        spend.BASELINE: [endpoint(tag, 1, 5, input_cache_read=0.1, input_cache_write=1.25, input_cache_write_1h=2) for tag in hosts],
    }
    for one in listed[SOL]:
        one["pricing"]["overrides"] = [{"min_prompt_tokens": 272_000, "prompt": "0.000004", "input_cache_write": "0.000005"}]
    return listed


def _dearest(one, *names):
    """The highest of an endpoint's prices for a short prompt, whatever the time of day."""
    tables = [one["pricing"], *(entry for entry in one["pricing"].get("overrides", []) if "min_prompt_tokens" not in entry)]
    return max((float(table[name]) for table in tables for name in names if name in table), default=0.0)


def _full_bill(one, body):
    """The most an endpoint can charge: a token for every byte, billed the dearest way, and the longest reply."""
    prompt = _dearest(one, "prompt", "input_cache_read", "input_cache_write", "input_cache_write_1h")
    reply = _dearest(one, "completion", "internal_reasoning")
    return len(json.dumps(body).encode()) * prompt + body["max_tokens"] * reply + _dearest(one, "request")


def _route(listed, body):
    """The dearest endpoint that OpenRouter's documented routing rules allow."""
    rules = body["provider"]
    only, ignore, limits = rules.get("only"), rules.get("ignore", []), rules["max_price"]

    def named(tag, slugs):  # a provider's slug stands for its variants and regions too
        return any(tag == slug or tag.startswith(f"{slug}/") for slug in slugs)

    allowed = [one for one in listed if (only is None or named(one["tag"], only)) and not named(one["tag"], ignore)
               and (one["service_tier"] is None or one["tag"] in (only or []))
               and all(_dearest(one, name) * unit <= limits[name] * (1 + 1e-9)
                       for name, unit in (("prompt", 1e6), ("completion", 1e6), ("request", 1)))]
    if not allowed:
        raise http_error(404, "No endpoints found that can handle the requested parameters.")
    return max(allowed, key=lambda one: _full_bill(one, body))


class FakeOpenRouter:
    """Stands in for urlopen: the public price lists, and calls answered by the stub."""

    def __init__(self):
        self.sent: list[dict] = []
        self.served: list[dict] = []
        self.billed = 0.0
        self.endpoints = _endpoints()
        self.models = [{"id": name, "pricing": dict(listed[0]["pricing"]),
                        "reasoning": {"supported_efforts": [] if name == spend.BASELINE else ["high", "low"]}}
                       for name, listed in self.endpoints.items()]
        self.edit = lambda claims, body: claims  # what the model gets wrong
        self.before = lambda body: None  # raise here to fail a call
        self.usage = lambda body, cost: {"prompt_tokens": 900, "completion_tokens": 700, "cost": cost,
                                         "completion_tokens_details": {"reasoning_tokens": 300}}
        self.cost = lambda body: 0.004

    def __call__(self, request, timeout=None):
        if isinstance(request, str):
            model = request.removeprefix(spend.MODELS_URL).removesuffix("/endpoints").strip("/")
            data = {"endpoints": self.endpoints[model]} if model else self.models
            if data in (None, {"endpoints": None}):
                raise urllib.error.URLError(socket.gaierror("no network"))
            return Reply({"data": data})
        assert request.get_header("Authorization") == f"Bearer {KEY}"
        body = json.loads(request.data)
        self.sent.append(body)
        self.served.append(_route(self.endpoints[body["model"]], body))
        self.before(body)
        system, user = (message["content"] for message in body["messages"])
        answer = stub.triage(json.loads(user)) if "TRIAGE" in system else stub.draft(user)
        if "claims" in answer:
            answer = {"claims": self.edit(answer["claims"], body)}
        cost = self.cost(body)
        self.billed += cost
        return Reply({"id": f"gen-{len(self.sent)}", "provider": "Fake", "usage": self.usage(body, cost), "choices": [
            {"finish_reason": "stop", "message": {"content": "```json\n" + json.dumps(answer) + "\n```"}}]})

    def full_bill(self, body):
        return _full_bill(self.served[-1], body)

    def models_called(self):
        return list(dict.fromkeys(body["model"] for body in self.sent))


class Reply(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode())


def http_error(code, message="No."):
    return urllib.error.HTTPError(spend.MODELS_URL, code, "Error", {}, io.BytesIO(
        json.dumps({"error": {"code": code, "message": message}}).encode()))


@pytest.fixture
def openrouter(monkeypatch):
    fake = FakeOpenRouter()
    monkeypatch.setattr("urllib.request.urlopen", fake)
    monkeypatch.setattr("os.fsync", lambda fd: None)  # only for speed
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    return fake


@pytest.fixture
def evaluate(openrouter, tmp_path, capsys):
    def go(*flags, code=0):
        assert live_run.main(["--run", "--out", str(tmp_path), *flags]) == code, capsys.readouterr().out
        return json.loads((tmp_path / "comparison.json").read_text())
    return go


def result(folder, model):
    return json.loads((folder / f"{live_run.live_report.file_stem(model)}.json").read_text())


def ledger_lines(folder):
    return [json.loads(line) for line in (folder / "ledger.jsonl").read_text().splitlines()]


# ---------------------------------------------------------------- estimate

def test_without_run_it_only_estimates(openrouter, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert live_run.main(["--out", str(tmp_path / "live")]) == 0
    assert openrouter.sent == [] and not (tmp_path / "live").exists()
    printed = capsys.readouterr().out
    assert "No model was called" in printed and "live model list" in printed and "claude-haiku" not in printed
    total = float(printed.split("Estimate for all of it: $")[1].split(". Budget")[0])
    assert 0.50 <= total <= 0.60


def test_running_needs_the_key(openrouter, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", " ")
    with pytest.raises(SystemExit) as stopped:
        live_run.main(["--run", "--out", str(tmp_path)])
    assert stopped.value.code == 2 and openrouter.sent == [] and not list(tmp_path.iterdir())


def test_live_prices_are_used_and_the_fixed_ones_are_the_fallback(openrouter):
    assert spend.price_list() == spend.PINNED
    openrouter.models[0]["pricing"]["completion"] = "0.00002"
    assert spend.price_list()[SONNET].completion == 0.00002
    for unreadable in (None, [], [{"id": "x"}], "text"):
        openrouter.models = unreadable
        assert spend.price_list() is None


@pytest.mark.parametrize("change", [{"prompt": "-1"}, {"completion": "nan"}, {"prompt": None}, {"request": "-1"}])
def test_a_model_without_a_fixed_price_is_refused(openrouter, tmp_path, change, capsys):
    openrouter.models[0]["pricing"].update(change)
    with pytest.raises(SystemExit):
        live_run.main(["--run", "--out", str(tmp_path)])
    assert f"no price for {SONNET}" in capsys.readouterr().err and openrouter.sent == []


@pytest.mark.parametrize("flags", [["--budget", "nan"], ["--budget", "inf"], ["--budget", "0"], ["--budget", "-1"],
                                   ["--models", "made/up"], ["--scenarios", "s05"], ["--scenarios", "s99"]])
def test_bad_options_are_refused_before_anything_is_sent(openrouter, tmp_path, flags):
    with pytest.raises(SystemExit) as stopped:
        live_run.main(["--run", "--out", str(tmp_path), *flags])
    assert stopped.value.code == 2 and openrouter.sent == []


# ---------------------------------------------------------------- a full run

def test_three_models_run_in_order_under_one_budget(evaluate, openrouter, tmp_path):
    data = evaluate()
    assert openrouter.models_called() == [SONNET, GEMINI, SOL] == [model["model"] for model in data["models"]]
    assert len(openrouter.sent) == data["calls"] == 42
    assert data["counted_usd"] == pytest.approx(openrouter.billed) == pytest.approx(0.168)
    for model in data["models"]:
        assert (model["status"], model["answered"], model["passed"], model["note"]) == ("complete", 7, 7, None)
        assert model["claims_shipped"] > 40 and model["cost_usd"] == pytest.approx(0.056)
        # s10 and s14 hold no evidence that could support a cause. The stub names one in s10
        # anyway, and in s15 it believes the alert.
        assert (model["causes_found"], model["causes_provable"], model["unsupported_causes_claimed"]) == (4, 5, 2)
        assert model["added_false_claims_rejected"] == model["added_false_claims"] > 0
        assert model["median_seconds"] is not None and model["prompt_tokens"] == 7 * 2 * 900
        page = (tmp_path / f"{live_run.live_report.file_stem(model['model'])}.md").read_text()
        assert "Complete" in page and "s15" in page
    text = (tmp_path / "comparison.md").read_text()
    assert all(model in text for model in spend.DEFAULT_MODELS)
    for link in ("anthropic-claude-sonnet-5.6.md", "google-gemini-helium.md", "openai-gpt-6.2-sol.md"):
        assert link in text and (tmp_path / link).exists()


def test_every_request_is_held_to_its_price_and_its_limit(evaluate, openrouter):
    evaluate("--baseline")
    dearer_variants = {GEMINI: ["google-ai-studio/flex", "google-ai-studio/priority"], SOL: ["openai/fast"]}
    for body in openrouter.sent:
        model, ignored = spend.PINNED[body["model"]], dearer_variants.get(body["model"])
        assert body["provider"] == {
            "require_parameters": True, "max_price": {
                "prompt": spend.per_million(model.prompt), "completion": spend.per_million(model.completion), "request": 0},
            "only": sorted(one["tag"] for one in openrouter.endpoints[body["model"]] if one["service_tier"] is None),
            **({"ignore": ignored} if ignored else {})}
        assert body["max_tokens"] == (agents.TRIAGE_TOKENS if "TRIAGE" in body["messages"][0]["content"] else agents.DRAFT_TOKENS)
        assert body.get("reasoning") == ({"effort": "low"} if model.effort else None)
        # Two of the models don't take a temperature, and unsupported fields exclude providers.
        assert set(body) - {"reasoning"} == {"model", "messages", "max_tokens", "provider"}
        # Nor does anything ask for a cache to be written, which takes a field here or in a message's content.
        assert all(set(message) == {"role", "content"} and type(message["content"]) is str for message in body["messages"])


def test_the_baseline_is_off_unless_asked_for(evaluate, openrouter):
    evaluate("--scenarios", "s14")
    assert spend.BASELINE not in openrouter.models_called()
    evaluate("--scenarios", "s14", "--baseline")
    assert openrouter.models_called()[-1] == spend.BASELINE


def test_rejections_are_recorded_with_reasons(evaluate, openrouter, tmp_path):
    def mistakes(claims, body):
        if body["model"] != GEMINI:
            return claims
        cause = {"text": "The certificate | expired", "kind": "root_cause", "citations": ["logs:payments-api"],
                 "facts": {"cause": "tls_expiry"}}
        return [cause, {**claims[1], "citations": ["events:deploys", "metrics:pool"]}, *claims[2:]]

    openrouter.edit = mistakes
    sonnet, gemini, _ = evaluate("--scenarios", "s01")["models"]
    assert sonnet["claims_rejected"] == 0 and sonnet["rejection_reasons"] == {}
    assert gemini["rejection_reasons"] == {"unsupported_root_cause": 1, "citation_mismatch": 1}
    assert (gemini["rejected_with_right_facts"], gemini["unsupported_causes_claimed"]) == (1, 1)
    row, = result(tmp_path, GEMINI)["scenarios"]
    cause, citation = row["claims_rejected"]
    assert not cause["facts_right"] and "no causal evidence of TLS expiry" in cause["reason"] and cause["would_ship_if"]
    assert citation["facts_right"]
    page = (tmp_path / "google-gemini-helium.md").read_text()
    assert "The certificate \\| expired" in page and "Only the citation was wrong" in page and "To ship:" in page
    assert "| `citation_mismatch` | 0 | 1 | 0 |" in (tmp_path / "comparison.md").read_text()


def test_a_verifier_that_ships_a_false_claim_fails_the_run(evaluate, monkeypatch, capsys):
    monkeypatch.setattr(agents, "_root_cause", lambda cause, cited: ("The cause.", None))
    evaluate("--scenarios", "s11", "--models", SOL, code=1)
    assert "THE VERIFIER FAILED: openai/gpt-6.2-sol s11: false_claims_not_shipped" in capsys.readouterr().out


# ---------------------------------------------------------------- checking saved results

def _change(path, *keys, value):
    data = json.loads(path.read_text())
    target = data
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = value
    path.write_text(json.dumps(data, indent=2) + "\n")


TLS = {"text": "The certificate expired.", "kind": "root_cause", "citations": ["logs:payments-api"], "facts": {"cause": "tls_expiry"}}


@pytest.mark.parametrize("file, keys, value, problem", [
    ("openai-gpt-6.2-sol", ("scenarios", 0, "claims_shipped", 0), {"id": "c1", **TLS}, "s01: c1 was saved as shipped"),
    ("openai-gpt-6.2-sol", ("scenarios", 0, "claims_shipped", 0, "text"), "Better wording.", "s01: c1 was saved as shipped"),
    ("openai-gpt-6.2-sol", ("scenarios", 0, "claims_rejected", 0, "reason_code"), "invalid_facts", "s01: c13 was saved as rejected"),
    ("openai-gpt-6.2-sol", ("scenarios", 0, "claims_rejected"), [], "s01: the claim counts do not match"),
    ("openai-gpt-6.2-sol", ("scenarios", 0, "calls", 1, "cost_usd"), 0.001, "s01: call 2 does not match the ledger"),
    ("openai-gpt-6.2-sol", ("scenarios", 0, "cost_usd"), 0.001, "s01: the cost is not the sum of its calls"),
    ("openai-gpt-6.2-sol", ("scenarios", 1, "checks", "citation_support_ok"), False, "s14: citation_support_ok"),
    ("openai-gpt-6.2-sol", ("totals", "claims_shipped"), 99, "the totals do not follow"),
    ("openai-gpt-6.2-sol", ("status",), "excellent", "openai-gpt-6.2-sol.md does not match its JSON file"),
    ("comparison", ("models", 0, "passed"), 1, "comparison.json does not follow"),
    ("comparison", ("budget_usd",), 0.001, "over the $0.00 budget")])
def test_changed_results_fail_the_check(evaluate, openrouter, tmp_path, capsys, monkeypatch, file, keys, value, problem):
    openrouter.edit = lambda claims, body: [*claims, TLS]
    evaluate("--scenarios", "s01", "s14", "--models", SOL)
    monkeypatch.delenv("OPENROUTER_API_KEY")
    sent = len(openrouter.sent)
    assert live_run.main(["--check", "--out", str(tmp_path)]) == 0
    _change(tmp_path / f"{file}.json", *keys, value=value)
    capsys.readouterr()
    assert live_run.main(["--check", "--out", str(tmp_path)]) == 1
    assert problem in capsys.readouterr().out and len(openrouter.sent) == sent


def test_a_call_without_a_reply_that_the_ledger_lost_fails_the_check(evaluate, openrouter, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(live_run, "CALL_SECONDS", 0.1)
    openrouter.before = lambda body: time.sleep(0.4 if len(openrouter.sent) == 1 else 0)
    evaluate("--scenarios", "s01", "--models", SOL, code=1)
    time.sleep(0.5)
    assert result(tmp_path, SOL)["scenarios"][0]["calls"][0]["basis"].startswith("no reply yet")
    (tmp_path / "ledger.jsonl").write_text("")
    capsys.readouterr()
    assert live_run.main(["--check", "--out", str(tmp_path)]) == 1
    assert "s01: call 1 does not match the ledger" in capsys.readouterr().out


def test_a_ledger_that_was_cut_short_fails_the_check(evaluate, tmp_path, capsys):
    evaluate("--scenarios", "s01", "--models", SOL)
    ledger = tmp_path / "ledger.jsonl"
    ledger.write_text(ledger.read_text()[:-20])
    capsys.readouterr()
    assert live_run.main(["--check", "--out", str(tmp_path)]) == 1
    assert "ledger.jsonl is damaged at line 4" in capsys.readouterr().out


def test_malformed_claims_do_not_fail_the_check(evaluate, openrouter, tmp_path, capsys):
    openrouter.edit = lambda claims, body: [
        TLS, {**TLS, "text": "x" * 2000}, {**TLS, "citations": "logs:payments-api"}, {**TLS, "facts": {"cause": ["tls_expiry"]}}]
    model, = evaluate("--scenarios", "s01", "--models", SOL)["models"]
    assert model["rejection_reasons"] == {
        "unsupported_root_cause": 1, "invalid_claim": 1, "malformed_citations": 1, "invalid_facts": 1}
    assert [claim["can_be_rechecked"] for claim in result(tmp_path, SOL)["scenarios"][0]["claims_rejected"]] == [
        True, False, False, False]
    assert live_run.main(["--check", "--out", str(tmp_path)]) == 0
    assert "Not checked: 3 malformed claims" in capsys.readouterr().out


@pytest.mark.skipif(not (live_run.OUT / "comparison.json").exists(), reason="no live results have been committed")
def test_the_published_live_results_hold():
    assert live_run.check(live_run.OUT) == []


def test_checking_an_empty_folder_is_an_error(tmp_path):
    with pytest.raises(SystemExit):
        live_run.main(["--check", "--out", str(tmp_path)])


# ---------------------------------------------------------------- the budget

@pytest.mark.parametrize("model", spend.PINNED)
@pytest.mark.parametrize("prompt_bytes, limit", [(1, 1), (700, 1500), (12_000, 4000)])
def test_the_worst_case_covers_every_way_to_be_billed(model, prompt_bytes, limit):
    body = {"max_tokens": limit, "messages": "x" * prompt_bytes}
    dearest = max(_full_bill(one, body) for one in _endpoints()[model] if one["service_tier"] is None)
    assert spend.PINNED[model].worst_case(len(json.dumps(body)), limit) > dearest


DEARER = {
    "cache writes": {"input_cache_write": "0.00005"},
    "one-hour cache writes": {"input_cache_write_1h": "0.00005"},
    "cache reads": {"input_cache_read": "0.00005"},
    "reasoning": {"internal_reasoning": "0.00005"},
    "requests": {"request": "0.2"},
    "cache writes at some hours": {"overrides": [{"utc_start": 100, "utc_end": 1500, "input_cache_write": "0.00005"}]},
}


@pytest.mark.parametrize("prices", DEARER.values(), ids=DEARER)
@pytest.mark.parametrize("tag", ["acme", "openai/eu"])  # a provider of its own, or a region of one that is fine
def test_an_endpoint_that_can_bill_more_than_was_set_aside_gets_no_call(evaluate, openrouter, tmp_path, tag, prices):
    dearer = endpoint(tag, 2, 10)
    dearer["pricing"].update(prices)
    openrouter.endpoints[SOL].append(dearer)
    openrouter.cost = openrouter.full_bill
    model, = evaluate("--models", SOL)["models"]
    set_aside, billed = ([line["counted_usd"] for line in ledger_lines(tmp_path) if line["event"] == event]
                         for event in ("sent", "settled"))
    assert model["status"] == "complete" and len(billed) == 14 and dearer not in openrouter.served
    assert all(cost < most for cost, most in zip(billed, set_aside, strict=True))


UNKNOWN = [{"input_cache_write": "varies"}, {"input_cache_write": None}, {"prompt": "-1"}, {"completion": "nan"},
           {"overrides": "none"}, {"overrides": [{"min_prompt_tokens": 10_000, "input_cache_write": "0.00005"}]}]


@pytest.mark.parametrize("pricing", [*({**endpoint("acme", 2, 10)["pricing"], **prices} for prices in UNKNOWN), {}, None])
def test_an_endpoint_without_a_known_price_is_left_out(openrouter, pricing):
    openrouter.endpoints[SOL] += [{"tag": "acme", "pricing": pricing}, endpoint("other", 2, 10)]
    assert spend.on_known_endpoints(spend.PINNED[SOL]).endpoints == ("google-vertex/global", "openai", "other")
    # Two entries can share a name, and then a request can't tell them apart.
    openrouter.endpoints[SOL].append(endpoint("acme", 2, 10))
    assert "acme" not in spend.on_known_endpoints(spend.PINNED[SOL]).endpoints


@pytest.mark.parametrize("listed, why", [
    ([endpoint("acme", 2, 10, input_cache_write=50)], "none of its providers"), ([], "none of its providers"),
    (None, "could not be read"), ("text", "could not be read"), ([{"pricing": {}}], "could not be read")])
def test_a_model_is_skipped_when_what_it_could_cost_is_not_known(evaluate, openrouter, listed, why):
    openrouter.endpoints[SONNET] = listed
    sonnet, gemini = evaluate("--models", SONNET, GEMINI, code=1)["models"]
    assert (sonnet["status"], sonnet["cost_usd"]) == ("skipped", 0) and why in sonnet["note"]
    assert openrouter.models_called() == [GEMINI] and gemini["status"] == "complete"


def test_nothing_can_be_sent_outside_known_prices(openrouter, tmp_path):
    ledger = spend.Ledger(tmp_path / "ledger.jsonl", 1.0)
    with pytest.raises(ValueError, match="not held to known endpoints"):
        spend.MeteredOpenRouter(spend.PINNED[SOL], ledger, 5)
    client = spend.MeteredOpenRouter(spend.on_known_endpoints(spend.PINNED[SOL]), ledger, 5)
    with pytest.raises(spend.BudgetExceeded):  # OpenAI's prices rise for very long prompts
        client.complete_json(agents.DRAFT_SYSTEM, "x" * 30_000)
    assert openrouter.sent == []


@pytest.mark.parametrize("seed", range(25))
def test_the_real_bill_never_passes_the_budget(openrouter, tmp_path, seed, capsys):
    """Any mix of endpoint prices, bills up to the most each endpoint can charge, failures and missing bills."""
    rng = random.Random(seed)
    budget = rng.uniform(0.05, 0.5)
    chosen = ["--models", *rng.sample(spend.DEFAULT_MODELS, 3), "--scenarios", *rng.sample(live_run.SCENARIOS, 2)]
    for one in (one for listed in openrouter.endpoints.values() for one in listed if rng.random() < 0.5):
        price = rng.choice(["prompt", "completion", "internal_reasoning", "input_cache_read", "input_cache_write", "input_cache_write_1h"])
        one["pricing"][price] = f"{rng.uniform(0.1, 60) / 1e6:.9f}"
    worst = openrouter.full_bill

    def fail(body):
        counted = sum(call["counted_usd"] for call in {line["call"]: line for line in ledger_lines(tmp_path)}.values())
        assert counted <= budget  # what this call could cost is already on record
        kind = rng.random()
        if kind < 0.1:
            raise http_error(rng.choice([402, 429]))
        if kind < 0.25:  # these may be billed without saying so
            openrouter.billed += rng.uniform(0, 1) * worst(body)
            raise rng.choice([TimeoutError("timed out"), http_error(rng.choice([408, 500, 502, 503]))])

    openrouter.before = fail
    openrouter.cost = lambda body: worst(body) * rng.choice([0.1, 0.5, 0.9, 1])
    openrouter.usage = lambda body, cost: rng.choice([{}, None, {"cost": None}, {"cost": cost}, {"cost": cost}, {"cost": cost}])
    for _ in range(2):
        live_run.main(["--run", "--out", str(tmp_path), "--budget", str(budget), *chosen])
        counted = json.loads((tmp_path / "comparison.json").read_text())["counted_usd"]
        assert openrouter.billed <= counted + 1e-6 and counted <= budget + 1e-6


def test_the_budget_stops_a_model_midway_and_skips_the_next(evaluate, openrouter, tmp_path):
    openrouter.cost = lambda body: 0.05 if body["max_tokens"] == agents.DRAFT_TOKENS else 0.01
    data = evaluate("--budget", "0.3", code=1)
    sonnet, gemini, sol = data["models"]
    assert openrouter.billed <= 0.3 and openrouter.models_called() == [SONNET]
    assert sonnet["status"] == "incomplete" and 0 < sonnet["answered"] < 7 and "so it was not sent" in sonnet["note"]
    for skipped in (gemini, sol):
        assert (skipped["status"], skipped["answered"], skipped["cost_usd"]) == ("skipped", 0, 0)
        assert skipped["note"].startswith("Skipped: about $") and "of the $0.30 budget was left" in skipped["note"]
    assert "Skipped: about" in (tmp_path / "comparison.md").read_text()


def test_a_cheaper_model_can_still_run_after_a_skip(evaluate, openrouter):
    data = evaluate("--budget", "0.18", "--models", SONNET, GEMINI, code=1)
    assert [model["status"] for model in data["models"]] == ["skipped", "complete"]
    assert openrouter.models_called() == [GEMINI]


def test_spending_carries_over_and_answers_are_kept(evaluate, openrouter, tmp_path):
    def down(body):
        if body["model"] == GEMINI:
            raise http_error(503)

    openrouter.before = down
    first = evaluate(code=1)
    gemini = first["models"][1]
    assert (gemini["status"], gemini["answered"]) == ("no answers", 0) and "2 scenarios in a row" in gemini["note"]
    before, billed = len(openrouter.sent), openrouter.billed
    openrouter.before = lambda body: None
    second = evaluate()
    assert {body["model"] for body in openrouter.sent[before:]} == {GEMINI} and len(openrouter.sent) == before + 14
    assert second["counted_usd"] == pytest.approx(first["counted_usd"] + openrouter.billed - billed)
    # The failed attempts stay on record and in the cost.
    retried = [row for row in result(tmp_path, GEMINI)["scenarios"] if row["earlier_attempts"]]
    assert [row["id"] for row in retried] == ["s01", "s10"] and "HTTP 503" in retried[0]["earlier_attempts"][0]["problem"]
    assert second["models"][1]["cost_usd"] == pytest.approx(14 * 0.004 + gemini["cost_usd"])
    assert "## Earlier attempts" in (tmp_path / "google-gemini-helium.md").read_text()


def test_results_from_other_code_are_set_aside_but_still_counted(evaluate, openrouter, tmp_path, monkeypatch):
    first = evaluate("--scenarios", "s14")
    old = result(tmp_path, SOL)["code"]
    monkeypatch.setattr(live_run, "fingerprint", lambda: "changed")
    second = evaluate("--scenarios", "s14")
    assert len(openrouter.sent) == 12 and second["counted_usd"] == pytest.approx(2 * first["counted_usd"])
    assert (tmp_path / "other_code" / f"openai-gpt-6.2-sol-{old}.json").exists()


def test_the_fingerprint_covers_the_code_a_result_depends_on():
    loaded = subprocess.run([sys.executable, "-c", "import sys, eval.live_run; print(*sys.modules)"], cwd=live_run.ROOT,
                            capture_output=True, text=True, check=True).stdout.split()
    used = {f"{name.replace('.', '/')}.py" for name in loaded if name.startswith(("app.", "eval."))}
    # Neither storing traces nor laying out the pages can change a result.
    assert used - {"app/tracing.py", "app/storage.py", "eval/live_report.py"} == set(live_run.CODE)
    assert all((live_run.ROOT / name).exists() for name in live_run.CODE)


def test_a_damaged_ledger_stops_everything(evaluate, openrouter, tmp_path):
    evaluate("--scenarios", "s14")
    sent = len(openrouter.sent)
    with open(tmp_path / "ledger.jsonl", "a") as f:
        f.write('{"call": 7, "event": "se')
    with pytest.raises(SystemExit):
        live_run.main(["--run", "--out", str(tmp_path)])
    assert len(openrouter.sent) == sent


def test_two_runs_cannot_share_a_folder(openrouter, tmp_path, capsys):
    (tmp_path / ".running").touch()
    with pytest.raises(SystemExit):
        live_run.main(["--run", "--out", str(tmp_path)])
    assert "another run is using" in capsys.readouterr().err and openrouter.sent == []


def test_an_interrupted_run_can_go_on_later(evaluate, openrouter, tmp_path):
    def interrupt(body):
        if len(openrouter.sent) == 5:
            signal.pthread_kill(threading.main_thread().ident, signal.SIGINT)  # as Ctrl-C does
            time.sleep(0.2)

    openrouter.before = interrupt
    model, = evaluate("--models", SOL, code=130)["models"]
    assert (model["status"], model["answered"], model["note"]) == ("incomplete", 2, "Interrupted.")
    assert not (tmp_path / ".running").exists()
    time.sleep(0.2)  # the call that was under way when it stopped
    openrouter.before = lambda body: None
    data = evaluate("--models", SOL)
    model, = data["models"]
    assert model["status"] == "complete" and len(openrouter.sent) == 5 + 10
    # The interrupted call was paid for, so the page says where that money went.
    assert data["counted_usd"] == pytest.approx(model["cost_usd"] + 0.004) and live_run.check(tmp_path) == []
    assert "$0.0040 of the total is not in the table" in (tmp_path / "comparison.md").read_text()


# ---------------------------------------------------------------- what a call cost

def _one_call(openrouter, tmp_path, model=SONNET):
    ledger = spend.Ledger(tmp_path / "ledger.jsonl", 1.0)
    client = spend.MeteredOpenRouter(spend.on_known_endpoints(spend.PINNED[model]), ledger, 5)
    try:
        client.complete_json(agents.TRIAGE_SYSTEM, '{"signal": "x"}', max_tokens=1500)
    except Exception as error:  # noqa: BLE001 - some of these calls are meant to fail
        return ledger.since(0)[0], error
    return ledger.since(0)[0], None


@pytest.mark.parametrize("usage, counted", [
    ({"cost": 0.002}, 0.002), ({"cost": 0}, 0),
    # With the account's own provider key, `cost` is only OpenRouter's fee.
    ({"cost": 0, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.003}}, 0.003),
    ({"cost": 0.001, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.003}}, 0.004),
    ({"cost": 0, "is_byok": True}, "worst"), ({"cost": 0, "is_byok": True, "cost_details": {"upstream_inference_cost": None}}, "worst"),
    ({}, "worst"), (None, "worst"), ("free", "worst"), ({"cost": -1}, "worst"), ({"cost": True}, "worst"), ({"cost": "0"}, "worst")])
def test_an_unclear_bill_counts_at_its_worst_case(openrouter, tmp_path, usage, counted):
    openrouter.usage = lambda body, cost: usage
    sent = {}
    openrouter.before = lambda body: sent.update(ledger_lines(tmp_path)[0])
    call, _ = _one_call(openrouter, tmp_path)
    assert sent["event"] == "sent" and sent["counted_usd"] > 0.015  # recorded before it was sent
    assert call["counted_usd"] == (sent["counted_usd"] if counted == "worst" else pytest.approx(counted))


@pytest.mark.parametrize("failure, billed, stops", [
    *((http_error(code), False, code != 429) for code in (400, 401, 402, 403, 404, 413, 422, 429)),
    *((http_error(code), True, False) for code in (408, 500, 502, 503, 524)),
    (TimeoutError("timed out"), True, False), (ConnectionResetError("reset"), True, False),
    (urllib.error.URLError(TimeoutError("timed out")), True, False),
    (urllib.error.URLError(socket.gaierror("no such host")), False, True),
    (urllib.error.URLError(ConnectionRefusedError("refused")), False, True)])
def test_only_calls_that_ran_no_model_are_free(openrouter, tmp_path, failure, billed, stops):
    def fail(body):
        raise failure

    openrouter.before = fail
    call, error = _one_call(openrouter, tmp_path)
    assert (call["counted_usd"] > 0) == billed and call["event"] == "settled"
    assert isinstance(error, spend.ModelStopped) == stops and call["problem"]


def test_an_error_inside_a_successful_reply_is_named(openrouter, tmp_path, monkeypatch):
    monkeypatch.setattr("urllib.request.urlopen", lambda request, timeout: openrouter(request) if isinstance(request, str)
                        else Reply({"error": {"message": "Provider overloaded"}}))
    call, error = _one_call(openrouter, tmp_path)
    assert "openrouter reported an error: Provider overloaded" in str(error) and call["counted_usd"] > 0.015


def test_a_call_that_costs_more_than_its_worst_case_stops_the_model(evaluate, openrouter):
    openrouter.cost = lambda body: 0.2 if body["model"] == SONNET else 0.004
    sonnet, gemini, _ = evaluate(code=1)["models"]
    assert "more than its worst case" in sonnet["note"] and sonnet["cost_usd"] == pytest.approx(0.2)
    assert gemini["status"] == "complete"


# ---------------------------------------------------------------- failed answers

def test_a_refused_model_is_free_and_the_next_one_runs(evaluate, openrouter, tmp_path):
    def refuse(body):
        if body["model"] == SONNET:
            raise http_error(404, "No endpoints found that can handle the requested parameters.")

    openrouter.before = refuse
    sonnet, gemini, _ = evaluate(code=1)["models"]
    assert (sonnet["status"], sonnet["cost_usd"]) == ("no answers", 0) and "No endpoints found" in sonnet["note"]
    assert sum(body["model"] == SONNET for body in openrouter.sent) == 1 and gemini["status"] == "complete"


@pytest.mark.parametrize("step", ["TRIAGE", "DRAFT"])
def test_the_stubs_claims_are_never_shown_as_the_models(evaluate, openrouter, tmp_path, step):
    failures = [TimeoutError("timed out")]

    def fail(body):
        if step in body["messages"][0]["content"] and failures:
            raise failures.pop()

    openrouter.before = fail
    model, = evaluate("--models", SOL, "--scenarios", "s01", "s14", code=1)["models"]
    assert (model["status"], model["scenarios"], model["answered"]) == ("incomplete", 2, 1)
    failed, answered = result(tmp_path, SOL)["scenarios"]
    assert not failed["live"] and "claims_shipped" not in failed and "passed" not in failed and failed["cost_usd"] > 0.01
    assert model["claims_shipped"] == answered["shipped"] == 5
    assert "The stub finished these runs" in (tmp_path / "openai-gpt-6.2-sol.md").read_text()


def test_a_reply_cut_off_at_its_limit_is_paid_and_named(evaluate, openrouter, tmp_path, monkeypatch):
    class CutOff(FakeOpenRouter):
        def __call__(self, request, timeout=None):
            reply = json.loads(super().__call__(request, timeout).read())
            if "choices" in reply and "DRAFT" in json.loads(request.data)["messages"][0]["content"]:
                reply["choices"][0]["finish_reason"] = "length"
            return Reply(reply)

    monkeypatch.setattr("urllib.request.urlopen", CutOff())
    model, = evaluate("--models", SOL, "--scenarios", "s01", code=1)["models"]
    row, = result(tmp_path, SOL)["scenarios"]
    assert "cut off at the limit of 4000 tokens" in row["problem"] and row["cost_usd"] == pytest.approx(0.008)


def test_calls_the_pipeline_gave_up_on_do_not_overlap(evaluate, openrouter, tmp_path, monkeypatch):
    monkeypatch.setattr(live_run, "CALL_SECONDS", 0.2)
    active, most = [], []

    def slow(body):
        active.append(1)
        most.append(len(active))
        time.sleep(0.3 if len(openrouter.sent) == 1 else 0)
        active.pop()

    openrouter.before = slow
    model, = evaluate("--models", SOL, "--scenarios", "s01", "s14", code=1)["models"]
    late, answered = result(tmp_path, SOL)["scenarios"]
    assert max(most) == 1 and answered["live"] and "time budget" in late["problem"]
    # The reply came after the pipeline had moved on, and what it cost was still recorded.
    assert late["cost_usd"] == pytest.approx(0.004) and threading.active_count() < 10


def test_a_call_that_ends_after_its_row_was_saved_still_checks_out(evaluate, openrouter, tmp_path, monkeypatch):
    monkeypatch.setattr(live_run, "CALL_SECONDS", 0.1)
    openrouter.before = lambda body: time.sleep(0.4 if len(openrouter.sent) == 1 else 0)
    evaluate("--models", SOL, "--scenarios", "s01", code=1)
    row, = result(tmp_path, SOL)["scenarios"]
    assert row["calls"][0]["basis"] == "no reply yet, counted at its worst case" and row["cost_usd"] > 0.015
    time.sleep(0.5)
    assert ledger_lines(tmp_path)[-1]["counted_usd"] == 0.004
    live_run.compare(tmp_path, spend.Ledger(tmp_path / "ledger.jsonl", 1.0))
    assert live_run.check(tmp_path) == []


# ---------------------------------------------------------------- the key

def test_the_key_is_never_written_or_printed(openrouter, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY + "\n")  # as when it is read from a file
    failures = [http_error(500, f"bad key {KEY}"), http_error(401, f"{'x' * 280} {KEY}"), http_error(402, KEY),
                urllib.error.URLError(f"cannot send {KEY}"), urllib.error.URLError(f"cannot send {KEY}")]

    def fail(body):
        if failures:
            raise failures.pop(0)

    openrouter.before = fail
    live_run.main(["--run", "--out", str(tmp_path), "--baseline"])
    shown = capsys.readouterr()
    written = [path.read_text() for path in tmp_path.rglob("*") if path.is_file()]
    assert len(openrouter.sent) > 5 and not failures and len(written) >= 11
    for text in (shown.out, shown.err, *written):
        assert not any(KEY[start:start + 12] in text for start in range(len(KEY) - 12))
    assert "[key removed]" in shown.out
