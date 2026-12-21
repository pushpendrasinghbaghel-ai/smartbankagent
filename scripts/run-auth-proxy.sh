#!/usr/bin/env bash
# GitHub login in front of the UI without Docker: runs oauth2-proxy as a plain binary (Linux, macOS, Windows Git Bash).
# Only users whose PRIMARY, VERIFIED GitHub email is on AUTH_EMAIL_DOMAIN (default dynatrace.com) get through.
#
#   export GITHUB_OAUTH_CLIENT_ID=...  GITHUB_OAUTH_CLIENT_SECRET=...     (or put them in .env)
#   ./scripts/local.sh up            # the app on 127.0.0.1:5173
#   ./scripts/run-auth-proxy.sh      # login proxy on http://localhost:4180 ; open that URL, not :5173
#
# Local test:  GitHub OAuth App callback URL = http://localhost:4180/oauth2/callback   (the default here)
# Shared host: AUTH_PUBLIC_URL=https://sba.example.com ./scripts/run-auth-proxy.sh  (terminate TLS in front, e.g. Caddy/nginx -> :4180)
# Options (env): AUTH_PUBLIC_URL, AUTH_LISTEN (default 127.0.0.1:4180), AUTH_UPSTREAM (default http://localhost:5173; Vite on Windows listens on IPv6 only),
#                AUTH_EMAIL_DOMAIN, OAUTH2_COOKIE_SECRET (generated per run if unset), OAUTH2_PROXY_VERSION
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

VERSION="${OAUTH2_PROXY_VERSION:-v7.15.6}"
ENV_FILE="${ENV_FILE:-.env}"
# Read only the variables this script needs from .env (it may hold unrelated secrets).
if [ -f "$ENV_FILE" ]; then
  for k in GITHUB_OAUTH_CLIENT_ID GITHUB_OAUTH_CLIENT_SECRET AUTH_EMAIL_DOMAIN OAUTH2_COOKIE_SECRET AUTH_PUBLIC_URL; do
    [ -n "${!k:-}" ] && continue
    line="$(grep -E "^$k=" "$ENV_FILE" | tail -1 || true)"; v="${line#*=}"
    case "$v" in \'*\') v="${v:1:${#v}-2}" ;; \"*\") v="${v:1:${#v}-2}" ;; esac
    [ -n "$v" ] && export "$k=$v"
  done
fi
: "${GITHUB_OAUTH_CLIENT_ID:?set GITHUB_OAUTH_CLIENT_ID (GitHub > Settings > Developer settings > OAuth Apps)}"
: "${GITHUB_OAUTH_CLIENT_SECRET:?set GITHUB_OAUTH_CLIENT_SECRET}"

PUBLIC_URL="${AUTH_PUBLIC_URL:-http://localhost:4180}"; PUBLIC_URL="${PUBLIC_URL%/}"
LISTEN="${AUTH_LISTEN:-127.0.0.1:4180}"
UPSTREAM="${AUTH_UPSTREAM:-http://localhost:5173}"
case "$PUBLIC_URL" in https://*) SECURE=true ;; http://localhost*|http://127.0.0.1*) SECURE=false ;;
  *) echo "AUTH_PUBLIC_URL must be https:// (plain http is only allowed for localhost): $PUBLIC_URL" >&2; exit 2 ;; esac

case "$(uname -s)" in Linux) os=linux ;; Darwin) os=darwin ;; MINGW*|MSYS*|CYGWIN*) os=windows ;; *) echo "unsupported OS $(uname -s)" >&2; exit 1 ;; esac
case "$(uname -m)" in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) echo "unsupported CPU $(uname -m)" >&2; exit 1 ;; esac
[ "$os" = windows ] && [ "$arch" != amd64 ] && { echo "no Windows build for $arch" >&2; exit 1; }

DIR=".tools/oauth2-proxy-$VERSION"; EXE=oauth2-proxy; [ "$os" = windows ] && EXE=oauth2-proxy.exe
BIN="$DIR/$EXE"
if [ ! -x "$BIN" ]; then
  command -v curl >/dev/null || { echo "curl is required" >&2; exit 1; }
  name="oauth2-proxy-$VERSION.$os-$arch"
  base="https://github.com/oauth2-proxy/oauth2-proxy/releases/download/$VERSION"
  echo "Downloading oauth2-proxy $VERSION ($os/$arch)..." >&2
  mkdir -p "$DIR"
  curl -fsSL "$base/$name.tar.gz" -o "$DIR/$name.tar.gz"
  curl -fsSL "$base/$name.tar.gz-sha256sum.txt" -o "$DIR/sum.txt"
  expected="$(awk '{print $1}' "$DIR/sum.txt")"
  if command -v sha256sum >/dev/null; then actual="$(sha256sum "$DIR/$name.tar.gz" | awk '{print $1}')"; else actual="$(shasum -a 256 "$DIR/$name.tar.gz" | awk '{print $1}')"; fi
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then rm -rf "$DIR"; echo "checksum mismatch for $name.tar.gz" >&2; exit 1; fi
  tar -xzf "$DIR/$name.tar.gz" -C "$DIR" --strip-components=1
  rm -f "$DIR/$name.tar.gz" "$DIR/sum.txt"; chmod +x "$BIN"
fi

COOKIE="${OAUTH2_COOKIE_SECRET:-$(head -c 32 /dev/urandom | base64 | tr -d '\n' | tr -- '+/' '-_')}"
echo "Login proxy: $PUBLIC_URL -> $UPSTREAM, only @${AUTH_EMAIL_DOMAIN:-dynatrace.com} (primary verified GitHub email). Ctrl+C to stop." >&2
echo "GitHub OAuth App callback URL must be: $PUBLIC_URL/oauth2/callback" >&2
export OAUTH2_PROXY_CLIENT_SECRET="$GITHUB_OAUTH_CLIENT_SECRET" OAUTH2_PROXY_COOKIE_SECRET="$COOKIE"
exec "$BIN" --provider=github --client-id="$GITHUB_OAUTH_CLIENT_ID" \
  --email-domain="${AUTH_EMAIL_DOMAIN:-dynatrace.com}" --upstream="$UPSTREAM" --http-address="$LISTEN" \
  --redirect-url="$PUBLIC_URL/oauth2/callback" --cookie-secure="$SECURE" --reverse-proxy=true \
  --skip-provider-button=true --upstream-timeout=180s
