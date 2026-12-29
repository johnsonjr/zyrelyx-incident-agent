"""Root causes: the evidence decides every one, and nothing else does."""
import copy
import random

import pytest

from app import agents
from app.agents import Claim
from app.causes import RETRY_STORM, RULES, apply_changes
from app.incidents import INCIDENTS
from app.telemetry import collect_all

TRUE_CAUSE = {"INC-001": RETRY_STORM, "INC-002": "tls_expiry", "INC-003": "db_crash", "INC-004": "traffic_surge"}
HOME = {cause: incident for incident, cause in TRUE_CAUSE.items()}


def _verdict(cause, outputs):
    """The verifier's own answer to a well-formed claim: None, or why not."""
    claim = Claim("x", "-", "root_cause", sorted(RULES[cause].sources), {"cause": cause})
    return agents.verify_claim(claim, outputs)


def _decide(cause, outputs):
    return all(check.ok for check in RULES[cause]({cid: outputs[cid] for cid in RULES[cause].sources}).checks())


# ---------------------------------------------------------------- the evidence decides

@pytest.mark.parametrize("incident", sorted(INCIDENTS))
@pytest.mark.parametrize("cause", sorted(RULES))
def test_a_cause_ships_exactly_where_it_is_true(cause, incident):
    reason = _verdict(cause, collect_all(incident))
    if TRUE_CAUSE[incident] == cause:
        assert reason is None
    else:
        assert reason.startswith(RULES[cause].refusal)


@pytest.mark.parametrize("cause", sorted(RULES))
@pytest.mark.parametrize("other", sorted(INCIDENTS))
def test_swapping_only_the_cited_evidence_swaps_the_verdict(cause, other):
    """No rule reads anything but its own sources, so evidence from another
    incident brings that incident's verdict with it."""
    home = HOME[cause]
    swapped = {**collect_all(home), **{cid: collect_all(other)[cid] for cid in RULES[cause].sources}}
    assert (_verdict(cause, swapped) is None) == (other == home)
    kept = {**collect_all(other), **{cid: collect_all(home)[cid] for cid in RULES[cause].sources}}
    assert _verdict(cause, kept) is None


def test_every_cause_reads_only_sources_that_exist():
    known = set(collect_all())
    assert all(rule.sources and rule.sources <= known for rule in RULES.values())
    assert set(RULES) == set(TRUE_CAUSE.values())


# ---------------------------------------------------------------- near misses

def _set(cid, metric, values):
    def edit(outputs):
        for point in outputs[cid]["series"][metric]:
            point["value"] = values.get(point["ts"][11:16], point["value"])
    return edit


def _drop(cid, metric, *minutes):
    def edit(outputs):
        series = outputs[cid]["series"]
        series[metric] = [p for p in series[metric] if p["ts"][11:16] not in minutes]
    return edit


def _log(cid, old, new, **fields):
    """Reword every line containing `old`. Give no new text to delete them."""
    def edit(outputs):
        found = [line for line in outputs[cid] if old in line["msg"]]
        assert found, old
        for line in found:
            line.update(msg=line["msg"].replace(old, new or ""), **fields)
        if new is None:
            outputs[cid] = [line for line in outputs[cid] if line not in found]
    return edit


def _add(cid, at, service, msg, level="WARN"):
    def edit(outputs):
        kind = {"kind": "deploy"} if cid == "events:deploys" else {"level": level}
        outputs[cid].append({"ts": f"2026-12-03T{at}Z", "service": service, "msg": msg, **kind})
        outputs[cid].sort(key=lambda record: record["ts"])
    return edit


def _fill(cid, metric, value, first, last):
    return _set(cid, metric, {f"02:{minute:02d}": value for minute in range(first, last + 1)})


def _lose(cid, metric, first, last, *but):
    """Drop the readings of these minutes, except the ones named."""
    return _drop(cid, metric, *({f"02:{minute:02d}" for minute in range(first, last + 1)} - set(but)))


