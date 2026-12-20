# Animation sequence: one continuous clip from a planned performance

*Type: reference*

```
rac run-stage animation-sequence --source <request.json> --output <recipe.json> --report <receipt.json> --blender <blender>
```

A studio plans a performance as a few action spans that overlap where one hands
over to the next: idle for frames 0–30, then a reach from frame 27, blended over
the three frames both cover. `interaction-candidate` holds a contact on one clip.
This stage turns the whole plan into that one clip, so the contact, the beats and
everything before and after them play on the performance's own timeline:

1. `animation-recipe` binds the library's clips at the performance's rate;
2. `animation-sequence` assembles the planned spans into one clip and binds it as a
   new inspected recipe;
3. `interaction-candidate` names that recipe and its clip with `clip_start_frame` 0.

Outside its blends each span plays its source frames exactly. The stage edits no
clip, retimes nothing and approves nothing.

## Version negotiation

`rac run-stage --list` lists `animation-sequence`. Its entry has
`accepts: ["reference-asset-compiler.animation-sequence-request.v1"]` and
`produces: "reference-asset-compiler.animation-sequence-receipt.v1"`.

- **A stage that is missing** from the list means the capability is unavailable on
  this machine. A studio says so and keeps its earlier single-clip behaviour.
- **A request version that is not in `accepts`** is refused by the stage, which
  names the version it does accept.
- **Every receipt carries `contract_version`**, which is 1 for this version.

## Request (`reference-asset-compiler.animation-sequence-request.v1`)

Unknown fields are refused. The shape is published as
[`schemas/animation-sequence-request.schema.json`](../schemas/animation-sequence-request.schema.json);
the stage checks more than a schema can.

| Field | Meaning |
| --- | --- |
| `schema` | `reference-asset-compiler.animation-sequence-request.v1` |
| `request_id` | The caller's attempt ID, echoed in the receipt and the assembled packet's provenance. |
| `recipe` | `{path, sha256}` of an inspected `animation-recipe.v1` holding every clip the spans play, made by `animation-recipe` at this request's rate. A relative path resolves beside the request. |
| `rate` | `{numerator, denominator}`: the output rate, a whole number of frames per second. It must be the rate the recipe sampled its clips at; version 1 does not retime. |
| `spans` | One to eight spans, in the order they start (below). |
| `root` | `in_place`: each span keeps its own root, and a clip that travels is refused. `root_driven`: each span after the first is moved and turned in the ground plane so its root continues from where the previous span's root is at the blend's first frame; travel and heading carry on, height, pitch and roll stay the clip's own. |
| `feet` | One to four `{name, bone, offset_cm?}`: the points whose slide is measured in every blend. `offset_cm` is in the bone's local frame. |
| `clip` | The assembled clip's name; no comma or bar. |
| `events` | Optional. `{span_id: [{name, source_s}]}`: events in their source clip's seconds, each inside its span's source frames. Names are unique across the plan. |
| `tolerances` | Optional. Any of the limits below, replacing the default. |

A span is `{id, action, clip, source_in_frame, source_out_frame, start_frame,
blend_in_frames}`. Frames are whole sample frames. A span plays source frames
`source_in_frame`…`source_out_frame` inclusive and lands them on output frames
`start_frame`…`start_frame + source_out_frame − source_in_frame`. The plan obeys the
same rule as a studio's planner, and a break is refused naming the pair:

- the first span starts at frame 0 and has no `blend_in_frames`;
- every later span starts after the one before, overlaps it, and gives
  `blend_in_frames` equal to that overlap: from 1 to round(0.5 s × fps) frames,
  rounded half away from zero (12 at 24 fps, 15 at 30);
- no gap, no exact touch (a cut is not a blend), no span inside another, and no
  frame covered by three spans.

A looping clip may be played past its last frame: the loop's last frame is its
first, so frame `frames` plays as frame 1. It must close within `loop_seam_cm`, and
a looping clip that travels is not repeated in version 1.

