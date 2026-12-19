# Motion package

*Type: reference*

A motion package hands a set of clips to a game engine with everything the engine
needs to play them correctly: the rig and its true rest pose, each clip with its
frame count and rate, whether the clip moves the character, its events at their
exact times, its contacts and curves, the compiler receipts and the licence. It is
opt-in and versioned on its own: `framewright.motion-package/1`. Nothing else in
the compiler changes when a package is made.

The schema is [`schemas/motion-package.schema.json`](../schemas/motion-package.schema.json).
The reference implementation of every check is
`src/reference_asset_compiler/motion_package.py`, and `tests/test_motion_package.py`
exercises it.

## What is in a package

A package is one folder. Every path in it is relative to the folder; an absolute
path, a path that climbs out of the folder, or anything that looks like a home
folder is refused.

```text
motion-package.json        the manifest, written last
rig/skeleton.json          bone names and parents, exactly as the library has them
rig/rest-pose.json         local rest transforms, and every bone's position in component centimetres
rig/rig.fbx                the rest pose alone, in centimetres, Z up, no animation
clips/<id>.fbx             one clip, animation only, onto that rig
clips/<id>.glb             the same clip as the compiler exported it
curves/<id>-<name>.json    one float curve, key for key
receipts/*.json            every compiler receipt, with local paths removed
license/License.txt        the licence evidence
```

| Manifest field | What it says |
| --- | --- |
| `package_id`, `created`, `producer` | Which package, when, and which compiler version made it. |
| `formats` | Units and axes for each file type: FBX in centimetres, Z up, Unreal space; GLB in metres, Y up, glTF space. Nothing is implied. |
| `rig` | The skeleton profile, bone count, a hash of the hierarchy, a hash of the rest pose, and the three rig files. |
| `clips[]` | `id`, `name`, `revision`, `frames`, `fps` (a fraction), `duration_s`, `root_motion` (`in_place` or `root_driven`), `root_travel_cm`, the FBX and GLB, `events`, `contacts`, `curves`. |
| `receipts[]`, `license` | Every file with its sha256 and size. The licence must be open data (`CC0-1.0`, `CC-BY-4.0`, `CC-BY-SA-4.0`). |

Every file is named with its sha256 and byte count, and the consumer checks both.

### Events

An event has a `name`, a `kind` (`gameplay`, `audio`, `fx`, `contact_open`,
`contact_close`) and an exact `time` as a fraction of a second, for example
`{"numerator": 19, "denominator": 20}`. `frame` and `time_s` are given too, for
people, and must agree with the fraction. The fraction is the authority: a float
time is what made events fire late before.

### Contacts

A contact says where a hand meets something, and for how long:

| Field | Meaning |
| --- | --- |
| `effector`, `anchor_id` | Names for the hand point and the thing it holds. |
| `opens_event`, `closes_event` | The `contact_open` and `contact_close` events that bound it. |
| `chain` | Three distinct bones that form one limb, parent to child, ending at the hand. |
| `effector_offset_cm` | The hand point in the end bone's space. |
| `anchor_cm` | Where the clip was authored to meet the anchor, in the actor's space (Unreal centimetres, Z up). |
| `weight_curve` | The clip curve that says how strongly to hold the contact on each frame. |

The consumer refuses a chain whose bones are missing or do not form one limb, and a
weight curve the clip does not carry.

### Reimport

A target keeps a registry of what it imported. A package is planned against it:

| Case | Result |
| --- | --- |
| A clip with the same content as one already imported | Skipped. |
| A clip with a new revision and changed content | Imported as a new candidate beside the old revision, which is not touched. |
| The same revision with different content | Refused (`reimport.revision`). |
| A clip that kept its id but changed its name | Refused (`reimport.name`). |
| A different rig under the same profile | Refused (`reimport.rig`). |

"Content" covers the files, events, curves and contacts, so moving an anchor is a
new revision too.

## The firing rule

A clip played at a fixed tick rate `Hz`, starting on tick `s`, is at
`(k - s) / Hz` seconds on tick `k`. An event at exact time `t` fires on

```text
fire_tick = s + ceil(t * Hz)
```

