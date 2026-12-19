# Interaction candidate: one held contact

*Type: reference*

```
rac run-stage interaction-candidate --source <request.json> --output <candidate.glb> --report <receipt.json> --blender <blender>
```

A studio asks the compiler for one bounded change: hold an effector on an anchor
between two declared events. For example, keep a palm on a door handle from
`grip` to `release`. The compiler returns three things:

- a candidate clip;
- the unchanged baseline beside it;
- a receipt that says what was held, where, when, and how well.

It does not retime, guess a target, move another limb or approve anything.

The clip can be one library clip, or a whole planned performance that
[`animation-sequence`](ANIMATION_SEQUENCE.md) assembled into one clip. For the
second, name the sequence's recipe and clip with `clip_start_frame` 0: the clip
already starts on the performance's first frame.

## Version negotiation

`rac run-stage --list` lists `interaction-candidate`. Its entry has
`accepts: ["reference-asset-compiler.interaction-request.v1"]` and
`produces: "reference-asset-compiler.interaction-receipt.v1"`.

- **A stage that is missing** from the list means the capability is unavailable
  on this machine. A studio says so and sends nothing.
- **A request version that is not in `accepts`** is refused by the stage, which
  names the version it does accept.
- **Every receipt carries `contract_version`**, which is 1 for this version.

## Request (`reference-asset-compiler.interaction-request.v1`)

The trusted local service resolves its own IDs to paths before it writes the
request. The compiler checks every hash it is given. Unknown fields are refused.

| Field | Meaning |
| --- | --- |
| `schema` | `reference-asset-compiler.interaction-request.v1` |
| `request_id` | The caller's attempt ID, echoed in the receipt. |
| `recipe` | `{path, sha256}` of an inspected animation recipe. The recipe binds the packet, the native character and the skeleton by hash. A relative path resolves beside the request. A studio without one asks `animation-recipe` ([ANIMATION_RECIPE.md](ANIMATION_RECIPE.md)) to build it from a licensed library. |
| `clip` | One clip in the packet. Version 1 refuses root-motion clips. |
| `effector` | `name`; `chain`, three consecutive bones with the root side first; `offset_cm`, the contact point in the last bone's UE-local axes; optional `pole`. |
| `anchor` | `id`; `surface_normal`, pointing out of the surface toward the actor; `calibration` (see below). |
| `contact` | `opens` and `closes` name declared events; `blend_s` (default 0.08) is the ease time on either side. Any non-zero `actor_velocity_cm_s` is refused. |
| `events` | `[{name, source_s}]`: unique names, times in the clip's own seconds. |
| `placement` | `rate` `{numerator, denominator}` and `clip_start_frame`: where the clip starts in the shot. |
| `tolerances` | Optional `drift_mm` (default 10) and `penetration_mm` (default 5). |

Calibration is always explicit, and the receipt repeats it:

- **`{"method": "explicit", "position_cm": [x, y, z]}`** gives the anchor in
  actor space: UE-local centimetres, Z up.
- **`{"method": "effector_at", "source_s": t, "adjust_cm": [x, y, z]}`** puts
  the anchor where the effector's contact point is at time `t`, plus an
  adjustment. The receipt keeps both points.

## What the stage does

The steps run in this order:

1. **Validate before reading.** Check the request, then load the recipe through
   `load_recipe`, which verifies every hash.
2. **Plan the hold.** Find the source frames at or before `opens` and at or
   after `closes`, and ease `blend_s` outside them. Every moment of the contact
   then falls between two frames that hold it fully. If there is no room to ease
   inside the clip, the request is refused.
3. **Solve the contact.** Run RAC's existing `solve_contact` (two-bone, with the
   effector orientation preserved). Only the three chain bones may change, and
   the receipt lists any other bone that did.
4. **Measure the contact point** against the anchor between `opens` and
   `closes`, at twice the source rate:
   - *drift* is the distance along the surface;
   - *penetration* is depth through the surface, along the normal.

   This is done for the baseline and for the candidate.
5. **Export both clips** through `animation_pipeline.py export`. The export
   keys skeleton bones only, never the armature node, and puts the library GLB's
   joint rest transforms and inverse bind matrices back into the exported GLB
   (Blender re-derives them with a few parts in a million of drift). Each export
   then reopens its GLB and FBX in Blender and compares every named bone at every
   source frame.
