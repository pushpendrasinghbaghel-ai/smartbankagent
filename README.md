# SmartBankAgent

An open-source, **multi-agent banking demo** for AI observability (Arize) and general observability (Dynatrace).
All data is synthetic. Not a real banking product and not for production use.

- Multi-agent: supervisor/router, Statement, Transfer, Fraud/Risk and General agents, with tools served over MCP
- Instrumented with **OpenTelemetry** and **OpenInference**; no vendor SDK in app code
- One OTel Collector fans out to Arize AX and/or Dynatrace

Design and roadmap: [docs/PLAN.md](docs/PLAN.md). Status: **Phase 0 (telemetry plumbing)**.

## Run the app locally (no Docker)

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
