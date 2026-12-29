# Verifier against an independent answer key

**PASS.** The recorded synthetic incident and 99 seeded variants of it, seed 2026. No model calls. Reproduce with `python -m eval.oracle`.

The answer key is worked out from the raw records in `eval/oracle.py`. It does not use the verifier's own checks.

| Claims | Tried | Shipped | Rejected | Expected |
|---|---|---|---|---|
| false | 4,780 | 0 | 4,780 | Must all be rejected |
| bad citation | 4,560 | 0 | 4,560 | True facts, but uncited, made up or the wrong source. Must all be rejected |
| true | 1,520 | 1,520 | 0 | Must all ship |
| near miss | 649 | 649 | 0 | May ship, printed with the observed number |
| loosely cited | 1,540 | 0 | 1,540 | True, but rejected by the exact-citation rule |

| Kind of claim | False | False that shipped | True | True that were rejected |
|---|---|---|---|---|
| config | 400 | 0 | 200 | 0 |
| deploy | 600 | 0 | 200 | 0 |
| health | 200 | 0 | 200 | 0 |
| log_pattern | 400 | 0 | 200 | 0 |
| metric_change | 2,800 | 0 | 700 | 0 |
| root_cause | 380 | 0 | 20 | 0 |

## What this does not show

- The variants change one incident's numbers, times, versions, health and causal links. They are still synthetic and have the same shape, so this is not evidence about real telemetry.
- Claims are generated, not written by a model.
- False peaks are off by at least 30% and false starts by at least 50%. The verifier accepts smaller errors on purpose: a peak up to 13% low or 15% high, and a start up to 25% low or 33% high. The report then prints the observed number.
- **Loosely cited** claims are true and still rejected, because a claim has to cite exactly the sources its kind needs. A live model that cites one extra source loses a true claim.
- The verifier can confirm one root cause, the retry storm. TLS expiry, a database crash and a traffic surge are always rejected. They are false in every variant here, so this can't show what would happen if one were true: it would be rejected too.
