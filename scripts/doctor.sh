#!/usr/bin/env bash
# Preflight for running SmartBankAgent with Docker on Linux: checks Docker, Compose, free ports and your .env.
#   ./scripts/doctor.sh
cd "$(dirname "${BASH_SOURCE[0]}")/.."
fail=0
ok()   { printf '  [ok]   %s\n' "$*"; }
warn() { printf '  [warn] %s\n' "$*"; }
bad()  { printf '  [FAIL] %s\n' "$*"; fail=1; }

echo "Docker"
if ! command -v docker >/dev/null 2>&1; then bad "docker not found. Install Docker Engine: https://docs.docker.com/engine/install/"
else
  ok "docker $(docker --version 2>/dev/null | sed 's/Docker version //; s/,.*//')"
  if docker info >/dev/null 2>&1; then ok "daemon reachable"
  else bad "cannot talk to the Docker daemon (is it running? are you in the 'docker' group: sudo usermod -aG docker \$USER, then log out and in)"; fi
  if docker compose version >/dev/null 2>&1; then ok "docker compose $(docker compose version --short 2>/dev/null)"
  else bad "Docker Compose v2 plugin missing (https://docs.docker.com/compose/install/linux/)"; fi
fi

echo "Ports (published on BIND_ADDR)"
for p in 5173 8002 4317 4318; do
  if command -v ss >/dev/null 2>&1 && ss -ltn "sport = :$p" 2>/dev/null | grep -q LISTEN; then bad "port $p is already in use"; else ok "port $p free"; fi
done

echo "Environment"
if [ -f .env ]; then
  if ./scripts/setup-env.sh --check >/tmp/sba-env-check.$$ 2>&1; then ok ".env is complete"; sed 's/^/         /' /tmp/sba-env-check.$$ | tail -n +2
  else bad ".env is incomplete:"; sed 's/^/         /' /tmp/sba-env-check.$$; fi
  rm -f /tmp/sba-env-check.$$
  [ "$(stat -c %a .env 2>/dev/null)" = "600" ] || warn ".env permissions are not 600 (chmod 600 .env)"
else bad ".env not found. Run ./scripts/setup-env.sh"; fi

echo
if [ "$fail" = 0 ]; then echo "Ready: docker compose up -d --build"; else echo "Fix the FAIL items above, then re-run."; fi
exit "$fail"
