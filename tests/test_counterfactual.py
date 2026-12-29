"""Counterfactual notes: what would have to be true for a rejected claim to ship.

The notes make promises ("it would ship if..."), so these tests keep them: they
apply each suggested change and ask the verifier.
"""
import copy
import json
import random

import pytest
from fastapi.testclient import TestClient

from app import agents, tracing
from app.agents import ALERT_LIMITS, METRIC_SOURCES, REJECTION_CODES, Claim
from app.causes import RULES, Change, apply_changes
from app.counterfactual import counterfactual
from app.demo import FALSE_CLAIMS, TEMPLATES, false_claims, field_name
from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import run_incident
from app.scenarios import alert_for, incident_for
from app.server import app
from app.telemetry import TelemetryService, ToolError, collect_all
from app.workspace import SCENARIOS, Selection, render_report_page

client = TestClient(app)
PAY, SHOP = "payments-api", "checkout-api"
POOL = {"metric": "pool_active", "from": 12, "to": 40}
STORM = sorted(agents.ROOT_SOURCES)
XSS = '"><img src=x onerror=alert(1)><script>alert(2)</script>'


def _report(*claims, scenario="s01", **alert):
    return run_incident({**alert_for(SCENARIOS[scenario])[0], **alert}, client=StubLLM(),
                        extra_claims=list(claims), incident=incident_for(SCENARIOS[scenario]))


def _reject(kind, citations, facts, scenario="s01", text="A claim.", **alert):
    """The rejected record for one claim, with its note."""
    report = _report(Claim("x", text, kind, citations, facts), scenario=scenario, **alert)
    return next(r for r in report["claims_rejected"] if r["claim_id"] == "x")


def _ships(kind, citations, facts, outputs):
    return agents.verify_claim(Claim("x", "-", kind, citations, facts), outputs) is None


def _changed(outputs, note):
    """The evidence with a note's changes made."""
    return apply_changes(outputs, [Change(**{"series": None, **change}) for change in note["evidence_changes"]])


# ---------------------------------------------------------------- every code

@pytest.mark.parametrize("code, kind, citations, facts, fix, words", [
    ("invalid_claim", None, ["metrics:pool"], POOL, "repair_claim", "a kind that is one of deploy, config"),
    ("missing_citations", "metric_change", None, POOL, "change_claim", "cite exactly metrics:pool"),
    ("missing_citations", "metric_change", [], POOL, "change_claim", "With that one change it would ship."),
    ("malformed_citations", "metric_change", "metrics:pool", POOL, "change_claim", "a list of 1 to 8"),
    ("malformed_citations", "metric_change", [None], POOL, "change_claim", "cite exactly metrics:pool"),
    ("duplicate_citation", "metric_change", ["metrics:pool"] * 2, POOL, "change_claim", "only once"),
    ("unknown_evidence", "metric_change", ["metrics:pool-backup"], POOL, "change_claim",
     "No evidence source named “metrics:pool-backup” exists"),
    ("invalid_facts", "deploy", ["events:deploys"], {"service": SHOP, "version": "2", "time": "02:07:41"},
     "repair_claim", "valid facts: version (such as v2.14.0)."),
    ("citation_mismatch", "metric_change", ["metrics:http"], POOL, "change_claim", "cite exactly metrics:pool"),
    ("insufficient_evidence", "metric_change", ["metrics:pool"], POOL, "collect_evidence",
     "6 before and 0 after. This run only looked at 02:00 to 02:05"),
    ("unsupported_facts", "metric_change", ["metrics:pool"], {**POOL, "to": 400}, "change_claim",
     "it peaked at 40"),
    ("unsupported_root_cause", "root_cause", ["metrics:pool"], {"cause": "db_crash"}, "different_evidence",
     "db_cpu_pct at 02:09, 02:10 and 02:11: no reading, instead of 34, 35 and 36"),
])
def test_each_rejection_code_gets_its_own_note(code, kind, citations, facts, fix, words):
    scenario = "s14" if code == "insufficient_evidence" else "s01"
    record = _reject(kind, citations, facts, scenario)
    assert record["reason_code"] == code
    assert record["counterfactual"]["fix"] == fix
    assert words in record["counterfactual"]["condition"]


