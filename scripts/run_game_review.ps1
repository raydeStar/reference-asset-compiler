<#
.SYNOPSIS
  The game review road: a polished character GLB to a playable review in the game, with in-game closeups.

.DESCRIPTION
  One command from a recipe (schema reference-asset-compiler.game-review-recipe.v1; see docs/GAME_REVIEW.md):

    01-single   game_review_single_mesh.py   join the meshes, bake rest morph weights (and any picked variant)
    02-rig      run_rig_candidate.ps1        landmark route, ue5_manny profile; a failed rig gate is recorded and
                                             the review goes on (review only, never production)
    02a-landmarks derive_humanoid_landmarks.py  the joints from the mesh; recipe arm_joints measured finds the elbow
                                             and wrist on the arm instead of placing them by template, and
                                             measured_shoulder the shoulder joint as well
    02a-body    rac body-fit                 the joints checked against a human body fitted inside the mesh, and
                                             corrected, when GNM is set up here (docs/BODY_FIT.md; recipe body_fit)
    02a-hands   fit_hand_landmarks.py        finger joints fitted to the hands of the mesh before rigging
                                             (recipe hand_fit false keeps Manny's template hand)
    02b-bind    game_review_bind.py          heat weights on a watertight voxel stand-in, copied to the real mesh
                                             (recipe bind.method rig keeps the rig's own weights)
    03-manny    manny_axes.py                Manny's bone axes on the landmark rig, joints and mesh unmoved
    04-finish   game_review_finish.py        rigid head + chin-measured neck weights, under-hair scatter mask,
                                             neck-turn render
    04b-coat    add_coat_chains.py           a recipe with a coat block: coat-tail bone chains, the skirt skinned to
                                             them (the import gives them the game's coat physics)
    04c-surface-check, 04d-bend-check            the finished character standing (holes, ink over the teeth) and in eight
                                             bends (cloth that a limb comes through, tears or opens); never a stop
    05-export   export_game_review.py        centimetre FBX (scale applied into the bones) + textures by slot
    06-unreal   game_review_import.py        headless import, materials and looks, Manny animations retargeted
    07-closeups game_review_play.py          in-game face (per look) and four body views, labelled sheet

  Each attempt needs a new directory. Under work/, the two newest finished attempts keep full scratch.
  Use -Keep to preserve all scratch for a particular review. See docs/CLEANUP.md.
  -Play opens the game afterwards with the character on the player pawn (-PlayLook <look> for a named look).
  -FaceLive (implies -Play; a rac face-rig character) listens on 127.0.0.1:-FaceLivePort (54777) for the webcam
  page, `rac face-live <source glb> --unreal`: while its weights arrive they drive the face, the game's own face
  component waits, and O toggles a face close-up.
  -Motion samples every animation the player uses (montages split into clips; empty ones flagged): motion.jpg.
  -Baseline also shoots the game's own hero (no swap) through the same animations at the same frames, and
  motion-compare.jpg puts the two side by side, clip by clip (implies -Motion).
  -Poses adds a pose sheet (bind, idle, walk, jog, attack, jump; four sides each) for judging the body rig.
  -Face adds the face pass: the game's face component held in each expression and each lip-sync mouth shape
  (face.jpg), with the recipe's face.mouth_morph_gain; morph names the mesh lacks are flagged on the sheet.
  -ReuseFrom takes steps 01-04 from an earlier attempt when nothing they read has changed (a look-only change runs
  in minutes). The game and editor must be closed for 06 and 07; this script refuses rather than closing them.
  The saved player Blueprint, level and default character are never modified.

.EXAMPLE
  .\scripts\run_game_review.ps1 -Recipe .\work\remora\game-review.json -OutputDirectory .\work\remora\game\attempt01 -Play
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string] $Recipe,
    [Parameter(Mandatory = $true)][string] $OutputDirectory,
    [string] $ReuseFrom,
    [string] $Compare,
    [ValidateSet('finish', 'export', 'unreal', 'closeups')][string] $Through = 'closeups',
    [switch] $Play,
    [switch] $Poses,
    [switch] $Motion,
    [switch] $Face,
    [switch] $Baseline,
    [string] $PlayLook = 'default',
    [switch] $FaceLive,
    [ValidateRange(1024, 65535)][int] $FaceLivePort = 54777,
    [string] $Blender = $env:RAC_BLENDER,
    [string] $CompilerPython,
    [int] $CloseupTimeoutSeconds = 300,
    [switch] $Keep
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# Relative paths are taken from PowerShell's location; .NET's GetFullPath would use the process directory instead
function Get-FullPath([string] $Path) { $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path) }
$repoRoot = Split-Path -Parent $PSScriptRoot
$python = & (Join-Path $PSScriptRoot 'resolve_python.ps1') -Python $CompilerPython
if (-not $Blender) {
    $Blender = (& $python (Join-Path $PSScriptRoot 'rac_env.py') --blender) | Select-Object -Last 1
    if ($LASTEXITCODE -ne 0 -or -not $Blender) { throw 'Blender could not be resolved; set RAC_BLENDER or pass -Blender.' }
}
$blenderPath = (Resolve-Path -LiteralPath $Blender).Path
$out = Get-FullPath($OutputDirectory)
if ((Test-Path -LiteralPath $out) -and @(Get-ChildItem -LiteralPath $out -Force).Count -gt 0) {
    throw "Refusing to reuse non-empty attempt directory $out; name a new one."
}
New-Item -ItemType Directory -Force -Path $out, (Join-Path $out 'logs') | Out-Null
$utf8 = New-Object System.Text.UTF8Encoding $false
$receipt = [ordered]@{ schema = 'reference-asset-compiler.game-review.v1'; review_only = $true; production_ready = $false
    started_utc = (Get-Date).ToUniversalTime().ToString('o'); steps = [ordered]@{} }
function Save-Receipt { [System.IO.File]::WriteAllText((Join-Path $out 'game-review.json'), ($receipt | ConvertTo-Json -Depth 8), $utf8) }
function Hash($path) { (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Read-Json($path) { Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json }

function Invoke-Logged {
    param([string] $Step, [string] $Exe, [string[]] $Arguments)
    $log = Join-Path $out "logs\$Step.log"
    Write-Host "[game-review] $Step" -ForegroundColor Cyan
    $started = Get-Date
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & $Exe @Arguments *> $log
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    $seconds = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
    $receipt.steps[$Step] = [ordered]@{ exit_code = $code; seconds = $seconds; log = $log }
    Save-Receipt
    if ($code -ne 0) {
        Get-Content -LiteralPath $log -Tail 20 | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
        throw "$Step failed (exit $code); see $log"
    }
}

function Invoke-Blender([string] $Step, [string[]] $Arguments) {
    Invoke-Logged -Step $Step -Exe $blenderPath -Arguments (@('--background', '--factory-startup', '--python-exit-code', '1') + $Arguments)
}

# --- the job ---------------------------------------------------------------------------------------------------
$env:PYTHONPATH = Join-Path $repoRoot 'src'
$resolveArgs = @('-m', 'reference_asset_compiler.game_review', 'resolve', (Get-FullPath $Recipe), $out, '--repo-root', $repoRoot)
if ($ReuseFrom) { $resolveArgs += @('--reuse-from', (Get-FullPath($ReuseFrom))) }
Invoke-Logged -Step '00-job' -Exe $python -Arguments $resolveArgs
$jobPath = Join-Path $out 'job.json'
$job = Read-Json $jobPath
if ($job.neck_profile -and $job.neck_profile.wider_than_both_settings) {
    Write-Warning ("Head and neck scaling overlap. The neck probe reaches {0}x width at {1} m. Check the collar before ordering a larger shirt." -f
        $job.neck_profile.peak_width_scale, $job.neck_profile.at_source_z_m)
}
if ($FaceLive -and -not $job.face_rig) { throw '-FaceLive needs a rac face-rig character (the recipe source has no face rig)' }
if (-not $ReuseFrom -and -not (Test-Path -LiteralPath $job.manny_refpose)) {      # said now, not after ten minutes of rigging
    throw "Manny's reference pose is missing ($($job.manny_refpose)). Dump it with the editor closed: UnrealEditor-Cmd.exe <project> -run=pythonscript -script=`"scripts\ue5\dump_manny_reference.py $(Split-Path $job.manny_refpose)`""
}
$paths = $job.paths
$receipt.job = $jobPath
$receipt.name = $job.name
$receipt.version = $job.version
$receipt.source = $job.source
$receipt.source_sha256 = $job.source_sha256
Save-Receipt

# --- Blender: one mesh, rig, Manny axes, finish ----------------------------------------------------------------
if ($ReuseFrom) {
    $earlier = Read-Json (Join-Path (Get-FullPath($ReuseFrom)) 'job.json')
    New-Item -ItemType Directory -Force -Path (Split-Path $paths.finish) | Out-Null
    Copy-Item -LiteralPath $earlier.paths.finish -Destination $paths.finish
    Copy-Item -LiteralPath ($earlier.paths.finish + '.json') -Destination ($paths.finish + '.json')
    $receipt.steps['01-04'] = [ordered]@{ reused_from = $earlier.paths.finish; sha256 = (Hash $paths.finish) }
    $earlierReceipt = Read-Json (Join-Path (Get-FullPath($ReuseFrom)) 'game-review.json')
    $receipt.rig_gate = $earlierReceipt.rig_gate
    if ($earlierReceipt.PSObject.Properties['bind']) { $receipt.bind = $earlierReceipt.bind }
} else {
    Invoke-Blender '01-single' @('--python', (Join-Path $repoRoot 'scripts\blender\game_review_single_mesh.py'), '--', $jobPath)

    $rigLandmarks = @()
    $drawn = @(if ($job.PSObject.Properties['drawn_points'] -and $job.drawn_points) { '--drawn-points', [string]$job.drawn_points })
    $armJoints = if ($job.PSObject.Properties['arm_joints']) { [string]$job.arm_joints } else { 'template' }
    $bodyFit = $job.PSObject.Properties['body_fit'] -and $job.body_fit
    if ($job.hand_fit -or $bodyFit -or $drawn -or $armJoints -ne 'template') {
        $landDir = $paths.landmarks
        Invoke-Blender '02a-landmarks' (@('--python', (Join-Path $repoRoot 'scripts\blender\derive_humanoid_landmarks.py'), '--',
            $paths.single, $landDir, '--profile', (Join-Path $repoRoot 'profiles\skeletons\ue5_manny.json'), '--arm-joints', $(if ($drawn) { 'template' } else { $armJoints })) + $drawn)
        $landmarksFile = Join-Path $landDir 'humanoid-landmarks.json'
        $derived = Read-Json $landmarksFile
        if ($derived.PSObject.Properties['arm_joints']) { $receipt.arm_joints = $derived.arm_joints; Save-Receipt }
        if ($bodyFit) {
            # before the hands, which are fitted from the wrist
            $bodyDir = Join-Path $landDir 'body'
            try {
                Invoke-Logged -Step '02a-body' -Exe $python -Arguments @('-m', 'reference_asset_compiler.cli', 'body-fit',
                    $paths.single, $bodyDir, '--landmarks', $landmarksFile)
                $checked = Read-Json (Join-Path $bodyDir 'body-fit.json')
                $receipt.body_fit = [ordered]@{ usable = $checked.usable; flags = $checked.flags; picture = (Join-Path $bodyDir 'body-fit.png') }
                if ($checked.usable) { $landmarksFile = $checked.landmarks.corrected }
                foreach ($flag in $checked.flags) { Write-Host "  LOOK AT $(Join-Path $bodyDir 'body-fit.png'): $flag" -ForegroundColor Yellow }
            } catch {
                if ($job.body_fit_required) { throw }
                $receipt.body_fit = [ordered]@{ usable = $false; failed = $_.Exception.Message }
                Write-Host '  the body fit failed; the derived joints are used unchecked (recipe body_fit true would stop here)' -ForegroundColor Yellow
            }
            Save-Receipt
        } elseif ($job.PSObject.Properties['body_fit_skipped'] -and $job.body_fit_skipped) {
            $receipt.body_fit = [ordered]@{ usable = $false; skipped = $job.body_fit_skipped }
            Save-Receipt
            Write-Host "  body fit not run: $($job.body_fit_skipped)" -ForegroundColor Yellow
        }
        if ($job.hand_fit) {
            $fittedLandmarks = Join-Path $landDir 'humanoid-landmarks-hands.json'
            Invoke-Blender '02a-hands' @('--python', (Join-Path $repoRoot 'scripts\blender\fit_hand_landmarks.py'), '--',
                $paths.single, $landmarksFile, $fittedLandmarks, (Join-Path $landDir 'hands'))
            $receipt.hand_fit = (Read-Json (Join-Path $landDir 'hand-fit.json')).hands
            Save-Receipt
            $landmarksFile = $fittedLandmarks
        }
        $rigLandmarks = @('-Landmarks', $landmarksFile)
    }
    $rigDir = $paths.rig
    $rigTier = @(if ($job.PSObject.Properties['character_tier'] -and $job.character_tier) { '-Tier', [string]$job.character_tier })
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $started = Get-Date
    try {
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'run_rig_candidate.ps1') `
            -InputMesh $paths.single -OutputDirectory $rigDir -Profile ue5_manny -Backbone landmark -BodyFit off -ArmJoints $armJoints -Blender $blenderPath `
            -CompilerPython $python @rigLandmarks @rigTier *> (Join-Path $out 'logs\02-rig.log')
        $rigCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previous }
    $stem = [System.IO.Path]::GetFileNameWithoutExtension($paths.single)
    $rigged = Join-Path $rigDir "${stem}_rigged.blend"
    if (-not (Test-Path -LiteralPath $rigged)) { throw "the rig route wrote no $rigged; see logs\02-rig.log" }
    $gate = Join-Path $rigDir 'gate-rig.json'
    $gateFailures = @()
    if (Test-Path -LiteralPath $gate) { $gateFailures = @((Read-Json $gate).failures) }
    $receipt.steps['02-rig'] = [ordered]@{ exit_code = $rigCode; seconds = [math]::Round(((Get-Date) - $started).TotalSeconds, 1)
        rigged_blend = $rigged; log = (Join-Path $out 'logs\02-rig.log') }
    $receipt.rig_gate = [ordered]@{ passed = ($rigCode -eq 0); failures = $gateFailures
        note = 'A review in the game does not need the production rig gate; a failed gate is recorded, never waived.' }
    Save-Receipt
    if ($gateFailures.Count) { Write-Host "  rig gate failed (recorded, review continues): $($gateFailures -join '; ')" -ForegroundColor Yellow }

    if ($job.bind.method -eq 'voxel_heat') {
        Invoke-Logged -Step '02b-bind' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $rigged,
            '--python', (Join-Path $repoRoot 'scripts\blender\game_review_bind.py'), '--', $jobPath, $paths.bound)
        $receipt.bind = Read-Json ($paths.bound + '.json')
        $rigged = $paths.bound
        Save-Receipt
    }
    if (-not (Test-Path -LiteralPath $job.manny_refpose)) {      # looked at before the rig too; it can go missing in between
        throw "Manny's reference pose is missing ($($job.manny_refpose)). Dump it with the editor closed: UnrealEditor-Cmd.exe <project> -run=pythonscript -script=`"scripts\ue5\dump_manny_reference.py $(Split-Path $job.manny_refpose)`""
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $paths.manny) | Out-Null
    Invoke-Logged -Step '03-manny' -Exe $blenderPath -Arguments (@('--background', '--python-exit-code', '1', $rigged,
        '--python', (Join-Path $repoRoot 'scripts\blender\manny_axes.py'), '--', $job.manny_refpose, $paths.manny) + @(if ($drawn) { '--level-feet' }))
    $neckPng = Join-Path (Split-Path $paths.finish) 'neck-pose.png'
    Invoke-Logged -Step '04-finish' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $paths.manny,
        '--python', (Join-Path $repoRoot 'scripts\blender\game_review_finish.py'), '--', $jobPath, $paths.finish, $neckPng)
}
$receipt.finish = Read-Json ($paths.finish + '.json')
$receipt.finish_blend = $paths.finish
$receipt.finish_sha256 = Hash $paths.finish
Save-Receipt
if ($Through -eq 'finish') { Write-Host "GAME_REVIEW_DONE through finish: $out"; return }

$exportFrom = $paths.finish
if ($job.face_bones) {
    Invoke-Logged -Step '04-face-bones' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $exportFrom,
        '--python', (Join-Path $repoRoot 'scripts\blender\game_review_face_bones.py'), '--', $jobPath)
    $exportFrom = $paths.facial
    $receipt.face_bones = Read-Json ($exportFrom + '.json')
    $receipt.facial_sha256 = Hash $exportFrom
    Save-Receipt
}
if ($null -ne $job.coat) {        # after the finish, so a reused finish still gets its coat; never saved over it
    $coatReceipt = Join-Path (Split-Path $paths.coated) "$($job.name).coat.json"
    Invoke-Logged -Step '04b-coat' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $exportFrom,
        '--python', (Join-Path $repoRoot 'scripts\blender\add_coat_chains.py'), '--', '--profile', $jobPath,
        '--receipt', $coatReceipt, '--save-blend', $paths.coated, '--no-export')
    $receipt.coat = Read-Json $coatReceipt
    $receipt.coated_blend = $paths.coated
    $receipt.coated_sha256 = Hash $paths.coated
    $exportFrom = $paths.coated
    Save-Receipt
}
# What the game would show and Blender hides: holes in single-sided cloth, ink over the teeth. Recorded, never a stop.
Invoke-Logged -Step '04c-surface-check' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $exportFrom,
    '--python', (Join-Path $repoRoot 'scripts\blender\game_review_surface_check.py'), '--', $jobPath, $paths.surface)
