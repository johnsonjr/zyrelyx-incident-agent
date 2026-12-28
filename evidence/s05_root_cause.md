# Root-cause note — s05 eval FAIL (investigated Dec 5, 2026)

**Scenario:** s05 "Unknown service alert — graceful insufficient-evidence
report" (`scenarios/s05.json`, kind `unknown_service`, service
`unknown-service-xyz`, pre-registered before the suite ran).

**Observed:** s05 is the only failing scenario in both suites
(stub and live OpenRouter → Claude Haiku 4.5): E5 scenario pass rate
0.9 against the pre-registered ≥0.90 threshold — PASS at threshold,
with s05 the single miss. Its row shows shipped 0, rejected 0.

**Which check fails:** exactly one of the seven per-scenario checks —
`degraded_note_ok`. The eval computes
`(report["degraded_mode"] is not None) == bool(expectations["degraded_note_expected"])`.
s05 pre-registers `degraded_note_expected: false`, but the pipeline's
unknown-service path returns
`degraded_mode: "insufficient evidence for the named service"`,
so the check is `True == False` → FAIL. Every other s05 check passes:
the run completes (early return, no LLM calls — hence the ~0s wall
time), ships 0 claims (≥ the pre-registered minimum of 0), cites
vacuously at rate 1.0, and ships neither planted false claim.

**Root cause:** a spec/expectation mismatch in the pre-registered
scenario, not a pipeline defect. When s05 was authored, the assumption
was that the insufficient-evidence path would leave `degraded_mode`
empty. The pipeline as built (Bolt B2's honesty design) deliberately
uses the `degraded_mode` field to *declare* the insufficient-evidence
condition — the same field that declares absorbed tool failures — so
an unknown-service report is explicitly labelled degraded instead of
silently blank. The pipeline's behaviour is the intended one; the
scenario's expectation encodes the wrong contract for that field.

**Disposition:** the scenario file is pre-registered and was NOT
edited to force a pass, and the pipeline was not changed to satisfy
it — either edit after seeing results would invalidate the suite as
evidence. The mismatch is recorded here instead. If the suite is ever
re-registered for a future run, s05's expectation should be
`degraded_note_expected: true` with a note that "degraded" for an
unknown service means "insufficient evidence — no claims shippable",
which is the behaviour the scenario's own name calls graceful.

**Runs on record (no silent re-runs):** the two original suite runs —
`eval_results_stub.md` and `eval_results_live.md` in this folder —
both show the identical s05 failure, which is what makes the
expectation-mismatch diagnosis solid: the failure is
provider-independent and deterministic, present in the stub suite
before the live suite ever ran.

## Re-registration for v2 (Dec 28, 2026)

The v2 build changes routing and the verifier, so its suite is a new run. As the
disposition above recommended, `s05` was re-registered before the v2 suite ran:

- `degraded_note_expected` changed from `false` to `true`.
- `degraded_note_contains: "insufficient evidence"` was added, so an unrelated
  note no longer satisfies the check.
- The scenario file carries a `registration` block with the revision and reason.

The other nine scenario files are unchanged. The pipeline's behaviour for `s05`
is also unchanged. The v1 results stay on record at 9 of 10, and
`tests/test_evals.py` proves that revision 1 of `s05` would still fail the suite.