def _read(cid, metric, value, *times):
    """Extra readings at these times."""
    def edit(outputs):
        points = outputs[cid]["series"][metric]
        points += [{"ts": f"2026-12-03T{at}Z", "value": value} for at in times]
        points.sort(key=lambda p: p["ts"])
    return edit


PAY_LOGS, SHOP_LOGS, EXPIRED = "logs:payments-api", "logs:checkout-api", "TLS certificate for payments-db expired"
NEAR_MISSES = {
    "tls_expiry": {
        "expires days later": _log(PAY_LOGS, EXPIRED, "TLS certificate for payments-db expires in 29 days"),
        "expires a minute after the errors start": [
            _log(PAY_LOGS, EXPIRED, None),
            _log(PAY_LOGS, "expires in 20 minutes", "expires in 21 minutes")],
        "another host's certificate expired": [
            _log(PAY_LOGS, EXPIRED, "TLS certificate for reports-db expired"),
            _log(PAY_LOGS, "payments-db expires in", "reports-db expires in")],
        "renewed before the errors": [
            _log(PAY_LOGS, EXPIRED, None),
            _add(PAY_LOGS, "02:06:00", "payments-api", "TLS certificate for payments-db expires in 90 days")],
        "expiry logged only after the errors": [
            _log(PAY_LOGS, "expires in 20 minutes", "expires in 29 days"),
            _log(PAY_LOGS, EXPIRED, EXPIRED, ts="2026-12-03T02:12:30Z")],
        "handshake failed for another reason": _log(PAY_LOGS, "failed: certificate expired", "failed: unknown authority"),
        "something else failed first": _add(PAY_LOGS, "02:11:00", "payments-api", "disk full", "ERROR"),
        "only checkout-api saw it": _log(PAY_LOGS, "TLS", "TLS", service="checkout-api"),
        "no errors at all": _log(PAY_LOGS, "TLS handshake", "TLS handshake", level="WARN"),
    },
    "db_crash": {
        "only two readings missing": lambda outputs: outputs["metrics:pool"]["series"].update(db_cpu_pct=sorted(
            [*outputs["metrics:pool"]["series"]["db_cpu_pct"],
             *({"ts": f"2026-12-03T02:{minute}:00Z", "value": 35} for minute in (14, 15, 16))], key=lambda p: p["ts"])),
        "connections stay up": _fill("metrics:pool", "pool_active", 12, 12, 16),
        "connections never fully drop": _fill("metrics:pool", "pool_active", 1, 14, 14),
        "a queue came first": _set("metrics:pool", "pool_wait", {"02:10": 7}),
        "the pool was full first": _set("metrics:pool", "pool_active", {"02:10": 40}),
        "no connections to lose": _set("metrics:pool", "pool_active", {"02:11": 0}),
        "no database readings before it": _drop("metrics:pool", "db_cpu_pct", *(f"02:{m:02d}" for m in range(12))),
        "no queue readings": _drop("metrics:pool", "pool_wait", *(f"02:{m:02d}" for m in range(31))),
        "connections return while it is silent": _drop("metrics:pool", "db_cpu_pct", "02:17", "02:18"),
        "it answers between the pool's readings": [_drop("metrics:pool", "pool_active", "02:13", "02:15"),
                                                   _read("metrics:pool", "db_cpu_pct", 35, "02:13:00", "02:15:00")],
        "it answers half a minute after the pool": _read("metrics:pool", "db_cpu_pct", 35,
                                                         *(f"02:{minute}:30" for minute in range(12, 17))),
        "connections may have dropped before it": _lose("metrics:pool", "pool_active", 5, 11),
        "a queue may have come first": _lose("metrics:pool", "pool_wait", 5, 11),
        "connections return after a lost reading": [
            _lose("metrics:pool", "db_cpu_pct", 17, 30), _drop("metrics:pool", "pool_active", "02:16")],
    },
    "traffic_surge": {
        "requests rise less than half": _fill("metrics:http", "requests_per_min", 1790, 8, 30),
        "two busy minutes": [_fill("metrics:http", "requests_per_min", 1200, 8, 30),
                             _fill("metrics:http", "requests_per_min", 4000, 9, 10)],
        "one busy minute, read three times": [
            _fill("metrics:http", "requests_per_min", 1200, 8, 30),
            _fill("metrics:http", "requests_per_min", 4000, 9, 10),
            _read("metrics:http", "requests_per_min", 4000, "02:09:30"),
            _read("metrics:clients", "retry_attempts_per_min", 52, "02:09:30")],
        "it starts after the errors": _fill("metrics:http", "requests_per_min", 1200, 8, 12),
        "retries explain half of it": _fill("metrics:clients", "retry_attempts_per_min", 1500, 8, 30),
        "nothing slowed or failed": [_fill("metrics:http", "p99_ms", 300, 8, 30),
                                     _fill("metrics:http", "error_rate_5xx_pct", 0.1, 8, 30)],
        "a short burst that slowed nothing, with a latency reading lost": [
            _fill("metrics:http", "requests_per_min", 4000, 8, 9),
            _fill("metrics:http", "requests_per_min", 1200, 10, 30),
            _fill("metrics:http", "p99_ms", 300, 8, 30), _fill("metrics:http", "error_rate_5xx_pct", 0.1, 8, 30),
            _drop("metrics:http", "p99_ms", "02:09")],
        "no normal traffic to compare with": _drop("metrics:http", "requests_per_min", *(f"02:{m:02d}" for m in range(8))),
        "three busy readings, minutes apart": [
            _lose("metrics:http", "requests_per_min", 8, 30, "02:08", "02:15", "02:25"),
            _fill("metrics:http", "requests_per_min", 4000, 8, 30), _set("metrics:http", "p99_ms", {"02:09": 900}),
            _fill("metrics:clients", "retry_attempts_per_min", 41, 0, 30)],
        "a minute missing between busy ones": [_fill("metrics:http", "requests_per_min", 1200, 13, 30),
                                               _drop("metrics:http", "requests_per_min", "02:11")],
        "latency may have come first": _lose("metrics:http", "p99_ms", 5, 10),
        "latency has no reading before": _lose("metrics:http", "p99_ms", 0, 10),
        "errors may have come first": _lose("metrics:http", "error_rate_5xx_pct", 5, 11),
        "retries take over after a lost reading": [_fill("metrics:clients", "retry_attempts_per_min", 3900, 14, 30),
                                                   _drop("metrics:http", "requests_per_min", "02:13")],
    },
    RETRY_STORM: {
        "no deploy": lambda outputs: outputs.update({"events:deploys": outputs["events:deploys"][:1]}),
        "deployed after the config line": _log("events:deploys", "deploy checkout-api", "deploy checkout-api",
                                               ts="2026-12-03T02:07:50Z"),
        "backoff was on": _log(SHOP_LOGS, "backoff_ms=0", "backoff_ms=200"),
        "backoff was fixed before retries rose": _add(
            SHOP_LOGS, "02:07:55", "checkout-api", "retry_policy max_retries=2 backoff_ms=200"),
        "retries stop at 1,000": _fill("metrics:clients", "retry_attempts_per_min", 1000, 8, 30),
        "retries rose before the deploy": _set("metrics:clients", "retry_attempts_per_min", {"02:05": 3900}),
        "one connection left": _fill("metrics:pool", "pool_active", 39, 11, 30),
        "the pool was full before": _set("metrics:pool", "pool_active", {"02:06": 40}),
        "retries may have come before the deploy": _drop("metrics:clients", "retry_attempts_per_min", "02:07"),
        "the pool may have filled first": _lose("metrics:pool", "pool_active", 6, 10),
    },
}


