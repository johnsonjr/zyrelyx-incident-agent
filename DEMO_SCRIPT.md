# Demo script: Verified Incident Response v2

**Video:** 180 seconds at most, one screen recording of the judge workspace.
**Record against:** https://zyrelyx-demo.tailfd8ca3.ts.net, or the same Compose
stack at `http://127.0.0.1:8080`. Start it with
`docker compose up --build --detach --wait`.

The existing `demo/demo-video.mp4` shows v1 on a live model. This script replaces
the one it was made from; `evidence/RECORDING_NOTES.md` covers that recording.

> **Honesty rules**
> - The page header must stay readable at least once in every run: it says
>   "Deterministic stub mode", "$0 API spend" and "Synthetic telemetry".
> - Never name a model or suggest live inference. Everything on screen is the stub.
> - Every number spoken must match the report on screen. If a report is
>   regenerated, change the script to match it. Say failures as measured.
> - Show nothing that the recorded build can't reproduce.

## Numbers used in the narration

| Number | Meaning | Source |
|---|---|---|
| 9 shipped, 6 rejected | Core outage with the three built-in false claims | The results page |
| 3,920 against 500 | Observed and claimed retry peak | The `demo-wrongnum` card |
| 10 of 10 | Scenarios passing the corrected suite | [Suite v2](evidence/v2/eval_suite_v2.md) |
| 9 of 10 | Scenarios passing the original suite | [Suite v1](evidence/v2/eval_suite_v1.md) |
| 0 of 4,780 | False claims that shipped, against an independent answer key | [Answer key report](evidence/v2/oracle.md) |
| 4.46 ms | p95 run time, in process, over 100 runs | [Latency report](evidence/v2/bench_latency.md) |

## Beat 1: the problem (0:00–0:20)

**On screen:** the workspace home page. Hold on the headline and the stub label.

> "It's two a.m. and an incident report says the TLS certificate expired. It
> sounds right. It's wrong, and it sends the team the wrong way. This agent
> investigates an outage, and no claim ships unless the evidence backs it. The
> telemetry here is synthetic, and every run is free and deterministic."

## Beat 2: attack it (0:20–1:05)

**On screen**

1. Click **Run the incident — inject a false claim**.
2. Hold on the result: 9 shipped, 6 rejected, and "All 3 injected false claims
   were rejected".
3. Scroll to **Injected claims**. Rest the cursor on the TLS card, then on the
   wrong-number card and its chart.

> "I'll add three false claims to the draft. All three are rejected, along with
> three mistakes planted in the stub's own draft. The certificate claim cites a real log
> line, but that line says it expires in twenty-nine days. This one says retries
> peaked at five hundred a minute. The evidence says three thousand, nine hundred
> and twenty."

## Beat 3: what would make it ship (1:05–1:30)

**On screen:** stay on the wrong-number card. Rest on **What would make this claim
ship?**, then click **Open full output: metrics:clients** to show the highlighted
evidence.

> "A rejection also says what would have to be true. Here, the exact range the
> verifier accepts, and a corrected claim it has already checked. One click shows
> the evidence that decided it."

## Beat 4: the agent chooses its tools (1:30–1:55)

**On screen**

1. Click **Workspace**, choose **False alarm**, keep **Let the agent choose**, and
   click **Run in stub mode**.
2. Scroll to **How the agent chose its tools**.

> "The agent doesn't call every tool every time. For this false alarm it checks
> two sources, finds nothing wrong and stops. Every skipped tool is listed, with
> the reason."

## Beat 5: break it (1:55–2:20)

**On screen**

1. Click **Workspace**, choose **Tool failure** and click **Run in stub mode**.
2. Hold on the **Degraded** note.

> "Now a metrics call fails with a rate limit. The run waits, retries and
> finishes, and the report says exactly what it had to absorb."

## Beat 6: results (2:20–2:48)

**On screen:** `evidence/v2/eval_suite_v2.md` on GitHub, then
`evidence/v2/bench_latency.md`.

> "On the free stub, ten of ten scenarios pass, and every planted false claim is
> rejected. Against a separate answer key, none of four thousand, seven hundred and
> eighty false claims shipped. Under our original expectations it's nine of ten, and we publish that
> miss. Ninety-five percent of normal runs finish within four and a half
> milliseconds, because there's no model call in them."

## Beat 7: close (2:48–3:00)

**On screen:** the README's live link and its `docker compose up --build` command.

> "It's live at the link below, and one command runs it on your own machine. Try to
> get a false claim past it."

## Before recording

- [ ] `python3 scripts/smoke_check.py` passes against the address being recorded
- [ ] One full rehearsal, with every click above, finishes in 180 seconds
- [ ] Every number in the table matches its report
- [ ] The stub label is readable, and rejection reasons can be read at normal speed
- [ ] The evidence pages in Beat 6 are visible on the branch shown
