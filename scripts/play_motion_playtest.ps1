<#
.SYNOPSIS
  Open the cooked RAC motion playtest in a window for a person to judge.

.DESCRIPTION
  Starts the staged game (cook_motion_playtest.ps1) windowed at a fixed tick
  (-Rate, 60 by default) and leaves it running: the scenarios loop until the
  window is closed or Esc is pressed. Nothing is measured or recorded here and
  nothing records a verdict: whether the motion looks right is the viewer's
  call, given in their own words afterwards. If the measured run's receipt
  (run_motion_playtest.ps1) is given, its outcome is shown first so nobody
  judges a run whose numbers failed without knowing it.

.EXAMPLE
  .\scripts\play_motion_playtest.ps1 -Archive <evidence>\cook\playtest -Receipt <evidence>\playtest\receipt.json
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $Archive,
    [string] $Receipt,
    [ValidateSet(30, 60, 120)][int] $Rate = 60,
    [string] $Clip,
    [int] $Revision = 0,
    [ValidateSet(0, 1)][int] $Camera = 0
)

$ErrorActionPreference = 'Stop'
$archivePath = [System.IO.Path]::GetFullPath($Archive)
$cookReceipt = "$archivePath.cook.json"
if (-not (Test-Path -LiteralPath $cookReceipt)) { throw "No cook receipt at $cookReceipt; cook with scripts/cook_motion_playtest.ps1 first." }
$cook = Get-Content -LiteralPath $cookReceipt -Raw | ConvertFrom-Json
# The receipt records where the cook put the game. Look for it at the same place
# inside this archive first, so a cooked playtest copied elsewhere still opens
# its own game rather than one at the old path.
$recordedArchive = [System.IO.Path]::GetFullPath([string]$cook.archive).TrimEnd('\')
$recordedExe = [System.IO.Path]::GetFullPath([string]$cook.executable)
$exe = $recordedExe
if ($recordedExe.StartsWith($recordedArchive + '\', [System.StringComparison]::OrdinalIgnoreCase)) {
    $exe = Join-Path $archivePath $recordedExe.Substring($recordedArchive.Length + 1)
}
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "The cooked game is missing: $exe" }

if ($Receipt) {
    $measured = Get-Content -LiteralPath ([System.IO.Path]::GetFullPath($Receipt)) -Raw | ConvertFrom-Json
    $rates = @($measured.rates | ForEach-Object { "$($_.tick_hz) Hz " + $(if ($_.passed) { 'held' } else { 'NOT held' }) }) -join ', '
    if ($measured.passed) {
        Write-Host "Measured run: passed ($rates). The numbers are fine; the look is yours to judge."
    } else {
        Write-Host "Measured run: DID NOT PASS ($rates). Read $Receipt before judging the motion."
    }
}

$log = Join-Path (Split-Path -Parent $archivePath) ('play-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + ".log")
$arguments = @('-windowed', '-ResX=1600', '-ResY=900', '-nosplash', "-RACPlaytestHz=$Rate", "-RACPlaytestCamera=$Camera", "`"-abslog=$log`"")
if ($Clip) { $arguments += "-RACPlaytestClip=$Clip" }
if ($Revision -gt 0) { $arguments += "-RACPlaytestRevision=$Revision" }
$game = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory (Split-Path -Parent $exe) -WindowStyle Normal -PassThru

Write-Host ''
Write-Host "MOTION_PLAYTEST_OPEN pid=$($game.Id) at a fixed $Rate Hz. The scenarios loop until you close the window."
Write-Host ''
Write-Host 'What to look at (the top of the screen names each scenario and what it should show):'
Write-Host '  1. performance: the hand meets the orange knob, the knob turns green while held, and the hand lets go'
Write-Host '     cleanly. Feet stay planted. No pop when the motion starts or ends.'
Write-Host '  2. move: the capsule is pushed backwards while the clip plays. The feet slide on purpose; this checks'
Write-Host '     the controller, not the art.'
Write-Host '  3. warp: an in-place clip has nothing to warp, so the request is refused and it plays where it stands.'
Write-Host '  4. cancels (before the grip, while holding, on the tick an event is due, after the release): the hand lets go on'
Write-Host '     that tick and the body eases out over 0.2 s, with no snap.'
Write-Host '  5. interrupt: another motion takes over while the knob is held; the hand lets go and it blends in.'
Write-Host ''
Write-Host 'Keys: C changes the camera, Space pauses, Esc quits.'
Write-Host ''
Write-Host 'The verdict is yours. This window measures nothing and records nothing; no tool records a verdict for you.'
Write-Host 'When you have watched it, say in your own words whether it is approved or what looks wrong.'
Write-Host "Game log: $log"
