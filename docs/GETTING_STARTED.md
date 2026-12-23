# Getting started

*Type: reference*

This walks you from a fresh clone to a playable UE5 gallery. Nothing here is
hidden behind chat history: every command is one you can run again.

## You will need

Be honest with yourself about this list before you start. The pipeline is
split so that the expensive parts are optional, but the parts you skip are
the parts that produce new characters.

| Need | For what | Notes |
|---|---|---|
| **Windows 10/11** | everything | The drivers are PowerShell and the AI stages were only verified on Windows. |
| **Python 3.11 or 3.12** | ledger, gates, packaging | `py -3.12` on the PATH. `pip install -e ".[dev]"` pulls numpy, Pillow, scipy. |
| **Blender 5.2 LTS** | retopology, UVs, rigging, deformation tests, renders | Free. Found automatically in Steam or Program Files; else set `RAC_BLENDER`. |
| **Unreal Engine 5.8** | import verification, gallery, cook | Free (Epic launcher). Needs the Third Person template that ships with it. |
| **Disk** | see the tiers below | About 32 GiB for a fresh one-image AI stack, 37 GiB with both shape modes; keep 45 to 50 GiB free, or 60 GiB for working room. The no-AI route is about 5 GB. Exact byte counts are in `docs/AI_STAGES_SETUP.md`. |
| **NVIDIA GPU, 12 GB or more** | AI geometry and AI texturing only | Verified on an RTX 4090 (24 GB), with memory capped to stand in for a 12 GB card; not yet run on a physical one. The studio painter (any `--atlas`, every section and part pass) needs 10.5 GiB free, so a 12 GB card, at every sheet up to 8192; the legacy painter refuses to start under 21 GiB (21,504 MiB) free; geometry needs 8 GiB in either mode (measured; 10 GiB with stage release off). |
| **Hunyuan3D checkouts + weights** | AI geometry and texturing | A separate studio tree named by `RAC_LEGACY_ROOT`: Hunyuan3D-2/2mv for shape and Hunyuan3D-Paint 2.1 for the existing mesh. Exact sizes and layout are in `docs/AI_STAGES_SETUP.md`. |
| **ComfyUI + wrapper nodes** (optional) | historical geometry graph or future guidance-view generation | Not required by the one-image operator. The preserved graph is `workflows/geometry/comfyui/hy3d_final_cut.json`. |
| **Auto-Rig Pro** (optional, paid) | better humanoid binding | Not required. `run_rig_candidate.ps1` uses it when present and falls back to the free landmark rig otherwise; see *Rigging with or without Auto-Rig Pro*. |
| **Google GNM** (optional, free) | joints where a body has them | Not required. The free landmark rig uses it by default once `RAC_GNM_PYTHON` and `RAC_GNM_ROOT` are set; CPU only, 76 MB of weights. See [BODY_FIT.md](BODY_FIT.md). |
| **Time** | | A clone to a walkable gallery of your own prop: about an hour. A new character from an image: a working day, most of it review. |

Nothing in this repository redistributes model weights, licensed add-ons,
Unreal Engine, or the reference artwork the cat was built from.

### Optional, for characters

None of these is needed for the first asset, and all of them run on this computer.

| Need | For what | Set up |
|---|---|---|
| **Google GNM** and a Python 3.12 environment | Checking a rig's joints, facial expressions, the tongue camera | [BODY_FIT.md](BODY_FIT.md#set-it-up-once), [FACE_RIG.md](FACE_RIG.md) |
| **Node.js** and MediaPipe's model files | The live webcam pages | [BODY_LIVE.md](BODY_LIVE.md#start-it) |
| **A webcam** | Driving a face or body live | Any; the video stays in the browser tab unless you press Record |

### Disk, in tiers

| Tier | What it enables | Approximate size |
|---|---|---|
| Base | ledger, gates, prop and pre-rigged character compiles, UE gallery | 1 GB Blender + the UE 5.8 install you already have + 2 GB UE project + 0.5 GB per asset |
| AI geometry | Direct Hunyuan3D single-view or multiview shape generation | 4,928,153,166-170 bytes (4.590 GiB) per pinned shape payload + 5,970,391,978 bytes (5.560 GiB) Python environment + 268,455,880 bytes (0.250 GiB) checkout |
| AI texturing | Hunyuan3D-Paint 2.1 on your meshes | 6,887,589,708 bytes (6.415 GiB) paint + 9,092,168,676 bytes (8.468 GiB) DINOv2 + 7,025,227,469 bytes (6.543 GiB) environment + 493,949,575 bytes (0.460 GiB) checkout/RealESRGAN |

