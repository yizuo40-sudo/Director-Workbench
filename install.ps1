param(
    [string]$InstallDir = "",
    [string]$ModelDir = "",
    [string]$ComfyHome = "",
    [string]$ComfyRuntime = "",
    [string]$ResourceDir = "",
    [string]$MediaImportRoots = "",
    [string[]]$ReuseModelDirs = @(),
    [string]$MediaToolsDir = "",
    [switch]$SkipSourceCopy,
    [switch]$RegisterGlobal
)

$ErrorActionPreference = 'Stop'
$sourceRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
if (-not $InstallDir) { $InstallDir = $sourceRoot }
$installRoot = [IO.Path]::GetFullPath($InstallDir)
$existingInstallMarker = Join-Path $installRoot 'config\installation.json'
if ((Test-Path -LiteralPath $installRoot -PathType Container) -and -not (Test-Path -LiteralPath $existingInstallMarker -PathType Leaf) -and (Get-ChildItem -LiteralPath $installRoot -Force | Select-Object -First 1)) { throw 'Install directory is not empty and has no Director installation record. Choose an empty folder to protect existing files.' }
if (-not $ModelDir) { $ModelDir = Join-Path $installRoot 'models' }
if (-not $ComfyHome) { $ComfyHome = Join-Path $installRoot 'runtime\ComfyUI_windows_portable' }
if (-not $ComfyRuntime) { $ComfyRuntime = Join-Path $installRoot 'data\comfy' }
if (-not $ResourceDir) { $ResourceDir = Join-Path $env:LOCALAPPDATA 'DirectorProduction\ResourceCoordinator' }
if (-not $MediaImportRoots) { $MediaImportRoots = Join-Path $installRoot 'assets' }
$modelRoot = [IO.Path]::GetFullPath($ModelDir)
$reuseModelRoots = @($ReuseModelDirs | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | ForEach-Object { [IO.Path]::GetFullPath($_) } | Select-Object -Unique)
foreach ($reuseRoot in $reuseModelRoots) { if (-not (Test-Path -LiteralPath $reuseRoot -PathType Container)) { throw "Reuse model directory not found: $reuseRoot" } }
$MediaToolsDir = if ($MediaToolsDir) { [IO.Path]::GetFullPath($MediaToolsDir) } else { '' }
if ($MediaToolsDir -and -not (Test-Path -LiteralPath $MediaToolsDir -PathType Container)) { throw "Media tools directory not found: $MediaToolsDir" }
$comfyRoot = [IO.Path]::GetFullPath($ComfyHome)
$comfyRuntimeRoot = [IO.Path]::GetFullPath($ComfyRuntime)
$resourceRoot = [IO.Path]::GetFullPath($ResourceDir)

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT) { throw 'Director Workbench installer currently supports Windows only.' }
if ([Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne [Runtime.InteropServices.Architecture]::X64) { throw 'Director Workbench installer currently requires Windows x64.' }
New-Item -ItemType Directory -Force -Path $installRoot, $modelRoot, $comfyRuntimeRoot, $resourceRoot | Out-Null
$drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($installRoot))
if ($drive.AvailableFreeSpace -lt 5GB) { throw "Install volume needs at least 5 GiB free; found $([Math]::Round($drive.AvailableFreeSpace / 1GB, 1)) GiB." }

