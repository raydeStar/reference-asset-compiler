<#
.SYNOPSIS
  Rebuild the rigged, speaking Raider from the accepted parts, in one run folder.

.DESCRIPTION
  The recorded chain from the assembled body, the painted hand acquisition and the baked face to the final rigged
  FBX, its gate and deformation reports, review renders and the speech demo. Every stage writes under
  <Work>\build\<Run>\ and nothing outside it is overwritten, so accepted authorities stay as they are.

  Inputs (git-ignored, machine-local, made by the earlier stages in docs/RAIDER_REVAMP.md):
    <Work>\parts-v2\raider-parts-v2.blend            parts (modeling gate v2)
    <Work>\assembled\raider-v3.glb                    painted body with the painted head placed
    work\raider-hand-r\textures\paint-attempt001\raider-hand-r.glb   painted hand-only acquisition
    work\raider-hand-r\references\primary.png        and its crop; <Work>\hand-src\*.lineage.json
    <Work>\evidence\seg-proto\parts-v2.npy            the reference part map
    <Work>\prod\ue5_manny-hero.json                   resolved UE5 Manny profile, hero tier
    <Work>\face\bake-v15\face-baked.blend             the wrapped, baked speaking face (wrap_face.py, bake_face.py,
                                                      fix_neck_paint.py)
    <Work>\body-paint\attempt002-pbr\raider-body*     calibrated body paint (metallic, roughness, paint mesh) and
    <Work>\body-paint\attempt002-masks\painted-face-parts.*   its per-face part labels
    work\raider-head\textures\paint-attempt002-rough60\raider-head*   calibrated head paint
  Blender needs MPFB 2 with MakeHuman's CC0 system assets for the skin and face stages. ffmpeg muxes the video.

  Stages, in order: labels, parts, paint, hands, production, materials, landmarks, fingers, rig, skin, face, shoulders,
  mouth, look, manny, finish, check, renders, speech. -From starts at a stage when the earlier ones are already in the run
  folder; the default, hands, starts from the accepted -Parts and -Assembled inputs above. -To stops after a stage,
  so a gate can be looked at before the next one runs.

  -From labels starts from the reference picture alone, as a new character does: scripts\auto_part_map.py splits
  <Work>\<Reference> into its parts (Grounding DINO boxes, Segment Anything masks, the vocabulary in
  profiles\segmentation\humanoid-gear.json) under labels\, with review.jpg to check by eye, and project_parts.py
  carries the map onto <Work>\<Dense> as face labels, with four-view part renders. parts then reads labels\ instead
  of <Work>\<Labels>. refine_labels.py, the Raider's hand-measured clean-up, is not run. The part map is a gate:
  run -From labels -To labels first and look at labels\review.jpg and labels\parts-*.png. The labeller needs a
  Python with torch, transformers and segment_anything (-TorchPython, RAC_TORCH_PYTHON, else ComfyUI's
  python_embeded under RAC_COMFYUI or C:\Comfy).

  -From parts rebuilds the body from the dense acquisition as well, inside the run folder: the part labels re-cut
  along smooth lines (recut_labels.py), clean shells reduced once to the production density (build_parts.py
  --clean-edges --budget-scale), pattern-cut UVs (body_paint_prep.py --part-uv), a Hunyuan3D-Paint run
  (scripts\run_hy3d21_texture.ps1, which checks VRAM and never retries), part masks, the non-metal calibration and
  the painted head placed. Its inputs: <Work>\<Dense>, <Work>\<Labels>\face-labels.npy and part-names.json,
  <Work>\<Reference>, the head paint, and RAC_LEGACY_ROOT for the painter. Pass -BodyBudget above the body's
  reduced triangle count so the production stage does not collapse it a second time, and -HeadBudget low enough
  that body, hands and the stand-in acquired head stay under the rig gate's 80k hero ceiling; the final check counts
  the speaking face, eyes and teeth as well (-HandBudget 5700 made room for them on v6).

  manny puts the final rig on the UE5 Manny axes (manny_axes.py, the torso on Manny's exact frames), re-splits the
  shoulder weights (shoulder_skin.py) and makes the armour solid (rigid_parts.py). It needs a Manny reference-pose
  dump (-MannyRef, or RAC_MANNY_REFPOSE), which is Epic content and stays out of the repository.

  finish is the material pass every character gets (scripts\blender\finish_materials.py with
  profiles\materials\character-finish.json): metal, leather, cloth and skin each get their own relief, roughness,
  metalness, worn edges and grime, baked into the atlas with a new normal map. It writes
  final\raider_hero_rigged_manny_finished.blend and its maps under final\finish.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\revamp\raider\build_raider.ps1 -Run v2
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\revamp\raider\build_raider.ps1 -Run v6 -From parts -BodyBudget 52000
#>
[CmdletBinding()]
param(
    [string] $Run = (Get-Date -Format 'yyyyMMdd-HHmm'),
    [string] $Work = 'work\raider-revamp',
    [string] $HandWork = 'work\raider-hand-r',
    [string] $FaceBake = 'face\bake-v15',
    [string] $BodyPaint = 'body-paint\attempt002-pbr',
    [string] $BodyParts = 'body-paint\attempt002-masks',
    [string] $HeadPaint = 'work\raider-head\textures\paint-attempt002-rough60',
    [string] $Parts = 'parts-v2\raider-parts-v2.blend',
    [string] $Assembled = 'assembled\raider-v3.glb',
    [string] $Dense = 'sources\raider-dense-acquired.glb',
    [string] $Labels = 'parts-v2',
    [double] $BudgetScale = 0.54,
    [string] $Reference = 'sources\raider-reference-v1.png',
    [int] $BodyBudget = 46000,
    [int] $HeadBudget = 18000,
    [int] $HandBudget = 6000,
    [string] $MannyRef = $env:RAC_MANNY_REFPOSE,
    [ValidateSet('labels', 'parts', 'paint', 'hands', 'production', 'materials', 'landmarks', 'fingers', 'rig', 'skin',
                 'face', 'shoulders', 'mouth', 'look', 'manny', 'finish', 'check', 'renders', 'speech')][string] $From = 'hands',
    [ValidateSet('labels', 'parts', 'paint', 'hands', 'production', 'materials', 'landmarks', 'fingers', 'rig', 'skin',
                 'face', 'shoulders', 'mouth', 'look', 'manny', 'finish', 'check', 'renders', 'speech')][string] $To = 'speech',
    [string] $TorchPython = $env:RAC_TORCH_PYTHON,
    [string] $Blender = $env:RAC_BLENDER,
    [string] $FFmpeg
)
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
Set-Location $repo
$here = Join-Path $repo 'scripts\revamp\raider'
$W = (Resolve-Path $Work).Path
$H = (Resolve-Path $HandWork).Path
$out = Join-Path $W "build\$Run"
New-Item -ItemType Directory -Force -Path (Join-Path $out 'logs') | Out-Null
$python = & (Join-Path $repo 'scripts\resolve_python.ps1')
if (-not $Blender) { $Blender = (& $python (Join-Path $repo 'scripts\rac_env.py') --blender) | Select-Object -Last 1 }
if (-not $Blender -or -not (Test-Path -LiteralPath $Blender)) { throw 'Blender not found; set RAC_BLENDER or pass -Blender.' }

$stages = 'labels', 'parts', 'paint', 'hands', 'production', 'materials', 'landmarks', 'fingers', 'rig', 'skin', 'face',
          'shoulders', 'mouth', 'look', 'manny', 'finish', 'check', 'renders', 'speech'
$start = [array]::IndexOf($stages, $From)
$end = [array]::IndexOf($stages, $To)
if ($end -lt $start) { throw "-To $To comes before -From $From" }
function Want([string] $name) { $i = [array]::IndexOf($stages, $name); return ($i -ge $start) -and ($i -le $end) }
function Step([string] $name, [scriptblock] $body) {
    if (-not (Want $name)) { return }
    $log = Join-Path $out "logs\$name.log"
    Write-Host "[raider] $name" -ForegroundColor Cyan
    $t = [Diagnostics.Stopwatch]::StartNew()
    $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $text = (& $body *>&1 | ForEach-Object { $_.ToString() }) -join [Environment]::NewLine
        $code = $LASTEXITCODE
        [System.IO.File]::WriteAllText($log, $text, (New-Object System.Text.UTF8Encoding $false))
    }
    finally { $ErrorActionPreference = $previous }
    if ($code -ne 0) { Get-Content $log -Tail 30; throw "stage '$name' failed (exit $code); log: $log" }
    Write-Host ("[raider] {0} done in {1:n0} s" -f $name, $t.Elapsed.TotalSeconds)
}
# Blender with the user's add-ons (MPFB) or without them; a Python error fails the stage
function B([string[]] $a) { & $Blender '--background' '--python-exit-code' '1' @a }
function BF([string[]] $a) { & $Blender '--background' '--factory-startup' '--python-exit-code' '1' @a }

