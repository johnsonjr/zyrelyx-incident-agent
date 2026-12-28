"""Synthetic telemetry service for scenario INC-001-payments-pool.

Deterministic fixture: same inputs always produce byte-identical outputs.
All timestamps are scenario-time UTC on 2026-12-03. Every tool returns a
stable output id that incident reports cite as evidence.

Scenario: "Retry storm drowns the payments DB pool"
  checkout-api v2.14.0 ships retry_policy backoff_ms=0 -> retries spike
  40/min -> 3,900/min -> payments-api DB pool (40) saturates -> p99 and 5xx
  blow up, while payments-db itself stays healthy and total request volume
  stays flat. A decoy WARN about a TLS cert expiring *in 29 days* is planted
  in the payments-api logs.

INC-002-payments-tls-expiry is its counterfactual twin. The alert looks the
same (latency and 5xx blow up at 02:12), but here the certificate really does
expire, retries stay flat and nothing was deployed. It exists to show that the
verifier follows evidence: the TLS claim it rejects in INC-001 ships here.
"""
from __future__ import annotations

import copy

SCENARIO_ID = "INC-001-payments-pool"
TWIN_ID = "INC-002-payments-tls-expiry"
DAY = "2026-12-03"


class ToolError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _ts(hhmm: str, ss: int = 0) -> str:
    return f"{DAY}T{hhmm}:{ss:02d}Z"


def _minutes() -> list[str]:
    return [f"02:{m:02d}" for m in range(0, 31)]  # 02:00 .. 02:30


# --- fixture construction (explicit per-minute series) ---------------------

_POOL_ACTIVE = [11, 12, 13, 12, 11, 13, 12, 18, 26, 33, 38, 40] + [40] * 19
_POOL_WAIT = [0, 0, 0, 0, 0, 0, 0, 0, 0, 12, 47, 96, 137] + [131, 142, 138, 145, 140, 136, 141, 139, 143, 137, 142, 138, 141, 140, 139, 142, 138]
_DB_CPU = [34, 35, 36, 35, 34, 35, 35, 36, 35, 34, 35, 36] + [35, 34, 35, 36, 35, 34, 35, 35, 36, 34, 35, 35, 36, 35, 34, 35, 36]
_P99 = [180, 205, 230, 195, 210, 225, 210, 260, 420, 760, 1350, 2400, 4800] + [4650, 4720, 4800, 4590, 4750, 4680, 4800, 4620, 4700, 4760, 4690, 4800, 4710, 4660, 4730, 4800]
_ERR5XX = [0.1] * 12 + [18.0, 17.2, 18.4, 17.8, 18.1, 17.5, 18.3, 17.9, 18.0, 17.6, 18.2, 17.7, 18.1, 17.8, 18.3, 17.9, 18.0, 17.6]
_VOLUME = [1200, 1185, 1215, 1195, 1205, 1190, 1210, 1200, 1188, 1212, 1198, 1206] + [1192, 1208, 1186, 1214, 1196, 1204, 1189, 1211, 1199, 1207, 1193, 1209, 1187, 1213, 1197, 1205, 1191]
_RETRIES = [40, 42, 38, 41, 39, 40, 42, 44] + [3900, 3850, 3920, 3880, 3905, 3860, 3910, 3890, 3900, 3870, 3915, 3885, 3900, 3865, 3910, 3895, 3900, 3875, 3905, 3880, 3910, 3890]
_SHARE = [22, 22, 23, 22, 21, 22, 22, 25, 41, 58, 69, 75, 78] + [77, 78, 78, 77, 78, 78, 77, 78, 78, 77, 78, 78, 77, 78, 78, 77]


def _series(values: list) -> list[dict]:
    return [{"ts": _ts(m), "value": v} for m, v in zip(_minutes(), values)]


