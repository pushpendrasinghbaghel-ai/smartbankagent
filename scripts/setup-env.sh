#!/usr/bin/env bash
# Creates the .env that docker-compose.yml reads: telemetry destination, Arize/Dynatrace credentials, LLM provider, bind address.
#
#   ./scripts/setup-env.sh                       interactive (secrets are read silently and never printed)
#   ./scripts/setup-env.sh --non-interactive     take values from exported environment variables / an existing .env
#   ./scripts/setup-env.sh --check               validate the current .env and exit (no changes)
#
# Options:  --telemetry debug|arize|dynatrace|both|phoenix     --llm mock|azure|openai|anthropic|custom
#           --env-file PATH (default: .env)    --non-interactive | -y    --check    --help
#
# Only the values needed for the options you pick are written; unrelated variables in your environment are ignored.
# Precedence for every value: exported environment variable > value already in the env file > built-in default.
# The existing file is backed up before it is replaced, and the new one is chmod 600.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

ENV_FILE=".env"
INTERACTIVE=1
CHECK_ONLY=0
TELEMETRY=""
LLM_KIND=""

usage() { sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --non-interactive|-y) INTERACTIVE=0 ;;
    --check) CHECK_ONLY=1; INTERACTIVE=0 ;;
    --telemetry) TELEMETRY="${2:?--telemetry needs a value}"; shift ;;
    --llm) LLM_KIND="${2:?--llm needs a value}"; shift ;;
    --env-file) ENV_FILE="${2:?--env-file needs a path}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

# No terminal on stdin and no explicit choice: do not hang waiting for answers.
if [ "$INTERACTIVE" = 1 ] && [ ! -t 0 ] && [ -z "${SBA_SETUP_PIPED:-}" ]; then
  echo "stdin is not a terminal; running with --non-interactive (set SBA_SETUP_PIPED=1 to read answers from a pipe)." >&2
  INTERACTIVE=0
fi

# ---------- helpers ---------------------------------------------------------------------------------------------
declare -A CUR   # values already present in the env file
declare -A VAL   # final values

load_existing() {
  [ -f "$ENV_FILE" ] || return 0
  local line key value
  while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in ''|\#*) continue ;; esac
    key="${line%%=*}"; value="${line#*=}"
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    case "$value" in \'*\') value="${value:1:${#value}-2}" ;; \"*\") value="${value:1:${#value}-2}" ;; esac
    CUR["$key"]="$value"
  done < "$ENV_FILE"
}

# current value of KEY: exported env var, else existing file, else default
cur() { local k="$1" d="${2:-}"; if [ -n "${!k:-}" ]; then printf '%s' "${!k}"; elif [ -n "${CUR[$k]:-}" ]; then printf '%s' "${CUR[$k]}"; else printf '%s' "$d"; fi; }

mask() { local v="$1"; if [ -z "$v" ]; then printf '(not set)'; elif [ "${#v}" -le 8 ]; then printf '****'; else printf '****%s' "${v: -4}"; fi; }

# ask KEY "Prompt" [default] [secret]
ask() {
  local key="$1" prompt="$2" def="${3:-}" secret="${4:-}" current answer
  current="$(cur "$key" "$def")"
  if [ "$INTERACTIVE" = 0 ]; then VAL[$key]="$current"; return; fi
  if [ -n "$secret" ]; then
    printf '%s [%s]: ' "$prompt" "$([ -n "$current" ] && echo "keep $(mask "$current")" || echo "required")" >&2
    IFS= read -rs answer || answer=""; echo >&2
  else
    printf '%s [%s]: ' "$prompt" "$current" >&2
    IFS= read -r answer || answer=""
  fi
  VAL[$key]="${answer:-$current}"
}

# choose KEY "Prompt" default opt1 opt2 ...
choose() {
  local key="$1" prompt="$2" def="$3"; shift 3
  local current answer opt
  current="$(cur "$key" "$def")"
  if [ "$INTERACTIVE" = 1 ]; then
    printf '%s (%s) [%s]: ' "$prompt" "$(IFS='|'; echo "$*")" "$current" >&2
    IFS= read -r answer || answer=""
    current="${answer:-$current}"
  fi
  for opt in "$@"; do [ "$opt" = "$current" ] && { VAL[$key]="$current"; return; }; done
  echo "invalid value '$current' for $key (allowed: $*)" >&2; exit 2
}

