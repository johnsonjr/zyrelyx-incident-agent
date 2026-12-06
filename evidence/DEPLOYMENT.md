# Live deployment — verification record

Deployed and verified Dec 5, 2026, ~23:30 EST (fresh session, public URL).

## Service

- **Live URL:** https://zyrelyx-incident-agent-651095413251.us-central1.run.app
- **Platform:** Google Cloud Run, region `us-central1`
- **Project:** `silicon-bivouac-204111` ("My First Project")
- **Revision:** `zyrelyx-incident-agent-00001-7qx`
- **Deployed source:** GitHub `main` commit `ea4b3b1`, deployed from a clean
  clone of the public repo (github.com/johnsonjr/zyrelyx-incident-agent)

## Configuration

- 1 vCPU / 512 Mi memory, min-instances 0 (scale-to-zero), max-instances 1
- Public default: `LLM_PROVIDER=stub` — the deployment serves the
  deterministic pipeline, so anyone can run it freely; the live-LLM route
  and its measurements are documented in this repo's evidence files.
- **max-instances note (discrepancy + resolution):** the repo's committed
  `deploy.sh` passes `--max-instances 2`. The approved plan caps the public
  service at 1, so the deploy was run from the clean clone with the flag set
  to `--max-instances 1`. The committed script was deliberately left
  untouched on the frozen main; the running service is capped at 1.

## Fresh-session verification (Dec 5, 2026, ~23:30 EST)

| Check | Result |
|---|---|
| `GET /` | 200 |
| `GET /health` | ok |
| `POST /run` (base alert) | 200 in 0.48s — **9 cited claims shipped, 3 rejected** |
| `GET /traces` | lists the run's trace (16 spans) |
| `GET /traces/{trace_id}` | 200 |

The 3 rejected claims include the planted TLS-certificate decoy: the report
draft claimed the certificate had expired; the verifier rejected it because
the cited evidence is a warning that the certificate **expires in 29 days**.
The rejection — the centre of this entry — can be triggered live on the
public deployment, not just read about in the evidence files.
