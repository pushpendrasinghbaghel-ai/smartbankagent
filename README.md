# SmartBankAgent

An open-source, **multi-agent banking demo** for AI observability (Arize) and general observability (Dynatrace).
All data is synthetic. Not a real banking product and not for production use.

- Multi-agent: supervisor/router, Statement, Transfer, Fraud/Risk and General agents, with tools served over MCP
- Instrumented with **OpenTelemetry** and **OpenInference**; no vendor SDK in app code
- One OTel Collector fans out to Arize AX and/or Dynatrace

Design and roadmap: [docs/PLAN.md](docs/PLAN.md). Demo script: [docs/DEMO.md](docs/DEMO.md).

## Quick start: Linux with Docker

The whole stack (UI, agent API, MCP server, core banking, fraud check, OpenTelemetry Collector) runs in containers.
You do not need Python or Node on the host.

**Prerequisites:** Docker Engine 24+ with the Compose v2 plugin (`docker compose version`), git, about 4 GB of free disk,
and outbound HTTPS (image pulls, and your Arize / Dynatrace / LLM endpoints).
Install Docker: https://docs.docker.com/engine/install/ , then let your user run it: `sudo usermod -aG docker $USER` and log in again.

```bash
git clone https://github.com/<you>/smartbankagent.git && cd smartbankagent
./scripts/setup-env.sh          # asks where traces go and which LLM to use, writes .env (chmod 600)
./scripts/doctor.sh             # optional preflight: Docker, Compose, free ports, .env
docker compose up -d --build    # first build takes a few minutes
docker compose ps               # wait until everything is "healthy"
```

Open **http://localhost:5173** (chat UI) and **http://localhost:5173/#/admin** (demo controls). On a remote server, tunnel the port
(`ssh -L 5173:localhost:5173 user@server`) or set `BIND_ADDR=0.0.0.0` in `.env` (the admin API has no authentication, so only on a trusted network).

### What `setup-env.sh` configures

| Choice | Options | Variables it writes |
|---|---|---|
| Where traces go | `debug` (collector log only), `arize`, `dynatrace`, `both`, `phoenix` | `COLLECTOR_CONFIG`, `ARIZE_SPACE_ID`, `ARIZE_API_KEY`, `ARIZE_PROJECT_NAME`, `DT_OTLP_ENDPOINT`, `DT_API_TOKEN` |
| LLM for the agents | `mock` (no key, default), `azure`, `openai`, `anthropic`, `custom` (any LiteLLM model) | `SBA_LLM_MODEL`, `AZURE_API_KEY`, `AZURE_API_BASE`, `AZURE_API_VERSION`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `SBA_LLM_API_*` |
| Exposure | `127.0.0.1` (default) or `0.0.0.0` | `BIND_ADDR` |

Secrets are read without echo and never printed back (only a masked tail). Re-running keeps your previous answers as defaults and
backs up the old file. It only writes the values your choices need, so unrelated variables in your shell do not leak into `.env`.
Unattended setup (CI, provisioning): export the variables and run `./scripts/setup-env.sh --non-interactive --telemetry both --llm azure`.
Validate later with `./scripts/setup-env.sh --check`. `.env.example` documents every variable.

- **Dynatrace token scopes:** `openTelemetryTrace.ingest`, `metrics.ingest`, `logs.ingest`; the endpoint looks like `https://<env-id>.live.dynatrace.com/api/v2/otlp`.
- **Azure OpenAI / AI Foundry:** the base URL is the resource root only; the model is your *deployment name* (`azure/<deployment>`); reasoning models need a recent `AZURE_API_VERSION`.
- **Phoenix (local, OSS):** choose `phoenix`, then `docker compose --profile phoenix up -d --build`; UI on port 6006.

### Put it behind GitHub login (Dynatrace employees only)

