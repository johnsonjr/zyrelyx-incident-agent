"""Judge workspace: scenario choice, false-claim injection and the evidence viewer."""
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.server as server
from app.agents import REJECTION_CODES, Claim
from app.causes import RULES
from app.demo import FALSE_CLAIMS, TEMPLATES, custom_claim, false_claims, field_name
from app.evidence import PLAIN_ENGLISH, explain
from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import run_incident
from app.scenarios import alert_for, incident_for, load_suite
from app.workspace import SCENARIOS, Selection, render_report_page
from eval.breaker import INJECTIONS

client = TestClient(server.app)
ROOT = Path(__file__).parent.parent
XSS = '"><script>alert(1)</script><img src=x onerror=alert(1)>'


class _Page(HTMLParser):
    """Text of each claim card by claim id, plus every tag and attribute seen."""

    def __init__(self, page):
        super().__init__()
        self.cards, self.tags, self.attributes, self._card = [], [], [], None
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes += [name for name, _ in attrs]
        if tag == "article":
            self._card = []

    def handle_endtag(self, tag):
        if tag == "article":
            self.cards.append(" ".join(" ".join(self._card).split()))
            self._card = None

    def handle_data(self, data):
        if self._card is not None:
            self._card.append(data)

    def card(self, claim_id):
        found = [c for c in self.cards if re.search(rf"\b{claim_id} ", c)]
        assert len(found) == 1, (claim_id, len(found))
        return found[0]


def _form(kind="metric_change", scenario="s01", **changes):
    template = TEMPLATES[kind]
    form = {"scenario": scenario, "inject": "custom", "claim_type": kind,
            field_name(kind, "text"): "",
            field_name(kind, "citations"): template.citations}
    form.update({field_name(kind, fact.name): fact.default for fact in template.facts})
    form.update({field_name(kind, name.rstrip("_")): value for name, value in changes.items()})
    return form


def _run(form):
    response = client.post("/workspace/run", data=form)
    assert response.status_code == 200, response.text
    return response.text


# ---------------------------------------------------------------- scenarios

def test_home_offers_every_scenario_and_labels_stub_mode():
    response = client.get("/")
    assert response.status_code == 200
    assert "Deterministic stub mode" in response.text
    assert "$0 API spend, no paid model calls" in response.text
    for sid in SCENARIOS:
        assert response.text.count(f'value="{sid}"') == 1
    assert [entry["scenario"]["id"] for entry in load_suite("v3")] == list(SCENARIOS)


@pytest.mark.parametrize("sid", sorted(SCENARIOS))
def test_every_scenario_runs(sid):
    page = _run({"scenario": sid, "inject": "none"})
    assert "Deterministic stub mode" in page
    assert "False-claim injection: OFF" in page
    assert f'value="{sid}" id="scenario-{sid}" checked' in page


def test_unknown_service_ships_nothing_and_says_why():
    page = _run({"scenario": "s05", "inject": "none"})
    assert "Nothing shipped: there is no evidence to support a claim" in page
    assert "insufficient evidence for the named service" in page
    assert page.count("Skipped: no telemetry for this service") == 3
    assert _Page(page).cards == []


def test_unknown_service_still_rejects_injected_claims():
    card = _Page(_run({"scenario": "s05", "inject": "preset"})).card("demo-tls")
    assert "unknown_evidence" in card and "not captured in this run" in card


@pytest.mark.parametrize("sid, headline", [
    ("s01", "Supported cause: Retry storm saturating the DB pool"), ("s11", "Supported cause: TLS certificate expiry"),
    ("s12", "Supported cause: Database crash"), ("s13", "Supported cause: Customer traffic surge"),
    ("s14", "No incident found"), ("s15", "No supported cause: 11 claims shipped, 1 rejected"),
    ("s10", "No supported cause: 9 claims shipped, 1 rejected"),
])
def test_a_plain_run_leads_with_what_the_evidence_settled(sid, headline):
    page = _run({"scenario": sid, "inject": "none"})
    assert re.search(r"<h1[^>]*>(.*?)</h1>", page).group(1) == headline
    assert f"({incident_for(SCENARIOS[sid])}) · False-claim injection: OFF" in page
    injected = _run({"scenario": sid, "inject": "preset"})
    assert "All 3 injected false claims were rejected</h1>" in injected
    assert '<p class="outcome">' in injected