$ramBytes = [int64](Get-CimInstance -ClassName Win32_ComputerSystem).TotalPhysicalMemory
$gpuInventory = @()
$nvidiaSmi = Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue
if ($nvidiaSmi) {
    $gpuLines = & $nvidiaSmi.Source '--query-gpu=name,memory.total' '--format=csv,noheader,nounits' 2>$null
    if ($LASTEXITCODE -eq 0) { foreach ($line in $gpuLines) { $parts = [string]$line -split ',',2; if ($parts.Count -eq 2) { $gpuInventory += [pscustomobject]@{name=$parts[0].Trim();vram_mib=[int]($parts[1].Trim() -replace '[^0-9]','');source='nvidia-smi'} } } }
}
if (-not $gpuInventory) { $gpuInventory = @(Get-CimInstance Win32_VideoController | ForEach-Object { [pscustomobject]@{name=[string]$_.Name;vram_mib=if ($_.AdapterRAM) {[int][Math]::Floor([double]$_.AdapterRAM/1MB)} else {$null};source='Win32_VideoController (may be capped)'} }) }
$hardware = [pscustomobject]@{checked_at_utc=[DateTime]::UtcNow.ToString('o');os_architecture=[string][Runtime.InteropServices.RuntimeInformation]::OSArchitecture;system_ram_bytes=$ramBytes;gpus=@($gpuInventory);install_volume_free_bytes=[int64]$drive.AvailableFreeSpace;model_volume_free_bytes=[int64]([IO.DriveInfo]::new([IO.Path]::GetPathRoot($modelRoot))).AvailableFreeSpace;note='Inventory only; no model was loaded and no GPU generation was started.'}
Write-Host ("Detected RAM: {0:N1} GiB; GPU(s): {1}; app volume free: {2:N1} GiB; model volume free: {3:N1} GiB" -f ($ramBytes/1GB),(($gpuInventory|%{"$($_.name) ($($_.vram_mib) MiB)"}) -join '; '),($drive.AvailableFreeSpace/1GB),(([IO.DriveInfo]::new([IO.Path]::GetPathRoot($modelRoot))).AvailableFreeSpace/1GB))