computed with integers, so an event that falls exactly on a tick fires on that
tick and not the next. Each event fires once.

- A cancellation requested at time `c` takes effect on `s + ceil(c * Hz)`. It wins
  over an event due on the same tick, and nothing fires after it. A cancellation
  after the clip's last tick cancels nothing.
- An open contact is released exactly once: by its closing event, by a
  cancellation, by an interruption, or by the end of the clip.

`fire_tick`, `cancel_tick` and `dispatch` in `motion_package.py` are the reference.
The Unreal plugin's `FRACMotionFiringRule` implements the same integer rule.

## Making a package

```text
py -3.12 scripts/anim/motion_package.py build --spec build.json --output <package> --blender <blender.exe>
py -3.12 scripts/anim/motion_package.py verify <package>
py -3.12 scripts/anim/motion_package.py plan <package> --registry <registry.json>
```

The build spec (`reference-asset-compiler.motion-package-build.v1`) names, per
clip, a compiler export (`animation_pipeline.py export`) and the packet it baked,
plus the clip's rate, root policy, events, contacts and curves. The builder checks
each export kept the library skeleton exactly, then runs
`scripts/blender/unreal_target_export.py` in the background, on the CPU, for:

- **the rig**: the rest pose alone, no animation stack, in a centimetre scene. An
  FBX with animation lets the importer take a clip frame as the reference pose
  (the G01 failure: 699 mm at the right hand). This one cannot.
- **each clip**: animation only, onto that rig.

Both are deterministic: building the same spec twice gives byte-identical files.
The FBX carries no local path. The manifest is written last, and the folder is
verified before the builder returns. It never writes into an existing folder.

### From a studio: the `motion-package` stage

```text
rac run-stage motion-package --source request.json --output <package> --report receipt.json --blender <blender.exe>
```

A studio that holds an approved interaction candidate asks for its package by
naming the candidate's receipt by hash; it never sends native files. The request
(`reference-asset-compiler.motion-package-request.v1`) also carries what the
studio decides: the package id and creation time, the clip's id, asset name and
revision, each event's kind and exact time as a fraction, the weight curve's name,
the licence evidence and a path-free provenance record. The stage refuses, by
name and before Blender starts, a request whose receipt or attempt files changed,
a candidate made before its export kept the library skeleton exactly, an event
whose time is not the candidate's own to within a microsecond, an edge of the
contact that is not `contact_open` or `contact_close` (or another event that is),
and any provenance string that looks like a local path. It then builds the
package with the candidate export as the rig, the contact's limb, offset and
anchor from its own receipt, and the weight curve over the interval and blend it
solved. The provenance becomes `receipts/provenance.json`. The receipt
(`reference-asset-compiler.motion-package-receipt.v1`) gives the manifest's
sha256, the clip's content hash and the events as written, and never claims a
human approval.

## Consuming a package in Unreal

The consumer is written for an isolated, marked sandbox project. Every script
refuses a folder without the `reference-asset-compiler.ue-sandbox.v1` marker, so it
cannot touch a game project.

1. `py -3.12 scripts/ue5/motion_sandbox.py <sandbox>` writes the project module and
   targets, enables MotionWarping, Python scripting and RACMotion, copies
   `integrations/unreal/RACMotion` into the project, and asks a cook to include
   `/Game/RACMotion`. Build the editor target with `Build.bat` afterwards.
2. `scripts/ue5/motion_package_import.py` runs inside Unreal
   (`UnrealEditor-Cmd.exe <project> -run=pythonscript -script=... -nullrhi -unattended`),
   configured by `RAC_MOTION_MODE` (`import` or `verify`), `RAC_MOTION_PACKAGE` and
   `RAC_MOTION_OUTPUT`.

**Import** stages a copy of the package, verifies it, plans against
`Saved/RACMotion/registry.json`, then:

- imports the rig once as `/Game/RACMotion/Rig/Rig`. Unreal renames bones (`.` becomes
  `_`); the consumer maps every name explicitly and requires the same parents, a
  root with unit scale, and every bone's reference position within 1 mm of the
  package's rest pose;
