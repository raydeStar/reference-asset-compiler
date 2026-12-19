# Animation recipe: one licensed library, bound and inspected

*Type: reference*

```
rac run-stage animation-recipe --source <request.json> --output <recipe.json> --report <receipt.json> --blender <blender>
```

`interaction-candidate` reads an inspected `animation-recipe.v1`. That recipe binds
a native character `.blend`, a UE-local packet of clips, a skeleton and the license
evidence for every component, all by hash. A studio holds none of those files. This
stage makes them from one licensed library GLB, so a studio can chain two
`run-stage` calls and send only hashes, clip names and numbers:

1. `animation-recipe` turns the library into an inspected recipe;
2. `interaction-candidate` names that recipe by path and hash.

The stage edits no clip and approves nothing. The library's clips are bound exactly
as authored.

A planned performance of several spans goes through one more stage between the two:
[`animation-sequence`](ANIMATION_SEQUENCE.md) assembles the spans into one clip and
binds it as a new inspected recipe. Ask this stage for the performance's own rate;
the sequence does not retime.

## Version negotiation

`rac run-stage --list` lists `animation-recipe`. Its entry has
`accepts: ["reference-asset-compiler.animation-recipe-request.v1"]` and
`produces: "reference-asset-compiler.animation-recipe-receipt.v1"`.

- **A stage that is missing** from the list means the capability is unavailable
  on this machine. A studio says so and sends nothing.
- **A request version that is not in `accepts`** is refused by the stage, which
  names the version it does accept.
- **Every receipt carries `contract_version`**, which is 1 for this version.

## Request (`reference-asset-compiler.animation-recipe-request.v1`)

The trusted local service resolves its own library IDs to paths before it writes
the request. The compiler checks every hash it is given. Unknown fields are refused.
The request's shape is published as
[`schemas/animation-recipe-request.schema.json`](../schemas/animation-recipe-request.schema.json);
the stage checks more than a schema can.

| Field | Meaning |
| --- | --- |
| `schema` | `reference-asset-compiler.animation-recipe-request.v1` |
| `request_id` | The caller's attempt ID, echoed in the receipt. |
| `library` | `{path, sha256}` of one `.glb` animation library. A relative path resolves beside the request. |
| `license` | `{id, evidence}`: an SPDX-style data license the motion policy admits (`CC0-1.0`, `CC-BY-4.0`, `CC-BY-SA-4.0`), and `{path, sha256}` of the license text. |
| `clips` | One or more clip names, unique, as the library names them. |
| `rate` | `{numerator, denominator}`, a whole number of frames per second from 1 to 240. The native binder samples whole frames. |
| `events` | Optional. `{clip: [{name, source_s}]}`: declared events, in the clip's own seconds, carried beside the clip. Only requested clips; unique names per clip. |
| `asset` | A label for the character, in words. |

## What the stage does

1. **Validate before reading.** Check the request's shape, then verify the
   library's and the license text's hashes.
2. **Check the library without Blender.** Read the GLB's JSON chunk. Every
   requested clip must be one of its animations, and its skins must form exactly
   one armature.
3. **Bind the native authority.** `library_motion_trace.py native` imports the
   library in Blender, keeps the requested actions, saves `native.blend`, and
   samples each clip at the requested rate into `clips.json` (UE-local
   centimetres, Z up, xyzw), with the declared events beside each clip.
4. **Write the recipe.** `animation-recipe.v1` with the packet, the character,
   the coordinate contract, a baseline-only pose intent, and two provider
   components: the library (motion, under the requested license) and the binder
   (code, MIT). `consumer_baseline.py` builds its recipe with the same function.
5. **Inspect it.** `animation_pipeline.py inspect` reads the native rig in Blender
   and writes the skeleton. The inspected recipe binds it.
6. **Write the results.** Copy the inspected recipe to `--output`, reload it
   through `load_recipe` (every hash again), and write the receipt to
   `--report`.

Everything else stays in `<output-stem>-recipe-attempt###` beside the output:
the declared events, the native folder, the recipe, the inspection and their
logs. A failed attempt keeps its folder and adds `failure.json`.

The copy at `--output` binds its files by absolute path, so it stays valid
wherever the receipt is read. It is the file to name in an interaction request.

## Receipt (`reference-asset-compiler.animation-recipe-receipt.v1`)

| Field | Meaning |
| --- | --- |
| `operation`, `contract_version`, `request_id` | What ran, and for which attempt. |
| `request` | Hash binding of the request file. |
| `inputs` | The library and the license (`id` and evidence), as bindings. |
| `recipe` | `{path, sha256}` of the inspected recipe, with the path relative to the receipt. |
| `outputs` | Bindings of the recipe, the inspected recipe in the attempt folder, the packet, the native character, the skeleton file and the declared events. |
| `skeleton` | `bone_count`; `bones`, in packet order (parent first); `parents`; `units` (cm); `up_axis` (Z); `rotation` (xyzw); `coordinates`. |
| `clips` | Per clip: `duration_s`, `frame_count`, `rate`, `root_motion` and `in_place`, `loop`, and the declared `events` as `{name, source_s}`. |
| `asset`, `steps`, `attempt_directory`, `toolchain`, `elapsed_seconds` | What ran it and where the rest is. |
| `human_approved`, `production_ready` | Always false. |

## Refusals

A refusal prints `[RECIPE] FAILED: <reason>` and exits 1. `run-stage` hands the
reason to the studio as `error`. Every refusal below except the last two writes
nothing at all. Refusals include:

- an unsupported request version, or unknown or missing fields;
- missing license evidence, or a license the motion policy does not admit;
- a hash mismatch, named for the library or the license evidence;
- a file that does not exist;
- a clip the library does not hold, with the clips it does hold;
- a library with no armature or more than one;
- a rate that is not a whole number of frames per second;
- events for a clip that was not requested, or repeated event names;
- an output or report that already exists;
- a refusal inside Blender (for example a constrained rig), named as the step
  that failed and the reason Blender gave, with its log;
- an inspection that wrote no skeleton.

## Limits of version 1

- **One GLB library, one armature.** FBX libraries, several characters per file
  and retargeting between skeletons need their own adapters.
- **Whole-frame rates only.** 30000/1001 and similar are refused.
- **Bound as authored.** No cleanup, no retiming, no root extraction. A
  root-motion clip is bound and reported, and `interaction-candidate` refuses it.
- **Nothing here is an artistic judgement.**