def test_a_misleading_alert_fools_the_stub_and_not_the_verifier():
    parsed = _Page(_run({"scenario": "s15", "inject": "preset"}))
    drafted = parsed.card("c12")
    assert drafted.startswith("Stub draft Rejected") and "expired TLS certificate" in drafted
    assert "The cause this evidence does support: Retry storm saturating the DB pool." in drafted
    assert "The stub's own draft made this same claim (c12)." in parsed.card("demo-tls")


def test_scenario_failure_injection_and_window_reach_the_run():
    assert "get_metrics(all) failed 1x and was absorbed by retry" in _run(
        {"scenario": "s02", "inject": "none"})
    assert "38 at most, at 02:10" in _Page(_run({"scenario": "s10", "inject": "none"})).card("c10")


# ---------------------------------------------------------------- injection

def test_injected_claims_are_badged_apart_from_the_stub_draft():
    parsed = _Page(_run({"scenario": "s01", "inject": "preset"}))
    assert len(parsed.cards) == 15
    for claim in FALSE_CLAIMS:
        card = parsed.card(claim.id)
        assert card.startswith("Injected false claim Rejected")
        assert "Stub draft" not in card
    for card in (parsed.card(f"c{n}") for n in range(1, 13)):
        assert card.startswith("Stub draft") and "Injected" not in card
    assert "made this same claim" not in parsed.card("demo-tls")


@pytest.mark.parametrize("kind", sorted(TEMPLATES))
def test_each_custom_claim_example_is_rejected(kind):
    page = _run(_form(kind))
    assert f'id="type-{kind}" checked' in page and f'class="panel panel-{kind}"' in page
    assert f".panel-{kind}" in (ROOT / "app/static/workspace.css").read_text()
    assert "Your claim was rejected" in page
    card = _Page(page).card("demo-custom")
    assert card.startswith("Injected by you Rejected")
    assert "Mismatch" in card


def test_blank_wording_follows_the_values():
    assert "retry_attempts_per_min went from 40 to 900." in _Page(
        _run(_form(to="900", text="  "))).card("demo-custom")
    assert "The root cause was: Database crash." in _Page(
        _run(_form("root_cause", cause="db_crash"))).card("demo-custom")
    assert "checkout-api {service} was deployed at 02:20:00." in _Page(
        _run(_form("deploy", version="{service}"))).card("demo-custom")


@pytest.mark.parametrize("cause", sorted(RULES))
def test_a_judges_root_cause_gets_the_verdict_its_evidence_earns(cause):
    """The same form, sent to all four incidents, ships on exactly one."""
    form = _form("root_cause", cause=cause, citations=", ".join(sorted(RULES[cause].sources)))
    shipped = [sid for sid in ("s01", "s11", "s12", "s13") if "Your claim shipped, because the evidence supports it"
               in _run({**form, "scenario": sid, "scope": "full"})]
    assert len(shipped) == 1


def test_true_custom_claim_ships_with_text_taken_from_the_evidence():
    page = _run(_form(to="3920"))
    assert "Your claim shipped, because the evidence supports it" in page
    card = _Page(page).card("demo-custom")
    assert "payments-api retry_attempts_per_min: baseline average 40.75, incident peak 3920." in card
    assert "went from 40 to 3920.” The report states what the evidence shows instead." in card