if ($installRoot.TrimEnd('\') -ne $sourceRoot.TrimEnd('\') -and -not $SkipSourceCopy) {
    $excluded = @('.venv','runtime','data','models','assets','exports','work','logs','cache','downloads')
    $argsCopy = @($sourceRoot,$installRoot,'/E','/COPY:DAT','/DCOPY:DAT','/R:3','/W:2','/NFL','/NDL','/NP','/XF','.env')
    foreach ($name in $excluded) { $argsCopy += @('/XD',(Join-Path $sourceRoot $name)) }
    & robocopy @argsCopy
    if ($LASTEXITCODE -ge 8) { throw "Project file staging failed (robocopy exit $LASTEXITCODE). Rerun to continue." }
}

$configDir = Join-Path $installRoot 'config'; New-Item -ItemType Directory -Force -Path $configDir | Out-Null
$configPath = Join-Path $configDir 'installation.json'
$settings = if (Test-Path -LiteralPath $configPath) { Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json } else { [pscustomobject]@{} }
foreach ($entry in @(@('ModelDir','model_dir',[ref]$modelRoot),@('ComfyHome','comfy_home',[ref]$comfyRoot),@('ComfyRuntime','comfy_runtime',[ref]$comfyRuntimeRoot),@('ResourceDir','resource_home',[ref]$resourceRoot),@('MediaImportRoots','media_import_roots',[ref]$MediaImportRoots))) {
    $parameter = $entry[0]; $property = $entry[1]; $reference = $entry[2]
    if (-not $PSBoundParameters.ContainsKey($parameter) -and $settings.$property) { $reference.Value = [string]$settings.$property }
}
if (-not $PSBoundParameters.ContainsKey('ReuseModelDirs') -and $settings.reuse_model_dirs) { $reuseModelRoots = @($settings.reuse_model_dirs | ForEach-Object { [IO.Path]::GetFullPath([string]$_) }) }
if (-not $PSBoundParameters.ContainsKey('MediaToolsDir') -and $settings.media_tools_dir) { $MediaToolsDir = [IO.Path]::GetFullPath([string]$settings.media_tools_dir) }
foreach ($reuseRoot in $reuseModelRoots) { if (-not (Test-Path -LiteralPath $reuseRoot -PathType Container)) { throw "Reuse model directory not found: $reuseRoot" } }
if ($MediaToolsDir -and -not (Test-Path -LiteralPath $MediaToolsDir -PathType Container)) { throw "Media tools directory not found: $MediaToolsDir" }
foreach ($path in @($modelRoot,$comfyRuntimeRoot,$resourceRoot)) { New-Item -ItemType Directory -Force -Path $path | Out-Null }
$settings | Add-Member -NotePropertyName model_dir -NotePropertyValue $modelRoot -Force
$settings | Add-Member -NotePropertyName comfy_home -NotePropertyValue $comfyRoot -Force
$settings | Add-Member -NotePropertyName comfy_runtime -NotePropertyValue $comfyRuntimeRoot -Force
$settings | Add-Member -NotePropertyName comfy_extra_model_paths -NotePropertyValue (Join-Path $configDir 'extra-model-paths.yaml') -Force
$settings | Add-Member -NotePropertyName reuse_model_dirs -NotePropertyValue @($reuseModelRoots) -Force
$settings | Add-Member -NotePropertyName media_tools_dir -NotePropertyValue $MediaToolsDir -Force
$settings | Add-Member -NotePropertyName media_tools_inventory -NotePropertyValue (Join-Path $configDir 'media-tools-inventory.json') -Force
$settings | Add-Member -NotePropertyName resource_home -NotePropertyValue $resourceRoot -Force
$settings | Add-Member -NotePropertyName media_import_roots -NotePropertyValue $MediaImportRoots -Force
$settings | Add-Member -NotePropertyName install_schema -NotePropertyValue 1 -Force
$settings | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $configPath -Encoding UTF8
$hardwareDir=Join-Path $installRoot 'logs\installer';New-Item -ItemType Directory -Force -Path $hardwareDir|Out-Null
$hardware|ConvertTo-Json -Depth 5|Set-Content -LiteralPath (Join-Path $hardwareDir ("hardware-{0}.json" -f [DateTime]::UtcNow.ToString('yyyyMMddTHHmmssZ'))) -Encoding UTF8

# A standard ComfyUI extra-paths file keeps model weights on the user-selected volume.
$modelRoots = @($modelRoot) + $reuseModelRoots
$modelYamlLines = @('director_user_models:', "  base_path: '$($modelRoot.Replace("'","''"))'", '  is_default: true', '  checkpoints: checkpoints/', '  diffusion_models: diffusion_models/', '  text_encoders: text_encoders/', '  clip_vision: clip_vision/', '  loras: loras/', '  vae: vae/', '  upscale_models: upscale_models/')
for ($i = 0; $i -lt $reuseModelRoots.Count; $i++) {
    $reuseYamlRoot = $reuseModelRoots[$i].Replace("'", "''")
    $modelYamlLines += @("director_reuse_$i`:", "  base_path: '$reuseYamlRoot'", '  is_default: false', '  checkpoints: checkpoints/', '  diffusion_models: diffusion_models/', '  text_encoders: text_encoders/', '  clip_vision: clip_vision/', '  loras: loras/', '  vae: vae/', '  upscale_models: upscale_models/')
}
$modelYaml = $modelYamlLines -join [Environment]::NewLine
Set-Content -LiteralPath (Join-Path $configDir 'extra-model-paths.yaml') -Value $modelYaml -Encoding UTF8

# Reuse the user's files in place. Only hash models in the pruned API graphs;
# other installed weights are catalogued by size so large optional libraries
# do not incur unnecessary full-disk reads.
$weightExtensions = @('.safetensors', '.gguf', '.pt', '.pth', '.bin', '.onnx')
$activeModelManifest = Join-Path $installRoot 'third-party-audit\production-workflow-active-models.json'
if (-not (Test-Path -LiteralPath $activeModelManifest -PathType Leaf)) { throw "Production active-model manifest missing: $activeModelManifest" }
$activeModelSet = @{}
$activeModelData = Get-Content -LiteralPath $activeModelManifest -Raw | ConvertFrom-Json
foreach ($dependency in $activeModelData.active_model_files) { $activeModelSet[[string]$dependency.file] = $dependency }
$archiveFingerprintFile = Join-Path $installRoot 'third-party-audit\workflow-model-archive-hashes.csv'
$archiveFingerprints = @{}
if (Test-Path -LiteralPath $archiveFingerprintFile) {
    foreach ($row in Import-Csv -LiteralPath $archiveFingerprintFile) {
        $fileName = [IO.Path]::GetFileName([string]$row.matched_archive_path)
        if ($fileName -and $row.sha256) { $archiveFingerprints[$fileName] = $row }
    }
}
$reuseInventory = @()
foreach ($reuseRoot in $modelRoots) {
    Write-Host "Scanning reusable model directory: $reuseRoot"
    foreach ($file in Get-ChildItem -LiteralPath $reuseRoot -File -Recurse -ErrorAction Stop | Where-Object { $weightExtensions -contains $_.Extension.ToLowerInvariant() }) {
        $required = $activeModelSet.ContainsKey($file.Name)
        $hash = if ($required) { (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant() } else { '' }
        $fingerprint = $archiveFingerprints[$file.Name]
        $matchStatus = if (-not $required) { 'present_not_default_required' } elseif ($fingerprint -and $hash -eq ([string]$fingerprint.sha256).ToLowerInvariant()) { 'matches_original_archive_fingerprint' } elseif ($fingerprint) { 'differs_from_original_archive_fingerprint' } else { 'local_sha256_only_upstream_unverified' }
        $reuseInventory += [pscustomobject]@{ name = $file.Name; path = $file.FullName; bytes = [int64]$file.Length; sha256 = $hash; source_root = $reuseRoot; reused_in_place = $true; required_by_default = $required; local_fingerprint_status = $matchStatus; redistribution_rights = 'not_asserted_by_local_file_ownership' }
    }
}
$reuseInventoryPath = Join-Path $configDir 'reused-model-inventory.json'
$reuseInventory | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $reuseInventoryPath -Encoding UTF8
$activeReadiness = @()
foreach ($dependency in $activeModelData.active_model_files) {
    $found = @($reuseInventory | Where-Object { $_.name -eq $dependency.file -and $_.required_by_default })
    $uniqueHashes = @($found | Select-Object -ExpandProperty sha256 -Unique)
    $expectedHash = ([string]$dependency.archive_sha256).ToLowerInvariant()
    $status = if (-not $found.Count) { 'missing' } elseif ($uniqueHashes.Count -gt 1) { 'duplicate_filename_different_hashes' } elseif (-not $expectedHash) { 'archive_fingerprint_unavailable' } elseif ($uniqueHashes[0] -ne $expectedHash) { 'differs_from_original_archive_fingerprint' } else { 'matches_original_archive_fingerprint' }
    $activeReadiness += [pscustomobject]@{ file=$dependency.file; required_by=$dependency.required_by; expected_archive_sha256=$expectedHash; status=$status; matched_paths=@($found|Select-Object -ExpandProperty path); local_sha256=$uniqueHashes }
}
$productionReadiness = [pscustomobject]@{ checked_at_utc=[DateTime]::UtcNow.ToString('o'); workflow_count=@($activeModelData.workflows).Count; program_runtime_ready=$false; model_dependencies_ready=(@($activeReadiness|Where-Object status -ne 'matches_original_archive_fingerprint').Count -eq 0); workflow_nodes_ready='not_checked_without_starting_selected_ComfyUI'; production_ready=$false; model_dependencies=$activeReadiness }
$productionReadiness | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $configDir 'production-readiness.json') -Encoding UTF8

$mediaInventory = [ordered]@{ scanned_root = $MediaToolsDir; checked_at_utc = [DateTime]::UtcNow.ToString('o'); tools = @() }
if ($MediaToolsDir) {
    foreach ($toolName in @('ffmpeg.exe', 'ffprobe.exe', 'ollama.exe')) {
        $tool = Get-ChildItem -LiteralPath $MediaToolsDir -Filter $toolName -File -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($tool) { $mediaInventory.tools += [pscustomobject]@{ name=$toolName; path=$tool.FullName; bytes=[int64]$tool.Length; sha256=(Get-FileHash -LiteralPath $tool.FullName -Algorithm SHA256).Hash.ToLowerInvariant() } }
    }
    $foundComfy = Get-ChildItem -LiteralPath $MediaToolsDir -Filter 'main.py' -File -Recurse -ErrorAction SilentlyContinue | Where-Object { $_.Directory.Name -eq 'ComfyUI' } | Select-Object -First 1
    if ($foundComfy) { $mediaInventory.tools += [pscustomobject]@{ name='ComfyUI'; path=$foundComfy.Directory.FullName; bytes=$null; sha256=$null } }
}
$mediaInventory | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $configDir 'media-tools-inventory.json') -Encoding UTF8
$ffmpegTool = $mediaInventory.tools | Where-Object { $_.name -eq 'ffmpeg.exe' } | Select-Object -First 1
if ($ffmpegTool) { $settings | Add-Member -NotePropertyName ffmpeg_exe -NotePropertyValue $ffmpegTool.path -Force }
$settings | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $configPath -Encoding UTF8

# Stage the archived, Apache-2.0 H3 Director plugin into an existing ComfyUI
# install only when no plugin is already present. Never overwrite a user's node.
$pluginSource = Join-Path $installRoot 'third_party\ComfyUI_MiniMaxH3_Director'
$pluginTarget = Join-Path $comfyRoot 'ComfyUI\custom_nodes\ComfyUI_MiniMaxH3_Director'
$pluginStatus = 'bundled_source_staged; ComfyUI runtime not found; plugin dependencies not installed'
if ((Test-Path -LiteralPath (Join-Path $comfyRoot 'ComfyUI\main.py')) -and (Test-Path -LiteralPath $pluginSource)) {
    if (Test-Path -LiteralPath $pluginTarget) {
        $pluginStatus = 'existing_custom_node_preserved; bundled snapshot not copied over it'
        Write-Host "Existing H3 Director plugin preserved: $pluginTarget"
    } else {
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $pluginTarget) | Out-Null
        & robocopy $pluginSource $pluginTarget /E /COPY:DAT /DCOPY:DAT /R:2 /W:1 /NFL /NDL /NP
        if ($LASTEXITCODE -ge 8) { throw "H3 Director plugin staging failed (robocopy exit $LASTEXITCODE). Rerun to continue." }
        $pluginStatus = 'archived_v1.0.0_snapshot_copied_into_existing_ComfyUI; requirements.txt not installed because its ranges are unpinned'
        Write-Host "Archived H3 Director plugin staged for ComfyUI: $pluginTarget"
    }
}
$pluginAudit = [pscustomobject]@{checked_at_utc=[DateTime]::UtcNow.ToString('o');source=$pluginSource;target=$pluginTarget;status=$pluginStatus;plugin_version='1.0.0';license='Apache-2.0';dependency_lock_status='OPEN: plugin requirements.txt uses version ranges and must be reconciled with the selected ComfyUI runtime'}
$pluginAudit | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $hardwareDir 'h3-director-plugin-provisioning.json') -Encoding UTF8