# Nothing is suggested where there is too little to go on, or readings came between the minutes.
NOTHING_TO_SUGGEST = {"no queue readings", "it answers half a minute after the pool",
                      "one busy minute, read three times", "no normal traffic to compare with"}


def _suggested(cause, outputs):
    """The changes a rule suggests, which have to be enough, with none to spare."""
    changes = RULES[cause]({cid: outputs[cid] for cid in RULES[cause].sources}).changes()
    if changes:
        assert _verdict(cause, apply_changes(outputs, changes)) is None, (cause, changes)
    for spare in changes:
        fewer = [change for change in changes if change is not spare]
        assert not _decide(cause, apply_changes(outputs, fewer)), (cause, spare, changes)
    return changes


@pytest.mark.parametrize("cause, case", [(cause, case) for cause, cases in NEAR_MISSES.items() for case in cases])
def test_almost_the_right_evidence_is_not_enough(cause, case):
    outputs = collect_all(HOME[cause])
    assert _verdict(cause, outputs) is None
    edits = NEAR_MISSES[cause][case]
    for edit in edits if isinstance(edits, list) else [edits]:
        edit(outputs)
    assert (_verdict(cause, outputs) or "").startswith(RULES[cause].refusal)
    assert bool(_suggested(cause, outputs)) == (case not in NOTHING_TO_SUGGEST)