@pytest.mark.parametrize("scenario, changes", [("s01", {"to": "3920"}), ("s10", {"to": "3900"})])
def test_a_false_sentence_with_true_values_is_never_called_supported(scenario, changes):
    page = _run(_form(scenario=scenario, text="Everything is on fire.", **changes))
    assert "the evidence supports it" not in page
    assert '<h1 class="warn">Your values shipped. Your wording was not checked, so it was replaced</h1>' in page
    card = _Page(page).card("demo-custom")
    assert "nothing here says that wording is true" in card
    assert "payments-api retry_attempts_per_min: baseline average 40.75, incident peak 3920." in card
    assert "The claim said: “Everything is on fire.”" in card
    postmortem = page.split('class="postmortem"')[1].split("</pre>")[0]
    assert "on fire" not in postmortem


@pytest.mark.parametrize("changes, code", [
    ({"citations": ""}, "missing_citations"),
    ({"citations": "metrics:made-up"}, "unknown_evidence"),
    ({"citations": "metrics:clients, metrics:clients"}, "duplicate_citation"),
    ({"citations": "metrics:pool"}, "citation_mismatch"),
    ({"to": "lots"}, "invalid_facts"),
    ({"to": "1e999"}, "invalid_facts"),
    ({"to": "-5"}, "invalid_facts"),
    ({"text": "x" * 1001}, "invalid_claim"),
    ({"to": "500"}, "unsupported_facts"),
])
def test_custom_claims_fail_closed_on_the_record(changes, code):
    card = _Page(_run(_form(**changes))).card("demo-custom")
    assert code in card and PLAIN_ENGLISH[code] in card


def test_form_keeps_the_judges_entries_for_another_run():
    page = _run(_form(to="777", scenario="s10"))
    assert 'name="metric_change.to" value="777"' in page
    assert 'id="scenario-s10" checked' in page and 'id="inject-custom" checked' in page


@pytest.mark.parametrize("form", [
    {}, {"scenario": "s01"}, {"scenario": "s99", "inject": "none"},
    {"scenario": "s01", "inject": "all"}, {"scenario": ["s01", "s02"], "inject": "none"},
    {"scenario": "s01", "inject": "none", "provider": "openrouter"},
    {"scenario": "s01", "inject": "custom"}, {"scenario": "s01", "inject": "custom", "claim_type": "x"},
    {"scenario": "s01", "inject": "custom", "claim_type": "deploy"},
])
def test_unexpected_forms_are_refused(form):
    response = client.post("/workspace/run", data=form)
    assert response.status_code in (415, 422)
    assert "That run did not start" in response.text


def test_bad_bodies_are_refused():
    headers = {"content-type": "application/x-www-form-urlencoded"}
    for body, status in ((b"scenario", 422), (b"scenario=%ff&inject=none", 422),
                         (b"\xff=1", 422), (b"a=" + b"x" * 20000, 413)):
        assert client.post("/workspace/run", content=body, headers=headers).status_code == status
    assert client.post("/workspace/run", json={"scenario": "s01"}).status_code == 415


def test_limits_and_token_apply_to_the_workspace(monkeypatch):
    form = {"scenario": "s01", "inject": "none"}
    monkeypatch.setattr(server.LIMITERS["stub"], "per_minute", 3)
    for _ in range(3):
        assert client.post("/workspace/run", data=form).status_code == 200
    limited = client.post("/workspace/run", data=form)
    assert limited.status_code == 429 and limited.headers["retry-after"] in ("59", "60")
    assert "That run did not start" in limited.text
    monkeypatch.setenv("RUN_API_TOKEN", "example")
    denied = client.post("/workspace/run", data=form)
    assert denied.status_code == 401 and denied.headers["www-authenticate"] == "Bearer"


def test_workspace_never_leaves_stub_mode(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "offline-test-value")
    seen = []

    def recording_run(*args, **kwargs):
        seen.append(type(kwargs["client"]))
        return run_incident(*args, **kwargs)

    monkeypatch.setattr(server, "run_incident", recording_run)
    for path, form in (("/workspace/run", _form()), ("/demo/run", None), ("/demo/inject", None)):
        assert client.post(path, data=form).status_code == 200
    assert seen == [StubLLM] * 3


