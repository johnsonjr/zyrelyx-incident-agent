# Verified Incident Response — the model proposes, the evidence decides

**Try it live, no login: https://zyrelyx-demo.tailfd8ca3.ts.net**

## The catch

Two outages raise the same alert. Suppose the draft report for each one says: **"The root cause was TLS certificate expiry."**

In the first one, that's false. The only certificate line in the logs says it *expires in 29 days*, and the first error is a connection pool timeout. The claim is rejected, with the log lines that decided it and a note saying what would have to be true for it to ship.

In the second one, it's true. The certificate expired at 02:12:00, and the first error, five seconds later, is a failed handshake with it. The same claim, checked by the same rule, ships.

Nothing tells the verifier which incident it is reading. **The model proposes. The evidence decides.** That is the product.

**What you are looking at:** the public demo runs a deterministic stub, not a live model, over synthetic telemetry. The stub drafts from the evidence it is given. False claims appear only when you add them, and they are labeled as injected.

## The problem

An alert fires at 2 a.m. Before anyone can fix anything, someone has to pull logs, check metrics and work out what happened in what order. Then someone has to write it up, fast, from memory and fragments.

That summary can contain claims that sound right and that no evidence supports. One wrong cause can send the team in the wrong direction, mislead stakeholders and end up as the official record in the postmortem.

A language model makes the write-up faster, not more trustworthy. A fluent draft gives the reader no way to tell which lines are evidence and which are guesses. So the rule here is simple: **no claim ships unless the evidence it cites supports it.**

## How it works

1. **Alert.** An alert arrives, structured or as one raw log line. The demo runs on synthetic telemetry, labeled as synthetic wherever it appears.
2. **Triage.** The model makes a first guess at severity, service and type of incident.
3. **Tool calls, chosen by the evidence.** The alert decides which two or three tools run first, over logs, metrics, health checks and deploy events. What they return decides which others run, and every skipped tool is listed with the reason.
4. **Draft.** The model proposes typed claims, such as "this metric rose from 40 to 3,920", and names the tool outputs each one rests on.
5. **Verification.** Deterministic code checks every value and citation against those outputs. A claim that isn't supported is removed before the report ships.
6. **Report.** The timeline and postmortem are built from the claims that passed, in wording taken from the evidence and not from the model. Suggested actions are labeled separately. The report ends in a supported cause, no supported cause, no incident or insufficient evidence.

Two steps can use a model: triage and drafting. Everything else is ordinary code, so a model can propose a claim but never approve one.

**How a cause is decided.** Each of the four causes has one rule, made of typed checks. A certificate expiry ships only if the certificate had expired by the first error, and that error is a failed handshake with it. A traffic surge ships only if requests stay at 1.5 times normal for three minutes, rise by the time latency or errors pass their limits, and aren't mostly retries. The page shows what each check needed beside what was observed.

Every step is an OpenTelemetry span, so a whole run can be inspected as one trace. When a tool call fails, the run retries, finishes and says in the report what it had to absorb.

## What makes it different

- **The evidence decides, not the name of the cause.** There are four incidents and four causes. Each cause ships on the one incident where it is true and is rejected on the other three. A verifier that accepts or blocks a cause by its name fails our tests.
- **The approval step isn't a model.** It isn't a prompt asking for accuracy, or a second model grading the first. It is code that gives the same verdict every time, and it can say no.
- **A rejection is useful.** It says what would have to be true for the claim to ship. A corrected claim, or changed evidence, is shown only after the verifier has accepted it.
- **It can say that nothing is wrong.** On a false alarm the report is a short list of what was checked and found within limits, not an outage story.
- **Judges can attack it.** Write your own claim, choose what it cites and try to get it through. A claim gets no special treatment: true values ship, reworded from the evidence. The verifier compares values and does not read the sentence, so the page never calls your own wording supported.
- **Failure is shown, not asserted.** Choose "Tool failure" in the workspace and watch a run absorb a rate limit.

## Measured results

There are two sets of measurements, and they are kept apart. **v2**, the current build, was measured only on the deterministic stub, at $0. **v1**, the first build, was also measured on a live model. v2 has not been run on a live model.

### v2, on the deterministic stub (Dec 29, 2026)

- **Verifier against an independent answer key:** 0 of 9,480 false claims shipped, 0 of 8,790 badly cited claims shipped, and 0 of 2,930 true, correctly cited claims were rejected. The key is computed from the raw records, without the verifier's own checks, over the four recorded incidents and 196 seeded variants, some with a broken causal chain or missing readings. Each cause is true in 13 to 15 of those 200 and false in the rest. **The cost:** all 2,958 true claims that cited one source too many or too few were rejected, because the citation rule is exact.
- **One wrong fact:** we changed one fact at a time in every claim that ships. 93 of 93 were caught.
- **Same claim, other evidence:** each of the four causes was claimed on each of the four incidents. 16 of 16 verdicts were right.
- **Claim injection: 10/10 caught**, and every registered false claim added to an eval scenario was rejected for the expected reason. These were written by hand, so the answer key is the stronger test.
- **Scenario suites:** 15/15 pass in `--suite v3`, which adds the three new incidents, a false alarm and a misleading alert. 10/10 pass with the corrected `s05` expectation (`--suite v2`). The original pre-registration (`--suite v1`) still gives 9/10, with `s05` failing as published.
- **Citation, citation-support and completion rates:** 1.0 in all three suites.
- **Latency, in process:** p50 10.69 ms, p95 20.98 ms and max 32.95 ms over 100 retry-storm runs with three false claims each. Runs that absorb two injected tool failures take 214.41 ms at p50, 226.19 ms at p95 and 244.32 ms at most over 50 runs, nearly all of it deliberate waiting before retries.

