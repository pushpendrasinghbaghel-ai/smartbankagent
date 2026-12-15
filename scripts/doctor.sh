#!/usr/bin/env bash
# Preflight for running SmartBankAgent on Linux: checks the tools, free ports and your .env.
#   ./scripts/doctor.sh             Docker mode: Docker, Compose
#   ./scripts/doctor.sh --native    no-Docker mode: uv, Node, curl (then use ./scripts/local.sh up)
cd "$(dirname "${BASH_SOURCE[0]}")/.."
fail=0
MODE=docker; [ "${1:-}" = "--native" ] && MODE=native
ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; fail=1; }

if [ "$MODE" = native ]; then
  echo "Tools (no-Docker mode)"
  if command -v uv >/dev/null 2>&1; then ok "uv $(uv --version | awk '{print $2}')"; else bad "uv not found: curl -LsSf https://astral.sh/uv/install.sh | sh"; fi
  if command -v node >/dev/null 2>&1; then
    nv="$(node --version | sed 's/v//; s/\..*//')"; if [ "$nv" -ge 20 ] 2>/dev/null; then ok "node $(node --version)"; else bad "Node 20+ needed for the UI (found $(node --version)); or run with --no-ui"; fi
  else bad "node not found (needed for the UI; install Node 20+ from https://nodejs.org, or run local.sh with --no-ui)"; fi
  command -v curl >/dev/null 2>&1 && ok "curl" || bad "curl not found"
  command -v tar >/dev/null 2>&1 && ok "tar (collector download)" || bad "tar not found"
  case "$(uname -m)" in x86_64|amd64|aarch64|arm64) ok "cpu $(uname -m)" ;; *) bad "unsupported CPU $(uname -m) for the collector binary" ;; esac
else
  echo "Docker"
  if ! command -v docker >/dev/null 2>&1; then bad "docker not found. Install Docker Engine: https://docs.docker.com/engine/install/"
  else
    ok "docker $(docker --version 2>/dev/null | sed 's/Docker version //; s/,.*//')"
    if docker info >/dev/null 2>&1; then ok "daemon reachable"
    else bad "cannot talk to the Docker daemon (is it running? are you in the 'docker' group: sudo usermod -aG docker \$USER, then log out and in)"; fi
    if docker compose version >/dev/null 2>&1; then ok "docker compose $(docker compose version --short 2>/dev/null)"
    else bad "Docker Compose v2 plugin missing (https://docs.docker.com/compose/install/linux/)"; fi
  fi
fi

echo "Ports"
if [ "$MODE" = native ]; then PORTS="5173 8000 8001 8002 8003 4317 4318"; else PORTS="5173 8002 4317 4318"; fi
for p in $PORTS; do
  if command -v ss >/dev/null 2>&1; then ss -ltn "sport = :$p" 2>/dev/null | grep -q LISTEN && busy=1 || busy=0
  else (exec 3<>"/dev/tcp/127.0.0.1/$p") 2>/dev/null && busy=1 || busy=0; fi
  if [ "$busy" = 1 ]; then bad "port $p is already in use (running stack? ./scripts/local.sh down or docker compose down)"; else ok "port $p free"; fi
done

echo "Environment"
if [ -f .env ]; then
  if ./scripts/setup-env.sh --check >/tmp/sba-env-check.$$ 2>&1; then ok ".env is complete"; sed 's/^/         /' /tmp/sba-env-check.$$ | tail -n +2
  else bad ".env is incomplete:"; sed 's/^/         /' /tmp/sba-env-check.$$; fi
  rm -f /tmp/sba-env-check.$$
  [ "$(stat -c %a .env 2>/dev/null)" = "600" ] || warn ".env permissions are not 600 (chmod 600 .env)"
else bad ".env not found. Run ./scripts/setup-env.sh"; fi

echo
if [ "$fail" = 0 ]; then [ "$MODE" = native ] && echo "Ready: ./scripts/local.sh up" || echo "Ready: docker compose up -d --build"; else echo "Fix the FAIL items above, then re-run."; fi
exit "$fail"
