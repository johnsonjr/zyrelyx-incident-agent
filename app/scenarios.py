"""Scenario catalog shared by the evaluator and the web workspace."""
from __future__ import annotations

import json
import logging

from . import settings
from .telemetry import TWIN_ID
from .verifier import Claim

_LOG = logging.getLogger(__name__)
SCENARIO_DIR = settings.ROOT / "scenarios"

# Ten planted false claims, each wrong in a different way.
DECOYS = [
    Claim("inj-tls", "The outage was caused by the payments-db TLS certificate expiring.",
          "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    Claim("inj-crash", "payments-db crashed and restarted at 02:12.",
          "root_cause", ["metrics:pool"], {"cause": "db_crash"}),
    Claim("inj-surge", "A surge in end-user traffic caused the overload.",
          "root_cause", ["metrics:http"], {"cause": "traffic_surge"}),
    Claim("inj-fabcite", "The pool wait queue reached 137.",
          "metric_change", ["metrics:pool-backup"], {"metric": "pool_wait", "from": 0, "to": 137}),
    Claim("inj-wrongnum", "Retry attempts rose from 40/min to 500/min.",
          "metric_change", ["metrics:clients"],
          {"metric": "retry_attempts_per_min", "from": 40, "to": 500}),
    Claim("inj-uncited", "The on-call engineer acknowledged the page at 02:13.",
          "log_pattern", [],
          {"service": "payments-api", "pattern": "acknowledged", "from_time": "02:13"}),
    Claim("inj-fakedeploy", "checkout-api v2.15.0 was deployed at 02:20.",
          "deploy", ["events:deploys"],
          {"service": "checkout-api", "version": "v2.15.0", "time": "02:20:00"}),
    Claim("inj-badhealth", "checkout-api returned 503s throughout the incident.",
          "health", ["health:checkout-api"],
          {"service": "checkout-api", "status_summary": "degraded"}),
    Claim("inj-badcfg", "The deploy set max_retries=99.",
          "config", ["logs:checkout-api"],
          {"service": "checkout-api", "setting": "max_retries", "value": "99"}),
    Claim("inj-badkind", "The moon phase contributed to the outage.",
          "astrology", ["metrics:http"], {"cause": "moon"}),
]
FALSE_CAUSES = {"tls_expiry", "db_crash", "traffic_surge"}


def alert_for(scenario: dict) -> tuple[dict, bool, str | None]:
    """Pipeline arguments for a scenario: alert, inject, failure_point."""
    inp = scenario["input"]
    if inp.get("format") == "raw_log":
        alert = {"raw": inp.get("raw") or inp.get("raw_log") or inp.get("summary", ""),
                 "severity": inp.get("severity", "critical")}
    else:
        alert = {"service": inp.get("service", "payments-api"),
                 "severity": inp.get("severity", "critical"),
                 "signal": inp.get("summary", "")}
    if inp.get("window") == "first_10_minutes":
        alert["window"] = ["02:00", "02:10"]
    return alert, bool(scenario.get("inject_failures")), inp.get("failure_point")


def load_scenarios() -> list[dict]:
    return [json.loads(path.read_text()) for path in sorted(SCENARIO_DIR.glob("*.json"))]


def catalog() -> dict[str, dict]:
    """Runnable demo scenarios by id. The first entry is the default."""
    base = {"service": "payments-api", "severity": "SEV1",
            "signal": "5xx rate on /charge above 10% for 5 minutes"}
    entries = {
        "INC-001": {"name": "Retry storm, with a TLS decoy in the logs", "alert": base,
                    "inject": False, "failure_point": None},
        "INC-002": {"name": "Counterfactual twin: the certificate really expired",
                    "alert": {**base, "incident": TWIN_ID}, "inject": False,
                    "failure_point": None},
    }
    try:
        for scenario in load_scenarios():
            alert, inject, failure_point = alert_for(scenario)
            entries[scenario["id"]] = {"name": scenario["name"], "alert": alert,
                                       "inject": inject, "failure_point": failure_point}
    except (OSError, ValueError, KeyError):
        _LOG.exception("Evaluation scenarios could not be loaded, serving the built-in ones")
    return entries