6. **Check the skeleton.** Each exported GLB must carry exactly the skeleton of
   the library GLB the recipe binds: the same joints in the same order, the same
   parents, the same rest values and inverse bind matrices, the same
   `rac-skeleton-v1` fingerprint, and no animation channel on a node that is not
   a joint. A studio binds a clip to an object by these, so a mismatch is refused
   here rather than there.
7. **Reopen the candidate GLB and FBX again** and measure the same contact point
   in each file, at source, 60 and 120 Hz.
8. **Compare the two exported GLB models** with `compare-models`: mesh, UVs,
   weights, skin bind data, materials and images must be identical.
9. **Write the results.** Copy the candidate GLB to `--output` and write the
   receipt to `--report`.

Everything else stays in `<output-stem>-interaction-attempt###` beside the
output. That folder holds both packets, both exports, the reopened traces and
their logs. A failed attempt keeps its folder and adds `failure.json`.

## Receipt (`reference-asset-compiler.interaction-receipt.v1`)

| Field | Meaning |
| --- | --- |
| `operation`, `contract_version`, `request_id` | What ran, and for which attempt. |
| `request`, `recipe`, `packet`, `character`, `skeleton`, `skeleton_bones` | Hash bindings of every input. |
| `units` | Packet: UE-local cm, Z up, xyzw quaternions. GLB: metres, Y up. FBX: Blender's −Z forward, Y up. |
| `motion` | Clip, source fps, frames, root policy (in place), `retimed: false`, interpolation. |
| `anchor` | ID, resolved position, normal, and the calibration as given. |
| `effector` | Name, chain, `offset_cm`. |
| `contact` | Events, contact interval in source seconds, `held_frames_s`, `solved_interval_s`, `blend_s`. |
| `events` | Per event: `source_s`, `output_s`, `output_frame`, and `on_frame` (whether the shot frame is whole). |
| `events_not_covered` | Events after the clip ends, with their shot frame and the reason. These are reported, not attached. |
| `baseline_contact`, `candidate_contact` | Drift, penetration and separation (mm); the time of the worst drift; the samples; the tolerances; `passed`. |
| `reopened_contact` | The same measurement in the reopened GLB and FBX, at source, 60 and 120 Hz. |
| `untouched_bones` | `only_chain_changed` and the list of any other bones that changed. |
| `exports` | Baseline and candidate GLB, FBX and `.blend` hashes; their round-trip errors; whether the native fingerprint is unchanged. |
| `model_comparison` | `model_preserved` and both model fingerprints. |
| `skeleton_identity` | The library GLB, its `rac-skeleton-v1` fingerprint, `equal` (both exports keep its skeleton exactly), `animated_non_joints` (always empty), and per export what `rest_restored` copied back and how far it had drifted. |
| `output`, `attempt_directory`, `toolchain`, `elapsed_seconds` | Where the result is, and what made it. |
| `contact_passed` | True only if the packet and both reopened files hold the contact within tolerance. |
| `human_approved`, `production_ready`, `gameplay_tested` | Always false. |

## Refusals

A refusal prints `[INTERACTION] FAILED: <reason>` and exits 1. `run-stage` hands
the reason to the studio as `error`. A request that is refused before export
writes no output and no receipt. Refusals include:

- an unsupported request version, or unknown or missing fields;
- a hash mismatch;
- an absent clip or bone;
- a root-motion clip;
- a moving actor;
- contact events outside the clip, or in the wrong order;
- no room to ease the contact;
- an output or report that already exists;
- a recipe that does not bind the library GLB its skeleton was imported from;
- an exported GLB whose skeleton is not that GLB's exactly, or whose clip keys a
  node that is not a joint (P04 blocker 1: Framewright refused a candidate that
  keyed the armature node `Rig` and had drifted 2.3e-6 in rest scale);
- an anchor the limb cannot reach.

The last refusal names the anchor and the effector. It also gives the time the
solver failed, the range of distances from the root of the chain to the anchor
during the contact, and the limb's length.

## Limits of version 1

- **One contact, one stationary actor, no root motion.** Several contacts at once
  need coordinated pose review, not chained local fixes.
- **The contact point is skeletal.** It is not the skinned palm surface, the
  door's collision, or the fingers' grip.
- **No retiming.** The source rate is kept, and shot frames are mapped exactly.
- **Nothing here is an artistic judgement.** A held hand can still read as
  stiff; a person decides.
