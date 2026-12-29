"""Four synthetic incidents on the same two services. Every run replays one.

They are fixed data: the same inputs always give byte-identical outputs. Times
are UTC on 2026-12-03. In all four, errors start at 02:12 and would trip the same
5xx alert. The cause is what differs:

  INC-001  Retry storm          checkout-api v2.14.0 ships with backoff_ms=0, its
                                retries fill the payments-api database pool
  INC-002  Certificate expired  the payments-db certificate expires at 02:12:00
  INC-003  Database down        payments-db stops answering from 02:12 to 02:16
  INC-004  Traffic surge        customer requests triple from 02:08

Each one also holds a lead that goes nowhere. INC-001, INC-003 and INC-004 log
that a certificate expires in 29 days. In INC-002, checkout-api was deployed
seven minutes before the errors, with safe retry settings. INC-004 fills the pool
and logs the same error as INC-001.
"""
from __future__ import annotations

from typing import NamedTuple

DAY = "2026-12-03"
DEFAULT_INCIDENT = "INC-001"


class Incident(NamedTuple):
    id: str
    title: str
    metrics: dict[str, dict]
    logs: dict[str, list[dict]]
    health: dict[str, list[dict]]
    events: list[dict]


def _ts(hhmm: str, ss: int = 0) -> str:
    return f"{DAY}T{hhmm}:{ss:02d}Z"


def _series(values: list) -> list[dict]:
    """One point a minute from 02:00. None is a reading that never arrived."""
    return [{"ts": _ts(f"02:{minute:02d}"), "value": value}
            for minute, value in enumerate(values) if value is not None]


def _metrics(**values: list) -> dict[str, dict]:
    outputs = {"metrics:pool": ("pool_active", "pool_wait", "db_cpu_pct"),
               "metrics:http": ("p99_ms", "error_rate_5xx_pct", "requests_per_min"),
               "metrics:clients": ("retry_attempts_per_min", "checkout_share_pct")}
    return {oid: {"service": "payments-api", "series": {name: _series(values[name]) for name in names}}
            for oid, names in outputs.items()}


def _line(at: str, ss: int, service: str, level: str, msg: str) -> dict:
    return {"ts": _ts(at, ss), "service": service, "level": level, "msg": msg}


def _errors(minutes: range, seconds: range, msg: str) -> list[dict]:
    return [_line(f"02:{minute:02d}", second, "payments-api", "ERROR", msg)
            for minute in minutes for second in seconds]


def _payments_logs(certificate: str, *later: dict) -> list[dict]:
    return [_line("01:52", 0, "payments-api", "WARN", f"TLS certificate for payments-db {certificate}"),
            _line("02:03", 12, "payments-api", "INFO", "request completed route=/charge status=200 ms=182"),
            _line("02:07", 5, "payments-api", "INFO", "request completed route=/charge status=200 ms=204"),
            *later]


_CHECKOUT_OK = _line("02:15", 30, "checkout-api", "INFO", "request completed route=/checkout status=200 ms=231")


def _health(failing: tuple[int, ...], detail: dict) -> dict[str, list[dict]]:
    """A check of each service every two minutes. checkout-api always passes."""
    out: dict[str, list[dict]] = {"payments-api": [], "checkout-api": []}
    for minute in range(0, 31, 2):
        for service, samples in out.items():
            bad = service == "payments-api" and minute in failing
            samples.append({"ts": _ts(f"02:{minute:02d}"), "service": service, "status": 503 if bad else 200,
                            "detail": dict(detail) if bad else {"status": "ok"}})
    return out


def _deploy(at: str, ss: int, service: str, msg: str) -> dict:
    return {"ts": _ts(at, ss), "service": service, "kind": "deploy", "msg": msg}


_ON_AND_OFF = (12, 14, 18, 20, 24, 26, 30)
_PAYMENTS_DEPLOY = _deploy("01:30", 10, "payments-api", "deploy payments-api v1.9.2 completed")
_POOL_TIMEOUT = "connection acquire timeout after 5000ms pool=40/40"
# 02:00 to 02:11 in the incidents where nothing is wrong before 02:12.
_POOL = [11, 12, 13, 12, 11, 13, 12, 12, 13, 11, 12, 12]
_CPU = [34, 35, 36, 35, 34, 35, 35, 36, 35, 34, 35, 36]
_P99 = [180, 205, 230, 195, 210, 225, 210, 215, 200, 220, 205, 215]
_REQUESTS = [1200, 1185, 1215, 1195, 1205, 1190, 1210, 1200, 1188, 1212, 1198, 1206]
_RETRIES = [40, 42, 38, 41, 39, 40, 42, 44, 41, 43, 40, 42]
_SHARE = [22, 22, 23, 22, 21, 22, 22, 23, 22, 21, 22, 23]

