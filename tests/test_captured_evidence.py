"""Reports and the demo page show the evidence captured in that run."""
import json
from html.parser import HTMLParser

from fastapi.testclient import TestClient

import app.pipeline as pipeline
import app.server as server
from app.agents import Claim
from app.demo import FALSE_CLAIMS
from app.llm import StubLLM
from app.pipeline import run_incident
from app.telemetry import TelemetryService
from app.workspace import Selection, render_report_page


class _Evidence(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blocks, self.links, self.ids, self._current = {}, set(), set(), None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.ids.add(attrs.get("id"))
        if tag == "pre" and attrs.get("class") == "evidence":
            self._current = attrs["id"]
            self.blocks[self._current] = ""
        if tag == "a" and attrs["href"].startswith("#"):
            self.links.add(attrs["href"][1:])

    def handle_endtag(self, tag):
        if tag == "pre":
            self._current = None

    def handle_data(self, data):
        if self._current:
            self.blocks[self._current] += data


def _render(report):
    return render_report_page(report, Selection(), None)


def _parse(page):
    parser = _Evidence()
    parser.feed(page)
    return parser


def test_report_carries_every_cited_output():
    report = run_incident(client=StubLLM(), extra_claims=FALSE_CLAIMS)
    assert set(report["tool_outputs"]) == set(TelemetryService.OUTPUT_IDS)
    for claim in report["claims_shipped"]:
        assert set(claim["citations"]) <= set(report["tool_outputs"])


def test_demo_shows_this_runs_outputs_without_collecting_again(monkeypatch):
    calls = []

    class OneOff(TelemetryService):
        def get_logs(self, service, level=None, window=None):
            calls.append(service)
            oid, data = super().get_logs(service, level, window)
            data.append({"ts": "2026-12-03T02:29:59Z", "service": service, "level": "INFO",
                         "msg": f"captured-in-call-{len(calls)} <b>&\"quoted\"</b>"})
            return oid, data

    reports = []

    def recording_run(*args, **kwargs):
        reports.append(run_incident(*args, **kwargs))
        return reports[-1]

    monkeypatch.setattr(pipeline, "TelemetryService", OneOff)
    monkeypatch.setattr(server, "run_incident", recording_run)
    page = TestClient(server.app).post("/demo/inject").text

    assert sorted(calls) == ["checkout-api", "payments-api"]
    assert "<b>&\"quoted\"" not in page
    parsed = _parse(page)
    captured = reports[0]["tool_outputs"]
    assert {k.removeprefix("evidence-"): json.loads(v) for k, v in parsed.blocks.items()} == captured
    assert "captured-in-call-" in json.dumps(captured)
    assert parsed.links and parsed.links <= parsed.ids


def test_restricted_run_shows_only_what_it_captured():
    claim = Claim("demo-logs", "Timeouts.", "log_pattern", ["logs:payments-api"],
                  {"service": "payments-api", "pattern": "timeout", "from_time": "02:12"})
    report = run_incident({"service": "payments-api", "diagnostic_scope": "health",
                           "window": ["02:00", "02:04"]}, client=StubLLM(), extra_claims=[claim])
    parsed = _parse(_render(report))

    assert "evidence-logs:payments-api" not in parsed.blocks
    assert "evidence-logs:payments-api" not in parsed.links
    assert len(json.loads(parsed.blocks["evidence-health:payments-api"])) == 3


def test_demo_renders_claims_with_malformed_citations():
    claim = Claim("demo-none", None, "metric_change", None, {})
    page = _render(run_incident(client=StubLLM(), extra_claims=[claim]))
    assert "(no readable claim text)" in page
    assert "no usable citation" in page


def test_changing_a_report_does_not_change_the_next_run():
    first = run_incident(client=StubLLM())
    before = json.dumps(first["tool_outputs"])
    for payload in first["tool_outputs"].values():
        for points in (payload["series"].values() if isinstance(payload, dict) else [payload]):
            points[0].clear()
    assert json.dumps(run_incident(client=StubLLM())["tool_outputs"]) == before
