# BRANCH_NOTES — feature/judge-demo

Base: `main @ c0d5116`. Folded into the v2 rebuild branch at `65ab695`
(Bolt B01); the notes below are the original branch record. Everything
below was verified on `feature/judge-demo` with the stub provider only —
$0 spend, no live API calls.

## What changed

1. **Judge-demo surface** (`app/demo.py` new, `app/server.py`,
   `app/pipeline.py`, `app/agents.py`)
   - Landing page now offers two one-click demo actions:
     **Run the incident** (`POST /demo/run`) and **Run the incident —
     inject a false claim** (`POST /demo/inject`). Both render the
     verified report as a page: shipped claims beside rejected claims,
     each rejection showing the verifier's reason and the evidence it
     checked (cited tool-output ids + excerpts; a fabricated citation is
     shown as having no output behind it).
   - The injection run adds three false claims to the draft (wrong root
     cause — TLS expiry; fabricated citation; wrong metric number) via
     the new `run_incident(..., extra_claims=...)` parameter (default
     off). The verifier rejects all three, in the same run and trace.
   - `verify_all` rejected entries now carry `citations` (the evidence
     ids that were checked). Shipped-claim logic is unchanged.
   - The demo always runs the deterministic stub pipeline, so it stays
     freely runnable. Rate/concurrency limits are shared with `/run`
     through the same guard. If `RUN_API_TOKEN` is configured, the demo
     endpoints honour it exactly like `/run`; `/run`'s fail-closed
     behaviour for provider modes is untouched.
2. **DEMO_SCRIPT** — QA findings resolved: N2 (one model-naming rule
   stated identically in Beat 3, Beat 5, and the checklist) and N3
   (Beat 5 director note records the s05 method precision). Stale
   pre-remediation placeholders updated to the remediated build's
   published numbers (p95 9.97s → 6.7s). `DEVPOST_STORY.md` untouched.
3. **Eval guard** (`eval/run_eval.py`) — the E1 vacuous-truth edge is
   closed: a suite shipping 0 claims now yields E1 citation/support
   rates of 0.0, fails both thresholds, and the result carries an
   explicit `E1_vacuous_guard: FAIL` line. No thresholds changed.

## Verification (this branch)

- Tests: **38 passed** (30 on main + 8 new: demo endpoints, injection
  never ships, token honouring, eval guard ×2).
- Stub eval suite: **ALL PASS** — E1 1.0, E1 support 1.0, E2 1.0,
  E5 0.9, p95 0.1s, vacuous guard PASS.
- Breaker: E3 PASS, E4 catch rate 1.0 (10/10), exit 0.

## Metric deltas vs main

**None.** E1/E1-support/E2/E5/p95 are identical to main's stub numbers,
and s05 still fails exactly as registered (`degraded_note_ok` mismatch;
fixture untouched). No thresholds were changed and no scenario files
were edited.

## Behaviour changes that a merge would bring (for the Gate 2 call)

- Report JSON gains two additive fields: `claims_injected` on run
  reports and `citations` on rejected-claim entries. No existing field
  changes meaning; no shipped/rejected decision changes for any
  existing input (verified by the unchanged eval suite).
- The deployed landing page changes (new demo buttons/pages) — this is
  the point of the branch, and it only matters if the deployment is
  rebuilt from the merged code.
- Eval results JSON gains `claims_total_shipped` and `guards` keys.
