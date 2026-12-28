# Verified Incident Response

An on-call copilot that publishes only the claims its evidence supports.

Agents triage an alert, read telemetry and draft an incident report. A
deterministic verifier then checks every drafted claim against the exact tool
outputs it cites. Supported claims are published in wording rebuilt from the
checked facts. The rest are rejected, with the reason on record.

In the demo incident the draft blames an expired TLS certificate. The log it
cites says the certificate expires in 29 days, so the claim never ships.

All telemetry is synthetic. The default provider is a deterministic stub that
needs no keys and makes no network calls.

## Run it

With OrbStack or Docker Desktop:

```bash
docker compose up --build --wait
open http://localhost:8080
```

Or with Python 3.12:

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.server:app --port 8080
```

## What to try

1. **Run the default incident.** Nine claims are published and three are
   rejected. Each rejection shows what its own citation says instead.
2. **Follow the link on the TLS claim** to run the twin incident, where the
   certificate really did expire. The same claim now ships and the retry-storm
   claims are rejected. The verifier follows evidence, not a list of bad causes.
3. **Plant a false claim**, or write your own, and try to get it published.
4. **Pick scenario `s02`** to watch a tool failure get retried and declared.
5. **Open the trace** to see each step, retry and rejection with its timing.

## How it works

```mermaid
flowchart LR
    A[Alert] --> T[Triage agent]
    T -->|suspected area| R[Diagnostic router]
    R -->|round 1, 2, ...| K[(Health, metrics,<br>logs, deploys)]
    K -->|leads| R
    R -->|tool outputs| D[Draft agent]
    D -->|claims, facts, citations| V{Deterministic<br>verifier}
    V -->|supported| P[Timeline and postmortem]
    V -->|rejected| X[Reason, evidence,<br>counterfactual]
    T & R & D & V & P -.spans.-> S[(SQLite traces)]
```

- **Verifier.** A claim must cite exactly the sources its kind requires, and
  its facts must match them. No model is involved in the decision.
- **Counterfactuals.** For each rejection the verifier looks for the smallest
  correction that would pass, and replays it before showing it.
- **Adaptive routing.** The router reads what triage suspects, then follows
  leads in the evidence. In the twin incident it reads four of six sources and
  records why it skipped the other two. `full` and `health` scopes remain.
- **Failure handling.** Tool errors are retried, provider errors fall back to
  the stub, and both are declared in `degraded_mode`.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) covers the rules, the routing
table, the storage model and the known limits.

## Results

Measured on this build with the deterministic stub. **These are not live-LLM
results.** Reports are in [evidence/v2](evidence/v2).

| Check | Result |
|---|---|
| Registered scenarios | 10 of 10 pass |
| False root causes drafted in those scenarios | 27 of 27 rejected |
| Planted false claims | 10 of 10 rejected |
| Single-edit mutants of supported claims | 225 of 225 rejected |
| Same TLS claim on both incidents | Rejected without an expiry, published with one |

The last live-model run was on the v1 build on Dec 5, 2026, with Claude Haiku
4.5 through OpenRouter: 9 of 10 scenarios, p95 6.7 s
([report](evidence/eval_results_live_remediated.md)). It does not describe this
build, which changed the triage prompt and the routing. To measure this build
(this spends money):

```bash
OPENROUTER_API_KEY=... .venv/bin/python -m eval.run_eval --provider openrouter --out evidence/v2-live
```

The report lists the cost and any scenario that fell back to the stub.

Scenario `s05` failed in v1 because its registered expectation was wrong. It
was re-registered for v2, and [the note](evidence/s05_root_cause.md) says why.

## Verify it

```bash
.venv/bin/pytest
.venv/bin/python -m eval.run_eval --provider stub --out results/eval
.venv/bin/python -m eval.breaker --out results/breaker
python3 scripts/smoke.py http://localhost:8080    # against a running server
```

Each command exits nonzero on failure. CI runs all of them on every push and
pull request, builds the image, and checks that traces survive recreating the
container.

## API

| Endpoint | Purpose |
|---|---|
| `GET /` | Interactive workspace |
| `GET /health` | Status, provider and storage modes |
| `POST /run` | Run an alert with the configured provider. An empty body runs the demo incident |
| `POST /demo/run` | Run a catalog scenario on the stub, with optional planted `claims` |
| `GET /demo/catalog` | Scenarios and planted claims |
| `GET /traces`, `GET /traces/{id}` | The 50 most recent runs, and one run's spans |

An alert accepts `service`, `severity`, `signal`, `source`, `raw`, `window`
(`["HH:MM", "HH:MM"]`), `diagnostic_scope` (`adaptive`, `full` or `health`) and
`incident` (which synthetic fixture to read).

## Settings

All optional. [.env.example](.env.example) has the full list for Compose.

| Variable | Default | Effect |
|---|---|---|
| `LLM_PROVIDER` | `stub` | `openrouter` or `anthropic` turns on live inference |
| `RUN_API_TOKEN` | none | Required for live inference. When set, both run endpoints need `Authorization: Bearer <token>` |
| `OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY` | none | Key for the chosen provider |
| `LLM_MODEL` | per provider | `anthropic/claude-haiku-4.5` or `claude-haiku-5-5` |
| `TRACE_DB_PATH` | `data/traces.sqlite` | Traces and run limits. `:memory:` keeps neither |
| `MAX_RUNS_PER_MINUTE`, `MAX_ACTIVE_RUNS` | 15, 2 | Limits shared by all processes on the node |

Keys belong in the environment only. To block accidental commits:

```bash
cp hooks/pre-commit .git/hooks/pre-commit && chmod +x .git/hooks/pre-commit
```

## Status and history

- **Hosted copy:** none right now. The v1 Cloud Run service returned 500 and
  503 when checked on Dec 28, 2026. [DEPLOY.md](DEPLOY.md) covers redeploying.
- **Video:** [demo/demo-video.mp4](demo/demo-video.mp4) shows the first v1
  build, before the workspace existed.
- **v1** was built Dec 1–7, 2026. **v2** (verifier explanations, adaptive
  routing, durable storage, workspace, Compose) was built on Dec 28, 2026.
- The v1 audit trail is in [.qa](.qa), [CODEX_QA_REPORT.md](CODEX_QA_REPORT.md)
  and [evidence](evidence). Libraries are credited in
  [THIRD_PARTY.md](THIRD_PARTY.md).
