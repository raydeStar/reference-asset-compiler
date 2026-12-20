# Ennix forward sprint

The first calibrated action is an in-place, forward sprint on the inspected Ennix rig.
The Quaternius UAL1 Sprint_Loop supplies the performance. The two-link fit keeps the
upper body, shortens the excessively wide stance and rotates the boot around its forefoot.
The controller or shot supplies 840 cm/s of travel. The 32-frame cycle travels 448 cm.
Frame 32 repeats frame 0 and must not add another tick to the loop.

## Run on this workstation

From the repository root, use PowerShell 7. The private rig, library, receipts, native
files, launchers and videos live in the pinned work folder.

```powershell
$pilot = 'work/animation-pilot-20261220'
pwsh -File "$pilot/Replay-Ennix.ps1" -Brief "Forward sprint, 32 frames per cycle, 22 cm stance"
```

This loads the locally installed Liquid LFM2.5 1.2B on CPU through LM Studio, calls its
existing loopback server on port 1235, exports to a fresh directory and unloads that instance.
An exact packet match permits a fixed-rate standalone replay of the existing V15 assets.
The game check verifies the active AnimBlueprint, 840 cm/s travel within 1%, repeated plants,
and rest at the end. A new packet stays portable until a separate review is built.

For a new stance or cadence, use `Direct-Ennix.ps1 -Brief "…"` in the same folder.
For exact control, remove the model from the loop. This is also the adapter for other
local models. Pass their response as UTF-8 on stdin to a fixed command.

```powershell
'{"action":"sprint","cycle_frames":32,"width_cm":22}' |
    python scripts/anim/sprint_take.py --rig "$pilot/rig.json"
```

Use exactly those three fields. The cycle length is 30, 32, 34 or 36 frames at 60 Hz.
Width is an integer from 16 through 26 cm. The model cannot choose a file, executable,
speed, tolerance or approval. The exact adapter never retries. The chat adapter may
request one fallback to 32 frames after a numeric rejection. Check the returned spec.

| Status | Meaning and next step |
| --- | --- |
| blocked | Repair invalid input, changed bindings or a failed tool. Never retry an editor crash automatically. |
| rejected | Keep the evidence. Change the request or inspect the specific failing joint. |
| portable_verified | GLB and FBX reopened. Inspect the loop and match travel to the actor. |
| review_required | The fixed-rate game check also passed. Review motion before using it. |

## Rebuild the private binding

Treat the rig profile as trusted operator input. On this machine `bake.ps1 library` uses
the V10 coated source and the local CC0 library with `profiles/animation/ual-to-ue-template.json`.
`feet.ps1 library soles` calls the packet inspector with `--boot-samples` for the native
skeleton, full skin weights and bind positions. Use a fresh sibling work directory with
the same relative layout. Inspect the inputs and run its `setup.py` once to write the
eight path and hash pairs in `rig.json`. Preserve the original license.
The runner checks all eight before fitting. A different character requires its own
geometry, timing and clearance calibration. Never repin a changed file just to pass.

The solver measures 17 subframe samples over each five-key support window and checks
the full loop for penetration. A 0.5 cm error in support height or horizontal drift is
the limit. At 60 Hz the maximum second difference is 8 cm for the knee and 7 cm for
ankle and toe. These are local regression thresholds. They do not measure artistry.
The portable rig carries baked coat tracks. A shot that touches scenery requires
separate cloth and contact review.

## Unreal review

For a different verified take, the operator can run the private `build.ps1 <take> <fresh V number>`
then `run.ps1 <take> <fresh capture>` from the repository root. Check with
`python scripts/anim/score_sprint.py <take path> <capture path>`. The editor commandlet
uses the local Aether project tools, forces the creation rate for that process only,
sets L/R markers, reads back three raw keys and copies the blend space and blueprint
under a fresh review directory. Only straight ahead uses the new source. The other
directions keep the existing rate-scaled movement. The preview requires the local
review modules. Do not apply it to the default pawn on the strength of these checks.

The runtime score uses horizontal toe-joint speed when both samples are within 2 cm
of that side's lowest point between 1 and 3.1 seconds. It requires at least three
plants per side, correct cadence, median at most 20 cm/s and p90 at most 80 cm/s at
60 Hz. Socket coordinates are rounded to 1 mm. Measure the separate 30/120 fps
diagnostics and inspect the footage before judging contact.