- imports each new or changed clip into `/Game/RACMotion/Clips/<id>/r<revision>`,
  checks frames, length and root travel, turns on root motion for root-driven clips,
  writes each event as a `RAC Motion Event` notify carrying its exact fraction,
  writes the curves key for key, and keeps the clip's facts (contacts included) on
  the animation as `RACMotionClipData`;
- saves the new assets, then records them in the registry.

A refused package, a failed check or an error deletes everything the run created,
removes the staged copy and leaves the registry byte-for-byte as it was. The
receipt says so (`left_in_memory`, `content_files_unchanged`, `registry_unchanged`,
`staging_removed`).

**Verify** runs in a fresh process, reloads every asset the registry names and
repeats the rig and clip checks against the staged package.

## The RACMotion plugin

`integrations/unreal/RACMotion` has three modules.

**RACMotionRuntime** is what a game would use:

| Class | Job |
| --- | --- |
| `URACMotionEventNotify` | The notify the importer writes: name, kind, exact time, clip and revision. |
| `URACMotionClipData` | The package's facts about a clip, kept on the animation asset. |
| `FRACMotionFiringRule` | The integer firing rule above. |
| `URACMotionAnimInstance` | Plays an in-place locomotion clip, blends the slot's montages over it with their root motion extracted, and solves a two-bone hand IK weighted by the clip's own contact curve. It counts its updates like the engine's single-node instance does; without that the mesh re-ticks it at zero time every frame and the engine's own notifies never dispatch. A montage that is blending out is still evaluated until its weight reaches zero, and montages crossing over share the slot by their normalised weights, so a stop or an interruption eases out instead of popping. |
| `URACMotionPerformer` | Starts an action on a tick, fires its events by the rule, attaches a prop on contact open and releases it on close, cancellation, interruption or the end, warps a root-driven clip to a target within a bound (and refuses one outside it), and records everything it did. |
| `ARACMotionCharacter` | A Character with the performer and motion warping, for the tests. |
| `URACMotionScripting` | The functions the importer and verifier call from Python. |

**RACMotionTests** (editor only) holds automation tests that run headless in a game
world at fixed 30, 60 and 120 Hz against the imported package:

| Test | What it proves |
| --- | --- |
| `RAC.Motion.FiringRule` | The C++ rule matches the reference on a table that includes exact-tick events. |
| `RAC.Motion.Locomotion` | An in-place walk loop under controller movement: the root bone stays on the capsule and the capsule travels as commanded. |
| `RAC.Motion.RootDriven` | A root-driven roll hands its travel to the capsule once; the root stays on the capsule; capsule against mesh travel is measured with and without a blend. |
| `RAC.Motion.Warp` | Motion warping lands on a target inside the bound; a target outside it is refused and the clip ends where it was authored. |
| `RAC.Motion.Contact` | The hand IK takes a displaced contact when the arm can reach it, and stops short by exactly the unreachable distance when it cannot; the prop rides the hand and is released. |
| `RAC.Motion.Exit` | Cancel before the grip, during the contact, on the very tick an event is due and after the release, and an interruption during the contact: one exit, nothing fires after it, prop and IK released with no IK weight after the exit, and no tick moves the hand further than the blend-out allows. |
| `RAC.Motion.Crossover` | While montages hold the whole slot, including the ticks where one takes over from another, the pose under them has no say: the hand is posed the same over a walk cycle as over the reference pose. |
| `RAC.Motion.Repeat` | Repeated actions fire each event once per playback. |

Run them with
`UnrealEditor-Cmd.exe <project> -ExecCmds="Automation RunTests RAC.Motion;Quit" -TestExit="Automation Test Queue Empty" -RACMotionTraceDir=<dir> -nullrhi -unattended -nosplash -nosound`.
Each test writes JSON traces to the trace folder.
`scripts/ue5/motion_trace_check.py <traces> <package>...` replays every traced
playback with the reference rule and requires the same events on the same ticks,
the same release and the same exit. It also reports the ticks the engine's own
float-time notifies fired on, without requiring them, since they are what the rule
replaces.

**RACMotionPlaytest** (runtime) is the cooked playtest: a game mode that spawns no
pawn and `ARACMotionPlaytestDirector`, which plays one imported clip on
`ARACMotionCharacter` through the performer, with a knob on the anchor (the prop the
contact holds), a stand-in door on the anchor's surface from the package's interaction
receipt, two cameras and an on-screen account of each scenario. It holds the clip's
first frame as the stance between scenarios, since a package carries no idle.

