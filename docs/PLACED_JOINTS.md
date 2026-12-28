# Joints placed by hand

The rig stage finds a character's joints by itself. When one lands in the wrong
place, a person can often see where it belongs faster than any rule can. They
name that place, and the stage builds the rig again with it.

```powershell
rac run-stage rig --source hero.glb --output rigged.glb --report rig.json --joints joints.json
```

`--source` is the character **without** a skeleton, the same file the first rig
was made from. The source is never changed, and the result goes through the same
gates and pose pictures as any other rig.

## The request

```json
{
  "schema": "reference-asset-compiler.placed-joints.v1",
  "space": "gltf_metres_y_up",
  "source_sha256": "<sha256 of the source GLB>",
  "base": { "pelvis": [0, 0.95, 0], "calf_l": [0.09, 0.40, 0.01] },
  "moved": { "calf_l": [0.09, 0.48, 0.01] }
}
```

- **`moved`** holds the joints a person placed, in metres, in the space the GLB
  stores. They can place `pelvis`, `spine_05`, `neck_01`, `head`, and on each
  side `clavicle`, `upperarm`, `lowerarm`, `hand`, `thigh`, `calf`, `foot` and
  `ball`.
- **`base`** is optional: where every joint of the rig being corrected is now.
  With it, only the placed joints move. Without it, the others are found afresh
  from the mesh.
- **`source_sha256`** ties the request to one mesh. Joints placed on another
  shape are refused.

A placed joint moves alone. Only joints that have no place of their own follow:
the twist bones along a limb, the spine between pelvis and chest, the fingers
with the wrist and the toe tip with the ball of the foot.

The stage refuses, in words. An unreadable request, an unknown joint name, a
request that moves nothing and joints placed on another mesh are refused before
Blender starts. A joint outside the character, a knee above its hip and two
joints in one spot are refused once the mesh has been measured, before anything
is built.

## What it records

The receipt gains a `placed_joints` block: where each joint was, where it went,
how far that is in centimetres, and the hash of the request. The landmarks say
`placed_by_hand_pending_pose_review`. The body-fit check is skipped, because it
would argue with the person who placed the joints.

`rac run-stage --list` reports the schema under the rig stage's `accepts`, so a
caller can tell whether this compiler knows how.

## Limits

- It corrects joint positions, not skin weights. A cuff that follows the wrong
  bone is another repair.
- A new rest pose is a new skeleton fingerprint. A clip exported for the old rig
  has to be made again for this one.
- Passing the gates is not approval. Look at the pose pictures.
