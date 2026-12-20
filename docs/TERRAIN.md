# Terrain takes for Unreal and Framewright

The local review is in `work/ennix-grounding-20261220`. V25 keeps the fitted
movement library, breathing and coat. It adds independent support under each
boot, tilt on slopes, pelvis reach, a loaded lead foot on landing and a slower
release through the torso. The review uses existing character art. It changes
neither the default pawn nor the source skin.

## Reuse an exact performance

For matching cuts, select an existing recording. The model can write this
request without choosing filenames, paths or timing. This verifies the profile,
library and matching ground hashes and returns the clip, playback settings and
set without launching Unreal, Blender or a model server.

```powershell
$review = 'work/ennix-grounding-20261220'
'{"terrain":"jump","pace":"jog","travel":"baked"}' |
  python scripts/anim/running_take.py --profile "$review/release.json" --reuse
```

Use the same file and clip for every angle. A fresh simulation may vary
slightly in secondary motion. Missing or changed files block reuse. The
director never silently substitutes a fresh recording.

## Direct one take

Use the trusted local profile with a small JSON request on stdin. The process
launches a separate Unreal game instance and exports the sampled performance
in Blender. Use PowerShell from the compiler root.

```powershell
$review = 'work/ennix-grounding-20261220'
'{"terrain":"stairs","pace":"walk","travel":"baked"}' |
  python scripts/anim/running_take.py --profile "$review/release.json"
```

The model controls exactly three fields. All other fields, duplicate keys
and unsupported combinations are rejected. The local profile, dependencies,
set dimensions, timing, landing force and joint limits stay outside the prompt.
A model can send JSON directly. For constrained text extraction, the same CLI
accepts `--model` and a loopback `--port`. With a running local model, try
`Walk up the stairs`, `Jog downhill`, `Jog and jump` or `Jog off a ledge`.
An explicit recognized brief wins if the model disagrees. The receipt records
which interpretation was used. `--plan-only` checks the request without
capturing. It does not verify the local rig. `--render` also records game frames.

| Terrain | Pace | Geometry or action |
| --- | --- | --- |
| level | walk, jog | flat control |
| uphill, downhill | walk, jog | 10 degree incline or descent |
| bank | walk, jog | 9 degree cross slope |
| stairs | walk | four 10 cm risers, 90 cm between edges |
| drop | jog | 75 cm ledge |
| jump | jog | running jump and landing on level ground |

Travel is either `baked` or `centered`. Each take lasts six seconds at 60 Hz
including both endpoints. Read `result.json` in the reported directory.
Only use a `review_required` result for visual review. Keep rejected results
for diagnosis. The output includes the inputs, sampled pose log, movement
report, packet, Blender master, FBX, GLB and the separate Framewright video copy.

## Stage the shot

Use the local `Ennix-Terrain.glb` library for all 22 clips, or `Framewright.glb`
from a single run. Import the video copy and the matching `Ground-<terrain>.glb`.
The ground is a collision reference for blocking, with no animation. Put both
at the origin with identity rotation and unit scale. Select the character as its
own clip source. For example, choose `Ennix_terrain_stairs_walk_baked` and
`Ground-stairs.glb`. Leave looping off, keep the full trim, and use Offset.
A script should use motion version 3, speed 1, start 0 and end 6.
Each top-level joint carries the same travel. Adding a second path will move
the boots off their marks. The horizontal travel goes along +Z in metres.
The height stays in the pose, including the final 40 cm rise on the stairs.

Use Hold for centered variants and omit the static set. Horizontal motion
has been removed but elevation remains. For a moving set, consume only the
horizontal columns of `actor_path_cm_xyzw` and move the set in the opposite
direction. Avoid Drop to floor or re-centering on a changing mesh bound.
A new surface needs another solve in Unreal. There is no runtime IK in a GLB.
The smaller video derivative retains joints but omits unused neutral morphs.
Keep the original Blender master for subsequent face work.

## Rebuild the trusted profile

Use the Unreal main revision containing AetherTerrain. Build both modules
with the editor closed. Keep the original review and dependency receipts.
Start with a verified v2 fitted profile and its calibrated boot hulls. If a
native build changed the DLLs, retain the old profile and verify a separate
rebind against the rebuilt modules before using it.

1. Inspect the bound master and packet again with
   `scripts/blender/animation_packet.py --mode inspect --full-soles`.
   Use the same Blender, source and packet as the rig profile. This includes
   heel samples carrying less than half of their weight on the foot.
2. From the compiler root, run the calibration below. Use a fresh sibling
   directory under work. The rig, inspection and hull paths are trusted
   workstation inputs. The hulls must name the original review mesh.

```powershell
python scripts/anim/prepare_terrain.py --rig work/animation-pilot-20261220/rig.json --inspection work/ennix-terrain-20261220/full --hulls work/ennix-recovery-20261220/hulls.json --out work/new-terrain
```

3. Run the versioned [recovery graph build](RECOVERY.md) with the fitted
   V22 job, a fresh destination version and `RAC_COAT_OUT` inside the new
   directory. Set `RAC_RUNNING_CUTS`, `RAC_RECOVERY` and `RAC_TERRAIN_CONTACT`
   to 1. Point `RAC_REVIEW_MOMENTUM` at the new hulls.json. The control order
   is Momentum, Breath, Terrain and Coat. The heel pairs and sample hash
   belong to the graph. Never overwrite an old review version.
4. Use the matching runtime from Unreal main. Substitute the actual version
   and project checkout in the command below. Keep the calibrated rig beside
   the resulting profile.

```powershell
python scripts/anim/bind_recovery.py --previous work/ennix-upper-20261220/release.json --job work/new-terrain/V25/job.json --terrain-runtime "$project/Tools/RunningReview/runtime.py"
```

To register a batch export for exact reuse, place its bone-only derivative
and ground sets beside the profile. Run the following once. It checks the
master, both reimports and the skinned video copy before writing takes.json.

```powershell
python scripts/anim/terrain_library.py --profile "$review/release.json" --packet "$review/library/clips.json" --receipt "$review/portable/receipt.json" --reports "$review/library/movements.json"
```

## Inspect before promotion

The compiler checks movement mode, clock, travel, flight, knee and pelvis
timing, support, arm motion, reconstructed tracks, reimports and the skinned
GLB. It evaluates the surface at each vertex. A riser has two distinct heights.
The support drift metric uses consecutive grounded frames with forward speed
above 40 cm/s and sole clearance below 2 cm. Near contact includes heel roll
and toe-off. On impact the same foot must stay within 2 cm of the surface
for five samples, moving at most 3 cm horizontally over that interval.

Review the approach, contact, release and held end in motion. Pay particular
attention to coat clearance, toe roll, knee direction and the timing of the
second step. The courses cover stationary collision and straight approaches.
Moving platforms, combined stair turns, climbing and arbitrary terrain in
video scenes remain separate tests. This gate does not confer human approval.
