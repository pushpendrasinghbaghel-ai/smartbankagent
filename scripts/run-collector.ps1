<#
.SYNOPSIS
  Runs the OpenTelemetry Collector (contrib) as a plain binary, no Docker needed.
.DESCRIPTION
  Downloads otelcol-contrib on first run into .tools\otelcol (SHA-256 verified), loads .env into the
  process environment, and starts the collector with telemetry\otel-collector\config.<profile>.yaml.
.EXAMPLE
  .\scripts\run-collector.ps1               # profile from COLLECTOR_CONFIG in .env (default: debug)
  .\scripts\run-collector.ps1 -Profile both
#>
param(
  [string]$Profile,
  [string]$Version = "0.167.0"
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$toolDir = Join-Path $root ".tools\otelcol-$Version"
$exe = Join-Path $toolDir "otelcol-contrib.exe"

# Load .env (KEY=VALUE lines, # comments allowed) into this process only.
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
      # Real environment variables win; empty .env placeholders never override them.
      $val = $Matches[2].Trim('"')
      if ($val -and -not [Environment]::GetEnvironmentVariable($Matches[1], "Process")) {
        [Environment]::SetEnvironmentVariable($Matches[1], $val, "Process")
      }
    }
  }
} else {
  Write-Warning ".env not found; using defaults (debug profile). Copy .env.example to .env for vendor export."
}
# Persistent User/Machine variables (System Properties, setx) win over values inherited from a parent
# process that may be stale (e.g. an IDE started before you changed them).
foreach ($scope in "Machine", "User") {
  $vars = [Environment]::GetEnvironmentVariables($scope)
  foreach ($k in $vars.Keys) {
    if ($k -match '^(ARIZE_|DT_|COLLECTOR_CONFIG$)') {
      [Environment]::SetEnvironmentVariable($k, $vars[$k], "Process")
    }
  }
}
if (-not $Profile) { $Profile = if ($env:COLLECTOR_CONFIG) { $env:COLLECTOR_CONFIG } else { "debug" } }
$config = Join-Path $root "telemetry\otel-collector\config.$Profile.yaml"
if (-not (Test-Path $config)) { throw "No such profile '$Profile' ($config)" }

if (-not (Test-Path $exe)) {
  Write-Host "Downloading otelcol-contrib $Version ..."
  $base = "https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v$Version"
  $archive = "otelcol-contrib_${Version}_windows_amd64.tar.gz"
  New-Item -ItemType Directory -Force $toolDir | Out-Null
  $tmp = Join-Path $toolDir $archive
  if (-not (Test-Path $tmp)) { Invoke-WebRequest "$base/$archive" -OutFile $tmp }
  Invoke-WebRequest "$base/$archive.sha256" -OutFile "$tmp.sha256"
  $expected = ((Get-Content "$tmp.sha256" -Raw).Trim() -split '\s+')[0]
  $actual = (Get-FileHash $tmp -Algorithm SHA256).Hash
  if (-not $expected -or $expected.ToLower() -ne $actual.ToLower()) { Remove-Item $tmp; throw "Checksum mismatch for $archive" }
  tar -xzf $tmp -C $toolDir otelcol-contrib.exe
  Remove-Item $tmp, "$tmp.sha256"
}

Write-Host "Starting collector with profile '$Profile' (OTLP gRPC :4317, HTTP :4318). Ctrl+C to stop."
& $exe --config $config