$assembled = Join-Path $out 'raider-assembled.glb'
$prodRaw = Join-Path $out 'raider_hero_production-raw.glb'
$prod = Join-Path $out 'raider_hero_production.glb'
$profileFile = Join-Path $W 'prod\ue5_manny-hero.json'
$fingers = Join-Path $out 'landmarks-fingers.json'
$rigDir = Join-Path $out 'rig'; $skinDir = Join-Path $out 'skin'; $faceDir = Join-Path $out 'face'
$shoulderDir = Join-Path $out 'shoulders'; $mouthDir = Join-Path $out 'mouth'; $final = Join-Path $out 'final'
New-Item -ItemType Directory -Force -Path $skinDir, $faceDir, $shoulderDir, $mouthDir, $final | Out-Null
$lineage = if (Test-Path -LiteralPath (Join-Path $W 'hand-src')) {
    Get-ChildItem (Join-Path $W 'hand-src') -Filter '*.lineage.json' | Select-Object -First 1 }
# the body this run starts from: the accepted inputs, or the parts and paint this run built itself
$partsDir = Join-Path $out 'parts'; $paintDir = Join-Path $out 'paint'
$ownBody = (Want 'paint') -or (Test-Path -LiteralPath (Join-Path $paintDir 'pbr\raider-body.obj'))
if ($ownBody) {
    $partsBlend = Join-Path $partsDir 'raider-parts-v2.blend'; $bodyGlb = Join-Path $out 'raider-body-assembled.glb'
    $bp = Join-Path $paintDir 'pbr'; $parts = Join-Path $paintDir 'masks'
} else {
    $partsBlend = Join-Path $W $Parts; $bodyGlb = Join-Path $W $Assembled
    $bp = Join-Path $W $BodyPaint; $parts = Join-Path $W $BodyParts
}

