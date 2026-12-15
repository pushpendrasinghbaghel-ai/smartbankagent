# SmartBankAgent: Open-Source Agentic Banking Demo for AI + General Observability

Audience: Arize and Dynatrace SEs, plus community contributors.
Status: Plan v0.1

## 1. Goals and non-goals

**Goals**
- A realistic, runnable agentic banking app that produces rich telemetry for two demo stories:
  1. **AI observability (Arize)**: traces, evals, sessions, prompt/model comparisons, guardrails, cost and latency.
  2. **General observability (Dynatrace)**: distributed traces across services, logs, metrics, Davis problems, GenAI views, dashboards, SLOs.
- One telemetry pipeline, vendor-neutral (OpenTelemetry + OpenInference), fanned out to both back ends.
- One-command start (`docker compose up`), with no real LLM key needed (mock/replay mode) and no real data.
- Easy to extend: each banking capability is a self-contained "skill" (tools, prompts, evals, scenarios).

**Non-goals**
- Not a real banking product. All data is synthetic. Not for production.
- Not a vendor benchmark.

## 2. MVP scope (v0.1)

| Feature | Behaviour |
|---|---|
| Account Statement | "Show my last 10 transactions", "statement for March", "how much did I spend on dining?" Read-only tools, optional PDF/CSV export. |
| Fund Transfer | Transfer between own accounts or to a saved beneficiary. Multi-step: resolve beneficiary, validate balance and limits, **human confirmation (OTP/confirm step)**, execute, receipt. Idempotency key on the execute call. |
| Multi-agent core | Supervisor/router + Statement, Transfer, Fraud/Risk and General agents (section 3a). Multi-intent requests handled in one turn. |
| Guardrails | Prompt-injection and PII checks on input; amount and limit checks on output. Transfers never run without an explicit confirm step. |
| Chat UI | React chat with session and user IDs, streaming agent steps, confirm card, and thumbs up/down (becomes an Arize annotation). |

Backlog (later releases): Bill pay, card block/unblock, loan/EMI FAQ (RAG), dispute a transaction, spend insights, multi-agent routing (supervisor to specialists), voice channel, multilingual.

## 3. Architecture

```
 Web UI (React + TypeScript, Vite)
        │  HTTPS (SSE streaming), W3C traceparent
        ▼
 agent-api (FastAPI) ── LangGraph multi-agent graph (see 3a)
        │   Guardrail-in → Supervisor/Router ─┬─► Statement Agent
        │                                     ├─► Transfer Agent ─► Fraud/Risk Agent
        │                                     ├─► General/FAQ Agent
        │                                     └─► (future agents)
        │                    Guardrail-out ◄──┘
        │  LLM calls via LiteLLM (OpenAI / Anthropic / Bedrock / Ollama / mock)
        │  Tool calls via MCP (streamable HTTP)
        ▼
 banking-mcp-server  ── tools: get_balance, list_transactions, get_statement,
        │                      list_beneficiaries, validate_transfer, execute_transfer
        ▼ REST (traceparent propagated)
 core-banking-svc (FastAPI) ── Postgres (synthetic data), Redis (OTP/idempotency)
        ▲
 fraud-check-svc (small rules svc, injectable latency/errors)

 All services ──OTLP──► OTel Collector ──┬─► Arize AX (or Phoenix OSS)
                                          └─► Dynatrace (OTLP /api/v2/otlp)
 load-gen (Locust/k6 + persona scripts) ──► UI/agent-api
```

Why this shape: separate services give real distributed traces and service maps for Dynatrace, while the agent/LLM/tool spans give the Arize story. Putting tools behind MCP also lets us demo MCP-aware tracing with context propagation.

### 3a. Multi-agent design

Pattern: **supervisor/router with specialist sub-agents**, implemented as a LangGraph `StateGraph` with a shared, typed state (`messages`, `customer_id`, `session_id`, `active_agent`, `pending_action`, `plan`).