@pytest.mark.parametrize("cause, edit", [
    # The certificate's last word came as a countdown, an hour or a day ahead.
    ("tls_expiry", _log(PAY_LOGS, EXPIRED, None)),
    ("tls_expiry", [_log(PAY_LOGS, EXPIRED, None), _log(PAY_LOGS, "expires in 20 minutes", "expired")]),
    # It logs its own expiry as an error, which does not make it the first symptom.
    ("tls_expiry", _log(PAY_LOGS, EXPIRED, EXPIRED, level="ERROR")),
    # The database stops part of the way through a minute.
    ("db_crash", _set("metrics:pool", "pool_active", {"02:12": 5})),
    # It is still down when the window ends.
    ("db_crash", [_drop("metrics:pool", "db_cpu_pct", *(f"02:{minute}" for minute in range(17, 31))),
                  _fill("metrics:pool", "pool_active", 0, 12, 30)]),
    ("traffic_surge", _fill("metrics:http", "requests_per_min", 1801, 8, 30)),
    ("traffic_surge", _fill("metrics:clients", "retry_attempts_per_min", 900, 8, 30)),
    (RETRY_STORM, _log(SHOP_LOGS, "max_retries=5", "max_retries=9")),
    (RETRY_STORM, _fill("metrics:clients", "retry_attempts_per_min", 1001, 8, 30)),
    # Readings are missing, but not where they could change the answer.
    ("db_crash", [_lose("metrics:pool", metric, *minutes) for metric in ("pool_active", "pool_wait", "db_cpu_pct")
                  for minutes in ((0, 10), (15, 30))]),
    ("db_crash", _drop("metrics:pool", "db_cpu_pct", "02:11")),
    ("db_crash", [_set("metrics:pool", "pool_active", {"02:12": 5}), _drop("metrics:pool", "pool_active", "02:11")]),
    ("traffic_surge", [_lose("metrics:http", metric, *minutes) for minutes in ((1, 7), (15, 30))
                       for metric in ("requests_per_min", "p99_ms", "error_rate_5xx_pct")]),
    ("traffic_surge", [_drop("metrics:http", "p99_ms", "02:10"), _lose("metrics:http", "error_rate_5xx_pct", 9, 11)]),
    (RETRY_STORM, [*(_lose("metrics:clients", "retry_attempts_per_min", *minutes) for minutes in ((0, 6), (9, 30))),
                   *(_lose("metrics:pool", "pool_active", *minutes) for minutes in ((0, 7), (9, 10)))]),
])
def test_the_same_story_told_another_way_still_ships(cause, edit):
    outputs = collect_all(HOME[cause])
    for one in edit if isinstance(edit, list) else [edit]:
        one(outputs)
    assert _verdict(cause, outputs) is None