# the part labels: this run's own (labels stage) when it made them, else the accepted -Labels folder
$labelsDir = Join-Path $out 'labels'
$labelSrc = if ((Want 'labels') -or (Test-Path -LiteralPath (Join-Path $labelsDir 'face-labels.npy'))) { $labelsDir }
            else { Join-Path $W $Labels }

Step 'labels' {
    if (-not $TorchPython) {
        $comfy = if ($env:RAC_COMFYUI) { $env:RAC_COMFYUI } else { 'C:\Comfy' }
        $TorchPython = Join-Path $comfy 'python_embeded\python.exe'
    }
    if (-not (Test-Path -LiteralPath $TorchPython)) { throw "No Python with torch at $TorchPython; pass -TorchPython." }
    & $TorchPython (Join-Path $repo 'scripts\auto_part_map.py') (Join-Path $W $Reference) $labelsDir
    if ($LASTEXITCODE -ne 0) { return }
    BF @('--python', "$here\project_parts.py", '--', (Join-Path $W $Dense), (Join-Path $labelsDir 'part-ids.npy'),
        (Join-Path $labelsDir 'part-names.json'), $labelsDir, (Join-Path $labelsDir 'body-ids.npy'))
}
Step 'parts' {
    BF @('--python', "$here\recut_labels.py", '--', (Join-Path $W $Dense), (Join-Path $labelSrc 'face-labels.npy'),
        (Join-Path $labelSrc 'part-names.json'), $partsDir)
    if ($LASTEXITCODE -ne 0) { return }
    Copy-Item (Join-Path $labelSrc 'part-names.json') $partsDir
    BF @('--python', "$here\build_parts.py", '--', (Join-Path $partsDir 'dense-recut.glb'), (Join-Path $partsDir 'face-labels.npy'),
        (Join-Path $partsDir 'part-names.json'), $partsDir, '--clean-edges', '--budget-scale', "$BudgetScale")
}
Step 'paint' {
    $attempt = Join-Path $paintDir 'attempt'; $masks = Join-Path $paintDir 'masks'
    New-Item -ItemType Directory -Force -Path $attempt, $masks | Out-Null
    B @($partsBlend, '--python', "$here\body_paint_prep.py", '--', (Join-Path $paintDir 'raider-body-paintmesh'), '--part-uv')
    if ($LASTEXITCODE -ne 0) { return }
    # the wrapper checks free VRAM, never retries, and exits 0 only when the topology/UV gate passed
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'scripts\run_hy3d21_texture.ps1') `
        -Mesh (Join-Path $paintDir 'raider-body-paintmesh.glb') -Reference (Join-Path $W $Reference) `
        -OutputObj (Join-Path $attempt 'raider-body.obj') -Views 12 -Resolution 768 -RunnerKind studio -Atlas 4096
    if ($LASTEXITCODE -ne 0) { return }
    B @($partsBlend, '--python', "$here\part_uv_mask.py", '--', (Join-Path $attempt 'raider-body.obj'), $masks, '4096')
    if ($LASTEXITCODE -ne 0) { return }
    & $python "$here\nonmetal_mask.py" (Join-Path $masks 'nonmetal-uv-tris.npy') (Join-Path $masks 'nonmetal-mask.png') 4096
    if ($LASTEXITCODE -ne 0) { return }
    & $python "$here\calibrate_pbr.py" $attempt $bp --stem raider-body --mask (Join-Path $masks 'nonmetal-mask.png') --floor 0.6
    if ($LASTEXITCODE -ne 0) { return }
    BF @('--python', "$here\obj_to_glb.py", '--', "$bp\raider-body.obj", "$bp\raider-body.glb")
    if ($LASTEXITCODE -ne 0) { return }
    B @($partsBlend, '--python', "$here\place_head.py", '--', "$bp\raider-body.glb",
        (Join-Path (Resolve-Path $HeadPaint).Path 'raider-head.glb'), $bodyGlb)
}
Step 'hands' { B @($partsBlend, '--python', "$here\place_hands.py", '--',
    $bodyGlb, (Join-Path $H 'textures\paint-attempt001\raider-hand-r.glb'),
    (Join-Path $H 'references\primary.png'), $lineage.FullName, (Join-Path $W 'evidence\seg-proto\parts-v2.npy'), $assembled) }
