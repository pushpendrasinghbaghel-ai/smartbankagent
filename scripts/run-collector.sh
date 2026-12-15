#!/usr/bin/env bash
# Runs the OpenTelemetry Collector (contrib) as a plain binary: no Docker. Linux and macOS (amd64/arm64).
# Downloads otelcol-contrib on first use into .tools/ (SHA-256 verified), loads .env, then runs the chosen profile.
#   ./scripts/run-collector.sh              profile from COLLECTOR_CONFIG in .env (default: debug)
#   ./scripts/run-collector.sh both         debug | arize | dynatrace | both | phoenix
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

VERSION="${OTELCOL_VERSION:-0.167.0}"
ENV_FILE="${ENV_FILE:-.env}"

if [ -f "$ENV_FILE" ]; then set -a; . "$ENV_FILE"; set +a
else echo "warning: $ENV_FILE not found; using defaults (debug profile). Run ./scripts/setup-env.sh for vendor export." >&2; fi

PROFILE="${1:-${COLLECTOR_CONFIG:-debug}}"
CONFIG="telemetry/otel-collector/config.${PROFILE}.yaml"
[ -f "$CONFIG" ] || { echo "no such profile '$PROFILE' ($CONFIG)" >&2; exit 2; }

case "$(uname -s)" in Linux) os=linux ;; Darwin) os=darwin ;; *) echo "unsupported OS $(uname -s)" >&2; exit 1 ;; esac
case "$(uname -m)" in x86_64|amd64) arch=amd64 ;; aarch64|arm64) arch=arm64 ;; *) echo "unsupported CPU $(uname -m)" >&2; exit 1 ;; esac

DIR=".tools/otelcol-$VERSION"
BIN="$DIR/otelcol-contrib"
if [ ! -x "$BIN" ]; then
  command -v curl >/dev/null || { echo "curl is required to download the collector" >&2; exit 1; }
  archive="otelcol-contrib_${VERSION}_${os}_${arch}.tar.gz"
  base="https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v${VERSION}"
  echo "Downloading otelcol-contrib $VERSION ($os/$arch)..." >&2
  mkdir -p "$DIR"
  curl -fsSL "$base/$archive" -o "$DIR/$archive"
  curl -fsSL "$base/$archive.sha256" -o "$DIR/$archive.sha256"
  expected="$(awk '{print $1}' "$DIR/$archive.sha256")"
  if command -v sha256sum >/dev/null; then actual="$(sha256sum "$DIR/$archive" | awk '{print $1}')"; else actual="$(shasum -a 256 "$DIR/$archive" | awk '{print $1}')"; fi
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then rm -f "$DIR/$archive" "$DIR/$archive.sha256"; echo "checksum mismatch for $archive" >&2; exit 1; fi
  tar -xzf "$DIR/$archive" -C "$DIR" otelcol-contrib
  rm -f "$DIR/$archive" "$DIR/$archive.sha256"
  chmod +x "$BIN"
fi

echo "Starting collector with profile '$PROFILE' (OTLP gRPC :4317, HTTP :4318). Ctrl+C to stop." >&2
exec "$BIN" --config "$CONFIG"
