# Verified Incident Response architecture

**Follow a citation.** Open [the contrast page](https://zyrelyx-demo.tailfd8ca3.ts.net/contrast)
and compare the first error in each payments log. The same TLS expiry claim
fails on a pool timeout and passes on a failed handshake with an expired
certificate. [app/contrast.py](../app/contrast.py) runs that comparison with
the same verifier used for incident reports.

[Run sequence](#one-incident-run) · [Verification](#the-trust-boundary) ·
[Deployment](#deployment-and-request-controls) · [Evaluation](#evaluation) ·
[Design and limits](DESIGN.md)

## System context

```mermaid
flowchart LR
    B["Judge or user browser"] -->|HTTPS| F["Tailscale Funnel"]
    F -->|Loopback| A["Docker container<br/>Uvicorn and FastAPI"]
    A -->|Default| S["Local deterministic stub"]
    A -->|Spans| T[("SQLite trace store")]
    A -.-> O["Optional live API<br/>OpenRouter or Anthropic"]
```

[LOCAL_HOSTING.md](LOCAL_HOSTING.md) describes the Mac running the tunnel and
[compose.yaml](../compose.yaml) pins the container to the stub.
The dotted path requires a separately configured server. Only the JSON run
route can use it over HTTP, as defined in [app/server.py](../app/server.py)
and [app/llm.py](../app/llm.py). The trace store holds completed spans, while
the caller receives the report.

## Components inside the app

```mermaid
flowchart TD
    H["server.py"] --> W["workspace.py"]
    W --> C["contrast.py"]
    W --> E["evidence.py"]
    C --> E
    H --> I["scenarios.py and demo.py"]
    H --> P["pipeline.py"]
    P --> R["routing.py"]
    P --> T["telemetry.py"]
    T --> F["incidents.py"]
    P --> A["agents.py"]
    A --> L["llm.py"]
    L --> S["stub.py"]
    A --> K["causes.py"]
    E --> K
    P --> N["counterfactual.py"]
    N --> K
    P --> O["tracing.py"]
    O --> D["storage.py"]
```

These are selected dependencies under [app/](../app/). For a workspace run,
[app/server.py](../app/server.py) turns the scenario and optional injected
claims into arguments for [app/pipeline.py](../app/pipeline.py).
The router chooses tools and the pipeline calls them on synthetic records.
[app/workspace.py](../app/workspace.py) uses `app/markup.py` to render the
result and `app/static/workspace.js` opens collapsed evidence for citation links.
The contrast page takes a shorter path through `app/contrast.py`, collecting
all outputs and checking a fixed claim without triage or drafting.

## One incident run

```mermaid
sequenceDiagram
    participant U as Caller
    participant H as FastAPI
    participant P as Pipeline
    participant M as Stub or model
    participant T as Telemetry
    participant V as Verifier
    participant S as Trace store
    U->>H: POST /run with alert
    H->>P: Admit run and select replay
    P->>P: Start root span
    P->>M: Triage the alert
    M-->>P: Suspected area and summary
    loop Initial tools and any follow-ups
        P->>T: Query a tool for the alert window
        T-->>P: Output IDs and records
        P->>P: Check signs and update routing
    end
    P->>M: Draft from alert and triage with evidence summary
    M-->>P: Proposed claims
    P->>V: Check facts and citations against captured outputs
    V-->>P: Shipped claims and rejection records
    P->>P: Explain rejections and build report
    P->>S: Close root span and complete trace
    P-->>H: Report with trace ID
    H-->>U: JSON with both verdict lists and evidence
```

[app/pipeline.py](../app/pipeline.py) follows this path for a known service.
The incident selector stays separate from the alert sent to triage.
In adaptive mode [app/routing.py](../app/routing.py) includes metrics in every
initial plan and follows high retries to the upstream service's logs. [app/tracing.py](../app/tracing.py) collects
spans as they end and finalizes the trace when `incident.run` ends.
Use the returned `trace_id` at `GET /traces/{trace_id}` to inspect the run.

## The trust boundary

```mermaid
flowchart TD
    subgraph Proposals["Stub or optional model"]
        T["Triage"]
        D["Draft structured claims"]
    end
    T -->|Suggested area| R["Python router and tools"]
    R -->|Compact evidence| D
    R -->|Full captured outputs| V{"Python verifier"}
    D --> V
    I["Optional injected claims"] --> V
    V -->|Supported| S["Rebuild text from evidence"]
    V -->|Rejected| N["Explain the failed check"]
    S --> P["Timeline and postmortem"]
    N --> X["Counterfactual note"]
```

[app/agents.py](../app/agents.py) calls `complete_json` only in `triage` and
`draft`. Triage is a preliminary guess and the router controls follow-ups.
The drafting prompt can abbreviate long logs, but `verify_all` checks each
claim against the full outputs captured for this run's window.
[app/pipeline.py](../app/pipeline.py) appends requested test claims after
drafting. [app/counterfactual.py](../app/counterfactual.py) can suggest a
verified correction without adding it to the shipped findings.

## Claims, citations and verdicts

```mermaid
classDiagram
    class Claim {
        str id
        str text
        str kind
        list~str~ citations
        dict facts
    }
    class Rejection {
        str code
        str reason
    }
    class Check {
        str label
        str needed
        str observed
        bool ok
        tuple spots
    }
    class Record {
        str citation
        Optional~str~ series
        int index
        str text
    }
    class Row {
        str label
        object claimed
        str observed
        Optional~bool~ match
    }
    class Finding {
        list~Row~ rows
        list~Record~ records
        Optional~Record~ chart
        str asks
    }
    class Verdict {
        str incident
        dict claim
        Finding finding
        Optional~dict~ note
    }
    Claim ..> Rejection : can fail with
    Claim ..> Check : root cause tests
    Check ..> Record : locates
    Finding --> Row : compares
    Finding --> Record : highlights
    Verdict --> Finding : displays
```

[app/agents.py](../app/agents.py) defines the `Claim` dataclass and the
internal `Rejection` tuple. Each citation is a string key into the report's
`tool_outputs` dictionary, such as `logs:payments-api`.
For causes, `Check.spots` in [app/causes.py](../app/causes.py) identifies
records by output ID, optional series and index.
[app/evidence.py](../app/evidence.py) builds a `Finding` with comparison rows,
records and an optional chart point. The `Verdict` tuple belongs to
[app/contrast.py](../app/contrast.py) and carries an optional rejection note.

**The run response** uses dictionaries in [app/pipeline.py](../app/pipeline.py).

| Field | What to inspect |
|---|---|
| `tool_outputs` | Logs, events and health samples are lists. Metric outputs hold a service and named series of timestamped values. |
| `claims_shipped` | `id`, evidence-derived `text`, `kind`, `citations` and the original structured `facts`. |
| `claims_rejected` | `claim_id`, bounded draft fields, `reason_code`, `reason` and a `counterfactual` with `fix` and `condition`. |

**Example.** A `root_cause` claim with `facts = {"cause": "tls_expiry"}`
must cite exactly `["logs:payments-api"]`. In [app/incidents.py](../app/incidents.py),
the retry storm includes a certificate warning. The first error is a pool
timeout, so the rule in [app/causes.py](../app/causes.py) fails even though
the citation is correct.

## How the report gets its outcome

```mermaid
flowchart TD
    A{"Any claim shipped?"} -->|No| I["insufficient_evidence"]
    A -->|Yes| B{"Root cause shipped?"}
    B -->|Yes| C["cause_confirmed"]
    B -->|No| D{"All metric sources and<br/>alerted service health?"}
    D -->|No| U["cause_not_confirmed"]
    D -->|Yes| E{"Any abnormal sign?"}
    E -->|Yes| U
    E -->|No| N["no_incident"]
```

`conclude` in [app/agents.py](../app/agents.py) uses shipped claims, the
metric output IDs in `app/routing.py` and the alerted service's health.
A supported cause means its rule passed on the available evidence.
An unknown service takes an early exit in [app/pipeline.py](../app/pipeline.py)
with `insufficient_evidence` and no tool or model calls.

## Deployment and request controls

```mermaid
flowchart TD
    F["Funnel on the Mac"] --> L["Loopback port published by Compose"]
    subgraph A["Non-root container with read-only root filesystem"]
        H["guard.py<br/>Security response headers"]
        H --> R["Request limits and body cap"]
        R --> G["Health, pages and trace reads"]
        R --> P["Run routes in server.py<br/>Token policy and input checks"]
        P --> V["Visitor run limit"]
        V --> C["limits.py<br/>Active slots and start counts"]
        C --> X["Run incident"]
    end
    L --> H
    C --> D[("/data/rate_limits.db")]
    X --> T[("/data/traces.db")]
    G -->|Trace reads| T
```

[Dockerfile](../Dockerfile) starts Uvicorn as the `app` user and checks
`/health`. [compose.yaml](../compose.yaml) publishes only `127.0.0.1:8080`,
drops all capabilities, prevents privilege escalation and caps memory, CPU
and process count. It mounts a writable `/data` volume and a size-limited
`/tmp` with `noexec,nosuid`. [app/storage.py](../app/storage.py) requires
WAL mode for file-backed SQLite databases.

| Layer and source | Enforced behavior |
|---|---|
| Browser · [app/guard.py](../app/guard.py) | Same-origin scripts and styles by default, no framing, no sniffing, no referrer, camera, microphone or geolocation. When [app/server.py](../app/server.py) enables API docs, only `/docs` and `/redoc` get a looser CSP. |
| Requests · [app/guard.py](../app/guard.py) | Fixed minute in memory, 300 per visitor and 1,200 total. `/health` bypasses this count. Global body cap of 64 × 1024 bytes. |
| Run routes · [app/server.py](../app/server.py) | When set, `RUN_API_TOKEN` requires bearer authentication on all run POSTs. Non-stub `/run` refuses to run without a configured token. JSON alerts allow 8192 bytes and workspace forms 16384 bytes. |
| Visitor runs · [app/guard.py](../app/guard.py), [app/server.py](../app/server.py) | Separate in-memory counter after validation, 30 per visitor per minute across run routes. |
| Shared starts · [app/limits.py](../app/limits.py) | Rolling minute in SQLite, 120 stub or 15 live starts in separate pools. Active slots per process allow 4 stub and 2 live runs. |
| Retention · [app/tracing.py](../app/tracing.py), [LOCAL_HOSTING.md](LOCAL_HOSTING.md) | Up to 50 recent traces. Reads are public. Compose retains traces and start counts across restarts. It does not archive reports. |

## Evaluation

```mermaid
flowchart TD
    S["scenarios/ via app/scenarios.py"] --> A["eval/run_eval.py<br/>Stub suite"]
    S --> L["eval/live_run.py<br/>Estimate by default"]
    L -->|Explicit paid run| G["eval/spend.py<br/>Select eligible endpoints"]
    G --> R["run_scenario with registered decoys"]
    A --> R
    R --> P["app/pipeline.py"]
    P -->|Live model steps only| B{"Ledger reservation fits?"}
    B -->|Yes| O["OpenRouter and cost settlement"]
    B -->|No| X["Stop before sending"]
    O -->|Model reply| P
    P -->|Completed report| V["Score against expectations"]
    V --> M["Suite results or live comparison"]
    M -->|Saved live results| C["Offline recheck"]
```

[eval/run_eval.py](../eval/run_eval.py) checks decoy rejections and replays
shipped claims against recollected evidence. [eval/live_run.py](../eval/live_run.py)
uses the same scenario runner and excludes stub fallbacks from model answers.
[eval/spend.py](../eval/spend.py) reserves each call in `ledger.jsonl` before
sending it and [eval/live_report.py](../eval/live_report.py) formats the results.
Offline, `eval/breaker.py` mutates claims, `eval/oracle.py` labels independent
test cases and `eval/bench_latency.py` times stub runs.
See the [verification commands](DESIGN.md#testing-and-verification).
