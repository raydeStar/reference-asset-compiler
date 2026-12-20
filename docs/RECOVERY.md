# Grounded breathing and recovery

Open `work/ennix-recovery-20261220/Review.html` on the production workstation.
Use `Play-Ennix.ps1` to play the V23 review, or pass `-Previous` for V22. Both
keep the original standing pose, rig, face, weights and textures. This review
covers unarmed ground movement. It does not authorize a default pawn change.

## Direct one take

From the repository root on the calibrated workstation, a local model emits
one JSON object. A trusted caller supplies the profile. The model never supplies
paths, numbers, executable code, character proportions or approval.

```powershell
'{"pace":"sprint","turns":["left","reverse","right"],"travel":"baked"}' |
  python scripts/anim/running_take.py --profile work/ennix-recovery-20261220/release.json
```

The sibling `Direct-Ennix.ps1 -Brief 'Sprint left, reverse, then right and stop. Baked travel.'`
uses the local model instead. Check `direction_checks` for a disagreement. If
the proposal reverses or reorders explicit instructions, the parsed brief wins.
See [running turns](RUNNING_TURNS.md) for the bounded grammar. Append
`-PlanOnly` to check the plan, or `-Render` to keep the Unreal filmstrip.
Only use a take with `status=review_required`. Rejections retain their reasons.

The v3 profile adds four seconds after the original course. A brake starts
5.26 seconds before the end. A shot should include that tail, play once at
speed 1, and hold the final pose. A centered take stays on its mark. A baked
take carries its own travel. Never animate the same path a second time.

## From the game to the shot

1. The Unreal graph consumes the V22 blend grid. AetherMomentum handles legs,
   then AetherBreath pitches about the line through the two thigh sockets,
   distributes flexion across the spine and stabilizes the neck. The knee lead
   drives a small delayed counterturn. AetherCoat sees the resulting pose.
2. The native control integrates effort in seconds. Speed raises effort with
   a 1.15 s time constant and it decays over 3.25 s. The breathing phase
   continues through stops. Intake is shorter than release. The stance folds
   as speed falls and opens again over the next breaths. These are tuning
   choices. They reset on teleport, long gaps and leaving the ground.
3. The director checks the entire trajectory, ground contacts, upper body,
   the last four seconds of chest movement and boot drift. It bakes the
   evaluated pose at 60 Hz. Every sample is reimported in GLB and FBX.
4. Keep `portable/animated.blend`, `animated.fbx` and `animated.glb` as masters.
   Import the separate `Framewright.glb` into the Framewright library, or use
   `work/ennix-recovery-20261220/Ennix-Recovery.glb` for all 28 variants.
   This video copy removes only unused neutral morphs and shares duplicate
   buffer bytes. It refuses animated or posed shapes. Bones including eyes
   and jaw, skin, materials, images and transform keys are retained. Use the
   masters for future facial morph work. The GLB exporter limits vertices
   to four influences, so inspect difficult bends in both consumers.
5. Point Framewright at this RAC checkout. Its inspector must accept
   `coat_hero_video` and the skin. That profile is only for playback of the
   115-joint coated video rig. Its ceiling is independent of the game budget.
   Bind a clip from the same revision in Scene. New bindings from this profile
   use motion version 3, with Offset for `_baked` and Hold for `_centered`.
   API callers should specify these fields explicitly. The first parentless
   joint is `center_of_mass`. All five roots carry the actor path. Remove
   its sampled ground displacement from each before applying the trimmed
   path once to the object. Preserve local vertical motion and body sway.

## Rebuild and rollback

Build TheAetherWars with its own Tools/Build.ps1. Local main includes the
game-side runtime, graph wrappers and Tools/RunningReview capture template.
Use [the upper-body setup](UPPER_BODY.md) for the existing fitted review and
verified profile. Rebuilds change module hashes. Verify the new modules and
the old review first. Retain the previous profiles and hashes separately.

Use `scripts/ue5/build_coat_review.py` with the fitted job, approved boot
hulls for that exact mesh and a fresh version and output directory. Set
`RAC_RUNNING_CUTS=1` and `RAC_RECOVERY=1`. The output is a new mesh and
post-process graph. The movement assets still belong to the previous grid.
Place the new folder beside the previous workstation review so the capture
runner resolves its calibrated rig. For a fresh folder containing only that
versioned job, bind once with the following command, substituting the actual
new job path. Retain the profile with the take.

```powershell
python scripts/anim/bind_recovery.py --previous work/ennix-upper-20261220/release.json --job work/new-review/V24/job.json
```

The private assets, calibration, rig profile and executable hashes remain
workstation dependencies. Generate steering at the same tick rate as the
capture when testing 30 or 120 Hz. Export uses 60 Hz. Numerical checks,
preview playback and library acceptance leave the artistic gate open.