def test_a_reason_names_every_failed_check_and_what_was_seen():
    assert _verdict("tls_expiry", collect_all("INC-001")) == (
        "no causal evidence of TLS expiry (certificate: “TLS certificate for payments-db expires in 29 days”, "
        "so on 2027-01-01; first error: 02:12:00 “connection acquire timeout after 5000ms pool=40/40”)")
    assert _verdict(RETRY_STORM, collect_all("INC-004")) == (
        "retry-storm evidence chain is incomplete in the cited telemetry (1. deploy: none on record; "
        "2. config: none on record; 3. retries: 93 at most, at 02:22)")


@pytest.mark.parametrize("cause, case, seen", [
    ("traffic_surge", "three busy readings, minutes apart",
     "request volume: 4,000 a minute at most, 3.33 times the normal 1,200, for at most 1 recorded minute in a row; "
     "order: no such rise, and p99_ms passes 500 at 02:09"),
    ("traffic_surge", "a minute missing between busy ones",
     "3,890 a minute at most, 3.24 times the normal 1,200, for at most 2 recorded minutes in a row"),
    ("traffic_surge", "latency may have come first",
     "order: rises at 02:09, and p99_ms passes 500 between 02:05 and 02:11"),
    ("traffic_surge", "latency has no reading before",
     "order: rises at 02:09, and p99_ms passes 500 by 02:11, the first reading"),
    ("db_crash", "it answers between the pool's readings",
     "database readings: 26 of 29 minutes reported, 34% to 72% CPU, missing for at most 1 recorded minute in a row"),
    ("db_crash", "connections may have dropped before it",
     "connections: 11 at 02:04, no reading until 02:12, then 0 at the lowest, at 02:12"),
    ("db_crash", "a queue may have come first", "before that: no queue reading at 02:11"),
    (RETRY_STORM, "retries may have come before the deploy",
     "3. retries: between 02:07:00 and 02:08:00, so the order is not known"),
    (RETRY_STORM, "the pool may have filled first",
     "4. pool: between 02:06:00 and 02:11:00, so the order is not known"),
])
def test_a_reason_says_which_readings_are_missing(cause, case, seen):
    outputs, edit = collect_all(HOME[cause]), NEAR_MISSES[cause][case]
    for one in edit if isinstance(edit, list) else [edit]:
        one(outputs)
    assert seen in _verdict(cause, outputs)


@pytest.mark.parametrize("edits, words", [
    ([], "from 02:12 to 02:16, and the pool's 12"),
    # The pool's readings stop, but the database's show that it came back.
    ([_lose("metrics:pool", "pool_active", 17, 30)], "from 02:12 to 02:16, and the pool's 12"),
    ([_lose("metrics:pool", "db_cpu_pct", 17, 30), _fill("metrics:pool", "pool_active", 0, 17, 30)],
     "from 02:12 to 02:30, the end of this window, and the pool's 12"),
])
def test_a_crash_says_whether_the_database_came_back(edits, words):
    outputs = collect_all("INC-003")
    for edit in edits:
        edit(outputs)
    shipped, _ = agents.verify_all([Claim("x", "-", "root_cause", ["metrics:pool"], {"cause": "db_crash"})], outputs)
    assert words in shipped[0].text


@pytest.mark.parametrize("cause", sorted(RULES))
def test_a_shipped_cause_quotes_the_values_that_decided_it(cause):
    claim = Claim("x", "Trust me.", "root_cause", sorted(RULES[cause].sources), {"cause": cause})
    shipped, _ = agents.verify_all([claim], collect_all(HOME[cause]))
    text = shipped[0].text
    assert text.startswith("Likely cause: ") and "Trust me" not in text
    assert all(value in text for value in {
        "tls_expiry": ("02:12:00", "02:12:05", "certificate expired"),
        "db_crash": ("02:12", "02:16", "12 connections"),
        "traffic_surge": ("02:09", "p99_ms", "02:11", "4,110", "1,200", "44 of the 2,675"),
        RETRY_STORM: ("v2.14.0", "02:07:41", "backoff_ms=0", "02:08", "02:11"),
    }[cause]), text


