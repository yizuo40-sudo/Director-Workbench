Set-StrictMode -Version Latest

function Get-DirectorRegistrationHash([string]$Path) {
    $stream=[IO.File]::OpenRead($Path); $sha=[Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($sha.ComputeHash($stream))).Replace('-','').ToLowerInvariant() }
    finally { $sha.Dispose(); $stream.Dispose() }
}

function Register-DirectorWorkbench([string]$InstallRoot,[string]$LocalAppData,[string]$BridgeToken,[string]$ResourceHome,[string]$ConfigDir) {
    $registryRoot=Join-Path $LocalAppData 'DirectorWorkbench'
    $registryPath=Join-Path $registryRoot 'installation.json'
    if (Test-Path -LiteralPath $registryPath -PathType Leaf) {
        $existing=$null
        try { $existing=Get-Content -LiteralPath $registryPath -Raw|ConvertFrom-Json } catch { }
        if ($existing -and $existing.PSObject.Properties['install_dir'] -and $existing.install_dir -and [IO.Path]::GetFullPath([string]$existing.install_dir).TrimEnd('\') -eq $InstallRoot.TrimEnd('\')) {
            Write-Output 'already_registered_same_install'
            return
        }
        throw "GLOBAL_WORKBENCH_REGISTRATION_EXISTS_PRESERVED|$registryPath"
    }
    New-Item -ItemType Directory -Force -Path $registryRoot|Out-Null
    $record=[pscustomobject]@{schema=1;install_dir=$InstallRoot;bridge_url='http://127.0.0.1:18790/mcp';bridge_token_file=$BridgeToken;resource_home=$ResourceHome;registered_at_utc=[DateTime]::UtcNow.ToString('o')}
    $json=$record|ConvertTo-Json -Depth 3
    $stream=[IO.File]::Open($registryPath,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
    try{$bytes=[Text.UTF8Encoding]::new($false).GetBytes($json);$stream.Write($bytes,0,$bytes.Length);$stream.Flush($true)}finally{$stream.Dispose()}
    $receipt=[pscustomobject]@{schema=1;registry_path=$registryPath;registry_sha256=(Get-DirectorRegistrationHash $registryPath);install_dir=$InstallRoot}
    $receipt|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $ConfigDir 'global-registration.json') -Encoding UTF8
    Write-Output 'registered_new_owned_file'
}

function Unregister-DirectorWorkbench([string]$InstallRoot,[string]$LocalAppData,[string]$ConfigDir) {
    $registryPath=Join-Path (Join-Path $LocalAppData 'DirectorWorkbench') 'installation.json'
    $receiptPath=Join-Path $ConfigDir 'global-registration.json'
    if (-not (Test-Path -LiteralPath $receiptPath -PathType Leaf)) { return 'no_owned_registration_receipt' }
    if (-not (Test-Path -LiteralPath $registryPath -PathType Leaf)) { return 'registration_already_absent' }
    $receipt=Get-Content -LiteralPath $receiptPath -Raw|ConvertFrom-Json
    $matchesPath=[IO.Path]::GetFullPath([string]$receipt.registry_path) -eq [IO.Path]::GetFullPath($registryPath)
    $matchesOwner=[IO.Path]::GetFullPath([string]$receipt.install_dir).TrimEnd('\') -eq $InstallRoot.TrimEnd('\')
    $matchesHash=(Get-DirectorRegistrationHash $registryPath) -eq ([string]$receipt.registry_sha256).ToLowerInvariant()
    if (-not ($matchesPath -and $matchesOwner -and $matchesHash)) { return 'existing_registry_preserved_receipt_mismatch' }
    Remove-Item -LiteralPath $registryPath -Force
    return 'owned_registration_removed'
}

Export-ModuleMember -Function Register-DirectorWorkbench,Unregister-DirectorWorkbench
