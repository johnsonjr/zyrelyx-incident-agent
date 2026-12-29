"""Root causes, decided by the evidence a claim cites.

Each cause has one rule, and a rule is a list of checks. The verifier ships a
cause when every check holds. The evidence view shows the same checks, and the
counterfactual notes use `changes` to say what would have to be different. A rule
is never told which incident it is reading.

Passing means these checks hold, in this evidence. It does not mean that nothing
else could explain the incident.

A minute without a reading is unknown. It never counts toward the minutes a rule
needs in a row, and right before a change it leaves open when the change came.
"""
from __future__ import annotations

import math
import operator
import re
from datetime import datetime, timedelta
from typing import NamedTuple

from .routing import LIMITS

SPLIT = "02:08"  # readings before this minute count as normal
SUSTAINED = 3  # minutes in a row; one or two can be a slow collector or a blip
POOL_SIZE = 40
STORM = 1000  # retries a minute
SURGE = 1.5  # times the normal request volume
STEP = timedelta(minutes=1)  # between readings; if two are further apart, some are missing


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


class Onset(NamedTuple):
    """When something set in, as far as the readings show. Reading `index` is the first to
    have it, at `latest`. If readings are missing right before that, it can have set in
    during any of them, from `earliest` on, which is None if there is no reading before."""
    index: int
    earliest: str | None
    latest: str

    def when(self, show=_minute) -> str:
        if self.earliest is None:
            return f"by {show(self.latest)}, the first reading"
        return (f"at {show(self.latest)}" if self.earliest == self.latest else
                f"between {show(self.earliest)} and {show(self.latest)}")

    @property
    def by(self) -> str:
        return f"{'at' if self.earliest == self.latest else 'by'} {_minute(self.latest)}"


def _onset(points: list[dict], index: int | None) -> Onset | None:
    if index is None:
        return None
    latest = points[index]["ts"]
    if index == 0:
        return Onset(index, None, latest)
    due = _time(points[index - 1]["ts"]) + STEP
    return Onset(index, latest if due >= _time(latest) else _stamp(due), latest)


def _first(points: list[dict], test) -> Onset | None:
    """When a series first passes a test."""
    return _onset(points, next((i for i, p in enumerate(points) if test(p["value"])), None))


def _seen_before(points: list[dict], ts: str) -> bool:
    """Whether a series has a reading for the minute right before this one."""
    last = max((p["ts"] for p in points if p["ts"] < ts), default=None)
    return last is not None and _time(ts) - _time(last) <= STEP


def _runs(points: list[dict], chosen: list[int]) -> list[list[int]]:
    """The chosen readings, split wherever another reading or a missing one comes between."""
    runs: list[list[int]] = []
    for i in chosen:
        if runs and runs[-1][-1] == i - 1 and _time(points[i]["ts"]) - _time(points[i - 1]["ts"]) <= STEP:
            runs[-1].append(i)
        else:
            runs.append([i])
    return runs


def _sustained(points: list[dict], runs: list[list[int]], others: list[dict]) -> list[int]:
    """The chosen readings from the first run that lasts long enough, until one of the
    others. A missing minute does not end it, or losing a reading could hide what does."""
    start = next((run[0] for run in runs if _time(points[run[-1]]["ts"]) - _time(points[run[0]]["ts"])
                  >= timedelta(minutes=SUSTAINED - 1)), None)
    if start is None:
        return []
    end = next((p["ts"] for p in others if p["ts"] > points[start]["ts"]), "~")
    return [i for run in runs for i in run if i >= start and points[i]["ts"] < end]


def _at_most(runs: list[list[int]]) -> str:
    longest = max(map(len, runs))
    return f"for at most {longest} recorded minute{'' if longest == 1 else 's'} in a row"