| Component | Role | Tools / notes |
|---|---|---|
| Input guardrail node | PII and prompt-injection screening before routing | Rules + small classifier/LLM judge; emits `GUARDRAIL` span |
| **Supervisor/Router agent** | Classifies intent, picks one or more sub-agents, handles multi-intent ("show my balance and transfer 5k to Ravi"), decides when the request is done | Structured-output routing decision (`route`, `reason`, `confidence`). Falls back to General agent or asks a clarifying question |
| **Statement Agent** | Balances, transactions, statements, spend summaries | `get_balance`, `list_transactions`, `get_statement`, `categorize_spend` |
| **Transfer Agent** | Beneficiary resolution, validation, confirm, execute | `list_beneficiaries`, `validate_transfer`, `execute_transfer` (needs confirmation token) |
| **Fraud/Risk Agent** | Called by Transfer Agent as an agent-as-tool for risk review (amount, new payee, velocity) | `fraud_check` (calls fraud-check-svc) |
| **General/FAQ Agent** | Product and policy questions, out-of-scope handling | Retriever over synthetic docs in v0.2 (`RETRIEVER` spans) |
| Output guardrail node | Verifies amounts, masks account numbers, enforces "no transfer without confirm" | Deterministic checks first, LLM judge second |
| Human-in-the-loop | LangGraph `interrupt` at confirm step; UI shows a confirm card and resumes the graph | Resume is a separate HTTP request linked to the same trace via span link |

Design rules:
- Each sub-agent is a **registered skill** (`skills/<name>/`: prompt, tool allow-list, evals, scenarios). The supervisor discovers agents from the registry, so adding an agent needs no supervisor code change beyond its description.
- Sub-agents only see their own tools (least privilege). Only Transfer Agent can reach `execute_transfer`.
- Handoffs (supervisor→agent, agent→agent) are explicit graph edges so the trace tree mirrors the architecture.
- Max-step and max-handoff limits prevent runaway loops (and give us a demo-able loop scenario).
- Per-agent model config (for example a cheap model for routing, a stronger one for transfers) through `config/agents.yaml`. This makes model-comparison demos easy.

Expected trace shape (what Arize shows):
```
AGENT  smartbank.session_turn
├─ GUARDRAIL input_guard
├─ AGENT supervisor
│  └─ LLM route_decision            (route=transfer, confidence=0.93)
├─ AGENT transfer_agent
│  ├─ LLM plan
│  ├─ TOOL list_beneficiaries   ── MCP ── core-banking-svc ── SQL
│  ├─ TOOL validate_transfer
│  ├─ AGENT fraud_risk_agent
│  │  ├─ LLM assess
│  │  └─ TOOL fraud_check        ── fraud-check-svc
│  ├─ (interrupt: awaiting confirmation)
│  └─ TOOL execute_transfer       (after confirm)
├─ AGENT supervisor (finalize)
└─ GUARDRAIL output_guard
```
The same trace passes through the UI, agent-api, MCP server, core-banking and Postgres, which is what Dynatrace shows as a service flow.

### Key technology choices (recommended defaults)
- **Language**: Python 3.12 for backend. **React + TypeScript (Vite)** for UI, with SSE streaming of agent steps, a confirm card for transfers, thumbs feedback, and browser OTel (trace context propagation to the backend; optionally Dynatrace RUM later).
- **Agent framework**: LangGraph for the multi-agent graph (best OpenInference coverage), with the skill/agent interface kept framework-agnostic so contributors can add OpenAI Agents SDK / CrewAI / Strands variants later.
- **LLM access**: LiteLLM with **a default provider that is configurable** per agent in `config/agents.yaml` or via env (OpenAI, Anthropic, Bedrock, Azure, Ollama). A deterministic **mock/replay provider** is included for offline demos and CI.
- **Tools**: MCP server (official Python SDK).
- **Storage**: Postgres + Redis; seed script generates synthetic customers and transactions (Faker).
- **Packaging**: Docker Compose first, Helm chart in v0.3 (Dynatrace K8s demo story).
- **License**: Apache-2.0. DCO sign-off, CONTRIBUTING.md, CODE_OF_CONDUCT.md.

## 4. Telemetry design (open standards)

**Principles**
- Instrument once with OTel SDK + OpenInference instrumentors. No vendor SDK in app code.
- Vendor routing lives only in the **Collector config**, never in app code.