These times contain no model calls, so they measure the pipeline and verifier, not a live agent. Reports: `evidence/v2/`.

### What we have not shown

- **v2 on a live model.** The repo has a command that runs three models on the same scenarios under one $1 budget, but there are no results yet. We don't know how often the exact-citation rule would reject a real model's true claims.
- **Real telemetry.** There are four made-up incidents and their variants, and no connector to a real monitoring system. The same author wrote the incidents, the rules and the answer key.
- **Any other cause.** Four causes have a rule. A fifth would be rejected even if it were true.
- **Proof.** A supported cause means that its checks hold in this evidence. It does not rule out every other explanation.

### v1, on a live model (Dec 5, 2026)

- **Claim injection: 10/10 caught.** Ten planted false claims were injected into drafts, among them a TLS expiry, a database crash, a traffic surge, a fabricated citation and a wrong number. This says less than it seems to: v1 rejected those three causes by name, whatever the evidence.
- **Failure injection: absorbed.** Tool calls were made to fail mid-run (HTTP 429 and 500). The run retried, completed and recorded a degraded-mode note.
- **The gate acts on real output, not just planted claims.** On live runs, the verifier rejected 1–3 drafted claims in every scenario that reaches drafting, while the citation and citation-support rates of what shipped stayed at 1.0. The published report does not say why each one was rejected, so some may have been true claims with imperfect citations.

These come from the project's 10-scenario suite, run against the remediated v1 build on Claude Haiku 4.5 through OpenRouter. Thresholds were registered before testing and were not edited afterwards. `s05`, the unknown-service scenario, stops before any model call and fails on a mismatched expectation. Its root-cause note is published, and the 0.9 pass rate is reported as measured.

| Metric | Measured result | Pre-registered threshold |
|---|---|---|
| Claim-citation rate — claims citing a tool-output ID / total claims (E1) | 1.0 | 1.0 |
| Claim-citation support rate — shipped claims re-checked by the same verifier against replayed fixture evidence (E1 support) | 1.0 | 1.0 |
| End-to-end completion rate — incidents completing with zero manual steps / scenarios run (E2) | 1.0 | 0.95 |
| Scenario pass rate — scenarios passing all checks / scenarios run (E5) | 0.9 | 0.90 |
| Incident run latency — p95 wall-clock per incident over the 10 scenarios, seconds (E6) | 6.7 | 300s |

E1 support re-uses the verifier, so it shows that verdicts repeat, not that they are right. v2's answer key exists to test the second.

Before remediation, the same suite gave the same rates and a p95 of 9.97 s. Full reports: `evidence/eval_results_live_remediated.md` and `evidence/breaker_results_remediated.md`. v1 also ran on Google Cloud that day and has since been retired (record: `evidence/DEPLOYMENT.md`).

## How this entry was built

**v1 passed its own evals, and then an independent QA pass took it apart.** Separate agents and a Codex audit of the published repo wrote a defect log: wording that outran evidence, a verifier metric that could pass vacuously, a breaker that always exited 0. Those were fixed and the whole suite was measured again, live. p95 latency went from 9.97 s to 6.7 s, at least partly because the postmortem no longer uses a model call.

**v2 was rebuilt from v1 inside the same submission window.** It made the verifier fail closed on malformed claims, turned the demo into a judge workspace, replaced fixed tool calls with adaptive routing and added the counterfactual notes. It also made traces and run limits survive restarts, packaged everything as one free container, and put the tests, evals and container behind CI. v1 is preserved on the branch `backup/submitted-v1-2026-12-05`.

**Then we reviewed v2 as harshly as we could, and it failed its own thesis.** The verifier refused three of the four causes by name, whatever the evidence said. It would have rejected a certificate expiry that really happened. The stub drafted the same twelve claims on every run, even on a false alarm. The rules, the three new incidents, the contrast page and a stub that reads its evidence all came from that review.

**AI coding tools were used throughout.** Coding agents wrote much of the code and docs under JJ's direction, and Codex audited v1. `THIRD_PARTY.md` lists them.

Total model spend for both versions: **$0.40 of the pre-registered $25 cap**, all of it on v1, logged in the project's harness and reconciled in `evidence/COST_LEDGER.md`. v2 used only the free stub.

## Built with

- **python** — the pipeline, tools and verifier
- **fastapi** — the judge workspace, JSON API and trace endpoints
- **opentelemetry** — a trace span for every step, so each run is fully inspectable
- **sqlite** — traces and run limits that survive restarts
- **docker** — one command to run it all, on ARM64 or AMD64

## Links

- **Live demo:** https://zyrelyx-demo.tailfd8ca3.ts.net. It needs no key, login or
  payment. It is this repo's container on one Mac, shared through a free tunnel,
  and stays up for judging through Jan 8, 2027. Setup: `docs/LOCAL_HOSTING.md`;
  what has been checked: `evidence/DEPLOYMENT.md`.
- **Source code:** https://github.com/johnsonjr/zyrelyx-incident-agent
- **Demo video:** in this submission's video field.
- **v1 recording, for history:** `demo/demo-video.mp4` in the repo (179s) shows
  the first version on a live model, not the current build. How it was made:
  `evidence/RECORDING_NOTES.md`.
- **Run it yourself:** `docker compose up --build`, then open
  http://127.0.0.1:8080. Press "Same claim, different evidence" to see one claim get
  two verdicts, or "Run the incident — inject a false claim" to attack a report.

## Disclosure

All core code, prompts and agent logic were developed within the official Dec 1–31, 2026 submission window. Third-party libraries, APIs, hosting, video tools and AI coding tools are credited in the repo's `THIRD_PARTY.md`.

## License

Apache License 2.0 (Apache-2.0). See `LICENSE` in the repo.
