# Ennix upper-body motion

V22 uses the existing V18 body, pivot controller and coat simulation. The review
blueprint reads a separate blend space with 17 copied unarmed movement sequences.
The idle is still the original asset. Walk and jog use eight directions each. The
dedicated forward sprint and the existing side-speed aliases complete the grid.
The game default and combat, facial, aerial and climbing actions stay unchanged.

## Watch and play

Open `work/ennix-upper-20261220/Review.html` on the review workstation. V18 is
on the left and V22 on the right. Select a view, then a measurement and click
the trace to pause. The Unreal footage is 20 fps. Each trace uses the 60 Hz
simulation. The Framewright section uses the viewer mounted from the local
checkout. It does not establish that a storyboard has been rendered.

```powershell
$review = 'work/ennix-upper-20261220'
& "$review/Play-Ennix.ps1"
```

Use WASD, Left Alt to walk and Shift to sprint. Add `-Previous` for the V18
comparison. Both sessions use the V18 skeletal mesh. Check the preview animation
blueprint name when identifying which version ran.

## Direct a run

The [running turns](RUNNING_TURNS.md) grammar and timing apply. Use this review
directory for the current motion. The local LM Studio adapter runs the 1.2B model
on CPU through loopback port 1235. It accepts one pace and one to four explicit
turns. The graph generates all upper-body motion automatically.

```powershell
$review = 'work/ennix-upper-20261220'
$brief = 'Sprint left, reverse, then right and stop. Baked travel.'
& "$review/Direct-Ennix.ps1" -Brief $brief -PlanOnly
& "$review/Direct-Ennix.ps1" -Brief $brief
```

Add `-Render` for game frames. Inspect `direction_checks.source`. In both tested
V22 runs, the model proposed reverse, right, reverse. The explicit directions
won. For an agent with a known plan use the machine interface instead.

```powershell
'{"pace":"sprint","turns":["left","reverse","right"],"travel":"baked"}' |
  python scripts/anim/running_take.py --profile work/ennix-upper-20261220/release.json
```

Select `jog` or `sprint`. Valid turns are `left`, `right`, `veer_left`,
`veer_right`, and `reverse`. Use `centered` for inspection in Framewright and
`baked` for movement across a stage. Avoid applying a second actor path or
coat simulation. Stable filenames in the returned directory are
`portable/animated.glb`, `portable/animated.fbx` and `portable/animated.blend`.
On a nonzero exit read the reason and stop. Only `review_required` identifies an
exported take to watch. A new profile version pins all 19 animation assets and the
original V18 dependencies. The model cannot choose paths, files or acceptance.

## What is measured

* Wrist bend is the angle between elbow-to-wrist and wrist-to-middle-knuckle
  directions. Curl compares the palm axis with the middle finger's second segment.
  The compiler rejects bends above 25° or middle-finger angles outside 20–115°.
* Shoulder height is the vertical separation of the upper-arm joint origins. The
  automatic limit is 14 cm. Also inspect the fore-and-aft swing and the silhouette.
* The head trace measures world rotation per tick, including actor rotation.
  The raw pose in `movement.json` reports the component-space step separately.
  The fastest reversal still turns very rapidly. It needs visual review.
* The private clearance diagnostic measures nearby skinned vertices on the hands
  and clothing. A pair within 4 mm flags a frame to inspect. The diagnostic samples
  every second frame and cannot certify collision-free triangles or finger pads.

## Rebuild on the authoring workstation

The private V18 project, native rig and Blender source are required. Keep this
comparison pinned. Use a fresh workspace and an unused numbered review folder.
The local `create.ps1` supplies the environment for both editor commandlets.

1. Run `scripts/ue5/inspect_running_pose.py` in the editor commandlet to capture
   native raw poses, paths and grid entries. Use the existing relaxed idle for
   the arm, neck and finger orientation reference.
2. From the RAC checkout run the builder with the captured grid, native skeleton
   and a fresh filename such as `V23.json`. It writes only the rotation overrides
   and original local joint translations. It does not overwrite an existing file.

   ```powershell
   python scripts/anim/build_upper_body.py "$review/raw.json" work/animation-pilot-20261220/soles/skeleton.json "$review/V23.json"
   ```

3. Use the matching new version with `scripts/ue5/upper_body_review.py`. It
   duplicates the grid, sequences and preview graph and checks raw key readback.
   Inspect the saved overrides and compare gait, idle and finger clearance before
   generating a new hash-bound profile. Recheck travel and both foot markers
   against V18. Preserve failures and keep visual approval separate.