# --body-budget: a body reduced once already (-From parts) is not collapsed again
Step 'production' { BF @('--python', "$here\prep_production.py", '--', $assembled, $prodRaw, '1.82', '--body-budget', "$BodyBudget",
    '--head-budget', "$HeadBudget", '--hand-budget', "$HandBudget") }
# materials: the body's and head's real metalness (the packed map had metallic = roughness), the plates toned to the
# reference's worn iron, the arm and chest skin to the reference's tone, and the jacket's slit below the collar closed
Step 'materials' {
    $hp = (Resolve-Path $HeadPaint).Path
    $pbr = Join-Path $out 'raider_hero_production-pbr.glb'; $toned = Join-Path $out 'raider_hero_production-toned.glb'
    BF @('--python', "$here\fix_pbr_maps.py", '--', $prodRaw, $pbr,
        "raider-body_roughness=$bp\raider-body", "raider-head_roughness=$hp\raider-head")
    if ($LASTEXITCODE -ne 0) { return }
    BF @('--python', "$here\tone_metal.py", '--', $pbr, $toned, "$bp\raider-body.obj",
        "$parts\painted-face-parts.npy", "$parts\painted-face-parts.json")
    if ($LASTEXITCODE -ne 0) { return }
    $skinned = Join-Path $out 'raider_hero_production-skin.glb'
    BF @('--python', "$here\tone_skin.py", '--', $toned, $skinned, "$bp\raider-body.obj",
        "$parts\painted-face-parts.npy", "$parts\painted-face-parts.json")
    if ($LASTEXITCODE -ne 0) { return }
    BF @('--python', "$here\fill_holes.py", '--', $skinned, $prod)
}
# run_rig_candidate.ps1 refuses a non-empty folder (it protects accepted rigs): a rerun moves the run's earlier
# rig folder aside, timestamped, and never deletes it
function Fresh([string] $dir) {
    if ((Test-Path -LiteralPath $dir) -and (Get-ChildItem -LiteralPath $dir -Force | Select-Object -First 1)) {
        Move-Item -LiteralPath $dir -Destination ("{0}.prev-{1}" -f $dir, (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
}
# landmarks: a first landmark-backbone run derives the humanoid landmarks from the production mesh
Step 'landmarks' { Fresh (Join-Path $out 'rig-landmarks'); & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'scripts\run_rig_candidate.ps1') -BodyFit off -ArmJoints template `
    -InputMesh $prod -Profile ue5_manny -ProfileFile $profileFile -Backbone landmark `
    -OutputDirectory (Join-Path $out 'rig-landmarks') -Blender $Blender }
Step 'fingers' { BF @('--python', (Join-Path $repo 'scripts\blender\measure_finger_landmarks.py'), '--', $prod,
    (Join-Path $out 'rig-landmarks\landmarks\humanoid-landmarks.json'), $fingers) }
Step 'rig' { Fresh $rigDir; & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'scripts\run_rig_candidate.ps1') -BodyFit off -ArmJoints template `
    -InputMesh $prod -Profile ue5_manny -ProfileFile $profileFile -Backbone landmark -Landmarks $fingers `
    -OutputDirectory $rigDir -Blender $Blender }
Step 'skin' { B @((Join-Path $rigDir 'raider_hero_rigged.blend'), '--python', (Join-Path $repo 'scripts\blender\skin_from_makehuman.py'), '--',
    (Join-Path $skinDir 'raider_hero_rigged.fbx'), (Join-Path $skinDir 'raider_hero_rigged.blend'), (Join-Path $skinDir 'mhskin-report.json')) }
Step 'face' { B @((Join-Path $skinDir 'raider_hero_rigged.blend'), '--python', "$here\attach_face.py", '--',
    (Join-Path $W "$FaceBake\face-baked.blend"), $assembled, "$prod.json",
    (Join-Path $faceDir 'raider_hero_rigged.fbx'), (Join-Path $faceDir 'raider_hero_rigged.blend')) }
Step 'shoulders' { B @((Join-Path $faceDir 'raider_hero_rigged.blend'), '--python', "$here\fix_shoulders.py", '--',
    (Join-Path $shoulderDir 'raider_hero_rigged.blend'), (Join-Path $shoulderDir 'raider_hero_rigged.fbx')) }
Step 'mouth' { B @((Join-Path $shoulderDir 'raider_hero_rigged.blend'), '--python', "$here\fix_mouth.py", '--',
    (Join-Path $mouthDir 'raider_hero_rigged.blend'), (Join-Path $mouthDir 'raider_hero_rigged.fbx')) }
# look: the face to the reference's look (grey-hazel eyes from MakeHuman's CC0 eye textures, skin tone, matte)
Step 'look' {
    $eyes = Get-ChildItem "$env:APPDATA\Blender Foundation\Blender" -Recurse -Filter 'brownlight_eye.png' -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $eyes) { throw 'MPFB eye textures not found (MakeHuman system assets)' }
    B @((Join-Path $mouthDir 'raider_hero_rigged.blend'), '--python', "$here\look_face.py", '--', $eyes.DirectoryName,
        (Join-Path $final 'raider_hero_rigged.blend'), (Join-Path $final 'raider_hero_rigged.fbx'))
}
$finalBlend = Join-Path $final 'raider_hero_rigged.blend'; $finalFbx = Join-Path $final 'raider_hero_rigged.fbx'
Step 'manny' {
    if (-not $MannyRef -or -not (Test-Path -LiteralPath $MannyRef)) {
        throw 'manny needs the Manny reference-pose dump: pass -MannyRef or set RAC_MANNY_REFPOSE'
    }
    $axes = Join-Path $final 'raider_hero_rigged_manny-axes.blend'
    $shoulders = Join-Path $final 'raider_hero_rigged_manny-shoulders.blend'
    B @($finalBlend, '--python', "$here\manny_axes.py", '--', $MannyRef, $axes)
    if ($LASTEXITCODE -ne 0) { return }
    B @($axes, '--python', "$here\shoulder_skin.py", '--', $shoulders)
    if ($LASTEXITCODE -ne 0) { return }
    B @($shoulders, '--python', "$here\rigid_parts.py", '--', "$bp\raider-body.obj", "$parts\painted-face-parts.npy",
        "$parts\painted-face-parts.json", (Join-Path $final 'raider_hero_rigged_manny.blend'))
}
Step 'finish' {
    $fin = Join-Path $final 'finish'; New-Item -ItemType Directory -Force -Path $fin | Out-Null
    $manny = Join-Path $final 'raider_hero_rigged_manny.blend'
    B @($manny, '--python', "$here\face_parts.py", '--', "$bp\raider-body.obj", "$parts\painted-face-parts.npy",
        "$parts\painted-face-parts.json", (Join-Path $fin 'face-parts.json'))
    if ($LASTEXITCODE -ne 0) { return }
    B @($manny, '--python', (Join-Path $repo 'scripts\blender\finish_materials.py'), '--',
        (Join-Path $final 'raider_hero_rigged_manny_finished.blend'), (Join-Path $fin 'maps'),
        '--face-parts', (Join-Path $fin 'face-parts.json'))
}
Step 'check' {
    BF @('--python', (Join-Path $repo 'scripts\blender\gate_rig.py'), '--', $finalFbx, $profileFile, (Join-Path $final 'gate-rig.json'))
    if ($LASTEXITCODE -ne 0) { return }
    BF @('--python', (Join-Path $repo 'scripts\blender\deform_test.py'), '--', $finalFbx, (Join-Path $final 'deform'),
        (Join-Path $final 'deform-report.json'), '900', 'ue5_manny')
}
Step 'renders' {
    B @($finalBlend, '--python', "$here\final_renders.py", '--', (Join-Path $final 'renders'))
    if ($LASTEXITCODE -ne 0) { return }
    B @($finalBlend, '--python', "$here\pose_sheet.py", '--', (Join-Path $final 'poses'))
    if ($LASTEXITCODE -ne 0) { return }
    B @($finalBlend, '--python', "$here\face_rig_sheet.py", '--', (Join-Path $final 'face-rig'))
}
Step 'speech' {
    $speech = Join-Path $out 'speech'
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$here\speak_line.ps1" -OutputDirectory $speech
    if ($LASTEXITCODE -ne 0) { return }
    & $python "$here\align_visemes.py" $speech
    if ($LASTEXITCODE -ne 0) { return }
    # the demo settings Mark reviewed: bigger mouth shapes capped below where the corners tear, no blinks, close shot
    $env:RAC_SPEAK_GAIN = '1.4'; $env:RAC_SPEAK_MAX = '0.7'; $env:RAC_SPEAK_BLINK = '0'; $env:RAC_SPEAK_DIST = '1.0'
    B @($finalBlend, '--python', "$here\speak_demo.py", '--', (Join-Path $speech 'visemes-aligned.json'), (Join-Path $speech 'frames'), '24')
    if ($LASTEXITCODE -ne 0) { return }
    if (-not $FFmpeg) { $FFmpeg = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source }
    if (-not $FFmpeg) { $FFmpeg = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName }
    if (-not $FFmpeg) { Write-Host 'ffmpeg not found: frames rendered, video not muxed'; return }
    & $FFmpeg -y -loglevel error -framerate 24 -start_number 1 -i (Join-Path $speech 'frames\f_%04d.png') -i (Join-Path $speech 'line.wav') `
        -c:v libx264 -crf 18 -pix_fmt yuv420p -c:a aac -shortest (Join-Path $speech 'raider-speaking.mp4')
}
Write-Host "RAIDER_BUILD_OK $out"