You do not need a general ComfyUI model library; the pipeline uses one graph
only as an optional historical route. The default geometry and texture stages
run their pinned Python entrypoints directly. `work/ue5-validate/Saved` and
`Intermediate` are engine scratch and safe to delete between sessions.

### Flexibility

- **Tool locations** are discovered, then overridable with `RAC_BLENDER`,
  `RAC_UNREAL_CMD`, `RAC_UNREAL_EDITOR`, and `RAC_LEGACY_ROOT`. Recipes may
  write `${RAC_LEGACY_ROOT}`; `rac_env.py` expands it. `${RAC_REPO_ROOT}` in a
  geometry request is not an environment variable: `rac geometry-preflight
  --repo-root` substitutes it.
- **Unreal version**: verified on 5.8. `setup_ue5_project.ps1` reads your
  install's `Build.version` and writes the matching engine association, with a
  warning if it is not 5.8; the editor Python calls it relies on exist from
  5.1 onward, the IK Retargeter batch API from 5.8.
- **Blender version**: verified on 5.2 LTS; the stages use `bpy` APIs that
  have been stable since 4.x.
- **Operating system**: the drivers are PowerShell and were verified on
  Windows. Every Blender stage is plain Python run with `blender -b --python`,
  so it is portable in principle; the UE stages need a platform Unreal supports.
- **Rigging**: Auto-Rig Pro if you have it, the free landmark rig if you do not.
- **GPU**: only the two AI stages need one. Everything else runs on CPU.

## 1. Clone and verify

```powershell
git clone https://github.com/raydeStar/reference-asset-compiler.git
cd reference-asset-compiler
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe scripts\rac_env.py --all
.\scripts\workflow_doctor.ps1 -Profile ledger
.\scripts\verify.ps1
```

`rac_env.py --all` prints where Blender and Unreal were found. If a line says
`not set`, point at the executable:

```powershell
$env:RAC_BLENDER        = "C:\path\to\blender.exe"
$env:RAC_UNREAL_CMD     = "C:\path\to\UnrealEditor-Cmd.exe"
$env:RAC_UNREAL_EDITOR  = "C:\path\to\UnrealEditor.exe"
```

`workflow_doctor.ps1 -Profile ledger` checks the compiler without requiring AI,
Blender or Unreal installations. Choose `geometry`, `texture`, or `ue` for those
routes; the default `all` checks every required route and probes optional add-ons.
Missing optional tools do not block a profile. Text and `-Json` both exit 0 for
ready, or 2 for missing required components; JSON includes `ok` and
`required_missing`. `-SkipAddonProbes` avoids opening background Blender probes.
The doctor checks installation readiness, not asset quality or permission to
use a busy GPU. Inference launchers retain their live GPU guards.

`verify.ps1` runs tests, Ruff, stage syntax, builds a wheel, and installs it in
a fresh temporary environment to exercise the CLI outside the checkout. It
must end with `RAC_VERIFY_OK`; building and testing the wheel may download Python
build/runtime dependencies. No models or inference are involved.

Both wrappers use `.venv` when available, then Python 3.12/3.11, then PATH.
Pass `-Python C:\path\to\python.exe` to select explicitly. For the remaining
`python` examples, activate `.venv` with `.\.venv\Scripts\Activate.ps1` or use
`.\.venv\Scripts\python.exe` in place of `python`.

For ledger-only use, install the release wheel with `python -m pip install
<wheel-file>` and run `rac --help` from any directory. External pipeline stages
still require the source checkout; installed `rac geometry-preflight` requires
`--repo-root` pointing at it, and `--workspace-root` when your asset workspaces
live somewhere other than `<checkout>/work` (the same root you gave `rac new`).
A wheel does not bundle Blender, Unreal or models.

`.\scripts\bootstrap.ps1` performs the venv creation and editable install
above in one step; `-PythonVersion 3.11` selects another interpreter.

## 2. Create the UE5 validation project