def _build_logs() -> dict[str, list[dict]]:
    payments = [
        {"ts": _ts("01:52"), "service": "payments-api", "level": "WARN",
         "msg": "TLS certificate for payments-db expires in 29 days"},
        {"ts": _ts("02:03", 12), "service": "payments-api", "level": "INFO",
         "msg": "request completed route=/charge status=200 ms=182"},
        {"ts": _ts("02:07", 5), "service": "payments-api", "level": "INFO",
         "msg": "request completed route=/charge status=200 ms=204"},
    ]
    for minute in range(12, 30):
        for i in range(14):
            payments.append({
                "ts": _ts(f"02:{minute:02d}", (i * 4) % 60),
                "service": "payments-api", "level": "ERROR",
                "msg": "connection acquire timeout after 5000ms pool=40/40",
            })
    checkout = [
        {"ts": _ts("02:07", 41), "service": "checkout-api", "level": "INFO",
         "msg": "deploy checkout-api v2.14.0 starting"},
        {"ts": _ts("02:07", 42), "service": "checkout-api", "level": "WARN",
         "msg": "retry_policy max_retries=5 backoff_ms=0"},
        {"ts": _ts("02:08", 5), "service": "checkout-api", "level": "INFO",
         "msg": "retry attempts elevated client=checkout-api"},
        {"ts": _ts("02:15", 30), "service": "checkout-api", "level": "INFO",
         "msg": "request completed route=/checkout status=200 ms=231"},
    ]
    return {"payments-api": payments, "checkout-api": checkout}


def _build_health() -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {"payments-api": [], "checkout-api": []}
    for i, m in enumerate(range(0, 31, 2)):
        hhmm = f"02:{m:02d}"
        out["checkout-api"].append({"ts": _ts(hhmm), "service": "checkout-api",
                                    "status": 200, "detail": {"status": "ok"}})
        if m < 12:
            out["payments-api"].append({"ts": _ts(hhmm), "service": "payments-api",
                                        "status": 200, "detail": {"status": "ok"}})
        else:
            status = 503 if (i % 3 != 2) else 200
            detail = {"db_pool": "exhausted"} if status == 503 else {"status": "ok"}
            out["payments-api"].append({"ts": _ts(hhmm), "service": "payments-api",
                                        "status": status, "detail": detail})
    return out


_EVENTS = [
    {"ts": _ts("01:30", 10), "service": "payments-api", "kind": "deploy",
     "msg": "deploy payments-api v1.9.2 completed"},
    {"ts": _ts("02:07", 41), "service": "checkout-api", "kind": "deploy",
     "msg": "deploy checkout-api v2.14.0"},
]

_METRICS = {
    "metrics:pool": {"service": "payments-api", "series": {
        "pool_active": _series(_POOL_ACTIVE), "pool_wait": _series(_POOL_WAIT),
        "db_cpu_pct": _series(_DB_CPU)}},
    "metrics:http": {"service": "payments-api", "series": {
        "p99_ms": _series(_P99), "error_rate_5xx_pct": _series(_ERR5XX),
        "requests_per_min": _series(_VOLUME)}},
    "metrics:clients": {"service": "payments-api", "series": {
        "retry_attempts_per_min": _series(_RETRIES),
        "checkout_share_pct": _series(_SHARE)}},
}



def _twin_logs() -> dict[str, list[dict]]:
    def line(hhmm, ss, service, level, msg):
        return {"ts": _ts(hhmm, ss), "service": service, "level": level, "msg": msg}

    payments = [
        line("01:52", 0, "payments-api", "WARN",
             "TLS certificate for payments-db expires in 19 minutes"),
        line("02:07", 5, "payments-api", "INFO",
             "request completed route=/charge status=200 ms=204"),
        line("02:11", 30, "payments-api", "WARN", "TLS certificate for payments-db expired"),
    ]
    payments += [line(f"02:{minute:02d}", second, "payments-api", "ERROR",
                      "TLS handshake failed: certificate expired")
                 for minute in range(12, 30) for second in range(5, 60, 10)]
    checkout = [line("02:15", 30, "checkout-api", "INFO",
                     "request completed route=/checkout status=200 ms=231")]
    return {"payments-api": payments, "checkout-api": checkout}


