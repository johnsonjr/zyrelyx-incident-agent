# Live models on suite v3

Each model drafts the claims for the same made-up incidents. The same deterministic verifier decides which claims ship.

One budget for all models: $1.00. Counted: **$0.4543** in 44 calls.

| Model | Status | Answered | Passed | Shipped | Rejected | Cause found | Unsupported causes claimed | Cost | Median run | Slowest run |
|---|---|---|---|---|---|---|---|---|---|---|
| anthropic/claude-sonnet-5.6 | complete | 7/7 | 7/7 | 69 | 1 | 5/5 | 1 | $0.1515 | 10.9 s | 12.7 s |
| google/gemini-helium | complete | 7/7 | 7/7 | 71 | 1 | 5/5 | 1 | $0.1382 | 18.9 s | 27.9 s |
| openai/gpt-6.2-sol | complete | 7/7 | 7/7 | 70 | 0 | 5/5 | 0 | $0.1646 | 11.9 s | 13.2 s |

## Why claims were rejected

| Reason | anthropic/claude-sonnet-5.6 | google/gemini-helium | openai/gpt-6.2-sol |
|---|---|---|---|
| `unsupported_root_cause` | 1 | 1 | 0 |
| Right facts, wrong citation (counted above) | 0 | 0 | 0 |

Every rejected claim, with its reason and what would make it ship: [anthropic/claude-sonnet-5.6](anthropic-claude-sonnet-5.6.md), [google/gemini-helium](google-gemini-helium.md), [openai/gpt-6.2-sol](openai-gpt-6.2-sol.md).

The harness also adds the registered false claims to every run. They are not in the counts above. Rejected: 20 of 20 for anthropic/claude-sonnet-5.6, 20 of 20 for google/gemini-helium, 20 of 20 for openai/gpt-6.2-sol.

## How to read this

- There is one run per scenario. A difference of a few claims or one scenario can be chance.
- **Passed** means the expectations registered for the scenario held. **Cause found** counts the scenarios where the evidence can support a cause and the model claimed it in a form that shipped. **Unsupported causes claimed** were rejected. Such a cause can still be the true one, when the run's window hides the proof.
- A shipped claim matches the evidence. It can still leave out something a responder would want.
- The incidents are made up, and the same author wrote them and the verifier's rules.
- Cost is what OpenRouter reported. A call whose cost is not known counts at its worst case.
- Times are for the model calls only, from the machine that ran this. The app allows 8 seconds a call. Calls over that: 5 of 14 for anthropic/claude-sonnet-5.6, 7 of 14 for google/gemini-helium, 6 of 14 for openai/gpt-6.2-sol. In the app, those runs would have been finished by the stub.