def test_the_table_above_covers_every_code_except_malformed_evidence():
    table = test_each_rejection_code_gets_its_own_note.pytestmark[0].args[1]
    assert {row[0] for row in table} == REJECTION_CODES - {"unusable_evidence"}


def test_malformed_evidence_has_to_be_collected_again(monkeypatch):
    monkeypatch.setattr(TelemetryService, "get_events", lambda self, window=None: ("events:deploys", [
        {"kind": "restart", "service": "db"}, {"kind": "deploy", "service": SHOP, "ts": "", "msg": None}]))
    record = _reject("deploy", ["events:deploys"], {"service": SHOP, "version": "v2.14.0", "time": "02:07:41"},
                     diagnostic_scope="health", window=["02:00", "02:05"])
    assert record["reason_code"] == "unknown_evidence"  # skipped, so never read
    claim = Claim("x", "-", "deploy", ["events:deploys"],
                  {"service": SHOP, "version": "v2.14.0", "time": "02:07:41"})
    outputs = dict([TelemetryService().get_events()])
    record = agents.verify_all([claim], outputs)[1][0]
    assert record["reason_code"] == "unusable_evidence"
    note = counterfactual(record, outputs, {"skipped_tools": [], "initial_tools": ["x"]})
    assert note["fix"] == "collect_evidence" and "come back well formed" in note["condition"]


def test_evidence_malformed_past_where_the_verifier_read_does_not_stop_the_run(caplog):
    # The verifier never needs `ts` here, but the note would quote it.
    outputs = {"events:deploys": [{"service": SHOP, "kind": "deploy", "msg": f"deploy {SHOP} v1.0.0"}]}
    claim = Claim("x", "-", "deploy", ["events:deploys"],
                  {"service": SHOP, "version": "v2.14.0", "time": "02:07:41"})
    record = agents.verify_all([claim], outputs)[1][0]
    assert record["reason_code"] == "unsupported_facts"
    note = counterfactual(record, outputs, {"skipped_tools": [], "initial_tools": ["x"]})
    assert "could not be read" in note["condition"]
    assert "No counterfactual for claim x" in caplog.text


# ---------------------------------------------------------------- skipped, uncaptured, made up

def test_a_skipped_source_says_why_and_how_to_collect_it():
    record = _reject("health", ["health:payments-api"],
                     {"service": PAY, "status_summary": "healthy_throughout"}, "s14")
    note = record["counterfactual"]
    assert note["condition"].startswith(
        "health:payments-api is a real source, but this run skipped it because "
        "pool_wait stayed within its limit of 0;")
    assert 'Rerun with diagnostic_scope "full", or collect health:payments-api' in note["condition"]
    assert note["rerun"] == {"collect": ["health:payments-api"], "diagnostic_scope": "full"}
    assert note["fix"] == "collect_evidence" and "corrected_claim" not in note
    assert "No evidence source" not in note["condition"]


def test_following_the_rerun_advice_settles_the_claim():
    claim = Claim("x", "-", "health", ["health:payments-api"],
                  {"service": PAY, "status_summary": "healthy_throughout"})
    assert "x" in {c["id"] for c in _report(
        claim, scenario="s14", diagnostic_scope="full")["claims_shipped"]}


def test_a_made_up_source_is_never_blamed_on_routing():
    note = _reject("metric_change", ["metrics:pool-backup"], POOL, "s10")["counterfactual"]
    assert "so no rerun could provide it" in note["condition"]
    assert "skipped" not in note["condition"] and "rerun" not in note


def test_a_mix_of_skipped_and_made_up_sources_explains_both():
    note = _reject("root_cause", ["logs:nowhere", "logs:payments-api"], {"cause": "tls_expiry"}, "s10")
    condition = note["counterfactual"]["condition"]
    assert "No evidence source named “logs:nowhere” exists" in condition
    assert "logs:payments-api is a real source, but this run skipped it" in condition
    assert note["counterfactual"]["rerun"]["diagnostic_scope"] == "full"


