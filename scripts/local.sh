#!/usr/bin/env bash
# Runs the whole SmartBankAgent stack natively (no Docker): collector, core-banking, fraud-check, MCP server, agent-api, UI.
#   ./scripts/local.sh up            start everything in the background and wait until it is healthy
#   ./scripts/local.sh status        what is running
#   ./scripts/local.sh logs [svc]    tail logs (svc: collector core-banking fraud-check banking-mcp agent-api ui)
#   ./scripts/local.sh down          stop everything this script started
#   ./scripts/local.sh restart [svc] restart one service or all
# Options: --no-collector (you run your own), --no-ui, --env-file PATH.   Needs: uv, node 20+ (UI only), curl, bash.
# State lives in .run/ (pids and logs). Configuration comes from .env (./scripts/setup-env.sh).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

ENV_FILE="${ENV_FILE:-.env}"; WITH_COLLECTOR=1; WITH_UI=1; CMD="${1:-help}"; shift || true
ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --no-collector) WITH_COLLECTOR=0 ;;
    --no-ui) WITH_UI=0 ;;
    --env-file) ENV_FILE="${2:?}"; shift ;;
    *) ARGS+=("$1") ;;
  esac; shift
done

RUN=.run; mkdir -p "$RUN"
SERVICES=(collector core-banking fraud-check banking-mcp agent-api ui)
port_of() { case "$1" in collector) echo 4317;; core-banking) echo 8000;; fraud-check) echo 8003;; banking-mcp) echo 8001;; agent-api) echo 8002;; ui) echo 5173;; esac; }

# venv bin dir differs on Windows (Git Bash) only; keep the script testable there
vbin() { [ -d .venv/bin ] && echo .venv/bin || echo .venv/Scripts; }

load_env() {
  if [ -f "$ENV_FILE" ]; then set -a; . "$ENV_FILE"; set +a
  else echo "note: $ENV_FILE not found, using defaults (mock LLM, collector profile 'debug'). Run ./scripts/setup-env.sh to configure." >&2; fi
}

listening() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && { exec 3>&-; return 0; } || return 1; }
pid_of() { cat "$RUN/$1.pid" 2>/dev/null; }
alive() { local p; p="$(pid_of "$1")"; [ -n "$p" ] && kill -0 "$p" 2>/dev/null; }

wait_ready() {  # name timeout
  local n="$1" t="${2:-90}" i=0 port; port="$(port_of "$n")"
  while [ "$i" -lt "$t" ]; do
    alive "$n" || { echo "  FAILED: $n exited. Last log lines:" >&2; tail -n 15 "$RUN/$n.log" >&2; return 1; }
    case "$n" in
      core-banking|fraud-check|agent-api) curl -fsS -m 2 "http://127.0.0.1:$port/healthz" >/dev/null 2>&1 && return 0 ;;
      *) listening "$port" && return 0 ;;
    esac
    sleep 1; i=$((i+1))
  done
  echo "  TIMEOUT waiting for $n (see $RUN/$n.log)" >&2; return 1
}

start_one() {  # name cmd...
  local n="$1"; shift
  if alive "$n"; then echo "  $n already running (pid $(pid_of "$n"))"; return 0; fi
  if listening "$(port_of "$n")"; then echo "  port $(port_of "$n") is already in use by something else; stop it first" >&2; return 1; fi
  : > "$RUN/$n.log"
  nohup "$@" >> "$RUN/$n.log" 2>&1 &
  echo $! > "$RUN/$n.pid"
  printf '  %-13s starting (pid %s, port %s)...' "$n" "$!" "$(port_of "$n")"
  if wait_ready "$n" "${READY_TIMEOUT:-90}"; then echo " ready"; else return 1; fi
}

stop_one() {
  local n="$1" p; p="$(pid_of "$n")"
  [ -n "$p" ] || return 0
  if kill -0 "$p" 2>/dev/null; then
    kill "$p" 2>/dev/null; for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$p" 2>/dev/null || break; sleep 0.5; done
    kill -0 "$p" 2>/dev/null && kill -9 "$p" 2>/dev/null
    echo "  stopped $n"
  fi
  rm -f "$RUN/$n.pid"
}