def _twin_health() -> dict[str, list[dict]]:
    out = _build_health()
    for sample in out["payments-api"]:
        if sample["status"] != 200:
            sample["detail"] = {"db": "tls handshake failed"}
    return out


_TWIN_METRICS = {
    "metrics:pool": {"service": "payments-api", "series": {
        "pool_active": _series([11, 12, 13, 12, 11, 13, 12, 12, 13, 12, 11, 12] + [0] * 19),
        "pool_wait": _series([0] * 31),
        "db_cpu_pct": _series(_DB_CPU[:12] + [4] * 19)}},
    "metrics:http": _METRICS["metrics:http"],
    "metrics:clients": {"service": "payments-api", "series": {
        "retry_attempts_per_min": _series(_RETRIES[:8] + [41, 43, 40, 42] + [44] * 19),
        "checkout_share_pct": _series([22] * 31)}},
}

_FIXTURES = {
    SCENARIO_ID: {"metrics": _METRICS, "logs": _build_logs(), "health": _build_health(),
                  "events": _EVENTS},
    TWIN_ID: {"metrics": _TWIN_METRICS, "logs": _twin_logs(), "health": _twin_health(),
              "events": _EVENTS[:1]},
}
INCIDENTS = tuple(_FIXTURES)


def _in_window(ts: str, window) -> bool:
    if not window:
        return True
    start, end = window  # "HH:MM" strings, scenario day
    hhmm = ts[11:16]
    return start <= hhmm <= end


class TelemetryService:
    """Tool surface used by the diagnostic agents.

    inject=True makes the first get_metrics call fail with HTTP 429 and the
    first get_logs call fail with HTTP 500 (Bolt B2 failure injection).
    failure_point restricts injection to one tool ('metrics' or 'logs').
    """

    OUTPUT_IDS = ["health:payments-api", "health:checkout-api", "metrics:pool",
                  "metrics:http", "metrics:clients", "logs:payments-api",
                  "logs:checkout-api", "events:deploys"]

    def __init__(self, inject: bool = False, failure_point: str | None = None,
                 incident: str = SCENARIO_ID):
        self._fixture = _FIXTURES[incident]
        self.inject = inject
        self.failure_point = failure_point
        self._failed: set[str] = set()

    def _maybe_fail(self, tool: str, status: int):
        if not self.inject or tool in self._failed:
            return
        if self.failure_point and self.failure_point != tool:
            return
        self._failed.add(tool)
        raise ToolError(status, f"injected failure: {tool} returned HTTP {status}")

    def get_health(self, service: str, window=None) -> tuple[str, list]:
        oid = f"health:{service}"
        data = [e for e in self._fixture["health"].get(service, []) if _in_window(e["ts"], window)]
        return oid, copy.deepcopy(data)

    def get_all_metrics(self, window=None) -> dict:
        self._maybe_fail("metrics", 429)
        out = {}
        for oid, payload in self._fixture["metrics"].items():
            series = {name: [p for p in points if _in_window(p["ts"], window)]
                      for name, points in payload["series"].items()}
            out[oid] = {"service": payload["service"], "series": series}
        return out

    def get_logs(self, service: str, level: str | None = None, window=None) -> tuple[str, list]:
        self._maybe_fail("logs", 500)
        oid = f"logs:{service}"
        data = [e for e in self._fixture["logs"].get(service, [])
                if _in_window(e["ts"], window) and (level is None or e["level"] == level)]
        return oid, copy.deepcopy(data)

    def get_events(self, window=None) -> tuple[str, list]:
        data = [e for e in self._fixture["events"] if _in_window(e["ts"], window)]
        return "events:deploys", copy.deepcopy(data)