ERRORS=()
need() { [ -n "${VAL[$1]:-}" ] || ERRORS+=("$1 is required for $2"); }

# ---------- gather ------------------------------------------------------------------------------------------------
load_existing

if [ "$CHECK_ONLY" = 1 ] && [ ! -f "$ENV_FILE" ]; then echo "$ENV_FILE does not exist; run ./scripts/setup-env.sh" >&2; exit 1; fi

[ "$INTERACTIVE" = 1 ] && {
  echo "SmartBankAgent environment setup -> $ENV_FILE"
  echo "Press Enter to keep the value in [brackets]. Secrets are not echoed."; echo
}

# 1) where do traces go?
[ -n "$TELEMETRY" ] && export COLLECTOR_CONFIG="$TELEMETRY"
choose COLLECTOR_CONFIG "Send traces to" "debug" debug arize dynatrace both phoenix
tel="${VAL[COLLECTOR_CONFIG]}"

if [ "$tel" = arize ] || [ "$tel" = both ]; then
  ask ARIZE_SPACE_ID "Arize space ID (Arize UI > Settings > Space; looks like U3BhY2U6...)"
  ask ARIZE_API_KEY "Arize API key" "" secret
  ask ARIZE_PROJECT_NAME "Arize project name" "smartbankagent"
  ask ARIZE_PROJECT_VERSION "Arize project version" "0.1.0"
  need ARIZE_SPACE_ID "COLLECTOR_CONFIG=$tel"; need ARIZE_API_KEY "COLLECTOR_CONFIG=$tel"
else
  # Not selected: keep only what the user previously stored in the file; never pull unrelated secrets in from the environment.
  for k in ARIZE_SPACE_ID ARIZE_API_KEY ARIZE_PROJECT_NAME ARIZE_PROJECT_VERSION; do VAL[$k]="${CUR[$k]:-}"; done
  [ -z "${VAL[ARIZE_PROJECT_NAME]}" ] && VAL[ARIZE_PROJECT_NAME]="smartbankagent"
  [ -z "${VAL[ARIZE_PROJECT_VERSION]}" ] && VAL[ARIZE_PROJECT_VERSION]="0.1.0"
fi

if [ "$tel" = dynatrace ] || [ "$tel" = both ]; then
  ask DT_OTLP_ENDPOINT "Dynatrace OTLP endpoint (https://<env-id>.live.dynatrace.com/api/v2/otlp)"
  ask DT_API_TOKEN "Dynatrace API token (scopes: openTelemetryTrace.ingest, metrics.ingest, logs.ingest)" "" secret
  need DT_OTLP_ENDPOINT "COLLECTOR_CONFIG=$tel"; need DT_API_TOKEN "COLLECTOR_CONFIG=$tel"
  case "${VAL[DT_OTLP_ENDPOINT]}" in https://*|"") ;; *) ERRORS+=("DT_OTLP_ENDPOINT must start with https://") ;; esac
else
  for k in DT_OTLP_ENDPOINT DT_API_TOKEN; do VAL[$k]="${CUR[$k]:-}"; done
fi

# 2) which LLM do the agents use?
if [ -z "$LLM_KIND" ]; then
  if [ -n "$(cur AZURE_API_KEY)" ]; then LLM_KIND=azure
  elif [ -n "$(cur OPENAI_API_KEY)" ]; then LLM_KIND=openai
  elif [ -n "$(cur ANTHROPIC_API_KEY)" ]; then LLM_KIND=anthropic
  elif [ -n "$(cur SBA_LLM_MODEL)" ]; then LLM_KIND=custom
  else LLM_KIND=mock; fi
fi
VAL[_LLM_KIND]="$LLM_KIND"
choose _LLM_KIND "LLM for the agents (mock = no API key, deterministic)" "$LLM_KIND" mock azure openai anthropic custom

