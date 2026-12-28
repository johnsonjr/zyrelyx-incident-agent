"""False claims a judge can add to a stub run: three built in, or their own.

The verifier is expected to reject every built-in one, on the record. A
judge's own claim gets no special treatment: it ships only if it is true.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .agents import METRIC_SOURCES, Claim
from .evidence import CAUSES

# One per failure mode the verifier exists to catch: a wrong root cause the
# telemetry contradicts, a citation to a tool output that does not exist, and
# a real metric with a wrong number.
FALSE_CLAIMS = [
    Claim("demo-tls",
          "The outage was caused by the payments-db TLS certificate expiring.",
          "root_cause", ["logs:payments-api"], {"cause": "tls_expiry"}),
    Claim("demo-fabcite",
          "The pool wait queue reached 137.",
          "metric_change", ["metrics:pool-backup"],
          {"metric": "pool_wait", "from": 0, "to": 137}),
    Claim("demo-wrongnum",
          "Retry attempts rose from 40/min to 500/min.",
          "metric_change", ["metrics:clients"],
          {"metric": "retry_attempts_per_min", "from": 40, "to": 500}),
]
INJECTED_PREFIX = "demo-"
CUSTOM_ID = "demo-custom"

_SERVICES = {"checkout-api": "checkout-api", "payments-api": "payments-api"}


@dataclass(frozen=True)
class Fact:
    name: str
    label: str
    default: str
    options: dict[str, str] | None = None
    numeric: bool = False


@dataclass(frozen=True)
class Template:
    label: str
    text: str
    citations: str
    facts: tuple[Fact, ...]
    hint: str


TEMPLATES = {
    "metric_change": Template(
        "Metric", "Retry attempts only rose to 500 per minute.", "metrics:clients",
        (Fact("metric", "Metric", "retry_attempts_per_min", {m: m for m in METRIC_SOURCES}),
         Fact("from", "Before the incident", "40", numeric=True),
         Fact("to", "Incident peak", "500", numeric=True)),
        "Set the peak to 3920 and the claim is true, so it ships."),
    "root_cause": Template(
        "Root cause", "A surge in customer traffic took payments down.", "metrics:http",
        (Fact("cause", "Cause", "traffic_surge", CAUSES),),
        "TLS expiry is checked against logs:payments-api, a database crash against metrics:pool."),
    "deploy": Template(
        "Deploy", "checkout-api v2.15.0 went out at 02:20.", "events:deploys",
        (Fact("service", "Service", "checkout-api", _SERVICES),
         Fact("version", "Version", "v2.15.0"), Fact("time", "Time (HH:MM:SS)", "02:20:00")),
        "The deploy on record is v2.14.0 at 02:07:41."),
    "config": Template(
        "Config", "The new release set max_retries to 99.", "logs:checkout-api",
        (Fact("service", "Service", "checkout-api", _SERVICES),
         Fact("setting", "Setting", "max_retries",
              {"max_retries": "max_retries", "backoff_ms": "backoff_ms"}),
         Fact("value", "Value", "99")),
        "The checkout-api logs record both settings."),
    "log_pattern": Template(
        "Log line", "payments-api was killed for running out of memory.", "logs:payments-api",
        (Fact("service", "Service", "payments-api", _SERVICES),
         Fact("pattern", "Log text", "OutOfMemory"), Fact("from_time", "First seen (HH:MM)", "02:05")),
        "Try the text \"connection acquire timeout\" at 02:12."),
    "health": Template(
        "Health", "checkout-api was failing health checks too.", "health:checkout-api",
        (Fact("service", "Service", "checkout-api", _SERVICES),
         Fact("status_summary", "Status", "degraded",
              {"degraded": "Degraded", "healthy_throughout": "Healthy throughout"})),
        "Each service has its own health output."),
}


def field_name(kind: str, name: str) -> str:
    return f"{kind}.{name}"


FIELDS = frozenset(field_name(kind, name) for kind, template in TEMPLATES.items()
                   for name in ("text", "citations", *(fact.name for fact in template.facts)))


def _number(text: str):
    """A number when the text is plainly one; otherwise the text itself, which
    the verifier then rejects on the record."""
    if re.fullmatch(r"-?[0-9]{1,15}", text):
        return int(text)
    return float(text) if re.fullmatch(r"-?[0-9]{1,12}\.[0-9]{1,6}", text) else text


def custom_claim(kind: str, form: dict[str, str]) -> Claim:
    """Build a judge's claim from form fields. Raises KeyError if one is absent."""
    template = TEMPLATES[kind]
    values = {fact.name: form[field_name(kind, fact.name)].strip() for fact in template.facts}
    return Claim(
        CUSTOM_ID, form[field_name(kind, "text")], kind,
        [cid.strip() for cid in form[field_name(kind, "citations")].split(",") if cid.strip()],
        {fact.name: _number(values[fact.name]) if fact.numeric else values[fact.name]
         for fact in template.facts})