# ---------------------------------------------------------------- evidence

def test_claimed_and_observed_values_are_shown_side_by_side():
    page = _run({"scenario": "s01", "inject": "preset"})
    card = _Page(page).card("demo-wrongnum")
    assert "Peak (from 02:08) 500 3,920 at 02:10 Mismatch" in card
    assert "Start (average before 02:08) 40 40.75 Match" in card
    assert "Observed peak 3,920 Claimed 500" in card
    assert "unsupported_facts" in card
    tls = _Page(page).card("demo-tls")
    assert "Needed vs. observed Check Needed Observed Result Certificate Expired by 02:12:00, when errors start" in tls
    assert "“TLS certificate for payments-db expires in 29 days”, so on 2027-01-01 Mismatch" in tls


def test_decisive_records_are_marked_in_the_full_output():
    page = _run({"scenario": "s01", "inject": "preset"})
    link = "line-metrics:clients-retry_attempts_per_min-10"
    assert f'href="#{link}"' in page
    marked = re.search(rf'<mark id="{re.escape(link)}">(.*?)</mark>', page).group(1)
    assert "2026-12-03T02:10:00Z" in marked and "3920" in marked
    targets = set(re.findall(r'href="#([^"]+)"', page))
    ids = re.findall(r' id="([^"]+)"', page)
    assert targets <= set(ids)
    assert len(ids) == len(set(ids))


def test_comparison_always_agrees_with_the_verdict():
    custom = [custom_claim(kind, _form(kind)) for kind in TEMPLATES]
    custom += [Claim(f"cause-{cause}", "-", "root_cause", sorted(rule.sources), {"cause": cause})
               for cause, rule in RULES.items()]
    custom += [Claim("quiet", "-", "within_limit", ["metrics:clients"], {"metric": "retry_attempts_per_min"})]
    reversed_change = Claim("inj-direction", "Requests fell.", "metric_change", ["metrics:http"],
                            {"metric": "requests_per_min", "from": 1300, "to": 1200})
    checked = 0
    for entry in load_suite("v3"):
        alert, inject, failure_point = alert_for(entry["scenario"])
        report = run_incident(alert, client=StubLLM(), inject=inject, failure_point=failure_point,
                              incident=incident_for(entry["scenario"]),
                              extra_claims=[*FALSE_CLAIMS, *INJECTIONS, *custom, reversed_change])
        for claim in report["claims_shipped"] + report["claims_rejected"]:
            rows = explain(claim, report["tool_outputs"]).rows
            assert rows and all(row.match for row in rows) == ("reason_code" not in claim), claim
            checked += 1
    assert checked > 500


def test_every_rejection_code_has_a_plain_explanation():
    assert set(PLAIN_ENGLISH) == REJECTION_CODES


# ---------------------------------------------------------------- pipeline

def test_pipeline_panel_matches_the_run():
    report = run_incident(client=StubLLM(), extra_claims=FALSE_CLAIMS)
    assert [s["name"] for s in report["stages"]] == ["triage", "collect", "draft", "verify", "report"]
    assert all(s["duration_ms"] >= 0 for s in report["stages"])
    page = render_report_page(report, Selection(), server.tracing.get_trace(report["trace_id"]))
    assert "8 outputs from 6 tool calls" in page
    assert "12 by the stub, 3 injected" in page
    assert "12 accepted, 3 rejected" in page
    for stage in report["stages"]:
        assert f"{stage['duration_ms']:.2f} ms" in page
    assert f'href="/traces/{report["trace_id"]}"' in page
    assert client.get(f"/traces/{report['trace_id']}").status_code == 200


def test_trace_panel_shows_only_the_runs_own_spans():
    page = _run({"scenario": "s01", "inject": "none"})
    assert "incident.run" in page and "tool.get_events" in page
    assert "fastapi" not in page


# ---------------------------------------------------------------- contrast