for k in SBA_LLM_MODEL SBA_LLM_API_BASE SBA_LLM_API_KEY SBA_LLM_API_VERSION AZURE_API_KEY AZURE_API_BASE AZURE_API_VERSION OPENAI_API_KEY ANTHROPIC_API_KEY; do VAL[$k]=""; done
case "${VAL[_LLM_KIND]}" in
  mock) ;;
  azure)
    ask AZURE_API_KEY "Azure OpenAI / AI Foundry API key" "" secret
    ask AZURE_API_BASE "Azure resource URL, root only (https://<resource>.openai.azure.com)"
    ask AZURE_API_VERSION "Azure API version" "2025-04-01-preview"
    dep="$(cur _AZURE_DEPLOYMENT "$(cur SBA_LLM_MODEL "")")"; dep="${dep#azure/}"
    if [ "$INTERACTIVE" = 1 ]; then printf 'Azure deployment name (not the model family) [%s]: ' "${dep:-gpt-5-mini}" >&2; IFS= read -r ans || ans=""; dep="${ans:-${dep:-gpt-5-mini}}"; else dep="${dep:-gpt-5-mini}"; fi
    VAL[SBA_LLM_MODEL]="azure/$dep"
    need AZURE_API_KEY "the Azure LLM"; need AZURE_API_BASE "the Azure LLM"
    case "${VAL[AZURE_API_BASE]}" in */openai/*|*/openai) ERRORS+=("AZURE_API_BASE must be the resource root only (no /openai/... path)") ;; esac
    case "${VAL[AZURE_API_BASE]}" in https://*|"") ;; *) ERRORS+=("AZURE_API_BASE must start with https://") ;; esac
    VAL[AZURE_API_BASE]="${VAL[AZURE_API_BASE]%/}" ;;
  openai)
    ask OPENAI_API_KEY "OpenAI API key" "" secret
    ask SBA_LLM_MODEL "Model (LiteLLM name; must support function calling)" "openai/gpt-4o-mini"
    need OPENAI_API_KEY "the OpenAI LLM" ;;
  anthropic)
    ask ANTHROPIC_API_KEY "Anthropic API key" "" secret
    ask SBA_LLM_MODEL "Model (LiteLLM name)" "anthropic/claude-sonnet-4-5"
    need ANTHROPIC_API_KEY "the Anthropic LLM" ;;
  custom)
    ask SBA_LLM_MODEL "LiteLLM model string (e.g. ollama/llama3.1, bedrock/...)"
    ask SBA_LLM_API_BASE "API base URL (blank if the provider needs none)"
    ask SBA_LLM_API_KEY "API key (blank if none)" "" secret
    need SBA_LLM_MODEL "a custom LLM" ;;
esac

# 3) network exposure
ask BIND_ADDR "Bind address for published ports (127.0.0.1 = this machine only, 0.0.0.0 = all interfaces)" "127.0.0.1"
ask DEPLOYMENT_ENVIRONMENT "deployment.environment resource attribute" "demo"