def _every_minute(points: list[dict]) -> list[str]:
    """When each reading was due, from the first to the last. Empty if they came at other times."""
    if not points:
        return []
    first, last = _time(points[0]["ts"]), _time(points[-1]["ts"])
    due = [_stamp(first + timedelta(minutes=n)) for n in range((last - first) // timedelta(minutes=1) + 1)]
    return due if {p["ts"] for p in points} <= set(due) else []


def _minute_before(ts: str) -> str:
    return _stamp(_time(ts) - timedelta(minutes=1))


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
        reported = {p["ts"][:16] for p in self.cpu}  # by the minute
        started = min(reported, default="~")
        # The pool metric is the clock: minutes it covers and the database does not.
        self.reported = sum(p["ts"][:16] in reported for p in self.pool)
        self.silent = _runs(self.pool, [i for i, p in enumerate(self.pool)
                                        if i and p["ts"][:16] > started and p["ts"][:16] not in reported])
        self.gap = _sustained(self.pool, self.silent, self.cpu)

    def _trouble_before(self, until: str) -> list[tuple[str, int, dict]]:
        return sorted([("pool_wait", i, p) for i, p in enumerate(self.wait) if p["value"] > 0 and p["ts"] < until]
                      + [("pool_active", i, p) for i, p in enumerate(self.pool)
                         if p["value"] >= POOL_SIZE and p["ts"] < until], key=lambda item: item[2]["ts"])

    def checks(self) -> list[Check]:
        source, values, dropped, calm = "metrics:pool", [p["value"] for p in self.cpu], False, bool(self.wait)
        queue = "none" if self.wait else "no queue readings", ()
        if self.gap:
            first, end = self.pool[self.gap[0]]["ts"], _minute(self.pool[self.gap[-1]]["ts"])
            last = max(i for i, p in enumerate(self.cpu) if p["ts"] < first)
            readings = f"none from {_minute(first)} to {end}", ((source, "db_cpu_pct", last),)
            before, during = self.pool[self.gap[0] - 1], [self.pool[i] for i in self.gap]
            # It can stop part of the way through the first minute, with connections still open.
            known, calm = during[0]["value"] > 0 or _seen_before(self.pool, first), _seen_before(self.wait, first)
            dropped = known and before["value"] > 0 and all(p["value"] == 0 for p in during[1:])
            lowest = min(during, key=lambda p: p["value"])
            connections = (f"{number(before['value'])} at {_minute(before['ts'])}, "
                           f"{'' if known else f'no reading until {_minute(first)}, '}then ")
            queue = "none" if calm else f"no queue reading at {_minute(_minute_before(first))}", ()
        else:
            readings = "no database readings", ()
            if values:
                low, high = min(values), max(values)
                readings = (f"{self.reported} of {len(self.pool)} minutes reported, "
                            f"{number(low)}% to {number(high)}% CPU"
                            + (f", missing {_at_most(self.silent)}" if sum(map(len, self.silent)) >= SUSTAINED else ""),
                            tuple((source, "db_cpu_pct", values.index(end)) for end in dict.fromkeys((low, high))))
            lowest = min(self.pool, key=lambda p: p["value"], default=None)
            connections = "" if lowest else "no pool readings"
        spots = ()
        if lowest:
            connections += f"{number(lowest['value'])} at the lowest, at {_minute(lowest['ts'])}"
            spots = ((source, "pool_active", self.pool.index(lowest)),)
        trouble = self._trouble_before(self.pool[self.gap[0]]["ts"] if self.gap else "~")
        if trouble:
            series, index, point = trouble[0]
            queue = (f"{number(point['value'])} waiting at {_minute(point['ts'])}" if series == "pool_wait"
                     else f"the pool was full at {_minute(point['ts'])}", ((source, series, index),))
        return [Check("Database readings", f"Missing for {SUSTAINED} or more minutes in a row", readings[0],
                      bool(self.gap), readings[1]),
                Check("Connections", "Drop to 0 while those are missing", connections, dropped, spots),
                Check("Before that", "No queue and no full pool", queue[0], calm and not trouble, queue[1])]

    def finding(self) -> str:
        start, end = (_minute(self.pool[i]["ts"]) for i in (self.gap[0], self.gap[-1]))
        back = self.cpu[-1]["ts"] > self.pool[self.gap[-1]]["ts"]
        return (f"Likely cause: payments-db went down. It reported nothing from {start} to {end}"
                f"{'' if back else ', the end of this window'}, and the pool's "
                f"{number(self.pool[self.gap[0] - 1]['value'])} connections dropped to 0 with no queue before that.")

    def changes(self) -> list[Change]:
        minutes, source = _every_minute(self.pool), "metrics:pool"
        if not self.wait or len(minutes) <= SUSTAINED or not self.cpu:
            return []
        pool, reported, queue = ({p["ts"]: p["value"] for p in points} for points in (self.pool, self.cpu, self.wait))

        def missing(i: int) -> bool:
            return 0 < i < len(minutes) and minutes[i] in pool and minutes[i] not in reported

        # The run that lasted long enough, or the best place for one.
        gap = [minutes.index(self.pool[i]["ts"]) for run in self.silent if run[0] in self.gap[:1] for i in run]
        if not gap:
            trouble = self._trouble_before("~")
            start = next((minutes.index(ts) for ts in (
                next((ts for ts, value in pool.items() if value == 0), None), trouble[0][2]["ts"] if trouble else None,
                next((ts for ts in minutes if _minute(ts) >= SPLIT), None)) if ts in minutes), len(minutes))
            start = max(1, min(start, len(minutes) - SUSTAINED))
            gap = list(range(start, start + SUSTAINED))
            while missing(gap[0] - 1):  # readings already missing on either side join the gap
                gap.insert(0, gap[0] - 1)
                if not missing(gap[-1]):
                    gap.pop()
            while missing(gap[-1] + 1):
                gap.append(gap[-1] + 1)
        before, gap = minutes[gap[0] - 1], [minutes[i] for i in gap]
        changes = []
        # Right before it stops, the database has to report, with connections open and no queue.
        if before not in reported:
            changes.append(Change(source, "db_cpu_pct", before, None, self.cpu[0]["value"]))
        if pool.get(before, 0) <= 0:
            changes.append(Change(source, "pool_active", before, pool.get(before), 1))
        if before not in queue:
            changes.append(Change(source, "pool_wait", before, None, 0))
        changes += [Change(source, "db_cpu_pct", ts, reported[ts], None) for ts in gap if ts in reported]
        changes += [Change(source, "pool_active", ts, pool.get(ts), 0) for ts in gap
                    if ts not in pool or ts != gap[0] and pool[ts] != 0]
        changes += [Change(source, series, point["ts"], point["value"], 0 if series == "pool_wait" else POOL_SIZE - 1)
                    for series, _, point in self._trouble_before(gap[0])]
        # If connections return after a lost minute, the database has to be back by then.
        edited = DatabaseDown(apply_changes(self.cited, changes))
        if back := next((edited.pool[i]["ts"] for i in edited.gap[1:] if edited.pool[i]["value"] != 0), None):
            changes.append(Change(source, "db_cpu_pct", back, None, self.cpu[0]["value"]))
        # Next to readings that were already missing, a shorter gap can be enough.
        return self._without_spares(changes)

    def _without_spares(self, changes: list[Change]) -> list[Change]:
        for spare in changes:
            fewer = [change for change in changes if change is not spare]
            if all(check.ok for check in DatabaseDown(apply_changes(self.cited, fewer)).checks()):
                return self._without_spares(fewer)
        return changes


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
        busy = [i for i in self.later if self.normal and self.requests[i]["value"] >= SURGE * self.normal]
        self.busy = _runs(self.requests, busy)
        self.surge = _sustained(self.requests, self.busy, [p for i, p in enumerate(self.requests) if i not in busy])
        self.start = _onset(self.requests, self.surge[0] if self.surge else None)
        self.breaches = [(onset, metric, limit) for metric, limit in LIMITS["metrics:http"].items()
                         if (onset := _first(http.get(metric, []), lambda value: value > limit))]
        # The one that can have come first.
        self.breach = min(self.breaches, key=lambda breach: (breach[0].earliest or "", breach[1]), default=None)

    def _comes_first(self, start: str, breach: Onset) -> bool:
        return breach.earliest is not None and start <= breach.earliest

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
            volume = (f"{number(top)} a minute at most, {top / self.normal:.2f} times the normal {number(self.normal)}"
                      + (f", {_at_most(self.busy)}" if self.busy and not self.surge else ""),
                      ((source, "requests_per_min", self._busiest()),))
        else:
            volume = f"no reading {'from' if self.normal else 'before'} {SPLIT}", ()
        limit = (f"{self.breach[1]} passes {self.breach[2]} {self.breach[0].when()}" if self.breach
                 else "latency and errors stay within their limits")
        return [
            Check("Request volume", f"{SURGE} times normal for {SUSTAINED} or more minutes in a row", volume[0],
                  bool(self.surge), volume[1]),
            Check("Order", "Rises by the time latency or errors pass their limits",
                  f"{f'rises {self.start.when()}' if self.start else 'no such rise'}, and {limit}",
                  bool(self.start and self.breach and self._comes_first(self.start.latest, self.breach[0])),
                  ((source, "requests_per_min", self.surge[0]),) if self.start else ()),
            Check("Retries", "Explain less than half of the extra requests",
                  f"{round(extra[1]):,} extra retries for {round(extra[0]):,} extra requests a minute" if extra
                  else "not enough readings to compare", bool(extra and extra[0] > 0 and extra[1] < extra[0] / 2))]

    def finding(self) -> str:
        requests, retries = self._extra()
        return (f"Likely cause: a surge in requests. They passed {SURGE} times normal {self.start.by}, "
                f"{self.breach[1]} passed its limit of {self.breach[2]} {self.breach[0].by}, and requests peaked at "
                f"{number(self.requests[self._busiest()]['value'])} a minute against a normal {number(self.normal)}. "
                f"Retries explain {round(max(retries, 0)):,} of the {round(requests):,} extra a minute.")

    def changes(self) -> list[Change]:
        if not self.normal or self.normal_retries is None:
            return []
        busy, changes, start = SURGE * self.normal, [], self.start and self.start.latest
        if not self.start or self.breach and not self._comes_first(self.start.latest, self.breach[0]):
            minutes = [ts for ts in _every_minute(self.requests) if _minute(ts) >= SPLIT]
            volume = {p["ts"]: p["value"] for p in self.requests}
            symptom = min((onset.latest for onset, _, _ in self.breaches), default="~")
            starts = [i for i, ts in enumerate(minutes[:1 - SUSTAINED]) if ts <= symptom]
            if not starts:
                return []

            def edits(i: int) -> list[Change]:
                return [*(Change("metrics:http", "requests_per_min", ts, volume.get(ts), math.ceil(busy))
                          for ts in minutes[i:i + SUSTAINED] if volume.get(ts, 0) < busy),
                        # Where readings are missing, one still within the limit settles when it was passed.
                        *(Change("metrics:http", metric, _minute_before(onset.latest), None, limit)
                          for onset, metric, limit in self.breaches if not self._comes_first(minutes[i], onset))]

            # The start that needs the fewest edits, and of those the closest to the first symptom.
            best = min(starts, key=lambda i: (len(edits(i)), -i if self.breach else i))
            changes, start = edits(best), minutes[best]
        if not self.breach:
            p99, limit = self.cited["metrics:http"]["series"].get("p99_ms", []), LIMITS["metrics:http"]["p99_ms"]
            if not _seen_before(p99, start):
                changes.append(Change("metrics:http", "p99_ms", _minute_before(start), None, limit))
            now = next((p["value"] for p in p99 if p["ts"] == start), None)
            changes.append(Change("metrics:http", "p99_ms", start, now, limit + 1))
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
        started = self.storm.latest if self.storm else "~"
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
        def crossing(cid: str, series: str, points: list[dict], onset: Onset | None):
            """When a limit was passed. If it was not, what to say instead."""
            if not points:
                return None, "no readings", ()
            shown = onset.index if onset else max(range(len(points)), key=lambda i: points[i]["value"])
            point, spots = points[shown], ((cid, series, shown),)
            if not onset:
                return None, f"{number(point['value'])} at most, at {_minute(point['ts'])}", spots
            if onset.earliest is None:
                return None, f"already there at the first reading, {_minute(point['ts'])}", spots
            return onset, "", spots

        deploy = policy = None, "none on record", ()
        if self.deploy:
            index, event = self.deploy
            deploy = Onset(index, event["ts"], event["ts"]), "", (("events:deploys", None, index),)
        if self.policy:
            index, line = self.policy
            backoff = next((token for token in line["msg"].split() if token.startswith("backoff_ms=")), "no backoff_ms")
            policy = (Onset(index, line["ts"], line["ts"]) if self._has_no_backoff(line) else None,
                      f"{_clock(line['ts'])} {backoff}", (("logs:checkout-api", None, index),))
        links = (
            ("1. Deploy", "A checkout-api deploy", deploy),
            ("2. Config", "Then backoff_ms=0 in its log", policy),
            ("3. Retries", f"Then retries pass {STORM:,} a minute",
             crossing("metrics:clients", "retry_attempts_per_min", self.retries, self.storm)),
            ("4. Pool", f"Then the pool reaches {POOL_SIZE} of {POOL_SIZE}",
             crossing("metrics:pool", "pool_active", self.pool, self.full)))
        checks, previous = [], ""
        for label, needed, (onset, observed, spots) in links:
            follows = operator.gt if label == "4. Pool" else operator.ge
            # Even at the earliest it can have come, it has to follow the link before.
            ok = bool(onset) and follows(onset.earliest, previous)
            if onset:
                order = ("" if ok else ", so the order is not known" if follows(onset.latest, previous) else
                         ", out of order")
                observed, previous = onset.when(_clock) + order, onset.latest
            if label == "1. Deploy" and self.deploy:
                observed = f"{self.deploy[1]['msg'].split()[2]} {observed}"
            checks.append(Check(label, needed, observed, ok, spots))
        return checks

    def finding(self) -> str:
        return (f"Likely cause: checkout-api {self.deploy[1]['msg'].split()[2]} shipped at "
                f"{_clock(self.deploy[1]['ts'])} with backoff_ms=0. Retries passed {STORM:,} a minute "
                f"{self.storm.by}, and the payments-api pool was full {self.full.by}.")

    def changes(self) -> list[Change]:
        if len(self.retries) < 2 or len(self.pool) < 2:
            return []
        clients, pool, changes, storm = "metrics:clients", "metrics:pool", [], self.storm

        if not storm:
            # Late enough for the setting to be in force, early enough to come before a full pool.
            filled = self.full is not None and self.full.index > 0
            full_at = self.full.latest if filled else self.pool[-1]["ts"]
            earliest = max(self.policy[1]["ts"] if self.policy else "", self.retries[1]["ts"])
            options = [i for i, p in enumerate(self.retries) if earliest <= p["ts"] < full_at]
            if not options:
                return []
            storm = _onset(self.retries, options[-1] if filled else next(
                (i for i in options if _minute(self.retries[i]["ts"]) >= SPLIT), options[0]))
            changes.append(Change(clients, "retry_attempts_per_min", storm.latest,
                                  self.retries[storm.index]["value"], STORM + 1))
        storm_at = storm.latest

        if self.policy and self.policy[1]["ts"] <= storm_at:
            line = self.policy[1]
            policy_at = line["ts"]
            if not self._has_no_backoff(line):
                kept = [token for token in line["msg"].split() if not token.startswith("backoff_ms=")]
                changes.append(Change("logs:checkout-api", None, policy_at, line,
                                      {**line, "msg": " ".join([*kept, "backoff_ms=0"])}))
        else:
            policy_at = _minute_before(storm_at)
            changes.append(Change("logs:checkout-api", None, policy_at, None, {
                "ts": policy_at, "service": "checkout-api", "level": "WARN",
                "msg": "retry_policy max_retries=5 backoff_ms=0"}))
        if not any(event["ts"] <= policy_at for _, event in self.deploys):
            changes.append(Change("events:deploys", None, policy_at, None, {
                "ts": policy_at, "service": "checkout-api", "kind": "deploy", "msg": "deploy checkout-api v2.14.0"}))
        # Where readings are missing, one more settles that the storm and the full pool came after.
        if storm.earliest is None or storm.earliest < policy_at:
            changes.insert(0, Change(clients, "retry_attempts_per_min", _minute_before(storm_at), None, STORM))

        changes += [Change(pool, "pool_active", p["ts"], p["value"], POOL_SIZE - 1)
                    for p in self.pool if p["value"] >= POOL_SIZE and p["ts"] <= storm_at]
        after = [i for i, p in enumerate(self.pool) if p["ts"] > storm_at]
        if not after:
            return []
        full = _onset(self.pool, next((i for i in after if self.pool[i]["value"] >= POOL_SIZE), after[0]))
        if self.pool[full.index]["value"] < POOL_SIZE:
            changes.append(Change(pool, "pool_active", full.latest, self.pool[full.index]["value"], POOL_SIZE))
        if full.earliest is None or full.earliest <= storm_at:
            changes.append(Change(pool, "pool_active", _minute_before(full.latest), None, POOL_SIZE - 1))
        return sorted(changes, key=lambda change: change.at)


RETRY_STORM = "retry_storm_pool_saturation"
RULES: dict[str, type[Cause]] = {
    "tls_expiry": CertificateExpired, "db_crash": DatabaseDown, "traffic_surge": TrafficSurge,
    RETRY_STORM: RetryStorm,
}
