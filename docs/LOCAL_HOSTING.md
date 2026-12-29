# Local hosting on a Mac

Run the judge workspace on an Apple Silicon Mac with
[OrbStack](https://orbstack.dev) and share it through a free tunnel. The image
builds natively for ARM64. Nothing here calls a paid API.

## Start it

Install OrbStack (`brew install orbstack`), open it once, then from the
repository root:

```sh
docker compose up --build --detach --wait
```

`--wait` returns when the container is healthy and fails if it does not get
there. Leave off `--detach --wait` to watch the logs instead.

OrbStack is free for personal, non-commercial use. Check its
[licensing page](https://docs.orbstack.dev/licensing) if that may not be you.

## Check it

```sh
curl -fsS http://127.0.0.1:8080/health     # {"status":"ok"}
open http://127.0.0.1:8080/                # the workspace, marked "Deterministic stub mode"
python3 scripts/smoke_check.py             # exits 0 only if every check passes
```

The smoke check covers `/health`, the workspace page, a stub run with its saved
trace, and a run with three false claims that must all be rejected. If the Mac
has no `python3`, use the container's:

```sh
docker compose exec -T app python - < scripts/smoke_check.py
```

## Keep these two settings

| Setting | Value | Why |
|---|---|---|
| `LLM_PROVIDER` | `stub` | Runs are deterministic and free |
| `RUN_API_TOKEN` | not set | Browser forms cannot send it, so every judge would get a 401 |

`compose.yaml` fixes the first and omits the second. It does not read your shell
or a `.env` file for either, so a provider key on your Mac never reaches the
container. The smoke check fails if either setting is wrong.

## Traces

The 50 most recent traces are stored in SQLite at `/data/traces.db`, on the
`traces` volume. To see one survive a new container, copy a trace ID from the
smoke check output:

```sh
docker compose down && docker compose up --detach --wait
curl -fsS http://127.0.0.1:8080/traces/TRACE_ID
```

`docker compose down --volumes` deletes them. Only traces are stored, not the
reports themselves.

## Share it with judges, Jan 1–8

The app listens only on the Mac itself, so run the tunnel on the Mac too.
Anyone with the link can use the workspace and read `/traces`. Everything there
is synthetic, but judges should not type private text into it.

### Tailscale Funnel (recommended)

The address stays the same all week, on a free Tailscale account.

```sh
tailscale funnel --bg 8080
tailscale funnel status      # shows the https://<machine>.<tailnet>.ts.net address
```

The first run may ask you to approve Funnel and HTTPS for your account. If the
`tailscale` command is missing, turn on the command line tool in the Tailscale
app's settings. Stop sharing with `tailscale funnel reset`.

### Cloudflare quick tunnel (backup)

No account needed, but the address changes every time it starts, and Cloudflare
offers it for testing with no uptime guarantee.

```sh
brew install cloudflared
cloudflared tunnel --url http://127.0.0.1:8080
```

### Before sending the link

1. Run the smoke check through the public address:
   `python3 scripts/smoke_check.py https://YOUR-ADDRESS`
2. Open the link on a phone with Wi-Fi turned off.
3. Keep the Mac awake: plug it in, leave the lid open and run `caffeinate -s`.
   The link stops working while the Mac sleeps.
4. Set OrbStack and Tailscale to open at login. The container restarts by
   itself once OrbStack is running.

## Limits and troubleshooting

- **"Incident run capacity reached" (429):** all judges share 15 runs per minute
  and two at a time. Wait a minute. The smoke check uses two runs.
- **Port 8080 is in use:** change the first `8080` under `ports` in
  `compose.yaml`, then use the new port for the smoke check and tunnel.
- **Marked unhealthy:** run `docker compose ps` and `docker compose logs app`.
  Docker restarts a container that exits, but not one that is only unhealthy;
  use `docker compose restart app` for that.
- **After pulling new code:** run the start command again to rebuild.
