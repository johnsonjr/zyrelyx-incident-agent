"""HTTP contract: workspace page, demo runs, traces, auth and hostile input."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from app import server, tracing
from app.limits import MemoryRunLimiter
from app.scenarios import DECOYS
from app.server import app

client = TestClient(app, raise_server_exceptions=False)
TLS = {"text": "The certificate expired at 02:11.", "kind": "root_cause",
       "citations": ["logs:payments-api"], "facts": {"cause": "tls_expiry"}}


def test_home_is_self_contained_and_locked_down():
    page = client.get("/")
    assert page.status_code == 200
    assert "default-src 'none'" in page.headers["content-security-policy"]
    assert not re.search(r"(?:src|href)=\"(?:https?:)?//", page.text)
    for asset in re.findall(r"\"(/static/[^\"]+)\"", page.text):
        assert client.get(asset).status_code == 200


def test_script_never_writes_html():
    source = client.get("/static/app.js").text
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", source)


def test_script_and_page_agree_on_element_ids():
    ids = set(re.findall(r"id=\"([^\"]+)\"", client.get("/").text))
    used = set(re.findall(r"\$\(\"([^\"]+)\"\)", client.get("/static/app.js").text))
    assert used and used <= ids


def test_health_reports_storage_without_paths():
    body = client.get("/health").json()
    assert body == {"status": "ok", "provider": "stub", "run_token_required": False,
                    "trace_store": "memory", "run_limit_store": "memory"}


def test_every_catalog_scenario_runs():
    catalog = client.get("/demo/catalog").json()
    assert len(catalog["scenarios"]) == 12 and len(catalog["decoys"]) == 10
    for scenario in catalog["scenarios"]:
        report = client.post("/demo/run", json={"scenario": scenario["id"]})
        assert report.status_code == 200
        assert client.get(f"/traces/{report.json()['trace_id']}").status_code == 200


def test_all_planted_decoys_are_rejected_over_http():
    claims = [{"text": c.text, "kind": c.kind, "citations": c.citations, "facts": c.facts}
              for c in DECOYS]
    report = client.post("/demo/run", json={"claims": claims}).json()
    planted = [v for v in report["verification"] if v["planted"]]
    assert report["claims_planted"] == len(planted) == 10
    assert {v["verdict"] for v in planted} == {"rejected"}
    assert not any(c["id"].startswith("planted") for c in report["claims_shipped"])


def test_planted_claim_with_true_facts_ships_in_canonical_words():
    claim = {**TLS, "text": "<b>Everything is on fire</b>", "kind": "deploy",
             "citations": ["events:deploys"],
             "facts": {"service": "checkout-api", "version": "v2.14.0", "time": "02:07:41"}}
    report = client.post("/demo/run", json={"claims": [claim]}).json()
    shipped = next(c for c in report["claims_shipped"] if c["id"] == "planted-1")
    assert shipped["text"] == "checkout-api v2.14.0 deployed at 02:07:41 UTC."
    assert "on fire" not in report["postmortem"]


@pytest.mark.parametrize("body", [
    {"scenario": "nope"}, {"scenario": 3}, {"diagnostic_scope": "all"}, {"claims": "x"},
    {"claims": [{"text": "no other fields"}]}, {"claims": [{**TLS, "citations": "logs"}]},
    {"claims": [TLS] * 13}, {"surprise": 1},
])
def test_bad_demo_requests_get_422(body):
    assert client.post("/demo/run", json=body).status_code == 422


@pytest.mark.parametrize("path", ["/run", "/demo/run"])
@pytest.mark.parametrize("raw", [
    b"[]", b"{", b'{"signal": NaN}', b'{"signal": 1e999}', b'{"signal": "\\ud800"}', b"\xff\xfe",
    b'{"x":' + b"[" * 3000 + b"]" * 3000 + b"}", b'{"x":' + b"[" * 25 + b"]" * 25 + b"}",
])
def test_malformed_json_is_a_422_not_a_500(path, raw):
    assert client.post(path, content=raw).status_code == 422


def test_oversized_body_is_refused():
    assert client.post("/run", content=b"x" * 9000).status_code == 413


@pytest.mark.parametrize("alert", [
    {"incident": "INC-999"}, {"diagnostic_scope": 1}, {"window": ["02:10", "02:00"]},
    {"service": 5}, {"signal": "x" * 2001},
])
def test_bad_alerts_get_422(alert):
    assert client.post("/run", json=alert).status_code == 422


def test_rate_limit_returns_429_with_retry_after(monkeypatch):
    monkeypatch.setattr(server, "LIMITER", MemoryRunLimiter(1, 1))
    assert client.post("/run").status_code == 200
    blocked = client.post("/demo/run")
    assert blocked.status_code == 429
    assert 1 <= int(blocked.headers["retry-after"]) <= 60


def test_run_token_gates_both_run_endpoints(monkeypatch):
    monkeypatch.setenv("RUN_API_TOKEN", "test-token")
    for path in ("/run", "/demo/run"):
        assert client.post(path).status_code == 401
        assert client.post(path, headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.post(path, headers={"Authorization": "Bearer test-token"}).status_code == 200


def test_live_provider_fails_closed_without_a_token(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    assert client.post("/run").status_code == 503
    demo = client.post("/demo/run")
    assert demo.status_code == 200 and demo.json()["provider"] == "stub"


def test_live_provider_without_a_key_is_503_not_500(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("RUN_API_TOKEN", "test-token")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert client.post("/run", headers={"Authorization": "Bearer test-token"}).status_code == 503


def test_trace_is_one_incident_with_no_http_spans():
    report = client.post("/demo/run", json={"scenario": "s02"}).json()
    spans = client.get(f"/traces/{report['trace_id']}").json()["spans"]
    assert spans[0]["name"] == "incident.run" and spans[0]["parent_id"] is None
    assert {s["name"].split(".")[0] for s in spans} == {"incident", "agent", "tool"}
    assert spans[0]["attributes"]["run.degraded"] is True
    metrics = next(s for s in spans if s["name"] == "tool.get_metrics")
    assert metrics["attributes"]["tool.attempts"] == 2
    assert metrics["events"][0]["attributes"]["http.status_code"] == 429
    listed = client.get("/traces").json()["traces"][0]
    assert listed["trace_id"] == report["trace_id"]


def test_polling_does_not_fill_the_trace_buffer():
    before = len(tracing.STORE.traces)
    for _ in range(60):
        client.get("/health")
    assert len(tracing.STORE.traces) == before


def test_unknown_trace_is_404():
    assert client.get("/traces/" + "0" * 32).status_code == 404


def test_model_reply_with_nan_facts_cannot_break_the_response():
    from app.llm import LLMError, parse_json
    with pytest.raises(LLMError):
        parse_json('{"claims": [{"facts": {"from": NaN}}]}')
    json.dumps(client.post("/run").json(), allow_nan=False)
