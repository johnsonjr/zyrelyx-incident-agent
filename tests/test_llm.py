"""The OpenRouter client, with HTTP mocked: what it sends and what it reports as spent."""
import io
import json
import urllib.error

import pytest

import app.llm as llm
from app.llm import LLMError, OpenRouterLLM
from app.pipeline import run_incident

KEY = "sk-or-test-key"


def reply(content, prompt=1000, completion=200, cost=0.002, **extra):
    return {"choices": [{"message": {"content": content}}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": completion, "cost": cost}, **extra}


@pytest.fixture
def http(monkeypatch):
    """Answers each request with the next queued reply, and keeps what was sent."""
    class Fake:
        replies, sent = [], []

        def __call__(self, request, timeout):
            self.sent.append((request, timeout))
            answer = self.replies.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return io.BytesIO(answer if isinstance(answer, bytes) else json.dumps(answer).encode())

    fake = Fake()
    fake.replies, fake.sent = [], []
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake)
    return fake


def test_a_request_carries_the_model_the_prompts_and_the_options(http):
    http.replies = [reply('{"ok": true}')]
    client = OpenRouterLLM("vendor/model")
    client.timeout, client.request_options = 30, {"provider": {"max_price": {"prompt": 1, "completion": 5}}}
    data, usage = client.complete_json("SYSTEM", "USER", 77)
    assert data == {"ok": True}
    assert (usage.prompt_tokens, usage.completion_tokens, usage.cost_usd) == (1000, 200, 0.002)
    (request, timeout), = http.sent
    assert timeout == 30 and request.get_header("Authorization") == f"Bearer {KEY}"
    assert json.loads(request.data) == {
        "model": "vendor/model", "max_tokens": 77, "provider": {"max_price": {"prompt": 1, "completion": 5}},
        "messages": [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "USER"}]}


@pytest.mark.parametrize("content", ["not json", "[1, 2]", None])
def test_an_unusable_answer_still_reports_what_it_cost(http, content):
    http.replies = [reply(content)]
    with pytest.raises(LLMError) as failed:
        OpenRouterLLM().complete_json("s", "u")
    assert failed.value.usage.cost_usd == 0.002 and KEY not in str(failed.value)


def test_a_reply_that_hit_the_token_limit_is_called_cut_off_and_still_costs(http):
    cut_off = reply('{"claims": [{"text": "The pool')
    cut_off["choices"][0]["finish_reason"] = "length"
    http.replies = [cut_off]
    with pytest.raises(LLMError, match="cut off at the limit of 1500 tokens") as failed:
        OpenRouterLLM().complete_json("s", "u")
    assert failed.value.usage.cost_usd == 0.002


@pytest.mark.parametrize("answer, said", [
    (urllib.error.HTTPError("https://openrouter.ai", 402, "Payment Required", {}, None), "HTTP 402"),
    (TimeoutError("timed out"), "transport failed"), (b"<html>", "invalid JSON"),
    ({"error": {"code": 502, "message": "provider down"}}, "invalid OpenRouter response envelope"),
])
def test_a_failure_whose_cost_is_unknown_says_so(http, answer, said):
    """None, not zero: a caller that has to stay within a budget must be able to tell."""
    http.replies = [answer]
    with pytest.raises(LLMError, match=said) as failed:
        OpenRouterLLM().complete_json("s", "u")
    assert failed.value.usage is None and KEY not in str(failed.value)


def test_a_report_counts_calls_that_failed_after_they_were_billed(http):
    http.replies = [reply('{"severity": "SEV1", "service": "payments-api", "summary": "s", '
                          '"suspected_area": "database_pool"}', cost=0.001),
                    reply("sorry, no JSON today", cost=0.004)]
    report = run_incident(client=OpenRouterLLM())
    assert report["usage"]["cost_usd"] == pytest.approx(0.005)
    assert report["usage"]["prompt_tokens"] == 2000
    assert "failed during draft" in report["degraded_mode"]
    assert report["outcome"] == "cause_confirmed"  # drafted by the stub, and said so