## What the stage does

1. **Validate before reading.** Check the request's shape and the plan's arithmetic.
2. **Load the recipe.** Every hash, through `load_recipe`. The recipe must carry an
   inspected skeleton and bind the library GLB that skeleton came from.
3. **Check the plan against it.** Every clip held, at the request's rate, with the
   source frames asked for and the same animated bones; feet that exist.
4. **Assemble.** Copy each span's frames; across each overlap, crossfade every
   bone from the outgoing span to the incoming one with a smoothstep weight:
   translation lerp, quaternion slerp on the shorter arc. The blend's first frame
   is exactly the outgoing span's and its last exactly the incoming span's. Values
   are rounded to 7 decimals, as the native binder rounds its packets.
5. **Measure every transition** (below) and refuse one beyond its tolerances.
   Nothing has been written yet, and a refusal writes nothing.
6. **Write the attempt.** In `<output-stem>-sequence-attempt###` beside the output:
   the assembled packet (`assembled/clips.json`, one clip, the input packet's
   provenance plus a `sequence` record), and a new `animation-recipe.v1` binding it
   on the same character and skeleton, with the recipe it came from as
   `parent_recipe`, this module as a code component (MIT), a baseline pose intent
   naming the spans, and `review: pending`. The recipe is loaded again (every hash).
7. **Export and reopen.** The existing export route writes GLB, FBX and `.blend`,
   reopens GLB and FBX and compares them with the packet at every frame, and
   restores the library's rest values and inverse binds. The exported GLB must keep
   the library skeleton exactly (joint names, order, parents, rest values, inverse
   bind matrices, and no channel on a node that is not a joint), or the attempt
   fails.
8. **Hand over.** Copy the recipe to `--output` and write the receipt to `--report`.

A failed attempt keeps its folder and adds `failure.json`; nothing is copied to
`--output`. The recipe at `--output` binds its files by absolute path. It is the
file to name in an interaction request, with the assembled clip, a placement at the
performance's rate and `clip_start_frame` 0: every event then lands on the
performance's own frame.

## Transition measurements

