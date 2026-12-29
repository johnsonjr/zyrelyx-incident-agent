"""The four incidents: fixed data, one alert, and no hint of which is which."""
import hashlib
import json

import pytest

from app.incidents import INCIDENTS
from app.llm import StubLLM
from app.pipeline import BASE_ALERT, run_incident
from app.telemetry import TelemetryService, collect_all


def _digest(window=None):
    t = TelemetryService()
    return hashlib.sha256(json.dumps(dict([
        t.get_health("payments-api", window), t.get_health("checkout-api", window),
        t.get_logs("payments-api", window=window), t.get_logs("checkout-api", window=window),
        t.get_events(window), *t.get_all_metrics(window).items()])).encode()).hexdigest()


@pytest.mark.parametrize("window, digest", [
    (None, "663d7dcfcd912979a40a0f0f3fcc0147a736c0fc2a4d2041b43b194d2d42fb78"),
    (("02:00", "02:10"), "13e27bd930b3bdee1a32b97dbb9802a9f236f85e011aee2489552824b39ac6b0"),
    (("02:00", "02:05"), "e9c6294f51bfdada03a908958a2ce05bfcee2b3e5af49f535298b011ff262cda"),
])
def test_the_first_incident_is_the_data_the_submitted_version_used(window, digest):
    assert _digest(window) == digest


def _values(outputs, cid, metric):
    return {p["ts"][11:16]: p["value"] for p in outputs[cid]["series"][metric]}


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_every_incident_trips_the_same_alert_at_the_same_minute(incident):
    assert BASE_ALERT["signal"] == "5xx rate on /charge above 10% for 5 minutes"
    outputs = collect_all(incident)
    errors = _values(outputs, "metrics:http", "error_rate_5xx_pct")
    assert [minute for minute, value in errors.items() if value > 10][:5] == ["02:12", "02:13", "02:14", "02:15", "02:16"]
    first = next(line for line in outputs["logs:payments-api"] if line["level"] == "ERROR")
    assert first["ts"][11:16] == "02:12"


@pytest.mark.parametrize("incident", sorted(INCIDENTS))
def test_nothing_the_agents_read_names_the_incident(incident):
    read = json.dumps(collect_all(incident))
    assert "INC-" not in read and "synthetic" not in read
    assert INCIDENTS[incident].title not in read


def test_every_incident_has_the_same_sources_and_series():
    shapes = {json.dumps({cid: sorted(output["series"]) if cid.startswith("metrics:") else "records"
                          for cid, output in sorted(collect_all(incident).items())}) for incident in INCIDENTS}
    assert len(shapes) == 1


def test_every_incident_holds_a_lead_that_goes_nowhere():
    outputs = {incident: collect_all(incident) for incident in INCIDENTS}
    for incident in ("INC-001", "INC-003", "INC-004"):
        assert "certificate for payments-db expires in 29 days" in json.dumps(outputs[incident]["logs:payments-api"])
    assert "deploy checkout-api v2.14.1" in json.dumps(outputs["INC-002"]["events:deploys"])
    assert "retry_policy max_retries=2 backoff_ms=200" in json.dumps(outputs["INC-002"]["logs:checkout-api"])
    errors = [{line["msg"] for line in outputs[incident]["logs:payments-api"] if line["level"] == "ERROR"}
              for incident in ("INC-001", "INC-004")]
    assert errors[0] == errors[1] == {"connection acquire timeout after 5000ms pool=40/40"}


def test_reading_an_incident_twice_gives_equal_and_separate_copies():
    first, second = collect_all("INC-002"), collect_all("INC-002")
    assert json.dumps(first) == json.dumps(second)
    first["logs:payments-api"][0]["msg"] = "edited"
    first["metrics:pool"]["series"]["pool_active"][0]["value"] = -1
    assert json.dumps(collect_all("INC-002")) == json.dumps(second)


def test_one_alert_ends_in_four_different_causes():
    causes = {}
    for incident in INCIDENTS:
        report = run_incident(client=StubLLM(), incident=incident)
        assert report["alert"] == BASE_ALERT and report["outcome"] == "cause_confirmed"
        causes[incident] = [claim["facts"]["cause"] for claim in report["claims_shipped"] if claim["kind"] == "root_cause"]
    assert causes == {"INC-001": ["retry_storm_pool_saturation"], "INC-002": ["tls_expiry"],
                      "INC-003": ["db_crash"], "INC-004": ["traffic_surge"]}