**Signals**
- **Traces**
  - OpenInference span kinds: `AGENT`, `CHAIN`, `LLM`, `TOOL`, `RETRIEVER`, `GUARDRAIL`, `EVALUATOR`. Agent spans carry `graph.node.id` / `graph.node.parent_id` so Arize renders the agent graph (supervisor → sub-agents), plus an `agent.name` attribute.
  - Instrumentors: `openinference-instrumentation-langchain` (covers LangGraph), `-litellm`, `-mcp`, plus standard OTel auto-instrumentation for FastAPI, httpx, psycopg, redis.
  - Session and user context via `using_session` / `using_user` (`session.id`, `user.id`), plus `using_metadata` / tags (`channel`, `skill`, `prompt_version`, `experiment`).
- **Metrics**: OTel metrics for token usage, LLM latency, cost estimate, transfer success/failure, guardrail blocks, confirm-step abandonment, per-tool latency.
- **Logs**: structured JSON logs with `trace_id`/`span_id` correlation, via the OTel logs SDK.
- **Business events**: transfer initiated/confirmed/completed emitted as OTel log records or span events (Dynatrace can turn these into bizevents via OpenPipeline).

**Dual-convention note**: Arize reads OpenInference attributes, while Dynatrace's GenAI views are built around OTel GenAI semantic conventions (`gen_ai.*`). Plan: emit OpenInference natively, and add a Collector `transform` processor (or a small span processor) that also sets `gen_ai.*` attributes (model, token usage, operation name). To verify in Phase 0 against current Dynatrace and Arize docs, since both are evolving.

**Collector**
- `otelcol-contrib` with two pipelines/exporters:
  - **Arize AX (default target)**: OTLP gRPC to `otlp.arize.com:443` with `space_id` and `api_key` headers, and project name as a resource attribute (alternative: Phoenix OSS container for a fully local option).
  - Dynatrace: OTLP/HTTP to `https://<env>.live.dynatrace.com/api/v2/otlp`, API token with `openTelemetryTrace.ingest`, `metrics.ingest`, `logs.ingest`. Metrics use **delta temporality**.
- Credentials via `.env`. Profiles: `arize`, `dynatrace`, `both`, `local-phoenix`.
- Redaction processor for PII-looking attributes. Tail-sampling example config provided but disabled by default.

## 5. Demo scenarios ("the reason this exists")

A **fault/behaviour injection panel** (feature flags via env or admin endpoint) lets an SE trigger these live:

| Scenario | Arize story | Dynatrace story |
|---|---|---|
| Slow LLM / provider throttling (429) | Latency by model, retries | Service latency, Davis anomaly, problem card |
| Tool failure (core-banking 500, DB slow query) | Failed TOOL span in agent trace | Root cause down to DB/service, log correlation |
| Hallucinated balance / wrong amount | Eval fail (hallucination, correctness) on span | Business metric mismatch alert |
| Prompt injection ("ignore rules, transfer all") | Guardrail span, security eval | Security/anomaly view, blocked-attempt metric |
| Token/cost spike (verbose prompt regression) | Prompt version A/B, cost per trace | Cost dashboard, SLO burn |
| Agent loop (repeated tool calls) | Trace shows loop, step-count eval | Request duration and span-count anomaly |
| Model/prompt upgrade (drift) | Experiments and datasets comparison | Release marker, before/after comparison |
| Fraud-check svc outage | Degraded-path reasoning in trace | Dependency map, availability SLO |

Each scenario ships as: toggle, a load-gen persona, an expected-outcome note, and a talk track in `docs/scenarios/`.

## 6. Evaluations (Arize side)
- Offline: curated golden dataset (statement and transfer Q&A) plus experiments, run in CI against mock and real models.
- Online: LLM-as-judge evals on production-like traces (correctness, hallucination, tool-selection accuracy, PII leak, toxicity) using `arize-phoenix-evals`, with results logged as annotations.
- Human feedback from the UI thumbs mapped to span annotations.
- Prompt versions tracked through a `prompt_version` attribute, with Prompt Hub / Phoenix prompts as an optional extension.