The app itself has no authentication. To share it, run it behind HTTPS and a GitHub login that admits only users whose **primary, verified
GitHub email** is on one domain (default `dynatrace.com`). It uses [oauth2-proxy](https://oauth2-proxy.github.io/oauth2-proxy/) (GitHub provider)
behind Caddy, which gets a Let's Encrypt certificate automatically. Both are the `auth` compose profile.

1. Pick a DNS name that points at the server (for example `sba.example.com`, an A record to its public IP).
2. Create a GitHub OAuth App (GitHub > Settings > Developer settings > OAuth Apps > New): Homepage URL `https://sba.example.com`,
   Authorization callback URL `https://sba.example.com/oauth2/callback`. Copy the client ID and generate a client secret.
3. Run `./scripts/setup-env.sh`, answer **https** to "Require GitHub login" (or **http** for an IP-only host, see below), and enter the host name, client ID and secret.
   It writes `COMPOSE_PROFILES=auth`, generates the cookie secret, and forces `BIND_ADDR=127.0.0.1`.
4. Firewall / security group: allow **only TCP 80 and 443** from the internet. Do not open 5173, 8002, 4317 or 4318.
5. `docker compose up -d --build`, then open `https://sba.example.com`. You are sent to GitHub and, if your primary email matches, back to the app.

Notes:
- The check uses the *primary* email on the GitHub account and it must be *verified*. A `dynatrace.com` address that is only a secondary email does not qualify,
  and users who have not granted the `user:email` scope are refused.
- **No domain, only an IP (plain HTTP).** In `setup-env.sh` answer **http** instead of https and enter the public IP (use an Elastic IP). It writes
  `COMPOSE_PROFILES=authhttp`: oauth2-proxy listens on port 80 with no Caddy. The GitHub callback URL is `http://<ip>/oauth2/callback`; allow only TCP 80.
  The GitHub sign-in itself is still over TLS on github.com, but the session cookie and chat traffic to your server are **unencrypted**, so restrict port 80
  to known source IPs and keep real data off the box. Re-run the script and pick https once you have a DNS name.
- Everyone who gets in can use the admin page (fault injection, data reset). That is fine for a shared demo box, not for anything holding real data.
- Sessions are cookies (about 7 days). To log out visit `/oauth2/sign_out`. To admit other domains add them as a comma-separated `AUTH_EMAIL_DOMAIN`.
- **Without Docker** (Linux, macOS, Windows Git Bash): start the app (`./scripts/local.sh up`), then
  `GITHUB_OAUTH_CLIENT_ID=... GITHUB_OAUTH_CLIENT_SECRET=... ./scripts/run-auth-proxy.sh` and open `http://localhost:4180` (not 5173).
  Set the GitHub callback URL to `http://localhost:4180/oauth2/callback`. It downloads a checksum-verified oauth2-proxy into `.tools/`.
  For a shared host put your own TLS terminator in front and set `AUTH_PUBLIC_URL=https://your.host`.
- **Try it on localhost first** (any machine with Docker): use `localhost` as the host name and `https://localhost/oauth2/callback` as the GitHub callback URL.
  Caddy issues a local self-signed certificate, so the browser warns once. To see the domain check refuse you, set `AUTH_EMAIL_DOMAIN=example.com` in `.env`
  and run `docker compose up -d`; you should get "Permission Denied" after GitHub login.
- A `nip.io`-style name works for Let's Encrypt in principle, but that shared domain is often rate-limited; prefer your own DNS name.

### Day-to-day

```bash
docker compose logs -f agent-api            # follow one service (also: core-banking, banking-mcp, fraud-check, otel-collector)
docker compose down                         # stop, keep demo data
docker compose down -v                      # stop and delete the demo database
docker compose up -d --build agent-api      # rebuild one service after a code change
```

Tools run on demand from the same image (profile `tools`), with no host install:

```bash
docker compose run --rm rehearsal                       # fire the demo prompts (--act 4 = hallucination scenario)
docker compose run --rm loadgen --users 3 --duration 120 --script "slow_llm@30,clear@90"
docker compose run --rm evals run --hours 1 --real-only --limit 20     # score recent turns, log to Arize
```

Server-side Arize evaluators and tasks (`observability-assets/arize/setup_evaluators.sh`, `run_evals.sh`) use the `ax` CLI;
install and log in per the Arize docs, then follow [docs/DEMO.md](docs/DEMO.md).

### Troubleshooting

| Symptom | Fix |
|---|---|
| `permission denied ... docker.sock` | add your user to the `docker` group and log in again |
| Port already in use | `./scripts/doctor.sh` shows which; stop the other process |
| A service stays `unhealthy` | `docker compose logs <service>`; `agent-api` waits for the MCP server, which waits for core-banking and fraud-check |
| Traces missing in Arize / Dynatrace | `docker compose logs otel-collector` shows export errors (wrong key, space ID or endpoint); re-run `./scripts/setup-env.sh` then `docker compose up -d` |
| First chat reply is slow (about 30 s) | cold LLM connection; the agent warms up at start, give it a minute |

## Quick start: Linux without Docker

Same stack, running as plain processes. Useful on machines where Docker is not allowed or when you want to edit and debug the code.

**Prerequisites:** `git`, `curl`, `tar`, [uv](https://docs.astral.sh/uv/) (installs Python 3.12 for you), and Node 20+ for the chat UI (skip with `--no-ui`).
Linux x86_64 or arm64; macOS also works.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # if uv is not installed (then open a new shell)
git clone https://github.com/<you>/smartbankagent.git && cd smartbankagent
./scripts/setup-env.sh            # same questions as the Docker path; writes .env (chmod 600)
./scripts/doctor.sh --native      # optional preflight: uv, Node, curl, free ports
./scripts/local.sh up             # installs dependencies, downloads the collector, starts everything, waits until healthy
```

Open **http://localhost:5173** and **http://localhost:5173/#/admin**. `local.sh` starts, in order: OpenTelemetry Collector (a verified
`otelcol-contrib` binary downloaded into `.tools/`), core-banking, fraud-check, the MCP server, agent-api and the UI (Vite).
Backend services listen on `127.0.0.1` (the UI follows `BIND_ADDR`). PIDs and logs live in `.run/`.

```bash
./scripts/local.sh status            # what is running (a collector you started yourself shows as "external")
./scripts/local.sh logs agent-api    # tail one service; no argument tails all
./scripts/local.sh restart agent-api # after changing code or .env
./scripts/local.sh down              # stop everything it started
./scripts/local.sh up --no-collector # you run your own collector (or none): ./scripts/run-collector.sh both
```

The tools run straight from the repo with uv. Load your `.env` first (`set -a; . ./.env; set +a`), because the evals read `ARIZE_*` and your LLM key from the environment:

```bash
uv run python scripts/demo_rehearsal.py                 # fire the demo prompts (--act 4 = hallucination scenario)
uv run sba-loadgen --users 3 --duration 120 --script "slow_llm@30,clear@90"
uv run sba-evals run --hours 1 --real-only --limit 20   # score recent turns, log to Arize
```

Server-side Arize evaluators and tasks use the `ax` CLI (`observability-assets/arize/setup_evaluators.sh`, `run_evals.sh`); see [docs/DEMO.md](docs/DEMO.md).
To run under systemd instead, create one unit per service using the command lines in `scripts/local.sh`.

## Windows (PowerShell, no Docker)

Prereqs: [uv](https://docs.astral.sh/uv/), and the collector running (`.\scripts\run-collector.ps1`, see Phase 0 below).

```bash
uv sync --all-packages
# each in its own terminal, from the repo root:
cd services/core-banking-svc  && uv run --package sba-core-banking uvicorn core_banking.main:app --port 8000
cd services/banking-mcp-server && uv run --package sba-banking-mcp python -m banking_mcp.server        # :8001
cd services/fraud-check-svc   && uv run --package sba-fraud-check uvicorn fraud_check.main:app --port 8003
cd services/agent-api          && uv run --package sba-agent-api uvicorn agent_api.main:app --port 8002
cd services/ui && npm install && npm run dev      # chat UI at http://localhost:5173
uv run --no-project python scripts/chat_smoke.py          # statement conversation
uv run --no-project python scripts/transfer_smoke.py      # transfers with human confirmation
```

The default LLM is a deterministic **mock** (no API key). To use a real model, set `SBA_LLM_MODEL`
(any LiteLLM model string) or per-agent models in `services/agent-api/config/agents.yaml`. The model must support
function calling. Check a model first with `services/agent-api/scripts/llm_check.py`.

**Azure AI Foundry / Azure OpenAI** (tested with a `gpt-5-mini` deployment):

```powershell
setx AZURE_API_KEY "<key>"
setx AZURE_API_BASE "https://<resource>.openai.azure.com"     # resource root only
setx AZURE_API_VERSION "2025-04-01-preview"                    # reasoning models need a recent version
setx SBA_LLM_MODEL "azure/<deployment-name>"                   # the deployment name, not the model family
.\scripts\run-service.ps1 services\agent-api "uv run --package sba-agent-api uvicorn agent_api.main:app --port 8002"
```

`scripts/run-service.ps1` loads these user-level variables (plus `.env`) before starting a service. Other providers work the
same way through LiteLLM (`openai/gpt-4o`, `anthropic/...`, `bedrock/...`, `ollama/...`); per-agent models go in `agents.yaml`.

Transfers are human-in-the-loop: `POST /chat` returns `status=awaiting_confirmation` with the transfer details, and
`POST /chat/confirm {session_id, approve}` resumes the graph. Money moves only in a plain-code graph node after approval;
no LLM is given the `execute_transfer` tool. Demo data lives in `services/core-banking-svc/data/` (delete it to reset).

Trace path for one chat turn: `agent-api` (supervisor, sub-agent, LLM, TOOL spans) -> `banking-mcp-server`
-> `core-banking-svc` -> SQLite, all in a single distributed trace.

## Demo controls: fault injection and reset

Open http://localhost:5173/#/admin (or "Demo controls" in the chat header). Each scenario has a suggested message and a
note on what to look at in Arize and Dynatrace. While a scenario is active the chat shows a banner and every trace carries
`demo.scenario` / `demo.active_faults`, so healthy and degraded traffic can be compared.

| Scenario | Effect |
|---|---|
| `slow_llm` | +4 s on every LLM call (inside the LLM span) |
| `llm_rate_limit` | 65% of LLM calls fail with a simulated 429; agents retry 3x with backoff |
| `db_slow` / `db_errors` | core-banking queries take 3 s / fail 60% with HTTP 500 |
| `fraud_outage` / `fraud_slow` | fraud-check 503 (agent fails safe to MEDIUM risk) / +5 s |
| `hallucinated_amounts` | statement agent reports amounts ~12% too high (silent quality failure) |
| `token_spike` | prompt regression: ~40 extra policy paragraphs per system prompt |
| `agent_loop` | statement agent never settles; stopped by `max_steps` |
| `router_confusion` | supervisor misroutes 50% of requests |
| `prompt_injection` | no fault; shows the input guardrail |

API: `GET /admin/scenarios`, `POST /admin/scenarios/{id}/activate`, `POST /admin/faults` (custom), `POST /admin/faults/clear`,
`POST /admin/reset-demo` (re-seeds balances and history, clears faults). Set `SBA_ADMIN_ENABLED=false` to disable.
`python scripts/fault_smoke.py` runs every scenario and prints what a user would experience.

## Live demo and evals

- [docs/DEMO.md](docs/DEMO.md): a 20-minute demo script with the exact prompts to type, what to show in Arize and Dynatrace, and how to run and read the evals.
- `observability-assets/arize/setup_evaluators.sh` registers the judges and per-turn tasks in your Arize space; `run_evals.sh` runs them.
- `evals/` (`sba-evals`) is the offline runner: it scores recent turns with code checks and LLM judges and logs the results back to Arize.
- `scripts/demo_rehearsal.py` fires the demo prompts so you can rehearse or pre-warm.

## Load generator

```bash
uv run --package sba-loadgen sba-loadgen --reset --users 5 --duration 600 --reset-every 120 \
    --script "slow_llm@120,clear@300"        # healthy -> degraded -> recovered timeline
uv run --package sba-loadgen sba-loadgen --list           # personas; tune with --mix transferor=60,spender=40
```

Virtual users play personas (balance checker, spender, transferor with approve/reject/abandon, chatter, attacker, annoyed)
with random think time and thumbs feedback. Every trace is tagged `channel=loadgen`, so you can filter synthetic traffic
from manual clicks. `--script` names are scenario ids from the admin API plus `clear` and `reset`. A final report shows
per-persona latency percentiles, outcomes and the fault timeline. Faults are always cleared when a run ends.

## Phase 0: hello trace

1. Check the spans locally (no collector, no credentials):

   ```bash
   uv run --no-project --with-requirements scripts/requirements.txt python scripts/hello_trace.py --console
   ```

2. Verify wiring through the collector:

   ```bash
   cp .env.example .env            # COLLECTOR_CONFIG=debug by default
   docker compose up -d
   uv run --no-project --with-requirements scripts/requirements.txt python scripts/hello_trace.py
   docker compose logs otel-collector     # spans should be printed
   ```

3. Send to vendors: fill the credentials in `.env`, set `COLLECTOR_CONFIG` to `arize`, `dynatrace` or `both`
   (or `phoenix` with `--profile phoenix`), then `docker compose up -d --force-recreate` and rerun the script.

Dynatrace token scopes: `openTelemetryTrace.ingest`, `metrics.ingest`, `logs.ingest`.

## Phase 0 checklist

- [x] Repo skeleton, Apache-2.0 license, compose, collector profiles
- [x] Hello trace with OpenInference span kinds (AGENT, LLM, TOOL, GUARDRAIL)
- [x] Hello trace renders in Arize AX via the collector (spans, kinds, sessions, token counts)
- [ ] Add graph attributes so Arize draws the supervisor to sub-agent graph
- [x] Hello trace renders in Dynatrace with the `gen_ai.*` mapping working (verified via DQL); mapping lives in
      `telemetry/otel-collector/config.*.yaml`
- [x] Arize AX OTLP headers and project routing (`model_id`) confirmed working

## License

Apache-2.0