$toolsRoot=Join-Path $installRoot 'tools';$downloads=Join-Path $toolsRoot 'downloads';New-Item -ItemType Directory -Force -Path $downloads|Out-Null
$uvRoot=Join-Path $toolsRoot 'uv-0.13.10';New-Item -ItemType Directory -Force -Path $uvRoot|Out-Null;$uvExe=Join-Path $uvRoot 'uv.exe'
if (-not (Test-Path -LiteralPath $uvExe)) {
    $uvUrl='https://releases.astral.sh/github/uv/releases/download/0.13.10/uv-x86_64-pc-windows-msvc.zip';$uvZip=Join-Path $downloads 'uv-x86_64-pc-windows-msvc.zip'
    $uvHash='297b3881fe1adfb922becc2c1613202abb41dc83ea5ff43d472aa087ca1f8683'
    if (-not (Test-Path -LiteralPath $uvZip) -or (Get-FileHash $uvZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $uvHash) { try { if(Test-Path $uvZip){Start-BitsTransfer -Source $uvUrl -Destination $uvZip -Resume -ErrorAction Stop}else{Start-BitsTransfer -Source $uvUrl -Destination $uvZip -ErrorAction Stop} } catch { Invoke-WebRequest -Uri $uvUrl -OutFile ($uvZip+'.partial') -UseBasicParsing -TimeoutSec 600;Move-Item ($uvZip+'.partial') $uvZip -Force };if((Get-FileHash $uvZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $uvHash){throw 'uv archive SHA-256 mismatch'} }
    Expand-Archive -LiteralPath $uvZip -DestinationPath $uvRoot -Force;$nested=Get-ChildItem $uvRoot -Filter uv.exe -File -Recurse|Select-Object -First 1;if(-not $nested){throw 'Verified uv archive did not contain uv.exe'};if($nested.FullName -ne $uvExe){Copy-Item $nested.FullName $uvExe -Force}
}
$env:UV_PYTHON_INSTALL_DIR=Join-Path $installRoot 'runtime\python';$env:UV_CACHE_DIR=Join-Path $installRoot 'cache\uv';$env:UV_PROJECT_ENVIRONMENT=Join-Path $installRoot '.venv'
$pythonPath=Join-Path $env:UV_PYTHON_INSTALL_DIR 'cpython-3.12.14-windows-x86_64-none\python.exe'
if(-not(Test-Path -LiteralPath $pythonPath)){& $uvExe python install 3.12.14 --install-dir $env:UV_PYTHON_INSTALL_DIR --no-bin --no-registry;if($LASTEXITCODE -ne 0){throw 'CPython 3.12.14 install failed; rerun to resume from cache'}}
& $uvExe sync --project $installRoot --locked --no-dev --python $pythonPath;if($LASTEXITCODE -ne 0){throw 'Workbench locked Python environment setup failed; rerun to resume from cache'}
$appPython=Join-Path $env:UV_PROJECT_ENVIRONMENT 'Scripts\python.exe'
& $appPython -c "import ast,pathlib;root=pathlib.Path(r'$installRoot');excluded={'.venv','runtime','tools','third_party','node_modules'};files=[p for p in root.rglob('*.py') if not any(part in excluded for part in p.parts)];[(ast.parse(p.read_text(encoding='utf-8-sig'),filename=str(p))) for p in files];print(f'Workbench Python source check OK: {len(files)} files')"
if($LASTEXITCODE -ne 0){throw 'Workbench source check failed'}

# Install the pinned Node runtime and the Bridge dependency lock; this does not start the Bridge.
$nodeVersion='24.22.0';$nodeDir=Join-Path $toolsRoot "node-v$nodeVersion-win-x64";$nodeExe=Join-Path $nodeDir 'node.exe'
if(-not(Test-Path -LiteralPath $nodeExe)){
    $nodeZip=Join-Path $downloads "node-v$nodeVersion-win-x64.zip";$nodeUrl="https://nodejs.org/download/release/v$nodeVersion/node-v$nodeVersion-win-x64.zip";$nodeHash='f9683a19877e12a9b167305c8db71040d812876359de21f0d2e97c3f321f80c3'
    if(-not(Test-Path $nodeZip) -or (Get-FileHash $nodeZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $nodeHash){try{if(Test-Path $nodeZip){Start-BitsTransfer -Source $nodeUrl -Destination $nodeZip -Resume -ErrorAction Stop}else{Start-BitsTransfer -Source $nodeUrl -Destination $nodeZip -ErrorAction Stop}}catch{Invoke-WebRequest -Uri $nodeUrl -OutFile ($nodeZip+'.partial') -UseBasicParsing -TimeoutSec 900;Move-Item ($nodeZip+'.partial') $nodeZip -Force};if((Get-FileHash $nodeZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $nodeHash){throw 'Node archive SHA-256 mismatch'}}
    $expand=Join-Path $toolsRoot 'node-extract';if(Test-Path $expand){Remove-Item $expand -Recurse -Force};Expand-Archive -LiteralPath $nodeZip -DestinationPath $expand -Force;$nested=Get-ChildItem $expand -Filter node.exe -File -Recurse|Select-Object -First 1;if(-not $nested){throw 'Verified Node archive did not contain node.exe'};Move-Item $nested.DirectoryName $nodeDir -Force;Remove-Item $expand -Recurse -Force
}
$env:PATH="$nodeDir;$env:PATH";$bridge=Join-Path $installRoot 'bridge-candidate'
    Push-Location $bridge;try{& (Join-Path $nodeDir 'npm.cmd') ci --ignore-scripts --no-audit --no-fund;if($LASTEXITCODE -ne 0){throw 'Bridge npm ci failed; rerun to resume from npm cache'}}finally{Pop-Location}
$bridgeHome=Join-Path $installRoot 'data\bridge';$bridgeSecrets=Join-Path $bridgeHome 'secrets';New-Item -ItemType Directory -Force -Path $bridgeSecrets|Out-Null
$settings | Add-Member -NotePropertyName node_exe -NotePropertyValue $nodeExe -Force
$settings | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $configPath -Encoding UTF8
$tokenPath=Join-Path $bridgeSecrets 'director-bridge.token';if(-not(Test-Path -LiteralPath $tokenPath)){$tokenBytes=New-Object byte[] 32;$rng=[Security.Cryptography.RandomNumberGenerator]::Create();try{$rng.GetBytes($tokenBytes)}finally{$rng.Dispose()};[Convert]::ToBase64String($tokenBytes)|Set-Content -LiteralPath $tokenPath -NoNewline -Encoding ascii}
if ($RegisterGlobal) {
    Import-Module (Join-Path $PSScriptRoot 'DirectorWorkbenchRegistration.psm1') -Force
    Register-DirectorWorkbench -InstallRoot $installRoot -LocalAppData $env:LOCALAPPDATA -BridgeToken $tokenPath -ResourceHome $resourceRoot -ConfigDir $configDir | ForEach-Object { Write-Host "Global Workbench registration: $_" }
} else {
    Write-Host 'Global Workbench discovery registration skipped; use explicit WorkbenchDir to connect an Agent.'
}
$protectedDirectories = @('config','data','models','assets','exports','work','logs','cache','downloads')
$ownedFiles = @()
foreach ($file in Get-ChildItem -LiteralPath $installRoot -File -Recurse -Force) {
    if (($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
    $relative = $file.FullName.Substring($installRoot.TrimEnd('\').Length).TrimStart('\')
    if ($protectedDirectories -contains (($relative -split '[\\/]')[0].ToLowerInvariant())) { continue }
    $ownedFiles += [pscustomobject]@{ relative_path=$relative; bytes=[int64]$file.Length; last_write_utc_ticks=[int64]$file.LastWriteTimeUtc.Ticks }
}
[pscustomobject]@{schema=1;product='Director-Workbench';updated_at_utc=[DateTime]::UtcNow.ToString('o');owned_files=$ownedFiles} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $configDir 'install-owned-files.json') -Encoding UTF8
Write-Host "Workbench files and locked application environments are ready: $installRoot"
Write-Host "Selected model storage: $modelRoot"
Write-Host ("Reusable model directories: {0}; indexed weight files: {1}" -f $reuseModelRoots.Count, $reuseInventory.Count)
Write-Host "Media tools inventory: $(Join-Path $configDir 'media-tools-inventory.json')"
$readinessPath = Join-Path $configDir 'production-readiness.json'
$readiness = Get-Content -LiteralPath $readinessPath -Raw | ConvertFrom-Json
$readiness.program_runtime_ready = $true
$readiness | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $readinessPath -Encoding UTF8
Write-Host ("Application runtime ready: true; active workflow models ready: {0}; production ready: false until ComfyUI node/runtime self-check" -f $readiness.model_dependencies_ready)
Write-Host "ComfyUI runtime remains external or may be installed at: $comfyRoot"
Write-Host 'No models were downloaded and no services or GPU tasks were started.'