prereqs() {
  command -v uv >/dev/null || { echo "uv not found. Install: curl -LsSf https://astral.sh/uv/install.sh | sh" >&2; return 1; }
  command -v curl >/dev/null || { echo "curl not found" >&2; return 1; }
  if [ "$WITH_UI" = 1 ]; then command -v node >/dev/null && command -v npm >/dev/null || { echo "node/npm not found (needed for the UI; use --no-ui to skip). Install Node 20+: https://nodejs.org" >&2; return 1; }; fi
}

up_one() {
  case "$1" in
    collector)    if [ "$WITH_COLLECTOR" = 1 ]; then start_one collector ./scripts/run-collector.sh; fi ;;
    core-banking) start_one core-banking "$(vbin)/uvicorn" core_banking.main:app --host 127.0.0.1 --port 8000 --log-level warning ;;
    fraud-check)  start_one fraud-check "$(vbin)/uvicorn" fraud_check.main:app --host 127.0.0.1 --port 8003 --log-level warning ;;
    banking-mcp)  start_one banking-mcp "$(vbin)/python" -W ignore -m banking_mcp.server ;;
    agent-api)    READY_TIMEOUT=150 start_one agent-api "$(vbin)/uvicorn" agent_api.main:app --host 127.0.0.1 --port 8002 --log-level info ;;
    ui)           if [ "$WITH_UI" = 1 ]; then (cd services/ui && start_one_ui); fi ;;
  esac
}
# The UI runs from its own directory but pid/log files live in the repo's .run/
start_one_ui() {
  RUN="$OLDPWD/$RUN"
  start_one ui node node_modules/vite/bin/vite.js --host "${BIND_ADDR:-127.0.0.1}" --port 5173 --strictPort
}

cmd_up() {
  prereqs || exit 1
  load_env
  echo "Installing Python dependencies (uv sync)..."
  uv sync --frozen --all-packages >"$RUN/uv-sync.log" 2>&1 || { tail -n 20 "$RUN/uv-sync.log" >&2; echo "uv sync failed" >&2; exit 1; }
  if [ "$WITH_UI" = 1 ] && [ ! -d services/ui/node_modules ]; then
    echo "Installing UI dependencies (npm ci)..."; (cd services/ui && npm ci >"../../$RUN/npm.log" 2>&1) || { tail -n 20 "$RUN/npm.log" >&2; exit 1; }
  fi
  echo "Starting services:"
  for s in "${SERVICES[@]}"; do up_one "$s" || { echo "Startup failed at $s. Stopping what was started." >&2; cmd_down; exit 1; }; done
  echo
  [ "$WITH_UI" = 1 ] && echo "Chat UI:     http://localhost:5173        Demo controls: http://localhost:5173/#/admin"
  echo "Agent API:   http://127.0.0.1:8002/healthz   Logs: ./scripts/local.sh logs [service]"
}

cmd_down() { for ((i=${#SERVICES[@]}-1; i>=0; i--)); do stop_one "${SERVICES[$i]}"; done; echo "all stopped"; }

cmd_status() {
  printf '%-14s %-9s %s\n' SERVICE STATE PORT
  for s in "${SERVICES[@]}"; do
    if alive "$s"; then st="running"; elif listening "$(port_of "$s")"; then st="external"; else st="stopped"; fi
    printf '%-14s %-9s %s\n' "$s" "$st" "$(port_of "$s")"
  done
}

cmd_logs() { if [ "${#ARGS[@]}" -gt 0 ]; then tail -n 50 -f "$RUN/${ARGS[0]}.log"; else tail -n 20 -f "$RUN"/*.log; fi; }

case "$CMD" in
  up|start) cmd_up ;;
  down|stop) cmd_down ;;
  status) cmd_status ;;
  logs) cmd_logs ;;
  restart)
    load_env
    if [ "${#ARGS[@]}" -gt 0 ]; then for s in "${ARGS[@]}"; do stop_one "$s"; up_one "$s"; done; else cmd_down; cmd_up; fi ;;
  *) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; [ "$CMD" = help ] || exit 2 ;;
esac