## Cooked playtest

The headless tests prove the rule with no renderer. The playtest plays the same clip
in a cooked Development Win64 game with rendering on, at a fixed tick, so the timing
can be measured where a game runs and a person can watch it.

**Scenarios.** Each one is one playback, chosen from the clip's own events:

| Scenario | What it does |
| --- | --- |
| `performance` | The clip as authored, start to end. |
| `move` | The controller pushes the capsule back at 40 cm/s while the clip plays. |
| `warp` | A warp target 50 cm away is requested (an in-place clip refuses it and plays where it stands). |
| `cancel-before-grip`, `cancel-during-contact`, `cancel-on-<event>-tick`, `cancel-after-release` | A cancellation before the contact opens, while it is held, on the very tick an event inside the contact is due, and after it closes. |
| `interrupt-during-contact` | Another montage takes the slot while the contact is held. |

A clip without a contact gets an early and a midway cancellation and a midway
interruption instead.

**Fixed rate.** The director sets `UEngine::bUseFixedFrameRate` with
`FixedFrameRate` = `-RACPlaytestHz` (and `r.VSync 0`). Unreal then advances game time
by exactly 1/Hz every frame and waits so frames come at that rate in real time
(`UEngine::UpdateTimeAndHandleMaxTickRate`); a slow frame lets game time fall behind
the clock rather than stretching the tick. `-UseFixedTimeStep -FPS=` was not used
because it runs unpaced, as fast as it can; `t.MaxFPS` alone paces frames but keeps a
variable step. The engine waits by sleeping, and Windows 11 ignores a process's 1 ms
timer request while its window is covered or minimised, so the sleep wakes on the
coarse system tick (about 15.6 ms) and frames come late. The playtest window often sits
behind other work, so the director opts its own process out of that throttling
(`SetProcessInformation(ProcessPowerThrottling)`, timer resolution and execution
speed) and records the outcome in `run.json` as `timing.windows_power_throttling`.
The director ticks after the performer and issues each command (start, cancel,
interruption, movement) for the performer's next tick, as the headless tests do
between world ticks.

**Event names.** A cooked build does not keep an `FName`'s case (case-preserving names
are an editor feature): an event named `release` can read back as `Release` if the name
table met that spelling first. Playtest traces are therefore matched to the package's
events ignoring case, and the receipt shows both spellings; a package that declares two
events equal ignoring case cannot be matched from a cooked build and is reported. The
headless editor traces are still matched exactly.