$receipt.surface_check = Read-Json (Join-Path $paths.surface 'surface-check.json')
Save-Receipt
foreach ($item in @($receipt.surface_check.look_at)) {
    Write-Host "  LOOK AT $($item.picture): $($item.fault). Fix: $($item.fix) (docs\GAME_REVIEW_FIXES.md)" -ForegroundColor Yellow
}
# The same character bent as the game bends it, with the weights the game gets: 02-rig bent only the first rig.
try {
    Invoke-Logged -Step '04d-bend-check' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $exportFrom,
        '--python', (Join-Path $repoRoot 'scripts\blender\game_review_bend_check.py'), '--', $jobPath, $paths.bend)
    $receipt.bend_check = Read-Json (Join-Path $paths.bend 'bend-check.json')
} catch {      # pictures to look at, never a stop: Blender crashed here once (2026-12-31) and passed on the same data the next time
    $receipt.bend_check = @{ failed = "$_"; look_at = @(); sheet = $null }
    Write-Host "  NO BEND PICTURES: $_. The build goes on; run again with -ReuseFrom for them." -ForegroundColor Yellow
}
Save-Receipt
foreach ($item in @($receipt.bend_check.look_at)) {
    Write-Host "  LOOK AT $($item.picture): $($item.fault), $($item.bend), $($item.material). Fix: $($item.fix) (docs\GAME_REVIEW_FIXES.md)" -ForegroundColor Yellow
}
if ($receipt.bend_check.sheet) { Write-Host "  every bend: $($receipt.bend_check.sheet)" }
Invoke-Logged -Step '05-export' -Exe $blenderPath -Arguments @('--background', '--python-exit-code', '1', $exportFrom,
    '--python', (Join-Path $repoRoot 'scripts\blender\export_game_review.py'), '--', $jobPath)
