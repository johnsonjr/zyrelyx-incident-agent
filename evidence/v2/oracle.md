# Verifier against an independent answer key

**PASS.** The four recorded synthetic incidents and 196 seeded variants of them, seed 2026. No model calls. Reproduce with `python -m eval.oracle`.

The answer key is worked out from the raw records in `eval/oracle.py`. It does not use the verifier's own checks.

| Claims | Tried | Shipped | Rejected | Expected |
|---|---|---|---|---|
| false | 9,480 | 0 | 9,480 | Must all be rejected |
| bad citation | 8,790 | 0 | 8,790 | True facts, but uncited, made up or the wrong source. Must all be rejected |
| true | 2,930 | 2,930 | 0 | Must all ship |
| near miss | 1,139 | 1,139 | 0 | May ship, printed with the observed number |
| loosely cited | 2,958 | 0 | 2,958 | True, but rejected by the exact-citation rule |

| Kind of claim | False | False that shipped | True | True that were rejected |
|---|---|---|---|---|
| config | 600 | 0 | 200 | 0 |
| deploy | 879 | 0 | 293 | 0 |
| health | 400 | 0 | 400 | 0 |
| log_pattern | 800 | 0 | 400 | 0 |
| metric_change | 5,438 | 0 | 1,400 | 0 |
| root_cause | 742 | 0 | 58 | 0 |
| within_limit | 621 | 0 | 179 | 0 |

All four causes are claimed in every variant. Each is true in some and false in the rest, so a verifier that accepts or rejects a cause by its name fails here.

About a third of the variants have readings missing. Where that changes nothing, the cause still has to ship. Where it leaves the cause open, claiming it counts as false.

| Root cause | False | False that shipped | True | True that were rejected |
|---|---|---|---|---|
| Retry storm | 185 | 0 | 15 | 0 |
| Certificate expiry | 185 | 0 | 15 | 0 |
| Database crash | 185 | 0 | 15 | 0 |
| Traffic surge | 187 | 0 | 13 | 0 |

## Near misses for each cause

In these variants one thing is off, or missing readings leave it open. No root cause is established.

- INC-001: pool never fills, nothing was deployed, deployed after the retries, backoff configured, no retry storm, retry readings lost around the deploy, pool readings lost as retries rose
- INC-002: expired after the errors, handshake failed for another reason, something else failed first
- INC-003: only the readings stopped, only the connections dropped, the pool was full first, one missed reading, the database answered in between, pool readings lost right before it stopped
- INC-004: requests rise after the errors, the extra requests are retries, requests rise by a third, one busy minute, busy readings never in a row, latency or errors lost as requests rose

## What this does not show

- The variants change four made-up incidents. They are still synthetic and have the same shape, so this is not evidence about real telemetry.
- The same author wrote the rules, the incidents and this answer key.
- Where a cause is true, it is clearly true. Close to a limit, such as a surge of exactly 1.5 times normal, a true cause can be rejected.
- Claims are generated, not written by a model.
- False peaks are off by at least 30% and false starts by at least 50%. The verifier accepts smaller errors on purpose: a peak up to 13% low or 15% high, and a start up to 25% low or 33% high. The report then prints the observed number.
- **Loosely cited** claims are true and still rejected, because a claim has to cite exactly the sources its kind needs. A live model that cites one extra source loses a true claim.
