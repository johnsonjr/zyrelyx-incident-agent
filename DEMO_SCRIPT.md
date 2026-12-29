# Demo script: Verified Incident Response v2

**Video:** 180 seconds at most, one screen recording of the judge workspace.
**Record against:** https://zyrelyx-demo.tailfd8ca3.ts.net, or the same Compose
stack at `http://127.0.0.1:8080`. Start it with
`docker compose up --build --detach --wait`. Rebuild first, so the page matches
this script.

The existing `demo/demo-video.mp4` shows v1 on a live model. This script replaces
the one it was made from; `evidence/RECORDING_NOTES.md` covers that recording.

> **Honesty rules**
> - The page header must stay readable at least once in every run: it says
>   "Deterministic stub mode", "$0 API spend" and "Synthetic telemetry".
> - Every run on screen is the stub. Never suggest that a live model is running. The
>   live results in Beat 6 are a saved report.
> - Don't say that the verifier caught many model mistakes, or that one model is
>   better. It rejected 2 of 212 claims, and there is one run per scenario.
> - Say "supported cause", not "proven cause".
> - Every number spoken must match the report on screen. If a report is
>   regenerated, change the script to match it. Say failures as measured.
> - Show nothing that the recorded build can't reproduce.

## Numbers used in the narration

| Number | Meaning | Source |
|---|---|---|
| 29 days | When the certificate expires in the retry storm (INC-001) | The contrast page |
| 5 seconds | From the expiry, 02:12:00, to the first failed handshake in INC-002 | The contrast page |
| 12 shipped, 3 rejected | Retry storm with the three built-in false claims | The results page |
| 3,920 against 500 | Observed and claimed retry peak | The `demo-wrongnum` card |
| 2 tool calls, 4 skipped | False alarm | The results page |
| 15 of 15 | Scenarios passing the current suite | [Suite v3](evidence/v2/eval_suite_v3.md) |
| 9 of 10 | Scenarios passing the original suite | [Suite v1](evidence/v2/eval_suite_v1.md) |
| 0 of 9,480 | False claims that shipped, against an independent answer key | [Answer key report](evidence/v2/oracle.md) |
| 210 of 212 | Claims from three live models that shipped, with one run per scenario | [Live comparison](evidence/v2/live/comparison.md) |

## Beat 1: the problem (0:00–0:18)

**On screen:** the workspace home page. Hold on the headline, "The model proposes.
The evidence decides.", and the stub label above it.

> "It's two a.m. and the incident report says the TLS certificate expired. It
> sounds right. Is it? A model can draft that sentence, but here it can't approve
> it. Everything you'll see is synthetic, free and repeatable."

## Beat 2: same claim, different evidence (0:18–0:58)

**On screen**

1. Click **Same claim, different evidence**.
2. Rest on the **Rejected** card, INC-001, then on the **Shipped** card, INC-002.
3. Scroll to **Every cause on every incident**.

> "Two incidents, one claim. On the left, the certificate still has twenty-nine
> days left, and the first error is a full connection pool. Rejected. On the right,
> it did expire, and five seconds later the first handshake fails. Shipped. It's
> the same rule both times, and it isn't told which incident it's reading. Four
> causes, four incidents, and each cause ships only where it's true."

## Beat 3: attack it (0:58–1:30)

**On screen**

1. Click **Workspace**, then **Run the incident — inject a false claim**.
2. Hold on the result: "All 3 injected false claims were rejected", 12 shipped and
   3 rejected.
3. Scroll to the `demo-wrongnum` card and its chart.

> "Now I'll add three false claims to a draft: a wrong cause, a made-up citation
> and a wrong number. All three are rejected. This one says retries peaked at five
> hundred a minute. The evidence says three thousand, nine hundred and twenty."

## Beat 4: what would make it ship (1:30–1:50)

**On screen:** stay on the wrong-number card. Rest on **What would make this claim
ship?**, then click **Open full output: metrics:clients** to show the highlighted
evidence.

> "A rejection also says what would have to be true. Here is the range the verifier
> accepts, and a corrected claim it has already checked. One click shows the
> evidence that decided it."

## Beat 5: when nothing is wrong (1:50–2:12)

**On screen**

1. Click **Workspace**. Under **Harder alerts**, choose **False alarm**. Choose
   **No false claim**, keep **Let the agent choose**, and click **Run in stub mode**.
2. Hold on "No incident found", then scroll to **How the agent chose its tools**.

> "This alert is a false alarm. The agent makes two tool calls, skips four, and says
> why. The report doesn't invent an outage. It lists what was checked and found
> normal."

## Beat 6: results (2:12–2:45)

**On screen:** `evidence/v2/oracle.md` on GitHub, then `evidence/v2/eval_suite_v3.md`,
then `evidence/v2/live/comparison.md`.

> "On the free stub, fifteen of fifteen scenarios pass. Against a separate answer
> key, none of nine thousand, four hundred and eighty false claims shipped. Under our
> original expectations it's nine of ten, and we publish that miss. We also ran three
> live models, once per scenario. Of their two hundred and twelve claims, two were
> rejected. Both named the cause before the evidence was in."

## Beat 7: close (2:45–3:00)

**On screen:** the README's live link and its `docker compose up --build` command.

> "It's live at the link below, and one command runs it on your own machine. Try to
> get a false claim past it."

## Before recording

- [ ] `python3 scripts/smoke_check.py` passes against the address being recorded
- [ ] One full rehearsal, with every click above, finishes in 180 seconds
- [ ] Every number in the table matches its report
- [ ] The stub label is readable, and rejection reasons can be read at normal speed
- [ ] The evidence pages in Beat 6 are visible on the branch shown