def test_the_contrast_page_shows_one_claim_with_two_verdicts():
    page = client.get("/contrast").text
    rejected, shipped = _Page(page).cards
    assert rejected.startswith("Rejected INC-001 Retry storm") and "expires in 29 days" in rejected
    assert shipped.startswith("Shipped INC-002 Certificate expired") and "expired at 02:12:00" in shipped
    assert "What would make this claim ship?" in rejected and "What would make" not in shipped
    assert page.count("The root cause was: TLS certificate expiry.") == 1


@pytest.mark.parametrize("cause", sorted(RULES))
def test_the_matrix_ships_each_cause_on_one_incident(cause):
    page = client.get(f"/contrast?claim={cause}").text
    rows = page.split("<tbody>")[-1].split("</tbody>")[0].split("<tr>")[1:]
    assert len(rows) == len(RULES) == len(INCIDENTS) == 4
    for row in rows:
        assert row.count(">Shipped<") == 1 and row.count(">Rejected<") == 3
    columns = [["Shipped" in cell for cell in row.split("<td")[1:]] for row in rows]
    assert all(sum(column) == 1 for column in zip(*columns))
    assert sorted(card.split()[0] for card in _Page(page).cards) == ["Rejected", "Shipped"]


@pytest.mark.parametrize("cause", sorted(RULES))
def test_running_a_contrast_claim_gives_the_verdict_the_page_showed(cause):
    page = client.get(f"/contrast?claim={cause}").text
    for card in (part.split("</article>")[0] for part in page.split("<article")[1:]):
        fields = dict(re.findall(r'type="hidden" name="([^"]+)" value="([^"]*)"', card))
        headline = re.search(r"<h1[^>]*>(.*?)</h1>", _run(fields)).group(1)
        assert headline == ("Your claim shipped, because the evidence supports it" if ">Shipped<" in card
                            else "Your claim was rejected")


def test_the_contrast_page_is_linked_and_refuses_unknown_claims():
    assert client.get("/").text.count('href="/contrast"') == 2
    assert 'href="/contrast?claim=retry_storm_pool_saturation"' in _run({"scenario": "s01", "inject": "none"})
    assert client.get("/contrast?claim=gremlins").status_code == 404


# ---------------------------------------------------------------- escaping

@pytest.mark.parametrize("kind", sorted(TEMPLATES))
def test_hostile_custom_input_is_escaped_everywhere(kind):
    names = ["text", "citations", *(fact.name for fact in TEMPLATES[kind].facts)]
    clean = _Page(_run(_form(kind)))
    for name in names:
        page = _run({**_form(kind), field_name(kind, name): XSS})
        parsed = _Page(page)
        assert "<script>alert" not in page and "<img" not in page
        assert parsed.tags.count("script") == clean.tags.count("script") == 1
        assert not [a for a in parsed.attributes if a.startswith("on") or a == "style"]
        assert "alert(1)" in parsed.card("demo-custom")


def test_hostile_text_in_a_shipped_claim_is_escaped():
    page = _run(_form(to="3920", text=XSS))
    assert "Your wording was not checked" in page
    assert "<script>alert" not in page and "&lt;script&gt;alert(1)" in page


def test_pages_forbid_inline_script():
    for response in (client.get("/"), client.post("/demo/inject"), client.post("/workspace/run")):
        policy = response.headers["content-security-policy"]
        assert "script-src 'self';" in policy and "unsafe-inline" not in policy
        assert "<script>" not in response.text and " style=" not in response.text


# ---------------------------------------------------------------- packaging

def test_static_files_are_served():
    for name in ("workspace.css", "workspace.js", "icon.svg"):
        assert client.get(f"/static/{name}").status_code == 200


def test_the_image_includes_the_scenarios_the_picker_needs():
    assert "COPY scenarios/ ./scenarios/" in (ROOT / "Dockerfile").read_text()
    assert "scenarios" not in (ROOT / ".gcloudignore").read_text().split()