# ---------------------------------------------------------------- random evidence

_WINDOWS = [None, ("02:00", "02:05"), ("02:00", "02:10"), ("02:09", "02:30"), ("01:00", "01:20"), ("02:07", "02:30"),
            ("02:12", "02:30"), ("02:10", "02:12"), ("02:28", "02:30"), ("01:50", "02:30"), ("02:08", "02:08")]
_LINES = ("TLS certificate for payments-db expired", "TLS certificate for payments-db expires in 5 minutes",
          "TLS certificate for other-db expired", "TLS certificate for payments-db expires in 90 days",
          "TLS handshake with payments-db failed: certificate expired",
          "TLS handshake with other-db failed: certificate expired")


def _scramble(outputs, rng):
    for _ in range(rng.randint(0, 6)):
        cid = rng.choice(("metrics:pool", "metrics:http", "metrics:clients"))
        points = rng.choice(list(outputs[cid]["series"].values()))
        at, what = f"02:{rng.randint(0, 30):02d}:{rng.randint(0, 59):02d}", rng.randrange(7)
        start, count = rng.randrange(len(points) or 1), rng.randint(1, 6)
        if what == 0:
            value = rng.choice((0, 1, 39, 40, 41, 500, 501, 1000, 1001, 1800, 5000))
            for point in points[start:start + count]:
                point["value"] = value
        elif what == 1:
            del points[start:start + count]
        elif what == 2:
            _add(PAY_LOGS, at, "payments-api", rng.choice(_LINES), rng.choice(("WARN", "ERROR")))(outputs)
        elif what == 3:
            _add(SHOP_LOGS, at, "checkout-api", f"retry_policy max_retries=5 backoff_ms={rng.choice((0, 0, 200))}")(outputs)
        elif what == 4:
            _add("events:deploys", at, "checkout-api", "deploy checkout-api v3.0.0")(outputs)
        elif what == 5:
            records = outputs[rng.choice((PAY_LOGS, SHOP_LOGS, "events:deploys"))]
            del records[rng.randrange(len(records) or 1):][:rng.choice((1, 3, 400))]
        else:
            factor = rng.choice((0.3, 1.6, 3))
            for point in points:
                point["value"] = round(point["value"] * factor, 1)
    for _ in range(rng.choice((0, 0, 3, 6))):  # and readings that never arrived
        points = rng.choice([points for cid in ("metrics:pool", "metrics:http", "metrics:clients")
                             for points in outputs[cid]["series"].values()])
        start = rng.randrange(len(points) or 1)
        del points[start:start + rng.choice((1, 1, 2, 5))]


@pytest.mark.parametrize("seed", range(4))
def test_suggested_changes_are_enough_and_none_is_spare(seed):
    """On scrambled evidence: a rule never fails to answer, and the changes it
    offers make the claim ship, while leaving any one of them out does not."""
    rng, offered, shipped = random.Random(seed), 0, 0
    for _ in range(400):
        outputs = collect_all(rng.choice(sorted(INCIDENTS)), rng.choice(_WINDOWS))
        _scramble(outputs, rng)
        before = copy.deepcopy(outputs)
        for cause, rule in RULES.items():
            read = rule({cid: outputs[cid] for cid in rule.sources})
            assert all(check.label and check.needed and check.observed for check in read.checks())
            changes = _suggested(cause, outputs)
            if _decide(cause, outputs):
                shipped += 1
                assert not changes and _verdict(cause, outputs) is None
            offered += bool(changes)
        assert outputs == before
    assert offered > 800 and shipped > 50