INCIDENTS = {
    "INC-001": Incident(
        "INC-001-payments-pool", "Retry storm",
        _metrics(
            pool_active=[11, 12, 13, 12, 11, 13, 12, 18, 26, 33, 38, 40] + [40] * 19,
            pool_wait=[0] * 9 + [12, 47, 96, 137, 131, 142, 138, 145, 140, 136, 141, 139, 143, 137, 142, 138,
                                 141, 140, 139, 142, 138],
            db_cpu_pct=[34, 35, 36, 35, 34, 35, 35, 36, 35, 34, 35, 36, 35, 34, 35, 36, 35, 34, 35, 35, 36, 34,
                        35, 35, 36, 35, 34, 35, 36],
            p99_ms=[180, 205, 230, 195, 210, 225, 210, 260, 420, 760, 1350, 2400, 4800, 4650, 4720, 4800, 4590,
                    4750, 4680, 4800, 4620, 4700, 4760, 4690, 4800, 4710, 4660, 4730, 4800],
            error_rate_5xx_pct=[0.1] * 12 + [18.0, 17.2, 18.4, 17.8, 18.1, 17.5, 18.3, 17.9, 18.0, 17.6, 18.2,
                                             17.7, 18.1, 17.8, 18.3, 17.9, 18.0, 17.6],
            requests_per_min=[1200, 1185, 1215, 1195, 1205, 1190, 1210, 1200, 1188, 1212, 1198, 1206, 1192, 1208,
                              1186, 1214, 1196, 1204, 1189, 1211, 1199, 1207, 1193, 1209, 1187, 1213, 1197, 1205,
                              1191],
            retry_attempts_per_min=[40, 42, 38, 41, 39, 40, 42, 44, 3900, 3850, 3920, 3880, 3905, 3860, 3910, 3890,
                                    3900, 3870, 3915, 3885, 3900, 3865, 3910, 3895, 3900, 3875, 3905, 3880, 3910,
                                    3890],
            checkout_share_pct=[22, 22, 23, 22, 21, 22, 22, 25, 41, 58, 69, 75, 78, 77, 78, 78, 77, 78, 78, 77, 78,
                                78, 77, 78, 78, 77, 78, 78, 77]),
        {"payments-api": _payments_logs("expires in 29 days",
                                        *_errors(range(12, 30), range(0, 56, 4), _POOL_TIMEOUT)),
         "checkout-api": [
             _line("02:07", 41, "checkout-api", "INFO", "deploy checkout-api v2.14.0 starting"),
             _line("02:07", 42, "checkout-api", "WARN", "retry_policy max_retries=5 backoff_ms=0"),
             _line("02:08", 5, "checkout-api", "INFO", "retry attempts elevated client=checkout-api"),
             _CHECKOUT_OK]},
        _health(_ON_AND_OFF, {"db_pool": "exhausted"}),
        [_PAYMENTS_DEPLOY, _deploy("02:07", 41, "checkout-api", "deploy checkout-api v2.14.0")]),

    # New connections fail once the certificate expires. The pool recycles its
    # connections every minute, so it is empty by 02:13. payments-db sits idle.
    "INC-002": Incident(
        "INC-002-payments-tls-expiry", "Certificate expired",
        _metrics(
            pool_active=_POOL + [3] + [0] * 18,
            pool_wait=[0] * 31,
            db_cpu_pct=_CPU + [11, 4, 4, 3, 4, 4, 5, 4, 3, 4, 4, 4, 3, 4, 5, 4, 4, 3, 4],
            p99_ms=_P99 + [940, 1180, 1120, 1210, 1160, 1190, 1140, 1200, 1170, 1150, 1210, 1180, 1130, 1190, 1160,
                           1200, 1140, 1180, 1170],
            error_rate_5xx_pct=[0.1] * 12 + [31.0, 42.3, 41.8, 42.6, 41.9, 42.4, 42.0, 41.7, 42.5, 42.1, 41.6, 42.3,
                                             42.2, 41.9, 42.4, 42.0, 41.8, 42.3, 42.1],
            requests_per_min=_REQUESTS + [1192, 1208, 1186, 1214, 1196, 1204, 1189, 1211, 1199, 1207, 1193, 1209,
                                          1187, 1213, 1197, 1205, 1191, 1203, 1198],
            retry_attempts_per_min=_RETRIES + [58, 63, 61, 64, 60, 62, 59, 63, 61, 60, 64, 62, 58, 61, 63, 60, 62, 59,
                                               61],
            checkout_share_pct=_SHARE + [22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22]),
        {"payments-api": _payments_logs(
            "expires in 20 minutes",
            _line("02:12", 0, "payments-api", "WARN", "TLS certificate for payments-db expired"),
            *_errors(range(12, 30), range(5, 60, 10), "TLS handshake with payments-db failed: certificate expired")),
         "checkout-api": [
             _line("02:05", 20, "checkout-api", "INFO", "deploy checkout-api v2.14.1 starting"),
             _line("02:05", 21, "checkout-api", "INFO", "retry_policy max_retries=2 backoff_ms=200"),
             _CHECKOUT_OK]},
        _health(_ON_AND_OFF, {"db": "tls handshake failed"}),
        [_PAYMENTS_DEPLOY, _deploy("02:05", 20, "checkout-api", "deploy checkout-api v2.14.1")]),

    # The process stops, so its readings stop with it and every connection drops.
    # It is back at 02:17, busy at first because its cache is empty.
    "INC-003": Incident(
        "INC-003-payments-db-down", "Database down",
        _metrics(
            pool_active=_POOL + [0] * 5 + [7, 12, 13, 12, 11, 13, 12, 12, 13, 11, 12, 12, 13, 12],
            pool_wait=[0] * 31,
            db_cpu_pct=_CPU + [None] * 5 + [72, 58, 44, 38, 36, 35, 34, 35, 36, 35, 34, 35, 35, 36],
            p99_ms=_P99 + [5030, 5020, 5040, 5010, 5030, 860, 340, 230, 210, 205, 220, 215, 200, 210, 225, 205, 215,
                           210, 220],
            error_rate_5xx_pct=[0.1] * 12 + [91.0, 97.4, 97.9, 97.2, 97.6, 12.4, 0.8, 0.2] + [0.1] * 11,
            requests_per_min=_REQUESTS + [1192, 1208, 1186, 1214, 1196, 1204, 1189, 1211, 1199, 1207, 1193, 1209,
                                          1187, 1213, 1197, 1205, 1191, 1203, 1198],
            retry_attempts_per_min=_RETRIES + [72, 88, 91, 86, 90, 64, 45, 41, 40, 42, 39, 41, 43, 40, 42, 41, 39, 40,
                                               42],
            checkout_share_pct=_SHARE + [22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22]),
        {"payments-api": _payments_logs(
            "expires in 29 days",
            *_errors(range(12, 17), range(3, 60, 8), "connection to payments-db refused"),
            _line("02:17", 4, "payments-api", "INFO", "reconnected to payments-db")),
         "checkout-api": [_CHECKOUT_OK]},
        _health((12, 14, 16), {"db": "connection refused"}),
        [_PAYMENTS_DEPLOY]),

    "INC-004": Incident(
        "INC-004-payments-traffic-surge", "Traffic surge",
        _metrics(
            pool_active=_POOL[:8] + [16, 22, 30, 38] + [40] * 19,
            pool_wait=[0] * 12 + [18, 64, 108, 121, 117, 124, 119, 122, 118, 125, 120, 123, 117, 121, 124, 119, 122,
                                  120, 118],
            db_cpu_pct=_CPU[:8] + [44, 57, 70, 81, 88, 90, 91, 89, 92, 90, 91, 93, 90, 89, 92, 91, 90, 92, 91, 89, 90,
                                   91, 92],
            p99_ms=_P99[:8] + [240, 310, 470, 980, 2600, 3350, 3420, 3390, 3460, 3410, 3480, 3440, 3370, 3430, 3460,
                               3400, 3450, 3420, 3390, 3470, 3440, 3410, 3450],
            error_rate_5xx_pct=[0.1] * 12 + [11.8, 14.2, 14.6, 13.9, 14.4, 14.1, 14.7, 14.3, 14.0, 14.5, 14.2, 14.6,
                                             13.8, 14.3, 14.5, 14.1, 14.4, 14.2, 14.6],
            requests_per_min=_REQUESTS[:8] + [1620, 2240, 2910, 3480, 3890, 3960, 4020, 4080, 3990, 4050, 4110, 4030,
                                              4070, 4000, 4060, 4090, 3980, 4040, 4100, 4010, 4050, 4020, 4080],
            retry_attempts_per_min=_RETRIES[:8] + [46, 52, 60, 71, 83, 88, 91, 87, 92, 89, 90, 86, 91, 88, 93, 90, 87,
                                                   92, 89, 91, 88, 90, 87],
            checkout_share_pct=_SHARE + [22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22, 21, 22, 23, 22, 22]),
        {"payments-api": _payments_logs("expires in 29 days",
                                        *_errors(range(12, 30), range(2, 60, 6), _POOL_TIMEOUT)),
         "checkout-api": [_CHECKOUT_OK]},
        _health(_ON_AND_OFF, {"db_pool": "exhausted"}),
        [_PAYMENTS_DEPLOY]),
}