```powershell
.\scripts\setup_ue5_project.ps1
```

This writes `work\ue5-validate\RacValidate.uproject`, its config, and copies
the Third Person Blueprint character, the Mannequin content and the Input pack
from your own engine install. It never deletes anything and refuses to touch an
existing project without `-Force`.

## 3. Compile a prop you already have (no AI, no GPU)

`examples/crate/` is a complete, CC0 example: a generated OBJ cube with
normals and UVs, a 64x64 base color, and the recipe `examples/crate/crate.json`
with paths relative to the repository root. From the repository root:

```powershell
python scripts\compile_prop.py examples\crate\crate.json
python scripts\build_production.py example-crate --no-sweep --strategy passthrough --resolution 256 --samples 4 --skip-render
python scripts\promote_production.py example-crate
```

You now have `out\example-crate-production\` with an FBX, PNG maps, and a
`.ue5import.json` manifest. For your own prop, copy `examples/crate/crate.json`
to `recipes/my-crate.json` and point it at any FBX, GLB or OBJ mesh and
base-color texture on your disk (`recipes/office-chair-ai-v2.json` is the
same shape, bound to workstation paths). `examples/crate/README.md` and
`docs/PROPS.md` explain each step.

## 4. Compile a rigged character you already have

Write a recipe with `"kind": "humanoid"` or `"mascot"`, a `skeleton_profile`
from `profiles/skeletons/`, and `material_textures` with a `BaseColor` and a
packed `ORM` (R occlusion, G roughness, B metallic). Use
`recipes/orange-adventurer-cat-ai-v2-production.json` as the template. Then:

```powershell
.\scripts\compile_asset.ps1 -Recipe recipes\my-character.json
```

The skeleton must match the profile exactly: bone names, parents, count, and
at most four influences per vertex. A mismatch is a hard failure with the bone
named, not a warning.

## 5. Import, build the gallery, walk it

```powershell
$env:RAC_ROOT = (Get-Location).Path
$ue = python scripts\rac_env.py --unreal-cmd
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\import_and_verify.py" -unattended -nop4 -nosplash -stdout
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\build_gallery_level.py" -unattended -nop4 -nosplash -stdout
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\setup_gallery_playable.py" -unattended -nop4 -nosplash -stdout
& (python scripts\rac_env.py --unreal-editor) .\work\ue5-validate\RacValidate.uproject -game -windowed -ResX=1920 -ResY=1080 -NoTextureStreaming
```

Each headless run takes one to three minutes; the first compiles shaders and
takes longer. `work\ue5-verify.json` lists what the engine actually built per
asset. `work\ue5-gallery-idle.json` lists, per character, which retarget
variant was chosen and how far its pose sits from Manny's. Then record the
import in the ledger:

```powershell
python scripts\record_ue5_import.py my-character
```

## 6. Make a new character from an image

This is the route in the README diagram and in `docs/WORKFLOW_PLAYBOOK.md`.
It needs the AI stages; `docs/AI_STAGES_SETUP.md` says exactly what to install
and where. The short version:

1. `rac new <id> <image.png> --kind mascot --articulation required --skeleton-profile mascot_biped_tail`
2. Write a geometry request (omitting `mode` runs multiview, which needs front/left/back guidance views; write `"mode": "single_view"` when only the picture exists), run `run_hy3d_geometry.ps1`, review four clay views; `rac promote modeling_approval`.
3. Cleanup and retopology scripts; review matcaps and wireframes; `rac promote production_retopology`.
4. `run_texture_uv_prep.ps1`, then `run_hy3d21_texture.ps1`; review **calibrated** lit views and unlit albedo; fix landmarks with `project_ai_reference_region.py` or channels with `clamp_region_roughness.py` if needed; `package_character_texture.py`; `rac promote texture_approval`.
5. `run_rig_candidate.ps1` (Auto-Rig Pro or the free landmark rig, then `gate_rig.py` and `deform_test.py`), then `record_rig_and_skin.py` and `record_deformation.py`.
6. Write the production recipe, `compile_asset.ps1`, and step 5 above.

## 7. Run from one image without Codex

The operator command needs no coding agent and no ComfyUI server:

```powershell
$env:RAC_LEGACY_ROOT = "D:\rac-studio"
python scripts\crank_from_image.py my-lantern D:\art\lantern.png `
  --kind static_prop --height 0.55 `
  --height-reason "Measured against the 0.9 m table in the concept sheet."
