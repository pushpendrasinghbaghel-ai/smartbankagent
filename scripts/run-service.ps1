<#
.SYNOPSIS
  Runs a command with SmartBankAgent environment loaded (no Docker needed).
.DESCRIPTION
  Loads .env (placeholders never override real values), then persistent Machine/User variables with these prefixes:
  ARIZE_, DT_, AZURE_, OPENAI_, ANTHROPIC_, LITELLM_, SBA_, OTEL_. User-level wins over a stale inherited value.
  Then runs the command in the given directory.
.EXAMPLE
  .\scripts\run-service.ps1 services\agent-api "uv run --package sba-agent-api uvicorn agent_api.main:app --port 8002"
#>
param(
  [Parameter(Mandatory = $true, Position = 0)][string]$Dir,
  [Parameter(Mandatory = $true, Position = 1, ValueFromRemainingArguments = $true)][string[]]$Command
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$prefix = '^(ARIZE_|DT_|AZURE_|OPENAI_|ANTHROPIC_|LITELLM_|SBA_|OTEL_|COLLECTOR_CONFIG$)'

$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
  Get-Content $envFile | ForEach-Object {
    if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
      $val = $Matches[2].Trim('"')
      if ($val -and -not [Environment]::GetEnvironmentVariable($Matches[1], "Process")) {
        [Environment]::SetEnvironmentVariable($Matches[1], $val, "Process")
      }
    }
  }
}
foreach ($scope in "Machine", "User") {
  $vars = [Environment]::GetEnvironmentVariables($scope)
  foreach ($k in $vars.Keys) { if ($k -match $prefix) { [Environment]::SetEnvironmentVariable($k, $vars[$k], "Process") } }
}
Set-Location (Join-Path $root $Dir)
Invoke-Expression ($Command -join " ")