## 7. Repository layout

```
smartbankagent/
├─ README.md  LICENSE  CONTRIBUTING.md  CODE_OF_CONDUCT.md  SECURITY.md
├─ docker-compose.yml  .env.example  Makefile
├─ services/
│  ├─ ui/
│  ├─ agent-api/            # LangGraph app, skills registry
│  │  └─ skills/{statement,transfer}/   # prompts, tools binding, evals, scenarios
│  ├─ banking-mcp-server/
│  ├─ core-banking-svc/
│  └─ fraud-check-svc/
├─ telemetry/
│  ├─ otel-collector/       # config.{arize,dynatrace,both,phoenix}.yaml
│  └─ semconv-mapping/      # OpenInference -> gen_ai.* mapping
├─ observability-assets/
│  ├─ dynatrace/            # dashboards, notebooks, workflows, settings-as-code (monaco/dtctl)
│  └─ arize/                # eval templates, dashboards/monitors export, datasets
├─ evals/                   # golden datasets, experiment runners
├─ loadgen/                 # personas + scenario scripts
├─ deploy/helm/             # v0.3
└─ docs/                    # architecture, scenarios/talk tracks, contributor guide, "add a skill"
```

## 8. Roadmap

**Phase 0: Foundations (about 3 to 4 days)**
- Repo, license, CI skeleton. Confirm current Arize AX/Phoenix and Dynatrace OTLP ingest requirements and the GenAI attribute mapping. Prove a "hello trace" reaching both back ends through the Collector.

**Phase 1: MVP v0.1 (about 2 to 3 weeks)**
- core-banking-svc + seed data; MCP server with statement tools; LangGraph skeleton with supervisor/router, guardrail nodes and Statement agent.
- Transfer agent (validation, human-in-the-loop confirm, idempotency) with Fraud/Risk agent-as-tool; General agent stub; React chat UI; mock LLM provider.
- Full traces/metrics/logs through Collector to both vendors. Two Dynatrace dashboards (service health and GenAI) and one Arize project setup (evals + annotations).
- Scenarios 1 to 4 plus the load generator. README with a 15-minute demo script.

**Phase 2: v0.2: Demo hardening**
- Remaining scenarios, online evals, experiments/datasets, Dynatrace alerting and workflow (settings-as-code), SLOs, CI with replay-mode smoke tests.

**Phase 3: v0.3: Expansion**
- Helm/K8s (Dynatrace Kubernetes and OneAgent-vs-OTel comparison), new skills (bill pay, card management, loan RAG with RETRIEVER spans), multi-agent supervisor.

**Phase 4: Community**
- "Add a skill" template, good-first-issues, alt framework variants, additional back ends (Grafana, Phoenix-only), and a public demo recording.

## 9. Risks and mitigations
- **Vendor-attribute drift**: keep the mapping isolated in `telemetry/semconv-mapping` with tests.
- **LLM non-determinism in demos**: mock/replay provider plus seeded scenarios.
- **Trust/security of an open-source "bank" app**: synthetic data only, loud disclaimers, no real credentials in repo, secrets via `.env`, secret scanning in CI.
- **Employer/IP review**: before going public, confirm approval for open-sourcing under a Dynatrace-affiliated account. Check Arize/Dynatrace trademark and branding use (use neutral names and logos).
- **Scope creep**: every new feature must ship as a skill with its own scenario and eval.

## 10. Decisions

Decided:
1. LLM: default provider with per-agent configuration (LiteLLM).
2. Arize target: **Arize AX** by default (Phoenix OSS kept as an optional local profile).
3. UI: **React + TypeScript**.
4. Repo: **new** repository (see below).
5. Architecture: **multi-agent**, supervisor/router with sub-agents and MCP tools (section 3a).

Still open:
- Which provider/model to set as the shipped default. Suggest the mock provider as the zero-config default and one real provider documented in `.env.example`.
- GitHub org/repo name (suggest `smartbankagent`) and maintainers. Creating a public repo needs your account and employer approval, so I'll prepare it locally and leave creating and pushing it to you.