def test_a_cause_whose_source_was_skipped_is_offered_a_check_and_no_promise():
    note = _reject("root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}, "s10")["counterfactual"]
    assert note["fix"] == "collect_evidence" and note["rerun"]["diagnostic_scope"] == "full"
    assert note["condition"].endswith("so the verifier can check the claim.")
    assert "would ship" not in note["condition"] and "evidence_changes" not in note


def test_a_skipped_source_the_claim_does_not_need_is_not_asked_for():
    note = _reject("metric_change", ["logs:payments-api"], {**POOL, "to": 38}, "s10")["counterfactual"]
    assert "skipped it" in note["condition"] and "cite exactly metrics:pool" in note["condition"]
    assert "rerun" not in note and note["corrected_claim"]["citations"] == ["metrics:pool"]


def test_a_rerun_that_would_still_miss_the_claimed_time_says_so():
    note = _reject("log_pattern", ["logs:payments-api"], {
        "service": PAY, "pattern": "connection acquire timeout", "from_time": "02:12"}, "s10")["counterfactual"]
    assert "only looked at 02:00 to 02:10, so the window would have to include 02:12" in note["condition"]
    assert note["rerun"]["window_must_include"] == "02:12"


def test_a_failed_tool_is_neither_skipped_nor_made_up(monkeypatch):
    def broken(self, window=None):
        raise ToolError(500, "metrics backend down")

    monkeypatch.setattr(TelemetryService, "get_all_metrics", broken)
    record = _reject("metric_change", ["metrics:pool"], POOL)
    assert "real source, but it was not captured" in record["reason"]
    assert "did not capture it: its tool failed" in record["counterfactual"]["condition"]
    assert "diagnostic_scope" not in record["counterfactual"]["rerun"]


def test_an_unknown_service_run_says_no_tool_covers_it():
    record = _reject("metric_change", ["metrics:pool"], POOL, "s05")
    assert "no tool covers the service this incident names" in record["counterfactual"]["condition"]
    assert "fabricated" not in record["reason"]


# ---------------------------------------------------------------- exact values

def test_a_wrong_number_names_what_was_seen_and_what_would_pass():
    note = _reject("metric_change", ["metrics:clients"],
                   {"metric": "retry_attempts_per_min", "from": 40, "to": 500})["counterfactual"]
    assert note["condition"] == (
        "As written, it would need retry_attempts_per_min to peak between 435 and 574.7 from 02:08 on "
        "(it peaked at 3,920). It would ship if it said from 40 to 3,920; "
        "any peak between 3,411 and 4,505 is close enough.")
    assert note["metric"] == {
        "name": "retry_attempts_per_min", "claimed": {"from": 40, "to": 500},
        "observed": {"from": 40.75, "to": 3920}, "accepted": {"from": [30.57, 54.33], "to": [3411, 4505]}}


@pytest.mark.parametrize("metric", sorted(METRIC_SOURCES))
def test_the_accepted_ranges_are_the_verifiers_own(metric):
    report = _report(Claim("x", "-", "metric_change", [METRIC_SOURCES[metric]],
                           {"metric": metric, "from": 7e8, "to": 9e8}))
    note = next(r for r in report["claims_rejected"] if r["claim_id"] == "x")["counterfactual"]["metric"]
    for end, good in (("from", note["observed"]["to"]), ("to", note["observed"]["from"])):
        low, high = note["accepted"][end]
        for value, expected in ((low, True), (high, True), (low * .998 - .01, False), (high * 1.002 + .01, False)):
            facts = {**note["observed"], end: value}
            agrees = agents.metric_agreement(facts, note["observed"]["from"], note["observed"]["to"])
            assert agrees[0 if end == "from" else 1] is expected, (end, value)


def test_a_limit_that_was_passed_names_the_first_reading_over_it():
    note = _reject("within_limit", ["metrics:http"], {"metric": "p99_ms"})["counterfactual"]
    assert note["condition"] == (
        "Every p99_ms reading would have to be 500 or less. 20 of 29 were higher, the first at 02:09 with 760. "
        "A claim that it went from 214.4 to 4,800 would ship.")
    assert note["corrected_claim"]["kind"] == "metric_change" and note["fix"] == "change_claim"
    empty = _reject("within_limit", ["metrics:http"], {"metric": "p99_ms"}, window=["01:00", "01:20"])
    assert empty["reason_code"] == "insufficient_evidence"
    assert "captured none between 01:00 and 01:20" in empty["counterfactual"]["condition"]


def test_a_change_in_the_wrong_direction_is_named():
    note = _reject("metric_change", ["metrics:http"],
                   {"metric": "requests_per_min", "from": 1300, "to": 1200})["counterfactual"]
    assert "to fall (it went from 1,200 to 1,214)" in note["condition"]


@pytest.mark.parametrize("kind, cid, facts, words, corrected", [
    ("deploy", "events:deploys", {"service": SHOP, "version": "v2.15.0", "time": "02:20:00"},
     "need the entry “deploy checkout-api v2.15.0” at 02:20:00. It has checkout-api v2.14.0 at 02:07:41",
     {"version": "v2.14.0", "time": "02:07:41"}),
    ("config", "logs:checkout-api", {"service": SHOP, "setting": "max_retries", "value": "99"},
     "contain “max_retries=99”. The log says max_retries=5", {"value": "5"}),
    ("config", "logs:payments-api", {"service": PAY, "setting": "backoff_ms", "value": "0"},
     "No captured line sets backoff_ms", None),
    ("log_pattern", "logs:payments-api", {"service": PAY, "pattern": "OutOfMemory", "from_time": "02:05"},
     "containing “OutOfMemory” would have to be at 02:05. No captured line contains it.", None),
    ("log_pattern", "logs:payments-api", {"service": PAY, "pattern": "acquire timeout", "from_time": "02:20"},
     "It first appears at 02:12:00", {"from_time": "02:12"}),
    ("health", "health:checkout-api", {"service": SHOP, "status_summary": "degraded"},
     "would have to fail. All 16 returned HTTP 200", {"status_summary": "healthy_throughout"}),
    ("health", "health:payments-api", {"service": PAY, "status_summary": "healthy_throughout"},
     "7 did not, the first at 02:12 with HTTP 503", {"status_summary": "degraded"}),
])
def test_mismatches_name_the_exact_record(kind, cid, facts, words, corrected):
    note = _reject(kind, [cid], facts)["counterfactual"]
    assert words in note["condition"]
    if corrected:
        assert note["fix"] == "change_claim"
        assert note["corrected_claim"]["facts"] == {**facts, **corrected}
    else:
        assert note["fix"] == "different_evidence" and "corrected_claim" not in note


def test_an_empty_window_asks_for_another_time_not_the_same_source_again():
    note = _reject("health", ["health:payments-api"], {"service": PAY, "status_summary": "degraded"},
                   window=["01:00", "01:20"])["counterfactual"]
    assert "captured none between 01:00 and 01:20" in note["condition"] and "rerun" not in note


# ---------------------------------------------------------------- root causes

_TRUE = {"INC-001": agents.ROOT_CAUSE, "INC-002": "tls_expiry", "INC-003": "db_crash", "INC-004": "traffic_surge"}


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
@pytest.mark.parametrize("cause", sorted(RULES))
def test_a_wrong_cause_names_the_evidence_that_would_make_it_right(cause, incident):
    if _TRUE[incident] == cause:
        return
    claim = Claim("x", "A claim.", "root_cause", sorted(RULES[cause].sources), {"cause": cause})
    report = run_incident({"service": PAY, "diagnostic_scope": "full"}, client=StubLLM(), extra_claims=[claim],
                          incident=incident)
    record = next(r for r in report["claims_rejected"] if r["claim_id"] == "x")
    note, outputs = record["counterfactual"], report["tool_outputs"]
    assert record["reason_code"] == "unsupported_root_cause" and note["fix"] == "different_evidence"
    assert note["condition"].startswith("It would ship if the evidence were different here:\n- ")
    assert not _ships("root_cause", record["citations"], record["facts"], outputs)
    assert _ships("root_cause", record["citations"], record["facts"], _changed(outputs, note))
    # And the note says which cause this evidence does support.
    assert note["corrected_claim"]["facts"] == {"cause": _TRUE[incident]}
    assert note["condition"].endswith(f"The cause this evidence does support: {RULES[_TRUE[incident]].title}.")


def test_an_unheard_of_cause_has_no_evidence_to_ask_for():
    note = _reject("root_cause", ["metrics:pool"], {"cause": "gremlins"})["counterfactual"]
    assert note["fix"] == "not_provable" and "no rule for this cause, so no evidence could confirm it" in (
        note["condition"])


def test_an_incomplete_chain_names_what_is_missing_and_that_the_window_was_short():
    note = _reject("root_cause", STORM, {"cause": agents.ROOT_CAUSE}, "s10")["counterfactual"]
    assert note["unmet_checks"] == ["4. Pool: then the pool reaches 40 of 40 (here: 38 at most, at 02:10)"]
    assert note["condition"] == (
        "It would ship if the evidence were different here:\n- pool_active at 02:09: 40, instead of 33\n"
        "This run only looked at 02:00 to 02:10. A longer window could settle it.")
    assert note["fix"] == "collect_evidence"
    late = _reject("root_cause", STORM, {"cause": agents.ROOT_CAUSE}, window=["02:08", "02:30"],
                   diagnostic_scope="full")["counterfactual"]
    assert late["unmet_checks"][0] == "1. Deploy: a checkout-api deploy (here: none on record)"


def test_missing_minutes_are_asked_for_and_never_filled_in():
    outputs = collect_all("INC-004")
    series = outputs["metrics:http"]["series"]
    series["requests_per_min"] = [p for p in series["requests_per_min"] if not "02:10" <= p["ts"][11:16] <= "02:12"]
    record = agents.verify_all([Claim("x", "-", "root_cause", ["metrics:clients", "metrics:http"],
                                      {"cause": "traffic_surge"})], outputs)[1][0]
    assert "rises between 02:10 and 02:13, and p99_ms passes 500 at 02:11" in record["reason"]
    note = counterfactual(record, outputs, {"skipped_tools": [], "initial_tools": ["x"]})
    assert note["condition"] == ("It would ship if the evidence were different here:\n"
                                 "- requests_per_min at 02:11 and 02:12: 1,800, where there are none")
    assert _ships("root_cause", record["citations"], record["facts"], _changed(outputs, note))


def test_a_cause_that_no_edit_could_rescue_lists_its_checks_and_promises_nothing():
    outputs = {"metrics:pool": {"service": PAY, "series": {"pool_active": [], "pool_wait": [], "db_cpu_pct": []}}}
    record = agents.verify_all([Claim("x", "-", "root_cause", ["metrics:pool"], {"cause": "db_crash"})], outputs)[1][0]
    note = counterfactual(record, outputs, {"skipped_tools": [], "initial_tools": ["x"]})
    assert note["condition"].startswith("It would ship only if all of this held:\n- Database readings: missing for 3")
    assert "evidence_changes" not in note and len(note["unmet_checks"]) == 3


# ---------------------------------------------------------------- malformed facts

@pytest.mark.parametrize("facts, named", [
    ({"service": PAY, "pattern": "x", "from_time": "2:5"}, {"from_time"}),
    ({"service": PAY, "from_time": "02:05"}, {"pattern"}),
    ({"service": PAY, "pattern": ["x"], "from_time": "02:05"}, {"pattern"}),
    ({"service": PAY, "pattern": "x" * 161, "from_time": "02:05"}, {"pattern"}),
    ({"service": PAY, "pattern": " x", "from_time": "02:05"}, {"pattern"}),
    ({"service": "db", "pattern": None, "from_time": 5}, {"service", "pattern", "from_time"}),
    ({}, {"service", "pattern", "from_time"}),
])
def test_only_the_facts_that_are_wrong_are_named(facts, named):
    condition = _reject("log_pattern", ["logs:payments-api"], facts)["counterfactual"]["condition"]
    assert {name for name in ("service", "pattern", "from_time") if f"{name} (" in condition} == named


def test_unknown_facts_and_kinds_are_named():
    extra = _reject("metric_change", ["metrics:pool"], {**POOL, "mood": "bad"})["counterfactual"]
    assert "leave out mood" in extra["condition"] and "valid facts" not in extra["condition"]
    kind = _reject("astrology", ["metrics:pool"], {})["counterfactual"]
    assert kind["condition"].startswith("The kind would have to be one of deploy, config")


def test_bad_citations_and_bad_facts_are_both_explained():
    note = _reject("metric_change", None, {**POOL, "to": "lots"})["counterfactual"]
    assert "cite the captured output" in note["condition"] and "to (a number" in note["condition"]


# ---------------------------------------------------------------- the notes keep their promises

def _random_claims(rng, count):
    ids = [*TelemetryService.OUTPUT_IDS, "metrics:nope"]
    times = ("01:52", "02:03", "02:07", "02:08", "02:12", "02:20", "02:45")
    values = {
        "deploy": lambda: {"service": rng.choice((PAY, SHOP)), "time": rng.choice(times) + ":41",
                           "version": rng.choice(("v2.14.0", "v1.9.2", "v3.0.0"))},
        "config": lambda: {"service": rng.choice((PAY, SHOP)), "value": rng.choice("059"),
                           "setting": rng.choice(("max_retries", "backoff_ms"))},
        "metric_change": lambda: {"metric": rng.choice(sorted(METRIC_SOURCES)),
                                  "from": rng.choice((0, 12, 40, 210, 1200, .1)),
                                  "to": rng.choice((0, 18, 40, 137, 500, 1200, 3900, 4800))},
        "within_limit": lambda: {"metric": rng.choice(sorted(ALERT_LIMITS))},
        "log_pattern": lambda: {"service": rng.choice((PAY, SHOP)), "from_time": rng.choice(times),
                                "pattern": rng.choice(("connection", "TLS", "deploy", "request", "zzz"))},
        "health": lambda: {"service": rng.choice((PAY, SHOP)),
                           "status_summary": rng.choice(("degraded", "healthy_throughout"))},
        "root_cause": lambda: {"cause": rng.choice([*RULES, "gremlins"])},
    }
    for i in range(count):
        kind = rng.choice(sorted(values))
        facts = values[kind]()
        cited = rng.choice((sorted(agents._required_sources(kind, facts)), None, "x",
                            rng.sample(ids, rng.randint(1, 4)), ["events:deploys"] * 2))
        yield Claim(f"r{i}", "-", kind, cited, facts)


@pytest.mark.parametrize("window", [None, ["02:00", "02:05"], ["02:00", "02:10"], ["02:09", "02:30"],
                                    ["01:00", "01:20"]])
@pytest.mark.parametrize("scope", ["adaptive", "full", "health"])
@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_every_suggested_change_really_ships(incident, window, scope, caplog):
    """For random claims: a corrected claim passes the verifier, and so do the
    original facts once the evidence says what the note asks for."""
    alert = {"service": PAY, "signal": "health check failing", "diagnostic_scope": scope,
             **({"window": window} if window else {})}
    report = run_incident(alert, client=StubLLM(), extra_claims=list(_random_claims(random.Random(7), 250)),
                          incident=incident)
    outputs, seen = report["tool_outputs"], set()
    before = copy.deepcopy(outputs)
    for record in report["claims_rejected"]:
        note = record["counterfactual"]
        assert note["condition"].strip() and note["fix"] in {
            "change_claim", "repair_claim", "collect_evidence", "different_evidence", "not_provable"}
        json.dumps(note, allow_nan=False)
        if fixed := note.get("corrected_claim"):
            seen.add("corrected")
            assert _ships(**fixed, outputs=outputs), (record, note)
        if needed := note.get("evidence_needed"):
            seen.add("evidence")
            added = {**outputs, needed["output"]: [*outputs[needed["output"]], needed["record"]]}
            assert _ships(record["kind"], [needed["output"]], record["facts"], added), (record, note)
        if "evidence_changes" in note:
            seen.add("changes")
            cited = note.get("required_citations", record["citations"])
            assert _ships(record["kind"], cited, record["facts"], _changed(outputs, note)), (record, note)
        if note["fix"] == "change_claim":
            assert "corrected_claim" in note and "would ship" in note["condition"]
        for cid in note.get("rerun", {}).get("collect", []):
            assert cid not in outputs
    assert outputs == before
    assert "No counterfactual" not in caplog.text
    if window is None and scope == "full":
        assert seen == {"corrected", "evidence", "changes"}


@pytest.mark.parametrize("sid", sorted(SCENARIOS))
def test_every_rejection_in_every_incident_has_a_note(sid):
    report = _report(*false_claims(incident_for(SCENARIOS[sid])), scenario=sid)
    assert len(report["claims_rejected"]) >= 3
    assert all(r["counterfactual"]["condition"] for r in report["claims_rejected"])


def test_the_trace_records_the_condition():
    report = _report(*FALSE_CLAIMS)
    spans = tracing.get_trace(report["trace_id"])["spans"]
    events = next(s for s in spans if s["name"] == "agent.verify")["events"]
    assert [e["attributes"]["counterfactual"] for e in events] == [
        r["counterfactual"]["condition"] for r in report["claims_rejected"]]


# ---------------------------------------------------------------- workspace

def _form(kind, scenario="s01", **changes):
    template = TEMPLATES[kind]
    values = {"text": "", "citations": template.citations,
              **{fact.name: fact.default for fact in template.facts}, **changes}
    return {"scenario": scenario, "inject": "custom", "claim_type": kind,
            **{field_name(kind, name): value for name, value in values.items()}}


def _card(page, claim_id):
    return next(card for card in page.split("<article")[1:]
                if f"<code>{claim_id}</code>" in card).split("</article>")[0]


def test_every_rejected_card_shows_its_note_and_no_shipped_card_does():
    page = client.post("/demo/inject").text
    assert page.count("What would make this claim ship?") == 3
    assert "any peak between 3,411 and 4,505 is close enough" in _card(page, "demo-wrongnum")
    assert "Skipped source." not in page
    assert "What would make" not in _card(page, "c1")


def test_a_skipped_source_hint_leads_to_a_run_that_settles_the_claim():
    form = _form("health", "s14", service=PAY, citations="health:payments-api",
                 status_summary="healthy_throughout")
    page = client.post("/workspace/run", data=form).text
    card = _card(page, "demo-custom")
    assert "Skipped source." in card and "Call every tool" in card and 'href="#setup"' in card
    page = client.post("/workspace/run", data={**form, "scope": "full"}).text
    assert "Your claim shipped" in page
    assert 'id="scope-full" checked' in page and "diagnostic_scope=full was requested" in page


def test_a_made_up_source_gets_no_skipped_hint():
    page = client.post("/workspace/run", data=_form("health", "s14", citations="health:nope")).text
    card = _card(page, "demo-custom")
    assert "No evidence source named “health:nope” exists" in card and "Skipped source." not in card


@pytest.mark.parametrize("scope", ["", "health", "everything"])
def test_only_the_listed_tool_choices_are_accepted(scope):
    response = client.post("/workspace/run", data={"scenario": "s01", "inject": "none", "scope": scope})
    assert response.status_code == 422


@pytest.mark.parametrize("kind, field", [("log_pattern", "pattern"), ("log_pattern", "citations"),
                                         ("root_cause", "cause"), ("deploy", "version")])
def test_hostile_values_quoted_in_a_note_are_escaped(kind, field):
    card = _card(client.post("/workspace/run", data=_form(kind, **{field: XSS})).text, "demo-custom")
    note = card.split('class="counterfactual"')[1].split("</div>")[0]
    assert "<img" not in card and "<script" not in card
    if field in ("pattern", "citations"):
        assert "&lt;img src=x onerror=alert(1)&gt;" in note


def test_hostile_fact_names_and_skip_reasons_are_escaped():
    report = _report(Claim("x", "-", "health", ["health:payments-api"], {
        "service": PAY, "status_summary": "degraded", XSS: 1}), scenario="s14")
    record = next(r for r in report["claims_rejected"] if r["claim_id"] == "x")
    report["routing_decisions"]["skipped_tools"][0]["reason"] = XSS
    record["counterfactual"] = counterfactual(record, report["tool_outputs"], report["routing_decisions"])
    assert record["counterfactual"]["condition"].count("<script>") == 2
    page = render_report_page(report, Selection(), None)
    assert "<img" not in page and "<script>" not in page
