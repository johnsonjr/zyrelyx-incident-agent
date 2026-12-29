# Devpost readiness: what is left to fill in for v2

Draft: "Verified Incident Response — verification-first copilot"
(submit-to/32231, draft id 1330130). The deadline is Dec 31, 2026 at 8:45 pm IST
(15:15 UTC). Judging runs Jan 1–8, 2027. JJ makes the final submission.

See the [QA checkpoint](.qa/CHECKPOINT.md) for test evidence.

## Fields to fill or update

1. **"Try it out" link:** https://zyrelyx-demo.tailfd8ca3.ts.net. Run
   `python3 scripts/smoke_check.py https://zyrelyx-demo.tailfd8ca3.ts.net` just
   before submitting. Replace the old Cloud Run address wherever the draft has it,
   because that service no longer responds. After merging anything, rebuild the
   container on the Mac so the live site matches `main`.
2. **Video link:** a new v2 recording, uploaded as Public or Unlisted.
   `demo/demo-video.mp4` shows v1 and must not go in this field as the v2 demo.
   Anything recorded before the Dec 29 upgrade shows old counts and labels.
3. **Repo link:** https://github.com/johnsonjr/zyrelyx-incident-agent. Judges see
   `main` by default, so check it holds v2 before submitting.
4. **Project story:** replace with the current [DEVPOST_STORY.md](DEVPOST_STORY.md).
   Suggested elevator pitch: "An on-call copilot that can't approve its own claims.
   A model drafts the incident report. Deterministic code ships only what the
   evidence supports."
5. **Built-with tags:** python, fastapi, opentelemetry, sqlite, docker,
   anthropic-claude, openrouter. The last two were used for the live runs, not by the demo.
6. **Remaining form steps:** complete whatever the manage page still lists
   (media, additional info, team).

## Needs a person, not a commit

- **Eligibility.** Confirm the entry meets the event's participant rules before
  submitting.
- **GitHub "About" box.** Add a one-line description and the live link.
- **Keep the Mac awake** and online through Jan 8, 2027. It is the only host.

## Already in the draft (check for old wording)

- Title: "Verified Incident Response — verification-first copilot"
- Elevator pitch and the first line of the story. Neither should say "multi-agent":
  two steps can use a model, and the rest is ordinary code
- Disclosure line: it should give the Dec 1–31, 2026 window, credit
  THIRD_PARTY.md and name the Apache-2.0 license
