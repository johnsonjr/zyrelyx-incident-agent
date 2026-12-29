# Hosting record

## v2: free local hosting (current)

Judges reach v2 through a Docker Compose stack on a Mac, shared by a free tunnel.
There is no cloud project, API key or bill. Setup, sharing and troubleshooting
are in [docs/LOCAL_HOSTING.md](../docs/LOCAL_HOSTING.md).

```sh
docker compose up --build --detach --wait
python3 scripts/smoke_check.py
```

The Compose stack always runs the deterministic stub and needs no login. It includes
the judge workspace with claimed vs. observed values, counterfactual notes on
rejected claims, adaptive tool routing, and traces and run limits that survive
restarts. The versioned `s05` suite (`--suite v2`) runs from the repository, not
the container.

| Check | Where | Result |
|---|---|---|
| Compose stack becomes healthy | Linux AMD64, and CI on every pull request update | Pass |
| Smoke check: health, stub badge, a run with its saved trace, three false claims rejected | Same | 4 of 4 |
| Trace still served after the container is replaced | Same | Pass |
| ARM64 image builds and the app loads | CI, under emulation | Pass |
| OrbStack on a real Mac, and the public tunnel | | **Not tested yet** |

Before sharing the tunnel address, run the smoke check against it from another
network, as the guide describes.

## v1: Google Cloud Run (retired)

v1 was deployed to Cloud Run in `us-central1` on Dec 5, 2026, from `main` commit
`ea4b3b1`, with the deterministic stub, 1 vCPU, 512 MiB and at most one instance.

**It no longer responds.** On Dec 29, 2026, at around 01:05 UTC, all 11
requests over about a minute returned HTTP 503 or 500. Its address has been removed from the docs,
and nothing in v2 depends on it.

These checks were made from a fresh session on Dec 5, 2026, at about 23:30 EST:

| Check | Result |
|---|---|
| `GET /` | 200 |
| `GET /health` | ok |
| `POST /run` (base alert) | 200 in 0.48s, 9 cited claims shipped, 3 rejected |
| `GET /traces` | listed the run's trace (16 spans) |
| `GET /traces/{trace_id}` | 200 |

One rejected claim was the planted TLS decoy. The draft said the certificate had
expired, but the cited evidence is a warning that it **expires in 29 days**.