```

The command resumes from retained receipts and stops at each visual gate. Look
at the directory it prints, then rerun with the requested approval option. The
static-prop route continues through direct Hunyuan3D-Paint packaging; add
`--import-ue5` to run headless import verification. Use `--prepare-only` to
create and validate the request without touching the GPU.

There is no separate operator-level texture-upscaling stage. `512` or `768`
controls the generated view resolution, **not** the final atlas size.
The installed Hunyuan3D-Paint pipeline includes RealESRGAN view enhancement,
bakes a 4096-square atlas, then exports it at 2048 square. The workshop runs
verified these sizes from actual files. Large furniture may fail the density
gate at this export size; do not waive that failure or label simple image
enlargement as newly generated detail. ComfyUI-generated wraparounds are
also not silently created; they remain a possible future input to the retained
multiview runner, with their derivation and hashes recorded.

Humanoids and mascots deliberately stop after modeling review. Their generic
deformation-aware topology and rig/export path is not complete, so the command
will not quietly ship an unproven character.

`docs/HANDOFF.md` is the worked example: every command the cat went through,
every rejection, and why.

## Rigging with or without Auto-Rig Pro

```powershell
.\scripts\run_rig_candidate.ps1 -InputMesh <approved_mesh.fbx> -Profile ue5_manny -OutputDirectory <new dir>
```

The command probes Blender for Auto-Rig Pro. With it operational and a
`-HandLandmarks` file, the Auto-Rig Pro candidate runs; without it, the free
landmark route derives the joints from the mesh and Manny's proportions,
builds the skeleton, binds, exports FBX and runs the two gates. Mascots
(`-Profile mascot_biped_tail`) always take the landmark route and need
`-RingProfile` and `-BindingReport` from the retopology and texture stages.
`rig-route.json` in the output says which route ran and why; the `landmarks/`
folder holds overlay renders to review before you trust the bones. Expect the
free route's heat weights to need touch-up on layered clothing, where it falls
back to envelope weights; that is the quality Auto-Rig Pro buys you.

## Where things live

```text
work/<asset>/state.json            the ledger: which stage passed, on what, by whom
work/<asset>/**/*.json             receipts with hashes for every attempt
docs/evidence/<asset>-*.json       compact evidence checked into Git
out/<asset>/                       compiled package + .ue5import.json
work/ue5-validate/                 the disposable UE project
docs/DECISIONS.md                  what failed and why, so you do not repeat it
```

## When something fails

- **A gate fails.** Read the JSON it wrote; the failure names the bone, the
  texel count, or the deviation. Fix the input and rerun; attempt directories
  refuse to be overwritten, so use a new attempt name.
- **A UV attempt fails.** Preserve it, diagnose the cause, and explicitly
  select a new `--uv-attempt N` when resuming `crank_from_image.py`. Retain
  that option on subsequent resumes of the same chosen UV candidate.
- **The AI paint crashed on teardown** (`-1073741819`). Its outputs were written
  before the crash and validated; do not rerun it, record it.
- **An exported paint atlas is too small.** When full-size diagnostic bakes
  survive, `scripts/recover_fullsize_paint_maps.py <paint-attempt> <fresh-dir>`
  checks correspondence and recovers those original maps without inference
  or upscaling. Resume with `--paint-map-directory <fresh-dir>` and a fresh
  `--texture-package-name prod-v3`; retain these flags on subsequent resumes.
  The new package still must pass texture checks and human review. Recovery
  cannot repair bad paint or baked lighting. See `docs/SUNSET_WORKSHOP.md`.
- **Characters look washed out in a Blender render.** Use the `calibrated`
  argument to `render_turnaround.py`. See `docs/DECISIONS.md`.
- **Characters are invisible in the UE gallery.** Check
  `work/ue5-gallery-idle.json` for `ok: false`; the retargeter needs the root
  scale compensation the setup script applies.
- **Hands twist under the retargeted idle.** Chain alignment cannot fix roll.
  Open the retargeter under `/Game/Compiled/Retargeted/<run>/Rigs/` and rotate
  `hand_l` / `hand_r` in the target retarget pose.
