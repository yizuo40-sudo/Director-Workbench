$ErrorActionPreference = 'Stop'
$root = if ($env:DIRECTOR_BRIDGE_HOME) { $env:DIRECTOR_BRIDGE_HOME } else { Join-Path (Split-Path -Parent $PSScriptRoot) 'data\bridge' }
$tokenPath = if ($env:DIRECTOR_BRIDGE_TOKEN_FILE) { $env:DIRECTOR_BRIDGE_TOKEN_FILE } else { Join-Path $root 'secrets\director-bridge.token' }
$env:DIRECTOR_BRIDGE_TOKEN = (Get-Content -LiteralPath $tokenPath -Raw).Trim()
$adminTokenPath = Join-Path $env:LOCALAPPDATA 'DirectorAgent\secrets\bridge-admin.token'
if (Test-Path -LiteralPath $adminTokenPath) {
  $env:DIRECTOR_BRIDGE_ADMIN_TOKEN = (Get-Content -LiteralPath $adminTokenPath -Raw).Trim()
} else {
  Remove-Item Env:DIRECTOR_BRIDGE_ADMIN_TOKEN -ErrorAction SilentlyContinue
  Write-Warning 'Maintenance token is not provisioned; authenticated lifecycle actions will remain disabled.'
}
$env:DIRECTOR_BRIDGE_BIND = '127.0.0.1'; $env:DIRECTOR_BRIDGE_PORT = '18790'
$node = $env:DIRECTOR_NODE_EXE
if (-not $node -and (Test-Path -LiteralPath (Join-Path (Split-Path -Parent $PSScriptRoot) 'config\installation.json'))) {
  $installSettings = Get-Content (Join-Path (Split-Path -Parent $PSScriptRoot) 'config\installation.json') -Raw | ConvertFrom-Json
  if ($installSettings.node_exe) { $node = [string]$installSettings.node_exe }
}
if (-not $node) { $node = (Get-Command node.exe -ErrorAction Stop).Source }
$server = if ($env:DIRECTOR_BRIDGE_SERVER) { $env:DIRECTOR_BRIDGE_SERVER } else { Join-Path $PSScriptRoot 'server.mjs' }
$logs = Join-Path $root 'logs'
New-Item -ItemType Directory -Path $logs -Force | Out-Null
if (-not (Get-NetTCPConnection -State Listen -LocalPort 18790 -ErrorAction SilentlyContinue)) {
  Start-Process -FilePath $node -ArgumentList @($server) -WindowStyle Hidden -RedirectStandardOutput (Join-Path $logs 'director-bridge.stdout.log') -RedirectStandardError (Join-Path $logs 'director-bridge.stderr.log') | Out-Null
  $deadline=(Get-Date).AddSeconds(30); do { Start-Sleep -Seconds 1; try { $r=Invoke-WebRequest -Uri 'http://127.0.0.1:18790/health' -TimeoutSec 2; $ready=($r.StatusCode -eq 200) } catch { $ready=$false } } while (-not $ready -and (Get-Date) -lt $deadline)
  if (-not $ready) { throw "Director MCP bridge did not start; check $(Join-Path $logs 'director-bridge.stderr.log')." }
}
