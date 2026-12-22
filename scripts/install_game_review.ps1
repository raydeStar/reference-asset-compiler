<#
.SYNOPSIS
  Make a reviewed character the game's playable hero, check it, or put the last one back.
.DESCRIPTION
  -Mode install backs up the player Blueprint, installs the character, then reads it back in a fresh process. If
  anything did not stick, the backup is put straight back. -Mode verify only reads. -Mode undo restores a backup.
  -Set melee_trace_radius=90 also sets a number on the player itself.
  Installing changes the game people play: ask the artist first (docs/GAME_REVIEW.md, Install it).
.EXAMPLE
  .\scripts\install_game_review.ps1 -Review .\work\remora\game\attempt01 -Mode install
.EXAMPLE
  .\scripts\install_game_review.ps1 -Review .\work\remora\game\attempt01 -Mode undo
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $Review,
    [ValidateSet('install', 'verify', 'undo')][string] $Mode = 'verify',
    [string[]] $Set = @(),
    [string] $Blueprint
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$attempt = (Resolve-Path -LiteralPath $Review).Path
function Read-Json($path) { Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json }
$job = Read-Json (Join-Path $attempt 'job.json')
# an attempt keeps its receipt in 06-unreal; a coat review (build_coat_review.py) keeps it beside its job
$folder = @((Join-Path $attempt '06-unreal'), $attempt) | Where-Object { Test-Path -LiteralPath (Join-Path $_ 'import.json') } |
    Select-Object -First 1
if (-not $folder) { throw "no import.json under $attempt; run the review through Unreal first" }
if (-not (Read-Json (Join-Path $folder 'import.json')).ok) { throw "that review's Unreal import failed; it cannot be installed" }
$settings = [ordered]@{}
foreach ($pair in @($Set | ForEach-Object { $_ -split ',' } | Where-Object { $_.Trim() })) {
    if ($pair.Trim() -notmatch '^([a-z][a-z0-9_]*)=(-?[0-9]+(?:\.[0-9]+)?)$') { throw "-Set takes name=number, not '$pair'" }
    $settings[$Matches[1]] = [double]::Parse($Matches[2], [Globalization.CultureInfo]::InvariantCulture)
}
$project = [string]$job.unreal.project
if (-not $Blueprint) { $Blueprint = [string]$job.unreal.player_blueprint }
if ($Blueprint -notlike '/Game/*') { throw 'the player Blueprint must be under /Game/' }
$asset = Join-Path (Split-Path -Parent $project) ('Content\' + $Blueprint.Substring(6).Replace('/', '\') + '.uasset')
if (-not (Test-Path -LiteralPath $asset)) { throw "no player Blueprint at $asset" }
$running = @(Get-CimInstance Win32_Process -Filter "Name like 'UnrealEditor%'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$(Split-Path -Leaf $project)*" })
if ($running.Count) { throw "Unreal is running on this project (pid $(($running | ForEach-Object ProcessId) -join ', ')); close it first" }
$out = Join-Path $attempt '08-install'
New-Item -ItemType Directory -Force -Path $out | Out-Null
$stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss-fff')
$leaf = [System.IO.Path]::GetFileNameWithoutExtension($asset)

function Invoke-Editor([string] $step) {
    $receipt = Join-Path $out "$stamp-$step.json"
    $env:RAC_INSTALL_MODE = $step; $env:RAC_INSTALL_REVIEW = $folder; $env:RAC_INSTALL_BLUEPRINT = $Blueprint
    $env:RAC_INSTALL_SETTINGS = ($settings | ConvertTo-Json -Compress); $env:RAC_INSTALL_OUT = $receipt
    & (Join-Path $job.unreal.engine_dir 'UnrealEditor-Cmd.exe') $project '-run=pythonscript' `
        "-script=$(Join-Path $PSScriptRoot 'ue5\game_review_install.py')" -NullRHI -unattended -nop4 -nosplash -nosound -stdout `
        "-abslog=$(Join-Path $out "$stamp-$step.log")" | Out-Null
    if (-not (Test-Path -LiteralPath $receipt)) { return [pscustomobject]@{ ok = $false; error = "Unreal wrote no receipt; see $out\$stamp-$step.log" } }
    Read-Json $receipt
}
function Get-Problem($result) {
    if ($result.PSObject.Properties['error']) { return $result.error }
    'did not match: ' + (@($result.wrong) -join ', ')
}

if ($Mode -eq 'undo') {
    $backup = Get-ChildItem -LiteralPath $out -Filter "*-$leaf.uasset" | Where-Object Name -NotLike 'undone-*' | Sort-Object Name | Select-Object -Last 1
    if (-not $backup) { throw "no backup of $leaf in $out" }
    Copy-Item -LiteralPath $asset -Destination (Join-Path $out "undone-$stamp-$leaf.uasset")
    Copy-Item -LiteralPath $backup.FullName -Destination $asset -Force
    Write-Host "GAME_INSTALL_UNDONE $($backup.Name) is back"
    return
}
if ($Mode -eq 'verify') {
    $read = Invoke-Editor 'verify'
    if (-not $read.ok) { throw "not installed as this review asks; $(Get-Problem $read)" }
    Write-Host "GAME_INSTALL_OK $($read.now.mesh)"
    return
}
$backup = Join-Path $out "$stamp-$leaf.uasset"
Copy-Item -LiteralPath $asset -Destination $backup
$done = Invoke-Editor 'install'
$read = if ($done.ok) { Invoke-Editor 'verify' } else { $done }
if (-not $read.ok) {
    Copy-Item -LiteralPath $backup -Destination $asset -Force
    Remove-Item -LiteralPath $backup      # it holds what is in place again: undo must reach the install before it
    throw "install failed and the player was put back; $(Get-Problem $read)"
}
Write-Host "GAME_INSTALL_DONE $($read.now.mesh)"
Write-Host "  undo: -Mode undo (backup $backup)"
Write-Host '  now run the game''s own test suite: a new body can move a hit, a grab or a reach.'
