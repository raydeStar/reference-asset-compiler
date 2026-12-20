# Direct a continuous run

Ennix V18 starts once, turns one to four times and stops once. One uninterrupted
Unreal performance supplies the portable animation, including coat motion. For
actions separated by deliberate stops use [ground motion](GROUND_MOTION.md).

## Watch or play

From the RAC checkout on the review workstation, open
`work/ennix-pivots-20261220/Review.html`. The two comparisons use identical
commands on V17 and V18. The path and speed come from V18. Video samples are
50 ms apart and the source traces are 60 Hz. Watch the outgoing boot and the
rapid change in upper-body direction. In the double pivot, check both contacts.

```powershell
$review = 'work/ennix-pivots-20261220'
& "$review/Play-Ennix.ps1"
```

Use WASD and Shift. Add `-Previous` for V17. This launches a separate game session
with a versioned review mesh. No default pawn, steering physics or production content
needs to change. Free play responds to your actual stick or keyboard input. The gradual
steering commands below belong to the directed runs.

## Direct with the local model

```powershell
$review = 'work/ennix-pivots-20261220'
$brief = 'Sprint left, reverse, then right and stop. Baked travel.'
& "$review/Direct-Ennix.ps1" -Brief $brief -PlanOnly
& "$review/Direct-Ennix.ps1" -Brief $brief
```

Add `-Render` to the second command for game frames in `live/shots/directed`.
The normal run captures Unreal offscreen without graphics, then exports with Blender.
The launcher uses LM Studio on loopback port 1235 and loads a temporary CPU instance
of liquid/lfm2.5-1.2b. Inspect `direction_checks` in stdout. The model proposes
ordered directions. An explicit angle, pace and travel mode come from the brief.
If directions disagree, the explicit sequence wins. Of six tested briefs, three
needed that correction. This small test does not establish free-text reliability.

Start with **jog** or **sprint**. Use commas or "then" between directions.
Use **left** or **right** for 90°, **veer left** or **veer right** for 45°,
and **reverse** for 180°. A reverse has no selectable pivot side. End with
**centered** for inspection or **baked** for travel across the set. Default is baked.
Examples include "Jog right then left, in place" and "Sprint reverse then reverse".

## Machine interface

For an unattended local agent, supply only the following object over stdin.
This skips LM Studio. The host supplies the trusted profile.

```powershell
'{"pace":"sprint","turns":["left","reverse","right"],"travel":"baked"}' |
  python scripts/anim/running_take.py --profile work/ennix-pivots-20261220/course.json
```

* Pace is `jog` or `sprint`. Turns are an ordered array of one to four entries
  from `veer_left`, `veer_right`, `left`, `right`, `reverse`. Travel is
  `centered` or `baked`. Unknown keys and duplicate keys fail.
* Read the JSON response. On a nonzero exit inspect the reason and stop.
  A plan-only response is a proposal. Only `review_required` points to an exported
  candidate. Inspect `directory` for the request, controller inputs, live capture,
  movement report, packet, export receipt and the three `portable/animated.*` files.
* For Framewright choose a centered GLB clip to inspect the full turn in place.
  Use baked with a stationary actor transform for stage travel. Do not add another
  movement track or cloth simulation to the baked performance.
* One pace applies to the whole course. The first change starts at 1.65 s and
  subsequent changes are one second apart. A 45° arc takes 14/60 s and a 90° arc
  takes 20/60 s. Reversals use opposite input so the pawn brakes, plants and
  accelerates. Sprint eases to jog before the final stop. A course lasts 4–7 s.
  Arbitrary beat timing, obstacles and mid-run pace changes are outside this version.

## Dependencies and checks

This is a local review workflow. Private dependencies include the V15 sprint profile,
V18 assets and modules in TheAetherWars, the capture driver, Blender source and the
bound rig. The C++ AetherMomentum node opts into running cuts before AetherCoat.
It reads movement intent and incoming velocity, changes the support pose during
opposing input, and releases the boot into the outgoing stride. V17 leaves that option off.

The local `course.json` binds the runtime, mesh, graph, job, import receipt, modules
and rig by hash. If a build changes those inputs, review the new build and create
a fresh versioned profile. Preserve the existing receipts. Never let model output
choose the profile, executables, files or acceptance thresholds.

The compiler checks clock continuity, speed, yaw, ground mode, travel, contact windows,
head motion, weighted soles and reconstruction against the live pose. The 60 Hz
thresholds use distances per tick. Compare 30/120 Hz diagnostic traces separately.
Use `controls(request, hz)` at the actual game rate to avoid stepped steering.
The library has 14 courses in two modes. The 28 clips passed 9,388 samples per
format. The Framewright viewer was mounted in isolation. Full storyboard rendering,
cooked gameplay, sloped terrain and human approval remain open.
