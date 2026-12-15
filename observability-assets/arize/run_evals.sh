#!/usr/bin/env bash
# Runs every "SBA ..." evaluation task in Arize over recent turns and waits for the result.
#   SPACE=<space name or id> MINUTES=120 MAX=100 ./run_evals.sh
set -uo pipefail
: "${SPACE:?set SPACE}"
MINUTES="${MINUTES:-120}"; MAX="${MAX:-100}"
START=$(date -u -d "-${MINUTES} minutes" +%Y-%m-%dT%H:%M:%S 2>/dev/null || date -u -v-"${MINUTES}"M +%Y-%m-%dT%H:%M:%S)
END=$(date -u -d "+5 minutes" +%Y-%m-%dT%H:%M:%S 2>/dev/null || date -u -v+5M +%Y-%m-%dT%H:%M:%S)
ax tasks list --space "$SPACE" -o json 2>/dev/null | grep -E '^\s+"(id|name)":' | paste - - |
  sed -n 's/.*"id": *"\([^"]*\)".*"name": *"\(SBA [^"]*(backfill)\)".*/\1|\2/p' |
while IFS='|' read -r id name; do
  printf '%-34s ' "$name"
  out=$(ax tasks trigger-run "$id" --data-start-time "$START" --data-end-time "$END" --max-spans "$MAX" --override-evaluations --wait -o json 2>&1)
  if echo "$out" | grep -q "No data found"; then echo "no matching turns in window"
  else echo "$out" | grep -E '"(status|num_successes|num_errors)"' | tr -d ' \n"' ; echo; fi
done
