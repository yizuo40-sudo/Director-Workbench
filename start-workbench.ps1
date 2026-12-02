$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$installConfig = Join-Path $root 'config\installation.json'
if (Test-Path -LiteralPath $installConfig) {
  $settings = Get-Content -LiteralPath $installConfig -Raw | ConvertFrom-Json
  if (-not $env:DIRECTOR_RESOURCE_HOME -and $settings.resource_home) { $env:DIRECTOR_RESOURCE_HOME = [string]$settings.resource_home }
  if (-not $env:DIRECTOR_COMFY_MODEL_DIR -and $settings.model_dir) { $env:DIRECTOR_COMFY_MODEL_DIR = [string]$settings.model_dir }
  if (-not $env:DIRECTOR_COMFY_EXTRA_MODEL_PATHS -and $settings.comfy_extra_model_paths) { $env:DIRECTOR_COMFY_EXTRA_MODEL_PATHS = [string]$settings.comfy_extra_model_paths }
  if (-not $env:DIRECTOR_COMFY_HOME -and $settings.comfy_home) { $env:DIRECTOR_COMFY_HOME = [string]$settings.comfy_home }
  if (-not $env:DIRECTOR_COMFY_RUNTIME -and $settings.comfy_runtime) { $env:DIRECTOR_COMFY_RUNTIME = [string]$settings.comfy_runtime }
  if (-not $env:DIRECTOR_MEDIA_IMPORT_ROOTS -and $settings.media_import_roots) { $env:DIRECTOR_MEDIA_IMPORT_ROOTS = [string]$settings.media_import_roots }
  if (-not $env:DIRECTOR_V2_FFMPEG -and $settings.ffmpeg_exe) { $env:DIRECTOR_V2_FFMPEG = [string]$settings.ffmpeg_exe }
}
if (-not $env:DIRECTOR_RESOURCE_HOME) { $env:DIRECTOR_RESOURCE_HOME = Join-Path $env:LOCALAPPDATA 'DirectorProduction\ResourceCoordinator' }
if (-not $env:DIRECTOR_COMFY_HOME) { $env:DIRECTOR_COMFY_HOME = Join-Path $root 'runtime\ComfyUI_windows_portable' }
if (-not $env:DIRECTOR_COMFY_RUNTIME) { $env:DIRECTOR_COMFY_RUNTIME = Join-Path $root 'data\comfy' }
if (-not $env:DIRECTOR_COMFY_MODEL_DIR) { $env:DIRECTOR_COMFY_MODEL_DIR = Join-Path $root 'models' }
if (-not $env:DIRECTOR_COMFY_EXTRA_MODEL_PATHS) { $env:DIRECTOR_COMFY_EXTRA_MODEL_PATHS = Join-Path $root 'config\extra-model-paths.yaml' }
if (-not $env:DIRECTOR_COMFY_PYTHON) { $env:DIRECTOR_COMFY_PYTHON = Join-Path $env:DIRECTOR_COMFY_HOME 'python_embeded\python.exe' }
$pythonExe = $env:DIRECTOR_PYTHON
if (-not $pythonExe) { $pythonExe = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $pythonExe)) {
  $pythonCommand = Get-Command python.exe -ErrorAction SilentlyContinue
  if ($pythonCommand) { $pythonExe = $pythonCommand.Source }
}
$url = if ($env:DIRECTOR_WORKBENCH_URL) { $env:DIRECTOR_WORKBENCH_URL.TrimEnd('/') + '/' } else { "http://127.0.0.1:8766/" }
$adminTokenPath = Join-Path $env:LOCALAPPDATA "DirectorWorkbench\secrets\workbench-admin.token"
try { Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 1 | Out-Null } catch {
  if (Test-Path -LiteralPath $adminTokenPath) {
    $env:DIRECTOR_WORKBENCH_ADMIN_TOKEN = (Get-Content -LiteralPath $adminTokenPath -Raw).Trim()
  } else {
    Write-Warning "Maintenance token is not provisioned; authenticated lifecycle actions will remain disabled."
  }
  Push-Location $root
  try {
    if (-not (Test-Path -LiteralPath $pythonExe)) { throw 'Python runtime not found. Run the installer or set DIRECTOR_PYTHON.' }
    & $pythonExe "server.py"
  }
  finally { Pop-Location }
  exit $LASTEXITCODE
}
Start-Process $url