Each overlap is measured between output frames `s` (the later span's
`start_frame`) and `e` (the earlier span's last frame). Positions are world
positions of every joint, in centimetres, from the packet's local transforms.

| Measurement | Meaning | Refused when over |
| --- | --- | --- |
| `seam_cm` | How far the assembled pose leaves the outgoing span at `s` and the incoming span at `e`. Zero by construction; a guard. | `seam_cm` (0.001 cm) |
| `pose_gap_cm` | The largest joint distance between the two spans' own poses at `s` and at `e`, and the joint: how much the blend has to cover. Reported, not refused. | — |
| `velocity_jump_cm_s` | Check each joint’s peak change in velocity (second difference of position × fps) against that same joint in the sources. The receipt shows the largest assembled peak, its joint and frame, and that joint’s source peak (`sources_worst`). The failure message identifies the joint furthest over its own limit. | the larger of `velocity_jump_cm_s` (150 cm/s) and that joint’s source peak plus 0.01 cm/s for rounding |
| `foot_slide` | For each foot, record each source’s highest speed in the blend. A full hold requires both speeds at or below `plant_speed_cm_s` (10 cm/s). Compare maximum horizontal displacement from the first held frame with the source displacement. If either foot track moves, `partial_holds` lists shorter shared holds on inclusive output frames. Each needs at least two consecutive intervals covering at least 1/12 second to discount a swing reversal. | `foot_slide_cm` (1 cm). A partial hold must also exceed the displacement already present in the sources to trigger refusal. |
| `root` | The top bone's position and heading gap between the two spans at `s` and `e` (after alignment, for `root_driven`), and its velocity jump. | `root_gap_cm` (1 cm), `heading_gap_deg` (2°) at `s` |

The defaults are provisional review alarms, like a studio's grounding alarm:
starting points to calibrate against a reviewed take, not quality claims.

## Receipt (`reference-asset-compiler.animation-sequence-receipt.v1`)

| Field | Meaning |
| --- | --- |
| `operation`, `contract_version`, `request_id` | What ran, and for which attempt. |
| `request`, `inputs` | Bindings of the request, the recipe, its packet, skeleton and character, and the library GLB. |
| `recipe` | `{path, sha256}` of the new recipe, with the path relative to the receipt. |
| `outputs` | Bindings of the recipe, the assembled packet, and the exported GLB, FBX and `.blend`. |
| `clip`, `rate`, `total_frames`, `duration_s`, `start_frame` | The assembled clip: one frame per output frame from 0. `start_frame` is always 0. |
| `root`, `root_motion`, `blend`, `retimed` | The root policy, whether the clip travels, the blend, and `false`. |
| `spans` | Each span as placed: output `start_frame`…`end_frame`, `blend_in_frames` and `blend_out_frames`, source frames, and for a repeated loop `loop_repeats` and `loop_seam_cm`, for `root_driven` its `root_alignment` (`travel_cm`, `heading_deg`). |
| `events` | Each event's span, `source_s`, `output_frame`, `output_s`, whether it falls on a whole frame, and whether it falls inside a blend. |
| `transitions` | Per pair: `from`, `to`, their actions, `pair`, `window`, `blend_frames`, the measurements above, `passed` and `problems`. |
| `tolerances`, `feet`, `passed` | The limits applied, the feet measured, and whether every transition passed. |
| `export` | The GLB and FBX round trips for the clip, whether the native character was left unchanged, whether the armature object was keyed, and the rest-pose restoration. |
| `skeleton_identity` | The library GLB, the `rac-skeleton-v1`-style fingerprint, `equal`, the joint count and any animated non-joint. |
| `attempt_directory`, `toolchain`, `elapsed_seconds` | Where the rest is and what ran it. |
| `human_approved`, `production_ready`, `gameplay_tested` | Always false. |

The same request gives the same assembled packet, GLB and `.blend` bytes. The new
recipe differs only by the attempt paths it binds, and Blender's FBX writer stamps
each FBX with its creation time.

## Refusals

A refusal prints `[SEQUENCE] FAILED: <reason>` and exits 1. `run-stage` hands the
reason to the studio as `error`. Every refusal below except the last two writes
nothing at all:

- an unsupported request version, or unknown or missing fields;
- a plan whose arithmetic breaks, named by the pair (`transition 1->2 (idle-1 ->
  reach-1, idle -> reach): ...`): a gap, a touch, a span inside another, an
  overlap longer than half a second, a blend that is not the overlap, three spans
  on one frame, spans out of order, or a first span that blends or starts late;
- events for an unknown span, outside their span, or with repeated names;
- a hash mismatch, a recipe without an inspected skeleton, or one that does not
  bind the library GLB its skeleton came from;
- a clip the recipe does not hold, a rate that is not the recipe's, source frames
  past a clip that does not loop, a loop that does not close, a travelling clip in
  place or repeated, spans animating different bones, or feet the skeleton lacks;
- a transition beyond its tolerances, naming the pair, the measurement, the joint
  or foot, the frame and the limit;
- an output or report that already exists;
- an export that does not reopen within tolerance, or that does not keep the
  library skeleton exactly (the attempt keeps its folder and `failure.json`).

## Limits of version 1

- **One rate.** The recipe must sample every clip at the output rate. A clip at
  another rate is re-bound by `animation-recipe`, not resampled here.
- **Crossfades only.** No inertial blending, no foot locking, no pose matching:
  a transition the clips cannot cross within tolerance is refused, not repaired.
- **Ground-plane root alignment.** `root_driven` carries travel and heading; it
  does not fit a path or correct a clip's own drift.
- **One skeleton.** Every span plays clips of the same recipe; retargeting needs
  its own stage.
- **Nothing here is an artistic judgement.** A passing transition is within the
  stated numbers, not reviewed motion.