$receipt.fbx = $paths.fbx
$receipt.fbx_sha256 = Hash $paths.fbx
if ($job.face_bones) {
    Invoke-Blender '05-face-check' @('--python', (Join-Path $repoRoot 'scripts\blender\check_exported_face_bones.py'), '--', $jobPath)
    $receipt.face_probe = Read-Json ($paths.fbx + '.bones.json')
}
Save-Receipt
if ($Through -eq 'export') { Write-Host "GAME_REVIEW_DONE through export: $out"; return }

# --- Unreal ----------------------------------------------------------------------------------------------------
$project = $job.unreal.project
$engine = $job.unreal.engine_dir
$running = @(Get-CimInstance Win32_Process -Filter "Name like 'UnrealEditor%'" |
    Where-Object { $_.CommandLine -and $_.CommandLine -like "*$(Split-Path -Leaf $project)*" })
if ($running.Count) {
    throw "Unreal is running on this project (pid $(($running | ForEach-Object ProcessId) -join ', ')); close it, then rerun with -ReuseFrom $out"
}
$dest = [string]$job.unreal.dest
if ($dest -like '/Game/RAC/*') {      # the review's own folder: cleared on disk too (a failed import can leave it locked)
    $folder = Join-Path (Split-Path -Parent $project) ('Content\' + $dest.Substring(6).Replace('/', '\'))
    if (Test-Path -LiteralPath $folder) { [System.IO.Directory]::Delete($folder, $true) }
}
New-Item -ItemType Directory -Force -Path $paths.unreal | Out-Null
$env:RAC_GAME_REVIEW_JOB = $jobPath
Invoke-Logged -Step '06-unreal' -Exe (Join-Path $engine 'UnrealEditor-Cmd.exe') -Arguments @($project, '-run=pythonscript',
    "-script=$(Join-Path $repoRoot 'scripts\ue5\game_review_import.py')", '-unattended', '-EnablePlugins=GeometryScripting', '-nop4', '-nosplash', '-stdout',
    "-abslog=$(Join-Path $out 'logs\06-unreal-engine.log')")
$import = Read-Json (Join-Path $paths.unreal 'import.json')
if (-not $import.ok) { throw "the Unreal import failed: see $(Join-Path $paths.unreal 'import.json')" }
$receipt.unreal = [ordered]@{ mesh = $import.mesh; retargeted = $import.retargeted; cut = $import.cut_no_manny_source
    looks = @($job.looks.PSObject.Properties | ForEach-Object { $_.Name }) }
Save-Receipt
if ($Through -eq 'unreal') { Write-Host "GAME_REVIEW_DONE through unreal: $out"; return }

function Test-LevelLoaded([string] $Log) {
    return (Test-Path -LiteralPath $Log) -and [bool](Select-String -LiteralPath $Log -SimpleMatch 'Bringing World' -Quiet)
}

function Get-GameFailure([string] $What, [System.Diagnostics.Process] $Game, [bool] $Ended, [string] $Log) {
    # why there are no pictures: the engine crashed, or it ran and never finished
    if (-not $Ended) { return "no $What within $CloseupTimeoutSeconds s; see $Log" }
    $said = @(if (Test-Path -LiteralPath $Log) { Select-String -LiteralPath $Log -Pattern '(Assertion failed: .*|Fatal error.*|Unhandled Exception.*)' })
    $why = if ($said) { $said[0].Matches[0].Value.Trim() } else { "exit code $($Game.ExitCode), no reason in the log" }
    if (-not (Test-LevelLoaded $Log)) {
        return "Unreal stopped while it was starting, before it loaded the character, so the character is not to blame: $why. If it keeps happening, let other heavy work finish and run again into a new folder with -ReuseFrom $out. See $Log."
    }
    return "Unreal stopped after the level had loaded, so look at the character first: $why. See $Log"
}

function Start-Game([string] $Mode, [string] $Log) {
    $env:RAC_GAME_REVIEW_MODE = $Mode
    $res = $job.unreal.resolution
    Start-Process -FilePath (Join-Path $engine 'UnrealEditor.exe') -PassThru -ArgumentList @("`"$project`"", $job.unreal.level,
        '-game', '-windowed', "-ResX=$($res[0])", "-ResY=$($res[1])", '-nosplash', '-nop4', "-abslog=`"$Log`"",
        # new materials compile before they draw, not behind the engine's grey stand-in (game_review_play.py WARM_FRAMES)
        '-ini:Engine:[DevOptions.Shaders]:bAllowAsynchronousShaderCompiling=False',
        "-ExecCmds=`"t.MaxFPS 60,py $(Join-Path $repoRoot 'scripts\ue5\game_review_play.py')`"")
}

function Wait-Game([System.Diagnostics.Process] $Game, [string] $Done) {      # true when the game ended on its own without the file
    $waited = 0
    while (-not (Test-Path -LiteralPath $Done) -and -not (Test-Path -LiteralPath $errorFile) -and -not $Game.HasExited -and $waited -lt $CloseupTimeoutSeconds) {
        Start-Sleep -Seconds 2; $waited += 2
    }
    $ended = $Game.HasExited -and -not (Test-Path -LiteralPath $Done)
    if (-not $Game.WaitForExit(30000)) { Stop-Process -Id $Game.Id }      # only the game this script started
    return $ended
}

$env:RAC_GAME_REVIEW_POSES = $(if ($Poses) { '1' } else { '0' })
$env:RAC_GAME_REVIEW_MOTION = $(if ($Motion) { '1' } else { '0' })
$env:RAC_GAME_REVIEW_FACE = $(if ($Face) { '1' } else { '0' })
$env:RAC_GAME_REVIEW_FACE_LIVE = '0'
if ($FaceLive) { $Play = $true }
if ($Baseline) { $Motion = $true; $env:RAC_GAME_REVIEW_MOTION = '1' }
$env:RAC_GAME_REVIEW_BASELINE = '0'
if ($Motion -and $CloseupTimeoutSeconds -lt 900) { $CloseupTimeoutSeconds = 900 }      # ~20 clips x 8 frames
$done = Join-Path $paths.closeups 'done.json'
$errorFile = Join-Path $paths.unreal 'runtime-error.json'
$gameLog = Join-Path $out 'logs\07-closeups-engine.log'
$game = Start-Game 'closeups' $gameLog
$ended = Wait-Game $game $done
if ($ended -and -not (Test-LevelLoaded $gameLog)) {
    # Seen twice on 5.8, both times on a busy computer: Unreal stops in its own shader compiler (NumPendingJobs) before it opens
    # the level, and the next quiet start is fine. The cause is not known. Once more, said out loud and kept in the receipt.
    $why = Get-GameFailure 'closeups' $game $ended $gameLog
    Write-Warning "$why Starting it once more."
    $receipt.engine_restarted = $why
    Save-Receipt
    [System.IO.File]::Move($gameLog, (Join-Path $out 'logs\07-closeups-engine-stopped.log'))
    $game = Start-Game 'closeups' $gameLog
    $ended = Wait-Game $game $done
}
if (Test-Path -LiteralPath $errorFile) { throw "the in-game script failed: see $errorFile" }
if (-not (Test-Path -LiteralPath $done)) { throw (Get-GameFailure 'closeups' $game $ended $gameLog) }
if ($Baseline) {      # the game's own hero through the same clips, for the side-by-side
    $env:RAC_GAME_REVIEW_BASELINE = '1'
    $base = Start-Game 'closeups' (Join-Path $out 'logs\07-baseline-engine.log')
    $baseDone = Join-Path $paths.closeups 'baseline\done.json'
    $ended = Wait-Game $base $baseDone
    $env:RAC_GAME_REVIEW_BASELINE = '0'
    if (Test-Path -LiteralPath $errorFile) { throw "the baseline in-game script failed: see $errorFile" }
    if (-not (Test-Path -LiteralPath $baseDone)) { throw (Get-GameFailure 'baseline' $base $ended (Join-Path $out 'logs\07-baseline-engine.log')) }
}
$sheetArgs = @((Join-Path $PSScriptRoot 'game_review_sheet.py'), $out)
if ($Compare) { $sheetArgs += @('--compare', (Get-FullPath($Compare))) }
Invoke-Logged -Step '07-sheet' -Exe $python -Arguments $sheetArgs
$shots = Get-ChildItem -LiteralPath $paths.closeups -File | Where-Object { $_.Extension -in '.png', '.jpg' }
$receipt.closeups = [ordered]@{}
foreach ($shot in $shots) { $receipt.closeups[$shot.Name] = Hash $shot.FullName }
$receipt.finished_utc = (Get-Date).ToUniversalTime().ToString('o')
$receipt.scratch_policy = 'reference-asset-compiler.review-scratch.v1'
$receipt.keep_full_review = [bool]$Keep
Save-Receipt

if ($Play) {
    $env:RAC_GAME_REVIEW_LOOK = $PlayLook
    if ($FaceLive) { $env:RAC_GAME_REVIEW_FACE_LIVE = "$FaceLivePort" }
    $p = Start-Game 'play' (Join-Path $out 'logs\08-play-engine.log')
    $env:RAC_GAME_REVIEW_FACE_LIVE = '0'
    $receipt.play_pid = $p.Id
    Save-Receipt
    Write-Host "[game-review] the game is open with $($job.name) $($job.version) (pid $($p.Id))"
    if ($FaceLive) {
        Write-Host "[game-review] webcam: rac face-live `"$($job.source)`" --unreal $FaceLivePort  (O: face close-up)"
    }
}
# Only a full review may rotate scratch. A housekeeping issue never invalidates a render.
if ((Split-Path -Leaf $out) -match '^attempt[0-9]+$' -and
    $out.StartsWith((Join-Path $repoRoot 'work\'), [StringComparison]::OrdinalIgnoreCase)) {
    try {
        & $python -m reference_asset_compiler.retention $out
        if ($LASTEXITCODE -ne 0) { Write-Warning 'Review saved. The broom stayed in its cupboard.' }
    } catch {
        Write-Warning "Review saved. Housekeeping skipped this round. $_"
    }
}
Write-Host "GAME_REVIEW_DONE $out $(Join-Path $paths.closeups 'closeups.jpg')"