**What it writes**, to `-RACPlaytestOut=<dir>` with `-RACPlaytestQuit` (one pass, then
exit): one trace per scenario in `traces/` (`reference-asset-compiler.ue-motion-trace.v1`,
test `RAC.Playtest.*`, the shape `motion_trace_check.py` replays, plus every frame's
game time, step, real frame time, game/render/RHI thread and GPU time, capsule, root
bone, hand, knob, contact, prop and IK state); `run.json` (engine, build, RHI, GPU,
timing settings, the clip's id, revision, package id and content hash); and a CSV
profile (Unreal's layout: the `EVENTS` column first, the full header again at the end,
then a metadata row; it covers every frame, between scenarios too). Other switches: `-RACPlaytestClip=<id>`, `-RACPlaytestRevision=<n>` (default:
the newest revision with a contact), `-RACPlaytestScenarios=<a,b>`,
`-RACPlaytestCamera=<0|1>`.

**Steps**, in a fresh marked sandbox:

1. `py -3.12 scripts/ue5/motion_sandbox.py <sandbox> --playtest`, then `Build.bat
   <Project>Editor Win64 Development -Project=<uproject> -WaitMutex`. `--playtest` makes
   the game start on `/Game/RACMotionPlaytest/Playtest` with the playtest game mode,
   cooks that map, and leaves the mouse free.
2. Import the package as above (`import` per package, then `verify` in a fresh process).
3. `UnrealEditor-Cmd.exe <uproject> -ExecutePythonScript=scripts/ue5/motion_playtest_map.py
   -nullrhi -unattended -nosplash` with `RAC_MOTION_OUTPUT=<map receipt>` builds the map
   once: floor, movable light, and the director naming the registry's rig, every imported
   clip revision and the anchor surface normal. It needs the editor's world, so not
   `-run=pythonscript` (a commandlet places nothing). A failed run removes the map it made.
4. `scripts/cook_motion_playtest.ps1 -Project <uproject> -MapReceipt <map receipt>
   -Archive <fresh folder>` runs BuildCookRun (Development, Win64, staged, pak) and
   writes `<archive>.cook.json` naming the game executable, the plugin digest and the
   checkout's revision. It refuses a sandbox whose `Plugins/RACMotion` copy is not this
   checkout's (`motion_sandbox.py <sandbox> --check-plugin`), so a cooked game is never
   built from stale code. It does not launch the game.
5. `scripts/run_motion_playtest.ps1 -Archive <archive> -Output <fresh folder> -Package
   <zip>, <zip>` launches the game once per rate (30, 60, 120 Hz), one at a time,
   windowed, with the CSV profile and the game log, and with `-Insights` an Unreal
   Insights trace (`-trace=cpu,gpu,frame,bookmark,log -tracefile=`). Insights is off by
   default because with it the 5.8.4 cooked game ends an otherwise clean shutdown with
   exit code 777003 (Unreal's crash-reporting thread terminating the process, after the
   log has closed); without it the same game exits 0, so a run with the trace cannot
   also show a clean exit. Before each launch it samples
   `nvidia-smi` (`-GpuSamples`, default 3 over 30 s) and does not launch while other
   work keeps the GPU above `-GpuBusyPercent` (default 30) on average: it waits and
   samples again, and after `-GpuWaitMinutes` (default 45) stops with the remaining
   rates unrun. Around each launch it records an `nvidia-smi` snapshot and a crash
   check (`scripts/workstation_guard.ps1`: boot time and Windows Error Reporting
   BlueScreen reports); a changed boot or a new report stops it, and nothing is
   launched again. A run past its timeout is stopped by its
   own process id. Then `scripts/ue5/motion_playtest.py receipt` replays every trace
   with the rule and writes `receipt.json`: per rate, whether every frame advanced
   exactly 1/Hz, the achieved rate, frame-time, GPU and thread p50/p95/max, whether
   the events fired on the rule's ticks, every exit with its cause and tick against the
   rule's, the prop and IK let go on the exit, in-place drift, the controller's travel,
   the warp refusal, and the package id, archive and manifest hashes and clip content
   hash played.
6. `scripts/play_motion_playtest.ps1 -Archive <archive> -Receipt <receipt>` opens the
   game for a person at 60 Hz (`-Rate` to change), scenarios looping, and says what to
   look at. `C` changes camera, `Space` pauses, `Esc` quits.

The receipt's `human_verdict` is always null. Whether the motion looks right is the
artist's verdict, given after watching; no tool records it.

## Limits

- One engine (Unreal 5.8) and one rig profile have been exercised.
- The tests run headless with no renderer. They prove timing, movement, release
  and pose numbers; they say nothing about how the motion looks. That needs a
  person.
- The hand IK is released on the exit tick with no fade of its own, so the hand
  moves by up to the contact displacement on that tick while the body blends out.
  The IK is two-bone with no stretch: a contact the arm cannot reach is held at
  the reach limit.
- The cooked game is launched only by the playtest tools:
  `run_motion_playtest.ps1` for the measured runs and `play_motion_playtest.ps1` for a
  person. The playtest measures timing and mechanics with rendering on; it does not
  judge how the motion looks. Other cooks are still checked by their log and by
  `Metadata/ReferencedSet.txt`.
- The playtest's anchor sits where the clip was authored to meet it, so it plays the
  contact as solved and does not displace the anchor; the hand IK under a displaced
  anchor is covered by `RAC.Motion.Contact` only. Its door is a stand-in slab on the
  anchor's surface, without collision.
- A rate is held only if the machine keeps up: other GPU work on the workstation shows
  up as frame time, and a run that falls behind is reported as not held, never
  stretched.
