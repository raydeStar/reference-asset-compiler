# Reference Asset Compiler

![A shop street in Frastown at sunset, with a red awning, stone fronts and a balcony full of toy boats](docs/images/showcase-2026-12/frastown-shops.jpg)

[![tests](https://github.com/raydeStar/reference-asset-compiler/actions/workflows/tests.yml/badge.svg)](https://github.com/raydeStar/reference-asset-compiler/actions/workflows/tests.yml)
![license](https://img.shields.io/badge/license-MIT-blue.svg)
![engine](https://img.shields.io/badge/Unreal%20Engine-5.8-black.svg)
![blender](https://img.shields.io/badge/Blender-5.2%20LTS-orange.svg)

**Turn concept art into game assets you can check and repeat.** RAC is an
open-source pipeline that takes a drawing to a textured prop or a rigged
character. AI models propose the shape and the paint. Blender, measured checks
and your own eyes decide what is kept, and every stage records exactly what went
in and what came out.

It runs on your own Windows PC, and the code is MIT licensed. Finished assets are
ordinary GLB, FBX and PNG files, with an import and check route for Unreal Engine 5.

**[Walk through Stillwater in your browser](https://markbhall.dev/stillwater/)** ·
**[Build the sample crate, no GPU needed](examples/crate/README.md)** ·
**[Set up a workstation](docs/GETTING_STARTED.md)** ·
**[Changelog](CHANGELOG.md)**

*Above: Frastown, a floating harbour town in Unreal Engine. It uses shop fronts,
roofs, lift parts and market goods made with RAC, together with scripted buildings
and some scenery from a separate asset pack.*

## New in December 2026

These are on `main`, after the [v0.5.0 release](https://github.com/raydeStar/reference-asset-compiler/releases/tag/v0.5.0).

### Go from a drawing to a painted character

One command takes a front drawing, better with a side and a back, to a character with
real fingers, painted cloth, leather, metal and skin, ready for either rig route. It
works on people, cartoon people and creatures, and one line in its file gives it a
talking face. The scan and any missing view need the GPU; the rest runs on the CPU.
[Guide](docs/DRAWN_CHARACTER.md)

### Bring a character back to its drawing

![Remora's drawing, her model before, and her model after match-artwork](docs/images/showcase-2026-12/remora-match-artwork.jpg)

`rac match-artwork` fits a finished character to the drawing it came from, then
paints it from that drawing. You mark matching points, and it draws the artwork,
before and after side by side for you to judge. It needs no GPU and no engine. It
cannot add what the model lacks: her collar and hair still differ from the drawing.
[Guide](docs/MATCH_ARTWORK.md)

### Drive a character from your webcam

![A test clip on the left, and the character following it on the right](docs/images/showcase-2026-12/body-live.gif)

`rac body-live` opens a local page where your camera moves a rigged character's
body, hands and face. You can record a take and save it as an animation in the
character's own GLB. The video stays on your computer. *The left side here is a
rendered test clip standing in for the webcam.* [Guide](docs/BODY_LIVE.md)

### Give it a face that moves

![Nine expressions on one character, from a smile to a pucker](docs/images/showcase-2026-12/face-expressions.jpg)

`rac face-rig` adds 68 expression controls to a head built on Google's open GNM
model, and `rac live-finish` repairs necks, lips and eyes that only look wrong once
they move. [Face guide](docs/FACE_RIG.md)

### Put the joints where a body has them

![The Raider looking up and the innkeeper sitting, before and after the body fit](docs/images/showcase-2026-12/body-fit.jpg)

`rac body-fit` places a human body inside the character and compares the joints, so
a head no longer turns about its nose and a skirt no longer hides the hips. It
runs on the CPU and refuses shapes that are not close to a person.
[Guide](docs/BODY_FIT.md)

### Play it

![Ennix standing in a torch-lit tomb in The Aether Wars](docs/images/showcase-2026-12/ennix-in-game.jpg)

*Ennix as the playable hero of The Aether Wars, a game in development.* The game
review road takes a character from GLB to playable, fits the hands, hips, climbing
and gliding from the character itself, and takes closeups in the game's own light.
It is wired to this one game today. [How it works](docs/GAME_REVIEW.md) ·
[What you see and how to fix it](docs/GAME_REVIEW_FIXES.md)

![Frastown at night, its windows lit in rows up the cliff](docs/images/showcase-2026-12/frastown-night.jpg)

*Frastown after dark.* It is a free Windows download, where you ride the lift and
glide off the porch: **[play it on itch.io](https://itchymeowmeow.itch.io/frastown)**
or [watch the film](https://www.youtube.com/watch?v=RLrk6WDoXiI).

**Also new:** [long coats that move](docs/GAME_REVIEW.md#coat-motion) ·
[characters reduced to a game budget](docs/GAME_WEIGHT.md) ·
[colours matched to the artwork](docs/PAINT_MATCH.md) ·
[animation packages for an engine](docs/MOTION_PACKAGE.md) ·
[sharper stone and wood up close](docs/DETAIL_LAYER.md) ·
[material wear and masks](docs/releases/material-coverage.md) ·
[optional Meshy geometry](docs/WORKFLOW_PLAYBOOK.md#optional-meshy-single-image-geometry)

## How it works

![From a single reference image to a skinned skeleton in UE5](docs/images/hero-cat-image-to-ue5.jpg)

*Left: the approved picture. Middle: the finished model in Blender. Right: its
26-bone skeleton. This cat went from one image to a playable Unreal gallery in one
working day, with two human approvals.*

No single model call produces a finished character. AI makes separate candidates,
and fixed views, measurements, posed tests and engine checks decide which one moves
on. Every stage writes a receipt with the SHA-256 of its inputs and outputs, so a
result can be traced and repeated.

| Stage | What runs | What you look at |
|---|---|---|
| Geometry | Hunyuan3D from one or several views; [TRELLIS.2](docs/TRELLIS2.md), Pixal3D or Meshy if you choose them | Clay front, three-quarter, side and back |
| Modeling approval | You | The same four views, with your name on the receipt |
| Cleanup and retopology | Reviewed AutoRemesher or reduction candidates | Wireframes and measured difference from the source |
| Texturing | Hunyuan3D-Paint 2.1 on the exact mesh, then [by part and by section](docs/releases/v0.5.0.md) for large props | Flat colour and calibrated lit views |
| Finishing | [Surface repair](docs/CHARACTER_SURFACE_WORKFLOW.md), [materials](docs/MATERIAL_SWEEP.md), [hair detail](docs/HAIR_DETAIL.md), [artwork match](docs/MATCH_ARTWORK.md) | Before and after from fixed cameras |
| Rig | Auto-Rig Pro if installed, otherwise the free landmark rig, checked by the [body fit](docs/BODY_FIT.md) when it is set up | Skeleton overlay and a five-pose test |
| Engine | FBX, PNG maps and a manifest, then a headless Unreal import check | A gallery you can walk through |

Reviews are made by a person by default. A demo can delegate them to an agent, and
the receipt then says so. Realistic assets are judged from
[the closest a player can get](docs/PIPELINE.md#realism-and-immersion-at-player-distance).
The full stage list is in
[docs/PIPELINE.md](docs/PIPELINE.md#ledger-stages).

## Quick start

**New here? Read [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md) first.**

| To do this | You need |
|---|---|
| Try the crate example | Windows, Python 3.11 or 3.12, Blender 5.2 LTS |
| Import and walk the gallery | The above plus Unreal Engine 5.8 |
| Generate geometry and textures | The above plus an NVIDIA GPU and about 60 GB of disk |

The AI stages were measured to fit a 12 GB card by capping memory on an RTX 4090.
They have not been run on a physical 12 GB card. The older painter still needs 24 GB.

```powershell
git clone https://github.com/raydeStar/reference-asset-compiler.git
cd reference-asset-compiler
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe scripts\rac_env.py --all
.\scripts\workflow_doctor.ps1 -Profile ledger  # check the compiler without AI or DCC tools
.\scripts\verify.ps1                          # full local/CI checks, including installed wheel
```

If a tool is not found, set `$env:RAC_BLENDER` or `$env:RAC_UNREAL_CMD`. The
doctor takes `-Profile geometry|texture|ue` and `-Json` (exit 0 ready, 2 missing)
and never launches inference. Wrappers prefer `.venv`; activate it for the
`python` commands below. The release wheel runs the ledger CLI outside a checkout.

### Run it without Codex

Codex is an operator, not a runtime dependency. The resumable operator command
drives the same hash-bound PowerShell, Python, Blender and Unreal stages:

```powershell
$env:RAC_LEGACY_ROOT = "D:\rac-studio"
python scripts\crank_from_image.py brass-lantern D:\art\lantern.png `
  --kind static_prop --height 0.55 `
  --height-reason "Measured against the 0.9 m table in the concept sheet."
```

It runs until the next visual gate, prints the review directory, and stops;
rerun with `--approve-modeling-by`, `--approve-retopology-by` or
`--approve-texture-by "Your Name"`. `--import-ue5` imports the packaged payload;
`--prepare-only` hashes the request without GPU work. Wired end-to-end for
**static props** (request/preflight and contract tests, not yet a fresh full
GPU-to-UE run); humanoids and mascots stop after modeling review because generic
retopology, hand landmarks, rig export and motion proof are not yet safe to automate.

Meshy is optional and nothing depends on it. To try it instead of local Hunyuan3D for geometry, set `MESHY_API_KEY` in
your environment and add `--geometry-adapter meshy` to the command above.
This sends the approved reference image to the Meshy API and uses API credits.
Under the [Meshy terms](https://www.meshy.ai/terms-of-use), paid plans generally
own private outputs; Free outputs are licensed under CC BY 4.0. Meshy may use
inputs and outputs from non-Enterprise customers, including API uploads, to
train and improve its services unless an Enterprise order says otherwise; you
can opt out by emailing `support@meshy.ai`. Download API outputs within
[3 days](https://docs.meshy.ai/en/api/v2/asset-retention) unless your plan retains them longer.
It produces an untextured candidate for the same modeling review; later stages
still use the existing local tools. See the [geometry playbook](docs/WORKFLOW_PLAYBOOK.md#optional-meshy-single-image-geometry).

### Try it on a mesh you already have (no AI, no GPU)

The static-prop route needs a mesh (FBX, GLB/glTF or OBJ) and a base color.
`examples/crate/` is a complete CC0 example that runs from a fresh clone:

```powershell
python scripts\compile_prop.py examples\crate\crate.json     # join, scale, rename
python scripts\build_production.py example-crate --no-sweep --strategy passthrough --resolution 256 --samples 4 --skip-render
python scripts\promote_production.py example-crate            # publish out\example-crate-production\
```

Copy its recipe for your own prop: [examples/crate/README.md](examples/crate/README.md),
[docs/PROPS.md](docs/PROPS.md).

### Try it on a rigged character you already have

Write a recipe with `"kind": "mascot"` or `"humanoid"`, a `skeleton_profile`
from `profiles/skeletons/`, and `material_textures` with `BaseColor` and a
packed `ORM` (R occlusion, G roughness, B metallic), then run
`.\scripts\compile_asset.ps1 -Recipe recipes\my-character.json`. It normalizes
scale and origin, gates the skeleton against the profile, measures texture
quality, renders fixed views, runs the five-pose deformation suite, and writes
`out\my-character\my-character.ue5import.json`.

### See it in Unreal

`.\scripts\setup_ue5_project.ps1` creates the disposable validation project
once from your own engine install (nothing is redistributed). Then:

```powershell
$env:RAC_ROOT = (Get-Location).Path
$ue = python scripts\rac_env.py --unreal-cmd
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\import_and_verify.py" -unattended -nop4 -nosplash -stdout
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\build_gallery_level.py" -unattended -nop4 -nosplash -stdout
& $ue .\work\ue5-validate\RacValidate.uproject -ExecutePythonScript="$env:RAC_ROOT\scripts\ue5\setup_gallery_playable.py" -unattended -nop4 -nosplash -stdout
& (python scripts\rac_env.py --unreal-editor) .\work\ue5-validate\RacValidate.uproject -game -windowed -ResX=1920 -ResY=1080 -NoTextureStreaming
```

Import and verify every `out\<asset>\<asset>.ue5import.json`, build a lit
gallery, retarget Manny's `MM_Idle` onto every skeleton, walk the line as
Manny. Details: [docs/UE5_VALIDATION.md](docs/UE5_VALIDATION.md).

## The full image-to-engine route

What the cat went through. Each command refuses to overwrite an attempt
directory and writes a JSON receipt; the ledger (`state.json` in the asset
workspace) records which stage passed on what evidence and who approved it.
Exact commands: `docs/WORKFLOW_PLAYBOOK.md`.

```text
approved image
  -> rac new                              immutable reference, routing decision
  -> run_hy3d_geometry.ps1                isolated AI geometry candidate: single image, or
                                          three guidance views when you have them (Hunyuan3D)
  -> rac promote modeling_approval        YOU, on four clay views
  -> run_semantic_cleanup.ps1             conservative topology sanitation
  -> run_paired_feature_qem.ps1 /         20k-triangle quad-dominant retopology with
     run_feature_fairing.ps1              joint-ring guides, deviation measured
  -> rac promote production_retopology    YOU, on matcaps and wireframes
  -> run_texture_uv_prep.ps1              geometry-locked UV transport for the painter
  -> run_hy3d21_texture.ps1               Hunyuan3D-Paint 2.1, topology and UV gate 1e-6
  -> project_ai_reference_region.py       region-bounded landmark fix if the paint drifted
  -> clamp_region_roughness.py            PBR channel fix if the paint left eyes mirror-glossy
  -> render_turnaround.py ... calibrated  the views you actually judge on
  -> package_character_texture.py         PNG maps bound to the UV authority, texture gate
  -> rac promote texture_approval         YOU, on calibrated lit views
  -> run_rig_candidate.ps1                Auto-Rig Pro if installed, else landmark rig:
                                          derive_*_landmarks.py + rig_from_landmarks.py,
                                          then gate_rig.py and deform_test.py
  -> record_rig_and_skin.py,              ledger receipts
     record_deformation.py
  -> compile_asset.ps1                    production package + UE import manifest
  -> import_and_verify.py                 headless UE5 import, payload checks
  -> record_ue5_import.py                 ledger receipt
  -> build_gallery_level.py,              playable gallery with retargeted idles
     setup_gallery_playable.py
  -> record_ue5_motion_review.py          YOU, in the engine
  -> cook and record_cook_evidence.py     the only path to production_ready: true
```

## AI stages: what you need and what is honest about them

- **Check the model licences first.** RAC's code is MIT, but the models are not.
  The [Hunyuan3D 2.1 licence](https://github.com/Tencent-Hunyuan/Hunyuan3D-2.1/blob/main/LICENSE)
  excludes the European Union, the United Kingdom and South Korea, and that covers
  its output as well. TRELLIS.2 is MIT, and drawn characters can be scanned with it
  instead ([what each part allows](docs/TRELLIS2.md#licences)). Read each model's own
  terms before you ship anything made with it.

- **Geometry** defaults to the hash-pinned Hunyuan3D-2/2mv Python runners, run
  straight from `workflows/geometry/hunyuan3d/` (`mode` omitted means multiview,
  `single_view` when only the picture exists). No ComfyUI graph is executed; the
  launcher only inspects a live ComfyUI queue so it will not steal the GPU.
- **Texturing** uses the official Hunyuan3D-Paint 2.1 pipeline through
  `scripts/run_hy3d21_texture.ps1`, patched only to keep your UVs. The studio
  painter needs 10.5 GiB free (a 12 GB card) at any sheet up to 8192, the legacy
  one 21 GiB; both need the studio's `upstream/Hunyuan3D-2.1` checkout plus
  weights; the wrapper hash-verifies the studio copy of the runner and never
  auto-retries a crash. `workflows/texture/hunyuan3d21/` holds provenance copies.
- **Rigging** is either-or per run (`scripts/run_rig_candidate.ps1`): Auto-Rig
  Pro when your Blender has it, otherwise the free landmark rig. With Google's
  GNM set up, the free rig's joints are checked against a human body fitted
  inside the mesh and corrected ([docs/BODY_FIT.md](docs/BODY_FIT.md)).
- **Texture upscaling** is not a separate stage: 512- or 768-square views,
  RealESRGAN enhancement, a 4096 bake, 2048-square export. View resolution is
  not atlas resolution; large furniture still has to pass the texel-density gate.
  Wraparound guidance images are not generated by the one-image operator.
- **Retargeting** aligns limb chains to Manny by bone name; it cannot fix roll
  about a bone axis, so hands with a different palm orientation twist. Rotate
  `hand_l` / `hand_r` in the target retarget pose.

`docs/AI_STAGES_SETUP.md` lists the studio tree file by file;
`workflows/README.md` is the routing table with runner hashes. Nothing here
redistributes model weights, licensed add-ons, Unreal Engine, or reference artwork.

### Measured AI install size

Logical file sizes on the verified Windows installation, 2026-09-04, plus the
exact files selected from the pinned shape-model revisions:

| Component | Bytes | GiB |
|---|---:|---:|
| One pinned FP16 shape model (single-view or multiview) | 4,928,153,166-170 | 4.590 |
| Hunyuan3D-Paint 2.1 PBR weights | 6,887,589,708 | 6.415 |
| DINOv2 giant | 9,092,168,676 | 8.468 |
| Geometry Python environment | 5,970,391,978 | 5.560 |
| Paint Python environment | 7,025,227,469 | 6.543 |
| Two pinned upstream checkouts, including RealESRGAN | 762,405,455 | 0.710 |
| **Fresh one-image stack** | **34,665,936,452** | **32.285** |
| **Fresh stack with both shape models** | **39,594,089,622** | **36.875** |

Keep **45 GiB free** for one-image-only, **50 GiB** for both geometry modes,
**60 GiB** with room for attempts. `scripts\measure_ai_install.ps1 -StudioRoot
D:\rac-studio` measures the actual installation.

## Rigging with or without Auto-Rig Pro

```powershell
.\scripts\run_rig_candidate.ps1 -InputMesh .\work\hero\prod-v1\hero_production.fbx `
    -Profile ue5_manny -OutputDirectory .\work\hero\rig\attempt001
```

One command probes Blender for Auto-Rig Pro; with it and `-HandLandmarks` it
runs the Auto-Rig Pro candidate, otherwise it derives joints from the mesh at
Manny's proportions, builds the skeleton, binds with heat weights (welded-proxy
and envelope fallbacks), exports FBX, and runs the same two gates either route
must pass. `rig-route.json` records which route ran; `-Backbone` forces one.

![Landmark-derived Manny-compatible skeleton over an unrigged humanoid, with the hand close-up](docs/images/humanoid-landmark-rig-overlay.jpg)

| | Auto-Rig Pro route | Landmark route |
|---|---|---|
| Cost | Paid Blender add-on, your licence | Free, in this repo |
| Inputs | Approved mesh + reviewed hand-landmark file | Approved mesh (+ joint-ring guides for mascots) |
| Binding | Pseudo-voxel; forgiving on layered clothing | Heat weights; falls back to a welded proxy, then envelope weights on meshes heat cannot solve |
| Fingers | From reviewed landmarks | From Manny's layout scaled to the hand |
| Gates | Same: `gate_rig.py`, `deform_test.py` | Same |
| Output | Candidate `.blend`, export via ARP game exporter | Rigged FBX directly |

## Known debts, stated plainly

Recorded in `docs/DECISIONS.md` and the per-asset evidence; the honest edge of
"99% of the way there":

- **Nothing here is certified production-ready.** The last full audit reports 0 of 7
  assets ready. The pictures above are real results still under review.
- **Skeleton root scale.** Blender's FBX export leaves a 100x scale on the root
  bone with bone offsets in metres. UE imports it correctly; tools that write
  component-space centimetres into that local space will not. The gallery
  script compensates; the durable fix is a centimetre export.
- **Texel density and UV layout.** The 2048 Hunyuan atlas spreads to roughly
  20 texels/cm² on a Manny-scale body, and Smart Project produces confetti
  islands. Both are measured on every build and carried as a named waiver.
- **Whiskers and thin detail** survive retopology as geometry spikes, which
  read as brown sticks up close.
- **Human gates** remain by design: modeling, retopology, texture, runtime and
  motion review, cook.

## Repository layout

```text
configs/ profiles/ recipes/ schemas/   adapter registry, hard gates, per-asset recipes, JSON contracts
docs/                                  reference docs, dated logs, evidence JSON; docs/README.md is the index
examples/                              `rac plan` intake samples and the runnable crate compile example
integrations/                          optional UE5 editor plugins (packaged-game audit, socket and seam helpers)
scripts/  (blender/, ue5/)             the compiler; stages that run inside Blender and Unreal
src/  tests/                           planner, immutable workspace, ledger and audit CLI; contract tests
workflows/                             preserved generation entrypoints and the routing catalog
out/, work/                            compiled packages and asset workspaces; ignored by Git
```

## Resuming with an agent

Start with `CLAUDE.md` (rules and routing), then [docs/STATUS.md](docs/STATUS.md)
for the current asset matrix, artifact paths and the next unresolved gate;
[docs/AGENT_TASKS.md](docs/AGENT_TASKS.md) for scoped open work;
[docs/DECISIONS.md](docs/DECISIONS.md) for what failed and why. `docs/HANDOFF.md`
is the dated history; [docs/README.md](docs/README.md) indexes every document.
Contributions: [CONTRIBUTING.md](CONTRIBUTING.md); reports: [SECURITY.md](SECURITY.md).

## License

MIT. Third-party models, tools, add-ons, artwork, and Unreal Engine retain
their own licenses.

[From Emberworks](https://github.com/raydeStar)