# 4) access control: HTTPS + GitHub login in front of the UI (the app itself has no authentication)
auth_def="no"
case ",${CUR[COMPOSE_PROFILES]:-}," in *,auth,*) auth_def="https" ;; *,authhttp,*) auth_def="http" ;; esac
echo "GitHub login: 'https' needs a DNS name (Caddy gets a certificate); 'http' works with just an IP but is unencrypted." >&2
choose _AUTH "Require GitHub login (only users whose primary GitHub email is on the allowed domain)" "$auth_def" no https http
if [ "${VAL[_AUTH]}" != no ]; then
  if [ "${VAL[_AUTH]}" = https ]; then
    ask PUBLIC_HOSTNAME "Public DNS name users will open, no https:// (must point at this server)"
  else
    ask PUBLIC_HOSTNAME "Public IP or name users will open, no http:// (use an Elastic IP so it never changes)"
  fi
  ask GITHUB_OAUTH_CLIENT_ID "GitHub OAuth App client ID"
  ask GITHUB_OAUTH_CLIENT_SECRET "GitHub OAuth App client secret" "" secret
  ask AUTH_EMAIL_DOMAIN "Allowed email domain" "dynatrace.com"
  VAL[OAUTH2_COOKIE_SECRET]="$(cur OAUTH2_COOKIE_SECRET "")"
  [ -z "${VAL[OAUTH2_COOKIE_SECRET]}" ] && VAL[OAUTH2_COOKIE_SECRET]="$(head -c 32 /dev/urandom | base64 | tr -d '\n' | tr -- '+/' '-_')"
  need PUBLIC_HOSTNAME "GitHub login"; need GITHUB_OAUTH_CLIENT_ID "GitHub login"; need GITHUB_OAUTH_CLIENT_SECRET "GitHub login"
  case "${VAL[PUBLIC_HOSTNAME]}" in *://*|*/*) ERRORS+=("PUBLIC_HOSTNAME must be a bare host name or IP such as sba.example.com (no scheme or path)") ;; esac
  case "${VAL[PUBLIC_HOSTNAME]}" in *.*|localhost|"") ;; *) ERRORS+=("PUBLIC_HOSTNAME needs a real DNS name or an IP (got '${VAL[PUBLIC_HOSTNAME]}')") ;; esac
  if [ "${VAL[_AUTH]}" = https ]; then
    case "${VAL[PUBLIC_HOSTNAME]}" in *[!0-9.]*|"") ;; *) ERRORS+=("HTTPS needs a DNS name, not an IP address; pick 'http' for an IP-only host") ;; esac
  fi
  if [ "${VAL[BIND_ADDR]}" != "127.0.0.1" ]; then
    echo "note: GitHub login is on, so BIND_ADDR is forced to 127.0.0.1 (only the login proxy on port 80 (and 443 for https) may be public)." >&2
    VAL[BIND_ADDR]="127.0.0.1"
  fi
fi

# ---------- check / write -----------------------------------------------------------------------------------------
if [ "${#ERRORS[@]}" -gt 0 ]; then
  echo "Cannot continue:" >&2; printf '  - %s\n' "${ERRORS[@]}" >&2
  [ "$INTERACTIVE" = 0 ] && echo "Export the missing variables or run ./scripts/setup-env.sh interactively." >&2
  exit 1
fi

summary() {
  echo "  traces        : $tel"
  case "$tel" in arize|both) echo "  Arize         : space ${VAL[ARIZE_SPACE_ID]:0:6}..., key $(mask "${VAL[ARIZE_API_KEY]}"), project ${VAL[ARIZE_PROJECT_NAME]}" ;; esac
  case "$tel" in dynatrace|both) echo "  Dynatrace     : ${VAL[DT_OTLP_ENDPOINT]}, token $(mask "${VAL[DT_API_TOKEN]}")" ;; esac
  echo "  LLM           : ${VAL[_LLM_KIND]}${VAL[SBA_LLM_MODEL]:+ (${VAL[SBA_LLM_MODEL]})}"
  echo "  bind address  : ${VAL[BIND_ADDR]}"
  if [ "${VAL[_AUTH]}" != no ]; then
    echo "  GitHub login  : on (${VAL[_AUTH]}), ${VAL[_AUTH]}://${VAL[PUBLIC_HOSTNAME]}, only @${VAL[AUTH_EMAIL_DOMAIN]} (client ${VAL[GITHUB_OAUTH_CLIENT_ID]:0:4}..., secret $(mask "${VAL[GITHUB_OAUTH_CLIENT_SECRET]}"))"
  else
    echo "  GitHub login  : off (no authentication; keep the bind address on 127.0.0.1)"
  fi
}

if [ "$CHECK_ONLY" = 1 ]; then echo "$ENV_FILE looks complete:"; summary; exit 0; fi

