# UE5 validation contract

*Type: reference*

## Humanoid

The default target is the declared existing UE5 Manny-compatible skeleton. The
importer must not create an unrelated skeleton and call it compatible.

Verify:

- expected root and bone names;
- centimeter scale and sane child-bone translations;
- maximum four skin influences;
- complete finger chains;
- stable bind pose and clean FBX round trip;
- correct materials and texture color spaces;
- representative elbow, wrist, hand, shoulder, neck, waist, knee, and ankle
  poses.

## Mascot and custom articulation

Record a named skeleton profile and verify every required chain. Tail count and
tail chain count are separate contracts; geometry duplication is not accepted
as extra articulation.

## Static objects

Verify scale, pivot, orientation, materials, LOD policy, and collision when the
asset needs physical interaction.

## Runtime acceptance

Capture the asset in the target level with neutral exposure as well as ordinary
game lighting. Run map check. Cook or package the sample. An editor-only render
is useful evidence, but it is not the terminal gate.

## Motion packages

Clips handed over as a `framewright.motion-package/1` are imported and checked by
`scripts/ue5/motion_package_import.py` in a marked sandbox only: explicit bone
renaming with the same parents, a reference pose within 1 mm of the authored rest,
root motion extracted rather than left in the pose, every event with its exact
time, curves key for key, and a fresh-process verify after reload. A refused
import leaves nothing behind. The `RACMotion` plugin's headless automation tests
(`RAC.Motion.*`, fixed 30, 60 and 120 Hz, `-nullrhi`) cover locomotion, root-driven
hand-over, bounded warping, hand IK on a contact, cancellation and interruption
with their blend-out, montage crossover, and events firing once.
See [MOTION_PACKAGE.md](MOTION_PACKAGE.md). These prove numbers, not how the
motion looks.

The cooked playtest (`RACMotionPlaytest`) is the runtime check: a Development Win64
cook with rendering on, run unattended at a fixed 30, 60 and 120 Hz
(`scripts/run_motion_playtest.ps1`) with a CSV profile, optionally an Unreal Insights
trace, and a crash check around each launch. Its receipt (`scripts/ue5/motion_playtest.py`)
requires every frame to advance exactly one tick, the rate to be held in real time,
every event, release and exit on the firing rule's tick, and the clip played to be
the package's. It reports frame and GPU time. The look is judged by a person
(`scripts/play_motion_playtest.ps1`); the receipt leaves that verdict empty.

## Playable gallery and retargeted idles

`work/ue5-validate` is a disposable UE 5.8 project. To make the gallery
walkable it carries three things copied from the engine install, none of them
redistributed by this repository:

- `Content/Characters/Mannequins/` from `Templates/TemplateResources/High/Characters/Content`;
- `Content/Input/` from `Templates/TemplateResources/High/Input/Content`;
- `Content/ThirdPerson/Blueprints/` from **`Templates/TP_ThirdPersonBP`** (the
  Blueprint template). The C++ template `TP_ThirdPerson` looks identical but its
  Blueprints reference a compiled `TP_ThirdPerson` module and fail to load,
  leaving a spectator pawn.

`Config/DefaultEngine.ini` sets `GlobalDefaultGameMode` to
`BP_ThirdPersonGameMode` and `Config/DefaultInput.ini` uses Enhanced Input.
`scripts/ue5/build_gallery_level.py` places every compiled skeletal and static
mesh with a PlayerStart; `scripts/ue5/setup_gallery_playable.py` builds IK Rigs
from bone names, retargets `MM_Idle` onto every skeleton with limb chains
aligned to Manny and spine/head at reference, compensates the compiled
skeletons' 100x root scale, and writes `work/ue5-gallery-idle.json` with the
pose-mismatch numbers for every variant it tried. Launch with
`UnrealEditor.exe <project> -game -windowed -NoTextureStreaming` to be dropped
in as Manny.

## Replacing the demo player with a compiled character

`scripts/ue5/probe_workshop_player.py` reads a level's game mode, player
Blueprint, mesh placement and animation-blueprint dependencies without
changing anything. `scripts/ue5/swap_workshop_player.py` then builds, as
versioned copies under `/Game/SunsetWorkshop/<Tag>Player/<Version>/`:

- IK Rigs for Manny and the target from bone names, an IK Retargeter with
  limbs aligned to Manny, and a batch retarget of the player's animation
  blueprint plus every sequence and blend space it references. In UE 5.8 the
  batch operation writes the retargeted animation blueprint but does not list
  it in its results; the script picks it up by path, re-aims its target
  skeleton, saves it, rescans the folder, and audits the saved package's
  dependencies (Blueprint graphs are not reflected to Python). Every
  retargeted sequence gets the pelvis rescale and ancestor-track strip that the
  compiled skeletons' 100x root scale requires.
- A copy of the player Blueprint with the target mesh, the retargeted
  animation blueprint, the capsule sized to the mesh height, the mesh yawed so
  heel-to-toe points down the actor's +X, and any socket-attached prop
  re-fitted to the new skeleton.
- A copy of the game mode with that pawn, and a copy of the level using it.

`scripts/ue5/probe_workshop_walkthrough.py` gives Play-in-Editor movement and
collision evidence with screenshots; `scripts/cook_workshop_level.ps1` cooks
the level into a fresh archive once that receipt exists. Neither is a human
visual approval.

