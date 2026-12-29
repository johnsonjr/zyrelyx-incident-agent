"""Root causes, decided by the evidence a claim cites.

Each cause has one rule, and a rule is a list of checks. The verifier ships a
cause when every check holds. The evidence view shows the same checks, and the
counterfactual notes use `changes` to say what would have to be different. A rule
is never told which incident it is reading.

Passing means these checks hold, in this evidence. It does not mean that nothing
else could explain the incident.
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timedelta
from typing import NamedTuple

from .routing import LIMITS

SPLIT = "02:08"  # readings before this minute count as normal
SUSTAINED = 3  # readings in a row; one or two can be a slow collector or a blip
POOL_SIZE = 40
STORM = 1000  # retries a minute
SURGE = 1.5  # times the normal request volume


class Check(NamedTuple):
    label: str
    needed: str
    observed: str
    ok: bool
    spots: tuple[tuple[str, str | None, int], ...] = ()  # (output, series, index) of the deciding records


class Change(NamedTuple):
    """One edit to the evidence: a reading in a series, or a whole record in a
    list. `now` is None for one to add, and `needed` is None for one to remove."""
    output: str
    series: str | None
    at: str
    now: object
    needed: object


def apply_changes(outputs: dict, changes: list[Change]) -> dict:
    """The same evidence with these edits made. The original is left alone."""
    edited = dict(outputs)
    for change in changes:
        output = edited[change.output]
        records = list(output["series"].get(change.series, []) if change.series else output)
        old, new = (None if content is None else {"ts": change.at, "value": content} if change.series else content
                    for content in (change.now, change.needed))
        at = (next((i for i, r in enumerate(records) if r["ts"] > change.at), len(records)) if old is None
              else records.index(old))
        records[at:at + (old is not None)] = [] if new is None else [new]
        edited[change.output] = ({**output, "series": {**output["series"], change.series: records}}
                                 if change.series else records)
    return edited


def number(value) -> str:
    return format(value, ",.4g") if abs(value) < 10_000 else format(value, ",.0f")


def _time(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def _stamp(at: datetime) -> str:
    return at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _clock(ts: str) -> str:
    return ts[11:19]


def _minute(ts: str) -> str:
    return ts[11:16]


def _average(points: list[dict]) -> float | None:
    values = [p["value"] for p in points if _minute(p["ts"]) < SPLIT]
    return sum(values) / len(values) if values else None


def _first(points: list[dict], test) -> int | None:
    return next((i for i, p in enumerate(points) if test(p["value"])), None)


class Cause:
    """One rule, applied to one set of cited outputs."""

    title = refusal = ""
    sources: frozenset[str] = frozenset()
    actions: tuple[str, ...] = ()

    def __init__(self, cited: dict):
        self.cited = cited

    def checks(self) -> list[Check]:
        raise NotImplementedError

    def finding(self) -> str:
        """The report text. Only meaningful when every check holds."""
        raise NotImplementedError

    def changes(self) -> list[Change]:
        """Edits after which every check holds, with none to spare. Empty if
        editing what was captured cannot get there."""
        raise NotImplementedError

    def _without_spares(self, changes: list[Change]) -> list[Change]:
        for spare in changes:
            fewer = [change for change in changes if change is not spare]
            if all(check.ok for check in type(self)(apply_changes(self.cited, fewer)).checks()):
                return self._without_spares(fewer)
        return changes


_CERTIFICATE = re.compile(r"TLS certificate for (?P<peer>\S+) (?:expired\b"
                          r"|expires in (?P<count>\d{1,6}) (?P<unit>day|hour|minute)s?\b)")
_HANDSHAKE = re.compile(r"TLS handshake with (?P<peer>\S+) failed: certificate expired\b")


class CertificateExpired(Cause):
    title = "TLS certificate expiry"
    refusal = "no causal evidence of TLS expiry"
    sources = frozenset({"logs:payments-api"})
    actions = ("Renew the expired certificate.", "Alert when a certificate has less than 14 days left.",
               "Renew certificates automatically.")

    def __init__(self, cited: dict):
        super().__init__(cited)
        lines = [(i, line) for i, line in enumerate(cited["logs:payments-api"])
                 if line["service"] == "payments-api"]
        self.latest = max((line["ts"] for _, line in lines), default=None)
        # A line about the certificate itself is the cause talking, whatever its level.
        self.error = min(((i, line) for i, line in lines if line["level"] == "ERROR"
                          and not _CERTIFICATE.search(line["msg"])), key=lambda item: item[1]["ts"], default=None)
        handshake = self.error and _HANDSHAKE.search(self.error[1]["msg"])
        self.peer = handshake["peer"] if handshake else None
        # What the log last said, before the errors, about the certificate that failed.
        stated = [(i, line, found) for i, line in lines if (found := _CERTIFICATE.search(line["msg"]))
                  and self.peer in (None, found["peer"])
                  and (self.error is None or line["ts"] <= self.error[1]["ts"])]
        self.stated = max(stated, key=lambda item: (item[1]["ts"], item[0]), default=None)
        self.expiry = None
        if self.stated:
            _, line, found = self.stated
            self.expiry = _time(line["ts"]) + (timedelta(**{f"{found['unit']}s": int(found["count"])})
                                               if found["unit"] else timedelta())

    def _expired_in_time(self) -> bool:
        return bool(self.error and self.expiry and self.expiry <= _time(self.error[1]["ts"]))

    def checks(self) -> list[Check]:
        source = "logs:payments-api"
        certificate = "no line before the errors says when one expires", ()
        if self.stated:
            index, line, found = self.stated
            same_day = self.expiry.date() == _time(line["ts"]).date()
            when = (f" at {_clock(line['ts'])}" if not found["unit"] else
                    f", so at {self.expiry:%H:%M:%S}" if same_day else f", so on {self.expiry:%Y-%m-%d}")
            certificate = f"“{line['msg']}”{when}", ((source, None, index),)
        error, deadline = ("no error is logged", ()), "before the first error"
        if self.error:
            index, line = self.error
            error = f"{_clock(line['ts'])} “{line['msg']}”", ((source, None, index),)
            deadline = f"by {_clock(line['ts'])}, when errors start"
        return [Check("Certificate", f"Expired {deadline}", certificate[0], self._expired_in_time(), certificate[1]),
                Check("First error", "A failed TLS handshake with that certificate", error[0],
                      self.peer is not None, error[1])]

    def finding(self) -> str:
        line = self.error[1]
        same_day = self.expiry.date() == _time(line["ts"]).date()
        return (f"Likely cause: the TLS certificate for {self.peer} expired at "
                f"{self.expiry.strftime('%H:%M:%S' if same_day else '%Y-%m-%d %H:%M:%S')}. The first error, at "
                f"{_clock(line['ts'])}, was “{line['msg']}”.")

    def changes(self) -> list[Change]:
        if self.latest is None:
            return []
        source, changes = "logs:payments-api", []
        at = self.error[1]["ts"] if self.error else self.latest
        peer = self.peer or (self.stated[2]["peer"] if self.stated else "payments-db")
        if not (self.expiry and self.expiry <= _time(at)):
            line = self.stated[1] if self.stated else {"ts": at, "service": "payments-api", "level": "WARN"}
            minutes = int((_time(at) - _time(line["ts"])).total_seconds() // 60)
            changes.append(Change(source, None, line["ts"], self.stated and line, {
                **line, "msg": f"TLS certificate for {peer} "
                               + (f"expires in {minutes} minutes" if minutes > 1 else "expired")}))
        if self.peer is None:
            line = self.error[1] if self.error else {"ts": at, "service": "payments-api", "level": "ERROR"}
            changes.append(Change(source, None, at, self.error and line, {
                **line, "msg": f"TLS handshake with {peer} failed: certificate expired"}))
        return changes


class DatabaseDown(Cause):
    title = "Database crash"
    refusal = "no causal evidence of a database crash"
    sources = frozenset({"metrics:pool"})
    actions = ("Find out why payments-db stopped. Its own logs are not part of this evidence.",
               "Alert when its readings stop arriving.")

    def __init__(self, cited: dict):
        super().__init__(cited)
        series = cited["metrics:pool"]["series"]
        self.pool, self.cpu, self.wait = (series.get(name, []) for name in ("pool_active", "db_cpu_pct", "pool_wait"))
        reported = {p["ts"] for p in self.cpu}
        started = min(reported, default="~")
        # The pool metric is the clock: minutes it covers and the database does not.
        self.gap: list[int] = []
        run: list[int] = []
        for i, p in enumerate(self.pool):
            run = [*run, i] if i and p["ts"] not in reported and p["ts"] > started else []
            if len(run) >= SUSTAINED:
                self.gap = run
            elif self.gap:
                break

    def _trouble_before(self, until: str) -> list[tuple[str, int, dict]]:
        return sorted([("pool_wait", i, p) for i, p in enumerate(self.wait) if p["value"] > 0 and p["ts"] < until]
                      + [("pool_active", i, p) for i, p in enumerate(self.pool)
                         if p["value"] >= POOL_SIZE and p["ts"] < until], key=lambda item: item[2]["ts"])

    def checks(self) -> list[Check]:
        source, values, dropped = "metrics:pool", [p["value"] for p in self.cpu], False
        if self.gap:
            start, end = (_minute(self.pool[i]["ts"]) for i in (self.gap[0], self.gap[-1]))
            last = max(i for i, p in enumerate(self.cpu) if p["ts"] < self.pool[self.gap[0]]["ts"])
            readings = f"none from {start} to {end}", ((source, "db_cpu_pct", last),)
            before, during = self.pool[self.gap[0] - 1], [self.pool[i] for i in self.gap]
            # It can stop part of the way through the first minute.
            dropped = before["value"] > 0 and all(p["value"] == 0 for p in during[1:])
            lowest = min(during, key=lambda p: p["value"])
            connections = f"{number(before['value'])} at {_minute(before['ts'])}, then "
        else:
            readings = "no database readings", ()
            if values:
                low, high = min(values), max(values)
                readings = (f"{len(values)} of {len(self.pool)} minutes reported, {number(low)}% to {number(high)}% CPU",
                            tuple((source, "db_cpu_pct", values.index(end)) for end in dict.fromkeys((low, high))))
            lowest = min(self.pool, key=lambda p: p["value"], default=None)
            connections = "" if lowest else "no pool readings"
        spots = ()
        if lowest:
            connections += f"{number(lowest['value'])} at the lowest, at {_minute(lowest['ts'])}"
            spots = ((source, "pool_active", self.pool.index(lowest)),)
        trouble = self._trouble_before(self.pool[self.gap[0]]["ts"] if self.gap else "~")
        queue = "none" if self.wait else "no queue readings", ()
        if trouble:
            series, index, point = trouble[0]
            queue = (f"{number(point['value'])} waiting at {_minute(point['ts'])}" if series == "pool_wait"
                     else f"the pool was full at {_minute(point['ts'])}", ((source, series, index),))
        return [Check("Database readings", f"Missing for {SUSTAINED} minutes or more", readings[0], bool(self.gap),
                      readings[1]),
                Check("Connections", "Drop to 0 while those are missing", connections, dropped, spots),
                Check("Before that", "No queue and no full pool", queue[0], bool(self.wait) and not trouble, queue[1])]

    def finding(self) -> str:
        start, end = (_minute(self.pool[i]["ts"]) for i in (self.gap[0], self.gap[-1]))
        back = self.gap[-1] < len(self.pool) - 1
        return (f"Likely cause: payments-db went down. It reported nothing from {start} to {end}"
                f"{'' if back else ', the end of this window'}, and the pool's "
                f"{number(self.pool[self.gap[0] - 1]['value'])} connections dropped to 0 with no queue before that.")

    def changes(self) -> list[Change]:
        gap, reported = list(self.gap), {p["ts"]: p["value"] for p in self.cpu}
        if not self.wait or len(self.pool) <= SUSTAINED or not self.cpu:
            return []

        def missing(i: int) -> bool:
            return 0 < i < len(self.pool) and self.pool[i]["ts"] not in reported

        if not gap:
            trouble = self._trouble_before("~")
            start = next((i for i in (
                _first(self.pool, lambda value: value == 0),
                next((i for i, p in enumerate(self.pool) if trouble and p["ts"] == trouble[0][2]["ts"]), None),
                next((i for i, p in enumerate(self.pool) if _minute(p["ts"]) >= SPLIT), None)) if i is not None),
                len(self.pool))
            start = max(1, min(start, len(self.pool) - SUSTAINED))
            gap = list(range(start, start + SUSTAINED))
            while missing(gap[0] - 1):  # readings already missing on either side join the gap
                gap.insert(0, gap[0] - 1)
                if not missing(gap[-1]):
                    gap.pop()
            while missing(gap[-1] + 1):
                gap.append(gap[-1] + 1)
        source, before, first = "metrics:pool", self.pool[gap[0] - 1], self.pool[gap[0]]["ts"]
        changes = []
        if min(reported) >= first:  # it has to report before it can stop
            changes.append(Change(source, "db_cpu_pct", before["ts"], None, self.cpu[0]["value"]))
        if before["value"] <= 0:
            changes.append(Change(source, "pool_active", before["ts"], before["value"], 1))
        changes += [Change(source, "db_cpu_pct", self.pool[i]["ts"], reported[self.pool[i]["ts"]], None)
                    for i in gap if self.pool[i]["ts"] in reported]
        changes += [Change(source, "pool_active", self.pool[i]["ts"], self.pool[i]["value"], 0)
                    for i in gap[1:] if self.pool[i]["value"] != 0]
        changes += [Change(source, series, point["ts"], point["value"], 0 if series == "pool_wait" else POOL_SIZE - 1)
                    for series, _, point in self._trouble_before(first)]
        # Next to readings that were already missing, a shorter gap can be enough.
        return self._without_spares(changes)


class TrafficSurge(Cause):
    title = "Customer traffic surge"
    refusal = "no causal evidence of a traffic surge"
    sources = frozenset({"metrics:http", "metrics:clients"})
    actions = ("Add capacity, or shed low-priority requests.", "Find out where the extra requests come from.",
               "Alert on request volume as well as errors.")

    def __init__(self, cited: dict):
        super().__init__(cited)
        http = cited["metrics:http"]["series"]
        self.requests = http.get("requests_per_min", [])
        self.retries = cited["metrics:clients"]["series"].get("retry_attempts_per_min", [])
        self.normal, self.normal_retries = _average(self.requests), _average(self.retries)
        self.later = [i for i, p in enumerate(self.requests) if _minute(p["ts"]) >= SPLIT]
        self.surge: list[int] = []
        run: list[int] = []
        for i in self.later:
            run = [*run, i] if self.normal and self.requests[i]["value"] >= SURGE * self.normal else []
            if len(run) >= SUSTAINED:
                self.surge = run
            elif self.surge:
                break
        self.breach = min(((p["ts"], metric, limit) for metric, limit in LIMITS["metrics:http"].items()
                           for p in http.get(metric, []) if p["value"] > limit), default=None)

    def _busiest(self) -> int:
        return max(self.later, key=lambda i: self.requests[i]["value"])

    def _extra(self) -> tuple[float, float] | None:
        """How far requests and retries are above normal, on average, during the
        surge, or in the busiest minute if there is none."""
        if self.normal is None or self.normal_retries is None or not self.later:
            return None
        minutes = self.surge or [self._busiest()]
        retries = {p["ts"]: p["value"] for p in self.retries}
        if any(self.requests[i]["ts"] not in retries for i in minutes):
            return None
        return (sum(self.requests[i]["value"] for i in minutes) / len(minutes) - self.normal,
                sum(retries[self.requests[i]["ts"]] for i in minutes) / len(minutes) - self.normal_retries)

    def checks(self) -> list[Check]:
        source, extra = "metrics:http", self._extra()
        if self.normal and self.later:
            top = self.requests[self._busiest()]["value"]
            volume = (f"{number(top)} a minute at most, {top / self.normal:.2f} times the normal {number(self.normal)}",
                      ((source, "requests_per_min", self._busiest()),))
        else:
            volume = f"no reading {'from' if self.normal else 'before'} {SPLIT}", ()
        limit = (f"{self.breach[1]} passes {self.breach[2]} at {_minute(self.breach[0])}" if self.breach
                 else "latency and errors stay within their limits")
        started = self.requests[self.surge[0]]["ts"] if self.surge else None
        return [
            Check("Request volume", f"{SURGE} times normal for {SUSTAINED} minutes or more", volume[0],
                  bool(self.surge), volume[1]),
            Check("Order", "Rises by the time latency or errors pass their limits",
                  f"{f'rises at {_minute(started)}' if started else 'no such rise'}, and {limit}",
                  bool(started and self.breach and started <= self.breach[0]),
                  ((source, "requests_per_min", self.surge[0]),) if started else ()),
            Check("Retries", "Explain less than half of the extra requests",
                  f"{round(extra[1]):,} extra retries for {round(extra[0]):,} extra requests a minute" if extra
                  else "not enough readings to compare", bool(extra and extra[0] > 0 and extra[1] < extra[0] / 2))]

    def finding(self) -> str:
        requests, retries = self._extra()
        return (f"Likely cause: a surge in requests. They passed {SURGE} times normal at "
                f"{_minute(self.requests[self.surge[0]]['ts'])}, {self.breach[1]} passed its limit of "
                f"{self.breach[2]} at {_minute(self.breach[0])}, and requests peaked at "
                f"{number(self.requests[self._busiest()]['value'])} a minute against a normal {number(self.normal)}. "
                f"Retries explain {round(max(retries, 0)):,} of the {round(requests):,} extra a minute.")

    def changes(self) -> list[Change]:
        if not self.normal or self.normal_retries is None:
            return []
        needed, changes = math.ceil(SURGE * self.normal), []
        at = self.breach[0] if self.breach else "~"
        starts = [i for i in self.later[:1 - SUSTAINED] if self.requests[i]["ts"] <= at]
        if not self.surge or self.requests[self.surge[0]]["ts"] > at:
            if not starts:
                return []
            # The start that needs the fewest edits, and of those the closest to the first symptom.
            start = min(starts, key=lambda i: (sum(self.requests[j]["value"] < needed for j in range(i, i + SUSTAINED)),
                                               -i if self.breach else i))
            changes += [Change("metrics:http", "requests_per_min", p["ts"], p["value"], needed)
                        for p in self.requests[start:start + SUSTAINED] if p["value"] < needed]
        if not self.breach:
            first = changes[0].at if changes else self.requests[self.surge[0]]["ts"]
            p99 = {p["ts"]: p["value"] for p in self.cited["metrics:http"]["series"].get("p99_ms", [])}
            changes.append(Change("metrics:http", "p99_ms", first, p99.get(first),
                                  LIMITS["metrics:http"]["p99_ms"] + 1))
        edited = TrafficSurge(apply_changes(self.cited, changes))
        retries = {p["ts"]: p["value"] for p in self.retries}
        minutes = [edited.requests[i]["ts"] for i in edited.surge]
        # Missing readings first, then the most retries, until customers explain the rest.
        for ts in sorted(minutes, key=lambda ts: (ts in retries, -retries.get(ts, 0))):
            if edited.checks()[-1].ok:
                break
            changes.append(Change("metrics:clients", "retry_attempts_per_min", ts, retries.get(ts),
                                  round(self.normal_retries)))
            edited = TrafficSurge(apply_changes(self.cited, changes))
        return sorted(changes, key=lambda change: (change.output == "metrics:clients", change.series, change.at))


class RetryStorm(Cause):
    title = "Retry storm saturating the DB pool"
    refusal = "retry-storm evidence chain is incomplete in the cited telemetry"
    sources = frozenset({"events:deploys", "logs:checkout-api", "metrics:clients", "metrics:pool"})
    actions = ("Restore retry backoff.", "Alert on connection pool saturation.",
               "Review retry-policy changes before deployment.")

    def __init__(self, cited: dict):
        super().__init__(cited)
        self.retries = cited["metrics:clients"]["series"].get("retry_attempts_per_min", [])
        self.pool = cited["metrics:pool"]["series"].get("pool_active", [])
        self.storm = _first(self.retries, lambda value: value > STORM)
        self.full = _first(self.pool, lambda value: value >= POOL_SIZE)
        started = "~" if self.storm is None else self.retries[self.storm]["ts"]
        # The setting in force when retries took off, and the deploy that brought it.
        self.policy = self._latest([
            (i, line) for i, line in enumerate(cited["logs:checkout-api"])
            if line["service"] == "checkout-api" and "retry_policy" in line["msg"].split()], started)
        self.deploys = [
            (i, event) for i, event in enumerate(cited["events:deploys"])
            if event["service"] == "checkout-api" and event["kind"] == "deploy"
            and re.match(r"deploy checkout-api \S", event["msg"])]
        self.deploy = self._latest(self.deploys, self.policy[1]["ts"] if self.policy else started)

    @staticmethod
    def _latest(items: list[tuple[int, dict]], until: str) -> tuple[int, dict] | None:
        """The last one by then, or the first one after that if there is none."""
        in_time = [item for item in items if item[1]["ts"] <= until]
        return (max(in_time, key=lambda item: (item[1]["ts"], item[0])) if in_time
                else min(items, key=lambda item: item[1]["ts"], default=None))

    @staticmethod
    def _has_no_backoff(line: dict) -> bool:
        return "backoff_ms=0" in line["msg"].split()

    def checks(self) -> list[Check]:
        def crossing(cid: str, series: str, points: list[dict], index: int | None):
            """When a limit was passed. If it was not, what to say instead."""
            if not points:
                return None, "no readings", ()
            shown = index if index is not None else max(range(len(points)), key=lambda i: points[i]["value"])
            point, spots = points[shown], ((cid, series, shown),)
            if index is None:
                return None, f"{number(point['value'])} at most, at {_minute(point['ts'])}", spots
            if index == 0:
                return None, f"already there at the first reading, {_minute(point['ts'])}", spots
            return point["ts"], "", spots

        deploy = policy = None, "none on record", ()
        if self.deploy:
            index, event = self.deploy
            deploy = event["ts"], "", (("events:deploys", None, index),)
        if self.policy:
            index, line = self.policy
            backoff = next((token for token in line["msg"].split() if token.startswith("backoff_ms=")), "no backoff_ms")
            policy = (line["ts"] if self._has_no_backoff(line) else None, f"{_clock(line['ts'])} {backoff}",
                      (("logs:checkout-api", None, index),))
        links = (
            ("1. Deploy", "A checkout-api deploy", deploy),
            ("2. Config", "Then backoff_ms=0 in its log", policy),
            ("3. Retries", f"Then retries pass {STORM:,} a minute",
             crossing("metrics:clients", "retry_attempts_per_min", self.retries, self.storm)),
            ("4. Pool", f"Then the pool reaches {POOL_SIZE} of {POOL_SIZE}",
             crossing("metrics:pool", "pool_active", self.pool, self.full)))
        checks, previous = [], ""
        for label, needed, (ts, missing, spots) in links:
            ok = ts is not None and (ts > previous if label == "4. Pool" else ts >= previous)
            observed = missing if ts is None else f"at {_clock(ts)}{'' if ok else ', out of order'}"
            if label == "1. Deploy" and self.deploy:
                observed = f"{self.deploy[1]['msg'].split()[2]} {observed}"
            checks.append(Check(label, needed, observed, ok, spots))
            previous = ts or previous
        return checks

    def finding(self) -> str:
        return (f"Likely cause: checkout-api {self.deploy[1]['msg'].split()[2]} shipped at "
                f"{_clock(self.deploy[1]['ts'])} with backoff_ms=0. Retries passed {STORM:,} a minute at "
                f"{_minute(self.retries[self.storm]['ts'])}, and the payments-api pool was full at "
                f"{_minute(self.pool[self.full]['ts'])}.")

    def changes(self) -> list[Change]:
        if len(self.retries) < 2 or len(self.pool) < 2:
            return []
        clients, pool, changes = "metrics:clients", "metrics:pool", []

        if self.storm is None:
            # Late enough for the setting to be in force, early enough to come before a full pool.
            full_at = self.pool[self.full]["ts"] if self.full else self.pool[-1]["ts"]
            earliest = max(self.policy[1]["ts"] if self.policy else "", self.retries[1]["ts"])
            options = [p for p in self.retries if earliest <= p["ts"] < full_at]
            if not options:
                return []
            point = options[-1] if self.full else next((p for p in options if _minute(p["ts"]) >= SPLIT), options[0])
            storm_at = point["ts"]
            changes.append(Change(clients, "retry_attempts_per_min", storm_at, point["value"], STORM + 1))
        else:
            storm_at = self.retries[self.storm]["ts"]
            if self.storm == 0:
                before = _stamp(_time(storm_at) - timedelta(minutes=1))
                changes.append(Change(clients, "retry_attempts_per_min", before, None, STORM))

        if self.policy and self.policy[1]["ts"] <= storm_at:
            line = self.policy[1]
            policy_at = line["ts"]
            if not self._has_no_backoff(line):
                kept = [token for token in line["msg"].split() if not token.startswith("backoff_ms=")]
                changes.append(Change("logs:checkout-api", None, policy_at, line,
                                      {**line, "msg": " ".join([*kept, "backoff_ms=0"])}))
        else:
            policy_at = _stamp(_time(storm_at) - timedelta(minutes=1))
            changes.append(Change("logs:checkout-api", None, policy_at, None, {
                "ts": policy_at, "service": "checkout-api", "level": "WARN",
                "msg": "retry_policy max_retries=5 backoff_ms=0"}))
        if not any(event["ts"] <= policy_at for _, event in self.deploys):
            changes.append(Change("events:deploys", None, policy_at, None, {
                "ts": policy_at, "service": "checkout-api", "kind": "deploy", "msg": "deploy checkout-api v2.14.0"}))

        changes += [Change(pool, "pool_active", p["ts"], p["value"], POOL_SIZE - 1)
                    for p in self.pool if p["value"] >= POOL_SIZE and p["ts"] <= storm_at]
        after = [p for p in self.pool if p["ts"] > storm_at]
        if not after:
            return []
        never_full = not any(p["value"] >= POOL_SIZE for p in after)
        if never_full:
            changes.append(Change(pool, "pool_active", after[0]["ts"], after[0]["value"], POOL_SIZE))
        if after[0] is self.pool[0] and (never_full or after[0]["value"] >= POOL_SIZE):  # nothing to fill up from
            before = _stamp(_time(after[0]["ts"]) - timedelta(minutes=1))
            changes.append(Change(pool, "pool_active", before, None, POOL_SIZE - 1))
        return sorted(changes, key=lambda change: change.at)


RETRY_STORM = "retry_storm_pool_saturation"
RULES: dict[str, type[Cause]] = {
    "tls_expiry": CertificateExpired, "db_crash": DatabaseDown, "traffic_surge": TrafficSurge,
    RETRY_STORM: RetryStorm,
}
