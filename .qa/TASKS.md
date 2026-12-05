# Remediation tasks

| Batch | Owner | Completion criteria |
| --- | --- | --- |
| Checkout and baseline | Technical lead | Inspect HEAD and status, isolate remediation, run existing regression tests, and record targeted evidence for the three P0 findings. |
| Verification boundary | Technical lead | Implement strict claim schemas, citation-scoped fact verification, deterministic claim text, and a verified final postmortem. |
| Reliability and abuse protection | Technical lead | Address malformed inference, missing telemetry, application-level endpoint protection, tool selection, and other high-impact findings. |
| Independent validation | Independent testing agent | Run deterministic regression, integration, reliability, and adversarial cases against the changes and review the P0 verification boundary. |
| Submission readiness | Technical lead | Update submission documentation, preserve historical results, and make a GO, CONDITIONAL GO, or NO-GO decision from execution evidence. |

The Task Manager maintains this register and [CHECKPOINT.md](CHECKPOINT.md). Deterministic stub inference is used first. Paid inference, external deployment, merges to `main`, and Devpost submission require authorization.
