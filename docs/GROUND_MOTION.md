# Ground motion for Unreal and Framewright

Ennix V17 uses the [V15 sprint](SPRINT_TAKES.md) and V11 coat. The playable review
responds to the pawn's movement. The portable clips are fixed performances captured
from that pawn. All paths below start at the RAC checkout on the review workstation.
The local profile, source character, Unreal project and review recordings are private
dependencies. A clean checkout alone cannot build Ennix.

## Direct a take

Use PowerShell with RAC installed, the pinned Blender and LM Studio available.
The local launcher uses the loopback server on port 1235. It loads
`liquid/lfm2.5-1.2b` on CPU and unloads that instance when finished.

```powershell
$review = 'work/ennix-transitions-20261220'
$brief = 'First jog left and stop. Then sprint right and stop. Use baked travel.'
& "$review/Direct-Ennix.ps1" -Brief $brief -PlanOnly
& "$review/Direct-Ennix.ps1" -Brief $brief -Replay
```

Omit both switches to export only. The optional replay launches a standalone Unreal
test and compares the actual horizontal capsule trajectory, stop heading and speed.
For rendered frames run `Replay-Ennix.ps1 -Take route-k0ydb80t -Render` in the review
directory. `Play-Ennix.ps1` opens free play. Its `-Previous` switch opens V15.

Use explicit positive instructions. Each action starts with jog or sprint, names
one direction and ends at rest. A side alone means 90 degrees. Say "veer left"
or "45 degrees right" for a shallow cut and "reverse" for a single 180-degree pivot.
The direction check records a conflicting prediction and uses the explicit words.
Keep to this grammar. A brief is not a general-purpose animation specification.

## Contract for another model

For automation, have the model return just the JSON object below on standard input.
This route skips the language adapter entirely. Keep the profile outside the request.

```powershell
'{"actions":[{"pace":"jog","turn":"left"},{"pace":"sprint","turn":"right"}],"travel":"baked"}' |
  python scripts/anim/ground_take.py --profile work/ennix-transitions-20261220/routes.json
```

* Supply one to three actions. Use `jog` or `sprint` for pace. Use `straight`,
  `veer_left`, `veer_right`, `left`, `right` or `reverse` for turn.
* Use `centered` to inspect motion in Framewright. Heading changes stay visible.
  For a shot that crosses the set, use `baked` and keep the actor transform stationary.
  Adding travel or a second coat simulation will double the movement.
* Read stdout as JSON. On a nonzero exit, inspect the reason and stop.
  Only `review_required` identifies a take ready to watch. With `-Replay` the take
  is under `portable` and the live check is under `game`. The generated directory
  contains `movement.json` with action offsets, event times and the actor path,
  `clips.json`, `result.json`, and `portable/animated.glb`, `.fbx` and `.blend`.
  The language adapter also writes `direction_checks.json`.

Each four-second action starts moving at 0.40 s, optionally sprints at 0.88 s,
changes direction at 1.65 s if requested, releases sprint at 2.32 s and brakes
at 2.74 s. Sprint stops therefore pass through jog. Each next action starts
3.75 s after the previous one, aligned to its final heading. The 16 shared
keys cover standing poses only. The compiler checks both feet at the join.
Continuous slalom, arbitrary timing, jumps and climbs are outside this library.

## Rebuild and inspect

The compiled `AetherMomentum` node lives in TheAetherWars with its editor wrapper.
It reads ground state in PreUpdate, offsets hips, chest and neck, and adjusts the
legs against sole hulls before `AetherCoat`. The gameplay controller owns travel.
The V17 review mesh uses a separate post-process graph in `/Game/RAC/GameReview/Ennix/V17`.
Keep the game default unchanged during review. The exported FBX is a portable
performance. Its import as a replacement gameplay animation remains untested.

Keep the pinned review directory intact. For a new capture use a fresh sibling
folder and version. The local `prepare.py` computes sole hulls from the bound boots.
After building the editor via the game project's build script, use `create.ps1`
with an explicit fresh version and update the version in the capture runners.
`record.ps1` runs the full 60 Hz set with poses and a four-route subset at 30
and 120 Hz. Inspect logs and completion receipts before using `bind.py` to bind
the source, job, import, capture and completion hashes in a new `routes.json`.
Keep the skeleton, boot samples, Blender source and source permissions bound via
the sprint profile. Rebuild the profile if any input changes intentionally.

Use `evidence.json` for the measured windows. Peak motion measures horizontal
distance between consecutive ball-of-foot samples both below 3.5 cm. Compare
at equal frame rates and inspect the sample counts. A low swinging foot can
enter that window. Review contact, wrists, balance and cloth by eye. A successful
technical check leaves human approval and production status false.
