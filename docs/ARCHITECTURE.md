# Architecture

One request runs one incident, synchronously, through five steps. Each step is
an OpenTelemetry span.

| Step | Code | Uses a model |
|---|---|---|
| Triage: severity and suspected area | `app/agents.py` | Yes |
| Diagnose: choose and call tools in rounds | `app/routing.py`, `app/pipeline.py` | No |
| Draft: claims with facts and citations | `app/agents.py` | Yes |
| Verify: accept or reject each claim | `app/verifier.py` | No |
| Report: timeline and postmortem | `app/agents.py` | No |

Model output is treated as untrusted. It can suggest where to look first and
propose claims. It cannot decide what is true or write published text.

## Verifier

A claim has a `kind`, structured `facts`, `citations` and free text. `judge()`
applies these rules in order. The first failure is the verdict.

| Code | Rejected when |
|---|---|
| `malformed_claim` | A field has the wrong type or size |
| `uncited` | Nothing is cited |
| `duplicate_citation` | A source is cited twice |
| `uncollected_citation` | The source exists, but this run never read it |
| `fabricated_citation` | No tool returns that id |
| `invalid_facts` | Facts are missing, extra or out of range for the kind |
| `citation_mismatch` | The citations are not exactly what the kind requires |
| `missing_samples` | A metric lacks baseline or incident samples |
| `contradicted_facts` | The cited output says something else |
| `incomplete_causal_chain` | The retry-storm sequence is missing a link or out of order |
| `unsupported_root_cause` | The cause has no direct evidence |

The free text of a supported claim is discarded and replaced with a sentence
rendered from the checked facts. True facts therefore cannot carry a false
sentence into the report.

### Root causes

| Cause | Evidence required |
|---|---|
| `retry_storm_pool_saturation` | Deploy, then `backoff_ms=0`, then a retry spike, then a full pool |
| `tls_expiry` | A recorded expiry, then a handshake failure as the first error |
| `db_crash`, `traffic_surge` | Never accepted. One metrics output cannot establish either, so they fail closed |

v1 rejected `tls_expiry` unconditionally. It now has a real test, and the
`INC-002` fixture proves the test can pass. The breaker fails if either half
stops holding.

### Explanations

`explain()` returns what was needed, what was found, the cited lines and a
counterfactual. A counterfactual is a corrected claim, different evidence, or
neither. It is run through `judge()` before it is reported, so the UI never
suggests a fix that would not pass. Corrections are shown, never published.

## Routing

Round 1 comes from the triage hint, matched against known areas by keyword.
Later rounds come from thresholds in the evidence.

| Signal | Reads next |
|---|---|
| Service errors, non-200 health or ERROR logs | The service's logs and health, metrics, deploys |
| Client retries over 1,000/min | Upstream logs and health, deploys |
| One client over 40% of traffic | Upstream logs and health, deploys |
| Pool full | The service's logs, deploys |

Routing stops when no signal is left. It fails open: an unrecognized hint or a
tool that stays down makes it read everything that remains. The report's
`routing` field and the tool spans record each call's round and reason.

## Failure handling

- A tool gets three attempts with backoff. A tool that stays down is skipped.
- A provider step has 8 seconds, inside a 20-second incident budget. On
  failure the stub answers from that step onward.
- Both cases are declared in `degraded_mode` and on the root span.
- Blank or invalid settings use their defaults. An unusable `TRACE_DB_PATH`
  switches to memory with a warning. `/health` shows the mode in use.
- JSON that could not be echoed back safely (NaN, lone surrogates, deep
  nesting) gets a 422.

## Storage and limits

One SQLite file holds the 50 most recent traces and the run-limit counters.

| Setup | Traces | Run limits |
|---|---|---|
| One process | Survive a restart | Survive a restart |
| Several workers, one node, one file | Shared | One shared budget |
| Several nodes | Separate per node | Separate per node, so the total is multiplied |
| `TRACE_DB_PATH=:memory:` | Lost on restart | Per process |

SQLite needs a local disk, not NFS or a mounted bucket. To run several nodes,
put a shared store behind the `slot()` contract in `app/limits.py` and behind
`TraceStore` in `app/tracing.py`, or cap the service at one instance as
`deploy.sh` does.

Limits are global rather than per caller, so one busy client can use up the
budget. A public deployment should add per-client limits at its proxy.

## Security

- Live inference needs both a provider setting and `RUN_API_TOKEN`. Without
  the token `/run` returns 503. The token is compared in constant time.
- `/demo/run` always uses the stub, so it cannot spend money.
- Traces are readable by anyone who can reach the server. They hold span
  metadata and rejection reasons, not alert text.
- The page has no inline script and no third-party requests, and it writes
  server values as text only. A strict Content-Security-Policy enforces this.
- The Compose container runs as a non-root user with a read-only filesystem
  and no capabilities, and listens on loopback only.

## Known limits

- Telemetry is synthetic. Tools read two built-in fixtures, not a real
  monitoring system.
- The verifier covers six claim kinds and the thresholds of these fixtures. A
  new failure mode needs a new rule.
- A true claim is rejected if its source was not read. `full` scope avoids
  this at the cost of more calls.
