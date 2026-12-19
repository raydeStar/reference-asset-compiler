<#
.SYNOPSIS
  Run the cooked RAC motion playtest unattended at fixed rates and write its receipt.

.DESCRIPTION
  Launches the staged game (cook_motion_playtest.ps1) once per rate, one at a
  time, windowed with rendering on. Each run plays every scenario once at
  -RACPlaytestHz and quits; the playtest holds the engine's fixed frame rate
  (UEngine::bUseFixedFrameRate) so every frame is exactly one tick of 1/Hz.
  Each run records a CSV profile, the game log, one JSON trace per scenario and
  run.json, and with -Insights an Unreal Insights trace
  (-trace=cpu,gpu,frame,bookmark,log -tracefile=). Insights is off by default:
  with it, the 5.8.4 cooked game ends its otherwise clean shutdown with exit
  code 777003 (the crash-reporting thread terminating the process), so a run
  that records it cannot also prove a clean exit. This script adds
  script adds runner.json with the exit code, wall time, nvidia-smi snapshots
  and a crash check (boot time and BlueScreen reports, workstation_guard.ps1)
  before and after the launch. A run that outlives -TimeoutSeconds is stopped
  by its own process id; nothing else is touched. A changed boot time or a new
  BlueScreen report stops everything: no further launch. It never starts beside
  another Unreal editor, cook or game process (-UnrealProcesses, and the
  game's own name), and before each launch it samples nvidia-smi -GpuSamples
  times over about -GpuSampleSeconds seconds; while either is busy (other work
  on the machine, the GPU above -GpuBusyPercent on average) it does not launch,
  waits and checks again, and after -GpuWaitMinutes it stops with the remaining
  rates unrun. Then
  scripts/ue5/motion_playtest.py replays the traces against the package firing
  rule and writes <Output>\receipt.json. The receipt never holds a verdict on
  how the motion looks; that is the artist's (play_motion_playtest.ps1).

.EXAMPLE
  .\scripts\run_motion_playtest.ps1 -Archive <evidence>\cook\playtest -Output <evidence>\playtest `
      -Package <evidence>\fw-0000-r1.zip, <evidence>\fw-0000-r2.zip
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $Archive,
    [Parameter(Mandatory = $true)][string] $Output,
    [Parameter(Mandatory = $true)][string[]] $Package,
    [ValidateSet(30, 60, 120)][int[]] $Rates = @(30, 60, 120),
    [string] $Clip,
    [int] $Revision = 0,
    [ValidateRange(10, 300)][int] $TimeoutSeconds = 60,
    [ValidateRange(0, 600)][int] $PauseSeconds = 30,
    [ValidateRange(1, 100)][int] $GpuBusyPercent = 30,
    [ValidateRange(1, 20)][int] $GpuSamples = 3,
    [ValidateRange(0, 300)][int] $GpuSampleSeconds = 30,
    [ValidateRange(0, 600)][int] $GpuWaitMinutes = 45,
    # Process names this never launches beside, as well as the game's own.
    [string[]] $UnrealProcesses = @('UnrealEditor*', 'UnrealGame*', 'UnrealBuildTool', 'ShaderCompileWorker'),
    # Also record an Unreal Insights trace (see the description for what it costs).
    [switch] $Insights,
    [int] $ResX = 1280,
    [int] $ResY = 720,
    [string] $CompilerPython
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$archivePath = [System.IO.Path]::GetFullPath($Archive)
$cookReceipt = "$archivePath.cook.json"
if (-not (Test-Path -LiteralPath $cookReceipt)) { throw "No cook receipt at $cookReceipt; cook with scripts/cook_motion_playtest.ps1 first." }
$cook = Get-Content -LiteralPath $cookReceipt -Raw | ConvertFrom-Json
if ($cook.schema -ne 'reference-asset-compiler.ue-motion-playtest-cook.v1' -or $cook.configuration -ne 'Development') {
    throw "$cookReceipt is not a Development motion playtest cook."
}
$exe = [string]$cook.executable
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "The cooked game is missing: $exe" }
$outputPath = [System.IO.Path]::GetFullPath($Output)
if (Test-Path -LiteralPath $outputPath) { throw "Output exists: $outputPath. Choose a fresh folder." }
# powershell -File passes "-Package a,b" as one string: split it here.
$packages = @($Package | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim().Trim('"') } | Where-Object { $_ } |
    ForEach-Object { [System.IO.Path]::GetFullPath($_) })
foreach ($item in $packages) { if (-not (Test-Path -LiteralPath $item)) { throw "Package not found: $item" } }
$compilerPython = & (Join-Path $PSScriptRoot 'resolve_python.ps1') -Python $CompilerPython
$guard = Join-Path $PSScriptRoot 'workstation_guard.ps1'
$utf8 = New-Object System.Text.UTF8Encoding $false

function Write-Json([string] $Path, $Value) {
    [System.IO.File]::WriteAllText($Path, ($Value | ConvertTo-Json -Depth 8), $utf8)
}

# Wait until no other Unreal process runs and the GPU is quiet enough not to stack this run on
# someone else's work. Gives up after -GpuWaitMinutes; never touches the other work.
function Wait-ClearToLaunch {
    $deadline = [DateTime]::UtcNow.AddMinutes($GpuWaitMinutes)
    $unrealNames = @($UnrealProcesses) + @([System.IO.Path]::GetFileNameWithoutExtension($exe))
    $rounds = @()
    while ($true) {
        $busy = @(Get-Process -Name $unrealNames -ErrorAction SilentlyContinue | ForEach-Object { "$($_.ProcessName) $($_.Id)" })
        $samples = @()
        if (-not $busy.Count) {
            for ($i = 0; $i -lt $GpuSamples; $i++) {
                if ($i -gt 0 -and $GpuSamples -gt 1) { Start-Sleep -Seconds ([math]::Floor($GpuSampleSeconds / ($GpuSamples - 1))) }
                $snapshot = & $guard
                if ($snapshot.gpu) { $samples += [double]$snapshot.gpu.utilization_percent }
            }
        }
        $average = $(if ($samples.Count) { ($samples | Measure-Object -Average).Average } else { $null })
        $rounds += [ordered]@{ taken_utc = [DateTime]::UtcNow.ToString('o'); other_unreal = $busy
            utilization_percent = $samples; average = $average }
        if ($busy.Count) {
            $reason = "another Unreal process was running ($($busy -join ', '))"
        } elseif ($null -ne $average -and $average -gt $GpuBusyPercent) {
            $reason = "the GPU averaged $([math]::Round($average, 1))% (over $GpuBusyPercent%)"
        } else {
            return [ordered]@{ clear = $true; threshold = $GpuBusyPercent; rounds = $rounds
                note = $(if ($null -eq $average) { 'nvidia-smi unavailable' } else { $null }) }
        }
        if ([DateTime]::UtcNow -ge $deadline) { return [ordered]@{ clear = $false; reason = $reason; threshold = $GpuBusyPercent; rounds = $rounds } }
        Write-Host "MOTION_PLAYTEST_WAITING $reason; not launching yet."
        Start-Sleep -Seconds 120
    }
}

New-Item -ItemType Directory -Path $outputPath | Out-Null
$first = & $guard
$stopped = $null
foreach ($hz in $Rates) {
    $folder = Join-Path $outputPath "${hz}hz"
    New-Item -ItemType Directory -Path $folder | Out-Null
    $before = & $guard
    $sinceStart = & $guard -Compare -Before $first -After $before
    if (-not $sinceStart.clean) {
        $stopped = "the machine went down or reported a BlueScreen before the $hz Hz launch"
        Write-Json (Join-Path $folder 'runner.json') ([ordered]@{
            schema = 'reference-asset-compiler.ue-motion-playtest-runner.v1'; tick_hz = $hz; launched = $false
            refused = $stopped; crash_check = $sinceStart })
        break
    }
    $gpuGate = Wait-ClearToLaunch
    if (-not $gpuGate.clear) {
        $stopped = "$($gpuGate.reason) for $GpuWaitMinutes minutes before the $hz Hz launch"
        Write-Json (Join-Path $folder 'runner.json') ([ordered]@{
            schema = 'reference-asset-compiler.ue-motion-playtest-runner.v1'; tick_hz = $hz; launched = $false
            refused = $stopped; gpu_gate = $gpuGate })
        break
    }
    $before = & $guard
    $trace = Join-Path $folder "insights-${hz}hz.utrace"
    $log = Join-Path $folder 'game.log'
    $arguments = @('-windowed', "-ResX=$ResX", "-ResY=$ResY", '-nosplash', '-nosound', '-unattended',
        "-RACPlaytestHz=$hz", "`"-RACPlaytestOut=$folder`"", '-RACPlaytestQuit', "`"-abslog=$log`"")
    if ($Insights) { $arguments += @('-trace=cpu,gpu,frame,bookmark,log', "`"-tracefile=$trace`"") }
    if ($Clip) { $arguments += "-RACPlaytestClip=$Clip" }
    if ($Revision -gt 0) { $arguments += "-RACPlaytestRevision=$Revision" }
    Write-Host "MOTION_PLAYTEST_LAUNCH ${hz}Hz gpu=$($before.gpu.utilization_percent)% $($before.gpu.memory_used_mib) MiB"
    $started = [DateTime]::UtcNow
    $game = Start-Process -FilePath $exe -ArgumentList $arguments -WorkingDirectory (Split-Path -Parent $exe) -WindowStyle Normal -PassThru
    # Windows PowerShell only keeps the exit code of a process whose handle was taken while it ran.
    $null = $game.Handle
    $timedOut = -not $game.WaitForExit($TimeoutSeconds * 1000)
    if ($timedOut) {
        # Only the process this script started, by its id.
        Stop-Process -Id $game.Id -Force -ErrorAction SilentlyContinue
        $null = $game.WaitForExit(15000)
    }
    $wall = ([DateTime]::UtcNow - $started).TotalSeconds
    $exitCode = $(if ($timedOut) { $null } else { $game.ExitCode })
    $after = & $guard
    $check = & $guard -Compare -Before $before -After $after
    $traceBytes = $(if (Test-Path -LiteralPath $trace) { (Get-Item -LiteralPath $trace).Length } else { 0 })
    Write-Json (Join-Path $folder 'runner.json') ([ordered]@{
        schema = 'reference-asset-compiler.ue-motion-playtest-runner.v1'
        tick_hz = $hz
        launched = $true
        executable = $exe
        arguments = $arguments
        pid = $game.Id
        exit_code = $exitCode
        timed_out = $timedOut
        wall_seconds = [math]::Round($wall, 3)
        insights_requested = [bool]$Insights
        insights_trace = $(if ($Insights) { Split-Path -Leaf $trace } else { $null })
        insights_trace_bytes = $traceBytes
        log = (Split-Path -Leaf $log)
        crash_check = $check
        nvidia_smi_before = $before.gpu
        gpu_gate = $gpuGate
        nvidia_smi_after = $after.gpu
        started_utc = $started.ToString('o')
    })
    Write-Host "MOTION_PLAYTEST_EXIT ${hz}Hz exit=$exitCode timed_out=$timedOut wall=$([math]::Round($wall, 1))s trace=$traceBytes bytes clean=$($check.clean)"
    if (-not $check.clean) {
        $stopped = "the crash check after the $hz Hz launch was not clean"
        break
    }
    if ($hz -ne $Rates[-1] -and $PauseSeconds -gt 0) { Start-Sleep -Seconds $PauseSeconds }
}
if ($stopped) {
    Write-Host "MOTION_PLAYTEST_STOPPED $stopped. Nothing further was launched."
    exit 3
}

$receipt = Join-Path $outputPath 'receipt.json'
$receiptArgs = @((Join-Path $PSScriptRoot 'ue5\motion_playtest.py'), 'receipt', '--runs', $outputPath, '--output', $receipt, '--rates') +
    @($Rates | ForEach-Object { "$_" })
foreach ($item in $packages) { $receiptArgs += @('--package', $item) }
$previous = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
    & $compilerPython @receiptArgs
    $code = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $previous
}
if ($code -eq 0) {
    Write-Host "MOTION_PLAYTEST_MEASURED $receipt -- the numbers hold. How it looks is the artist's call: scripts/play_motion_playtest.ps1."
} else {
    Write-Host "MOTION_PLAYTEST_PROBLEMS $receipt (exit $code). Read its problems before anyone judges the motion."
}
exit $code
