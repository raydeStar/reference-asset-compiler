<#
.SYNOPSIS
  Build, cook and stage the RAC motion playtest as a Development Win64 game.

.DESCRIPTION
  Wraps RunUAT BuildCookRun for a marked RAC sandbox prepared with
  `scripts/ue5/motion_sandbox.py --playtest`, whose editor target is already
  built and whose map receipt (scripts/ue5/motion_playtest_map.py) says the
  playtest map was saved. The game renders: this is a real cooked game, not a
  headless run. Refuses an existing archive, never retries, keeps the full UAT
  log beside the archive, and writes <archive>.cook.json naming the staged
  game executable. It does not launch the game: run_motion_playtest.ps1 does
  the measured runs, play_motion_playtest.ps1 opens it for a person.

.EXAMPLE
  .\scripts\cook_motion_playtest.ps1 -Project <sandbox>\<Project>.uproject `
      -MapReceipt <evidence>\map.json -Archive <evidence>\cook\playtest
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $Project,
    [Parameter(Mandatory = $true)][string] $MapReceipt,
    [Parameter(Mandatory = $true)][string] $Archive,
    [string] $CompilerPython
)

$ErrorActionPreference = 'Stop'
$map = '/Game/RACMotionPlaytest/Playtest'
$projectPath = [System.IO.Path]::GetFullPath($Project)
if (-not (Test-Path -LiteralPath $projectPath -PathType Leaf)) { throw "Project not found: $projectPath" }
$sandbox = Split-Path -Parent $projectPath
$marker = Join-Path $sandbox 'rac-sandbox.json'
if (-not (Test-Path -LiteralPath $marker) -or (Get-Content -LiteralPath $marker -Raw | ConvertFrom-Json).schema -ne 'reference-asset-compiler.ue-sandbox.v1') {
    throw "$sandbox carries no RAC sandbox marker; this tool cooks only RAC sandboxes."
}
$engineConfig = Join-Path $sandbox 'Config\DefaultEngine.ini'
if (-not (Test-Path -LiteralPath $engineConfig) -or -not ((Get-Content -LiteralPath $engineConfig -Raw) -match 'RACMotionPlaytestGameMode')) {
    throw 'The sandbox is not prepared for the playtest: run scripts/ue5/motion_sandbox.py <sandbox> --playtest.'
}
$mapReceiptPath = [System.IO.Path]::GetFullPath($MapReceipt)
if (-not (Test-Path -LiteralPath $mapReceiptPath)) { throw "No map receipt at $mapReceiptPath; build the map first." }
$built = Get-Content -LiteralPath $mapReceiptPath -Raw | ConvertFrom-Json
if (-not $built.saved -or $built.map -ne $map) { throw "The map receipt does not report $map saved; nothing to cook." }

$archivePath = [System.IO.Path]::GetFullPath($Archive)
if (Test-Path -LiteralPath $archivePath) { throw "Archive exists: $archivePath. Choose a fresh one." }
$staging = "$archivePath-staging"
if (Test-Path -LiteralPath $staging) { throw "Staging folder exists: $staging. Choose a fresh archive." }

$compilerPython = & (Join-Path $PSScriptRoot 'resolve_python.ps1') -Python $CompilerPython
# Never cook a stale plugin copy: the game must be built from this checkout's RACMotion.
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    $pluginCheck = (& $compilerPython (Join-Path $PSScriptRoot 'ue5\motion_sandbox.py') $sandbox --check-plugin 2>&1 | Select-Object -Last 1)
    $pluginCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previous
}
if ($pluginCode -ne 0) {
    throw "The sandbox's RACMotion copy is not this checkout's ($pluginCheck). Run scripts/ue5/motion_sandbox.py <sandbox> --playtest and build the editor again."
}
$plugin = "$pluginCheck" | ConvertFrom-Json
$repo = Split-Path -Parent $PSScriptRoot
$revision = $null
$dirty = $null
if (Get-Command git -ErrorAction SilentlyContinue) {
    $revision = (& git -C $repo rev-parse HEAD 2>$null | Select-Object -First 1)
    $dirty = [bool](& git -C $repo status --porcelain -- integrations/unreal/RACMotion 2>$null)
}
$unrealCmd = (& $compilerPython (Join-Path $PSScriptRoot 'rac_env.py') --unreal-cmd) | Select-Object -Last 1
if ($LASTEXITCODE -ne 0 -or -not $unrealCmd) { throw 'UnrealEditor-Cmd.exe could not be resolved; set RAC_UNREAL_CMD.' }
# <Engine>/Binaries/Win64/UnrealEditor-Cmd.exe -> <Engine>/Build/BatchFiles/RunUAT.bat
$engineRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $unrealCmd))
$uat = Join-Path $engineRoot 'Build\BatchFiles\RunUAT.bat'
if (-not (Test-Path -LiteralPath $uat)) { throw "RunUAT.bat not found next to $unrealCmd" }

$log = "$archivePath.cook.log"
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $archivePath) | Out-Null
# Staging asks the local Zen server (http://[::1]:8558) through .NET's HttpClient, which honours
# HTTP(S)_PROXY and matches NO_PROXY against the bracketed IPv6 host. On a machine kept offline by a
# dead proxy, '::1' alone does not exempt it and staging fails "ZenServer is not running". Loopback only.
if ($env:HTTP_PROXY -or $env:HTTPS_PROXY) {
    $exempt = @($env:NO_PROXY -split ',' | Where-Object { $_ })
    foreach ($loopback in @('localhost', '127.0.0.1', '::1', '[::1]')) { if ($exempt -notcontains $loopback) { $exempt += $loopback } }
    $env:NO_PROXY = $exempt -join ','
}
$started = [DateTime]::UtcNow
Write-Host "MOTION_PLAYTEST_COOK_BEGIN project=$projectPath archive=$archivePath"
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$writer = New-Object System.IO.StreamWriter($log, $false, (New-Object System.Text.UTF8Encoding $false))
try {
    & $uat BuildCookRun "-project=$projectPath" -noP4 -platform=Win64 -clientconfig=Development `
        -build -nocompileeditor -cook "-map=$map" -stage -pak -archive "-stagingdirectory=$staging" `
        "-archivedirectory=$archivePath" -unattended -utf8output 2>&1 | ForEach-Object { $writer.WriteLine("$_") }
    $code = $LASTEXITCODE
} finally {
    $writer.Dispose()
    $ErrorActionPreference = $previous
}
if ($code -ne 0) { throw "Cook failed with exit code $code. No automatic retry. Log: $log" }
$name = [System.IO.Path]::GetFileNameWithoutExtension($projectPath)
$exe = Join-Path $archivePath "Windows\$name\Binaries\Win64\$name.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "The cook reported success but staged no $name.exe under $archivePath. Log: $log" }
$bytes = (Get-ChildItem -LiteralPath $archivePath -Recurse -File | Measure-Object -Property Length -Sum).Sum
$summary = [ordered]@{
    schema = 'reference-asset-compiler.ue-motion-playtest-cook.v1'
    project = $projectPath
    map = $map
    map_receipt = $mapReceiptPath
    configuration = 'Development'
    platform = 'Win64'
    archive = $archivePath
    executable = $exe
    plugin_sha256 = $plugin.sandbox_sha256
    checkout_revision = $revision
    checkout_plugin_dirty = $dirty
    bytes = $bytes
    log = $log
    started_utc = $started.ToString('o')
    completed_utc = [DateTime]::UtcNow.ToString('o')
}
[System.IO.File]::WriteAllText("$archivePath.cook.json", ($summary | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding $false))
Write-Host "MOTION_PLAYTEST_COOK_OK $exe ($([math]::Round($bytes / 1MB)) MB). Not launched."