q() {  # quote only when needed; compose treats single-quoted values literally (no $ interpolation)
  local v="$1"
  [[ "$v" == *\'* ]] && { echo "a value contains a single quote, which this script cannot store safely" >&2; exit 1; }
  if [[ "$v" =~ ^[A-Za-z0-9_./:@%+=,-]*$ ]]; then printf '%s' "$v"; else printf "'%s'" "$v"; fi
}

if [ -f "$ENV_FILE" ]; then
  backup="$ENV_FILE.bak-$(date +%Y%m%d-%H%M%S)"; cp -p "$ENV_FILE" "$backup"; chmod 600 "$backup"
  echo "Existing $ENV_FILE backed up to $backup"
fi

umask 077
tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
{
  echo "# Generated by scripts/setup-env.sh on $(date -u +%Y-%m-%dT%H:%M:%SZ). Contains secrets: never commit this file."
  echo
  echo "# --- Traces: debug | arize | dynatrace | both | phoenix ---"
  echo "COLLECTOR_CONFIG=$(q "${VAL[COLLECTOR_CONFIG]}")"
  echo "ARIZE_SPACE_ID=$(q "${VAL[ARIZE_SPACE_ID]}")"
  echo "ARIZE_API_KEY=$(q "${VAL[ARIZE_API_KEY]}")"
  echo "ARIZE_PROJECT_NAME=$(q "${VAL[ARIZE_PROJECT_NAME]}")"
  echo "ARIZE_PROJECT_VERSION=$(q "${VAL[ARIZE_PROJECT_VERSION]}")"
  echo "DT_OTLP_ENDPOINT=$(q "${VAL[DT_OTLP_ENDPOINT]}")"
  echo "DT_API_TOKEN=$(q "${VAL[DT_API_TOKEN]}")"
  echo
  echo "# --- LLM (empty SBA_LLM_MODEL = built-in mock model) ---"
  for k in SBA_LLM_MODEL SBA_LLM_API_BASE SBA_LLM_API_KEY SBA_LLM_API_VERSION AZURE_API_KEY AZURE_API_BASE AZURE_API_VERSION OPENAI_API_KEY ANTHROPIC_API_KEY; do
    echo "$k=$(q "${VAL[$k]}")"
  done
  echo
  echo "# --- Runtime ---"
  echo "BIND_ADDR=$(q "${VAL[BIND_ADDR]}")"
  echo "DEPLOYMENT_ENVIRONMENT=$(q "${VAL[DEPLOYMENT_ENVIRONMENT]}")"
  if [ "${VAL[_AUTH]}" != no ]; then
    echo
    echo "# --- GitHub login (compose profile auth = Caddy HTTPS + oauth2-proxy, authhttp = oauth2-proxy on port 80) ---"
    if [ "${VAL[_AUTH]}" = https ]; then echo "COMPOSE_PROFILES=auth"; else echo "COMPOSE_PROFILES=authhttp"; fi
    for k in PUBLIC_HOSTNAME GITHUB_OAUTH_CLIENT_ID GITHUB_OAUTH_CLIENT_SECRET AUTH_EMAIL_DOMAIN OAUTH2_COOKIE_SECRET; do
      echo "$k=$(q "${VAL[$k]}")"
    done
  fi
} > "$tmp"
chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"

echo "Wrote $ENV_FILE (mode 600):"; summary
echo
if [ "${VAL[_AUTH]}" != no ]; then
  echo "Next:  1) GitHub > Settings > Developer settings > OAuth Apps: Homepage URL ${VAL[_AUTH]}://${VAL[PUBLIC_HOSTNAME]}"
  echo "          Authorization callback URL  ${VAL[_AUTH]}://${VAL[PUBLIC_HOSTNAME]}/oauth2/callback"
  echo "       2) Security group / firewall: allow only TCP 80 (and 443 for https), ideally from known IPs only; nothing else"
  echo "       3) docker compose up -d --build     then open ${VAL[_AUTH]}://${VAL[PUBLIC_HOSTNAME]}"
else
echo "Next:  docker compose up -d --build     then open http://localhost:5173"
fi
[ "$tel" = phoenix ] && echo "       (phoenix profile) docker compose --profile phoenix up -d --build   -> Phoenix UI on :6006"
exit 0
