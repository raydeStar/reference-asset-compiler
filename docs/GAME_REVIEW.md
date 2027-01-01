# Game review road

*Type: reference*

The paved road from a polished character GLB to that character playable in the game, with fixed closeups in the
game's own light. One recipe, one command, a new attempt folder each time. It was paved from Remora's first trip
into The Aether Wars (2026-11-06/07, `work/remora-airship-20261106/game86`), and every fix that trip needed is a
default here.

It is a **review**: nothing here is production-ready, the saved player Blueprint, level and default character are
never changed, and a failed production rig gate is recorded rather than waived. Mark judges the closeups and the play
session; numbers in the receipt support that judgement and never replace it.

## Neck, face and long coat review

For a new painted character, start with the unaltered acquisition. Check the held idle and the head
turn before changing the proportions. Use a new version number for each Unreal comparison. The
importer clears the review destination for that version.

* With a head reshape the resolved job includes `neck_profile`. It samples the combined width and
  vertical stretch of a neck-sized cylinder from the lowest band to the chin. The launcher warns
  when the two scales stack past either setting. Inspect the bind report and compare the four
  `07-closeups/neck_*.png` shots in game. These appear with reshape or face bones. Changing the
  reshape needs a new bind. A retarget pitch change can reuse a finish.
* On a RAC face rig with lower teeth, separate eye surfaces and jaw and gaze morphs, set
  `"face_bones": true`. After finish, the binder fits the lower teeth's opening arc and each
  eyeball's two gaze arcs. It splits only the affected head weights, then reattaches the ink.
  The three deform joints are `jaw`, `eye_l` and `eye_r`, parented to `head`. The FBX check
  cycles them separately through eight degrees, checks movement and isolation, and checks source
  controls and aliases against the baked rest receipt. See `*.fbx.bones.json`. Closeups also
  require the three bones on the player. Expressions and the webcam still use morphs. Drive either
  the joint or its equivalent morph for a given movement to avoid doubling it. Inspect the lids,
  lip corners and ink at the intended range. These joints do not provide lid or lip correctives.
* When whole patches of painted skin share a single UV, list those exact joined material names
  under `vertex_skin_materials` on a RAC face rig. The FBX keeps their linear colour in RGB and
  the hair scatter mask in alpha. Unreal multiplies the texture by RGB before grading. The source
  must have a Color attribute, and paint must agree at each vertex. Other materials keep their
  existing export path.
* With `"fit_hem": true` inside `coat`, search upward from the specified hem in steps of at most
  1 cm, within one segment and below the midpoint. A miss stops the build. Each panel uses its
  own hit height for its chain and its weights. Check the recorded hit angles and heights, then
  play a run, two jumps, landing and mantle. A successful fit cannot supply wall collision.

These options run after the reusable finish. Leave them out for legacy behaviour. The
Ennix V6 and V7 examples are in `work/ennix-neck-20261219/` and `work/ennix-refine-20261219/`.

For a fitted RAC face with `face_bones` enabled, first compare front and side shots at the same
camera and pose. If the jaw sits too high above the standing collar, start with just
`portrait_fit.shorten_neck_m`. Here is the full V7 correction, in metres, for this particular rig.

```json
{
  "face_bones": true,
  "portrait_fit": {
    "shorten_neck_m": 0.022,
    "eye_rim_m": 0.0036,
    "blink_m": 0.0035,
    "canine_inset_m": 0.005
  },
  "clear_face_ink": true
}
```

The skull drops rigidly, neck_02 drops halfway and the skin eases to zero displacement at
`keep_below`. The build rejects a peak compression above 50%. The FBX check compares the
neck, head and face joint heights with the expected rig within 0.1 mm and records the final
triangle count. The earlier rig gate still describes the mesh before the finish.

The eye rim adjustment recesses the outside edges of the eye caps. Blink moves each cap
inward during closure. The canine adjustment tucks the outer upper teeth in on the raised
side of a smile. These offsets assume the RAC face orientation and control names.
If black spokes cross a moving mouth or lid, check the inverted hull. `clear_face_ink`
removes ink faces around the measured teeth and eyes. Keep this off for a model without
that shell. The mouth alone needs no setting: step 04 clears it for every face rig (below, Ink outlines).
Inspect the neutral outline, blink, wide speech and smile from two angles.
Use a new version for each Unreal import. A reused finish's own preview predates these edits.

## One command

```powershell
.\scripts\run_game_review.ps1 -Recipe .\work\<asset>\game-review.json -OutputDirectory .\work\<asset>\game\attempt01 -Play
```

- `-Keep` preserves all scratch for this attempt. By default, new reviews under `work/.../attemptNN` keep the
  latest two complete sets of intermediate rigs and raw motion frames per character, project and series.
  Older finishes, exports, comparison views, sheets and receipts stay. See [retention](CLEANUP.md) for
  pins and the read-only `rac retention` preview.
- `-ReuseFrom <earlier attempt>`: take steps 01-04 from an earlier attempt when nothing they read changed (same
  source hash, materials, bind, head weights, scatter mask, baked morphs). A look-only change then takes minutes.
- `-Compare <earlier attempt>`: also writes `07-closeups/compare.jpg`, BEFORE above AFTER, face and body.
- `-Through finish|export|unreal`: stop early (the Blender half runs while the game is open).
- `-Poses`: also shoot a pose sheet (bind, idle, walk, jog, attack, jump; front, three-quarter, side, back) and
  both hands up close (relaxed, and in the attack's fist) for judging the body rig: `07-closeups/poses.jpg`, and
  pose rows in `compare.jpg`.
- `-Motion`: also sample every animation the player uses (montages split into their clips) at 15/40/65/90% from
  the three-quarter and side views: `07-closeups/motion.jpg`. A montage with an empty clip, which would play
  nothing, is flagged at the top.
- `-Face`: also hold the game's own face component in each expression it plays (none, idle, combat, hurt, climb,
  hang, glide, and the lids shut) and each lip-sync mouth shape (Rhubarb's X and A-H), from the front and the
  three-quarter: `07-closeups/face.jpg`, and `face-compare.jpg` with `-Compare`. Any morph name the face drives (or
  the recipe's gains name) that the mesh does not carry is flagged at the top: the game skips a missing morph silently.
- `-Baseline`: also shoot the game's own hero, unswapped, through the same animations at the same frames, and write
  `07-closeups/motion-compare.jpg`: the hero above the character, clip by clip (implies `-Motion`).
- `-Play`: after the closeups, open the game with the character on the player pawn and leave it open;
  `-PlayLook <look>` plays with a named look's materials. She says the game's lip-sync demo line
  (`VL_LipSyncDemo`) at the face close-up after 9 s, and again whenever **L** is pressed.

The game and editor must be closed for steps 06-07; the script refuses rather than closing them. The first run on a
machine needs Manny's reference pose (Epic's content, kept in `work/`, never committed):

```powershell
UnrealEditor-Cmd.exe <project>.uproject -run=pythonscript -script="scripts\ue5\dump_manny_reference.py work\_unreal"
```

Something looks wrong? [GAME_REVIEW_FIXES.md](GAME_REVIEW_FIXES.md) goes from what is on screen to the setting.

## Steps

| Folder | Script | What it does |
|---|---|---|
| `00` | `reference_asset_compiler.game_review resolve` | Validates the recipe, fills every default, hashes the source: `job.json` is what every step reads. |
| `01-single` | `scripts/blender/game_review_single_mesh.py` | Joins the meshes; bakes glTF rest morph weights (and `bake_morphs`) into the basis, keeping every morph delta. Checks height and skin slots. With `closed_lids.clear`, repaints the lid skin a blink uncovers (`scripts/blender/clear_closed_lids.py`, below). With `mouth.fit`, seats the teeth under the lips and lets the tongue ride the jaw (`scripts/blender/fit_mouth.py`, below). |
| `02-landmarks` | `derive_humanoid_landmarks.py`, then `scripts/blender/fit_hand_landmarks.py` | The landmark route's joints, with the finger and metacarpal joints refitted to the mesh's hands: each hand's frame (fingers, knuckle line, palm), size and centre measured, then Manny's hand placed by a bounded fit that keeps every joint inside the hand without folding the fingers into the palm. When Manny's hand does not fit at any turn and scale (Ennix: a shorter thumb, straighter fingers), the joints are traced down the middle of each finger instead (`digits.py`; the report's `method` says `template` or `traced`). Refused (landmarks kept) unless more joints end up inside. `hand_fit: false` skips it. Overlays in `02-landmarks/hands/`. With `arm_joints: measured` the landmark step finds the elbow and wrist on the arm itself instead of placing them by template (below); how each was found is in `humanoid-landmarks.json` and the receipt's `arm_joints`. The crotch and the leg centrelines are measured from inside the legs, so a long coat is not read as leg (`legs` in the landmark file; see Legs and arms in a long coat). |
| `02-rig` | `scripts/run_rig_candidate.ps1 -Profile ue5_manny -Backbone landmark` | Landmark skeleton + heat weights. The production gate usually fails on triangles and UVs; that is recorded in `game-review.json` and the review goes on. |
| `02b-bind` | `scripts/blender/game_review_bind.py` | Heat weights on a watertight voxel stand-in of body and outfit (hair, eyes and mouth left out; seams welded and holes capped first), copied to every vertex from the nearest stand-in surface. The report lists any material the stand-in missed (`stand_in_gaps`). Layers that lie together move together. Last, a forearm or hand keeps its weight only on what wraps it (`bind.limb_enclosure_cm`); with `bind.upperarm_reach_cm`, upper-arm weight stays near the upper arm (below). `bind.method: rig` keeps the rig's own weights. |
| `03-manny` | `scripts/blender/manny_axes.py` | Manny's bone axes (torso frames exact), joints and rest mesh unmoved (< 0.1 mm). Without it every Manny clip rolls forearms and knees. |
| `04-finish` | `scripts/blender/game_review_finish.py` | Rigid head and neck blend from the measured chin; under-hair scatter mask; hair sway shapes; ink outline shells given the weights and shape-key deltas of the surface they outline (`scripts/blender/ink_shells.py`, below); `neck-pose.png` (head turned and tilted, rendered at the jaw) and `hair-sway-*.png` (each sway shape at full weight). The renders clear single-sided back faces as the game does (`scripts/blender/single_sided.py`), or an ink shell's near side covers the character. |
| `04b-coat` | `scripts/blender/add_coat_chains.py --no-export` | Only with a `coat` block: bone chains under the pelvis for a long coat's skirt, the coat skinned to them (`scripts/coat_profile.py`), saved as `04-finish/<name>_coated.blend`; `05-export` exports that instead. The receipt's `coat` says where each chain's hem was found (below, Coat motion). |
| `04c-surface-check` | `scripts/blender/game_review_surface_check.py` | Draws the character from eight sides as a game does and reports holes in single-sided cloth, and with the jaw open how much of the teeth the ink covers. Findings go to the receipt and the console with a marked picture and the fix ([GAME_REVIEW_FIXES.md](GAME_REVIEW_FIXES.md)); they never stop the build. |
| `04d-bend-check` | `scripts/blender/game_review_bend_check.py` | Bends the finished character eight ways (elbows, arms forward and raised, a stride on each leg, sitting, leaning, turning) with the weights the game gets, and reports a limb through its cloth, cloth pulled to spikes, and a hem that comes off the piece it lay on. `bend-check.jpg` shows every bend, the fault in red; findings go to the receipt and the console with a close-up and the fix, and never stop the build. It takes 10 to 20 seconds. Coat tails on their own bones are left out: the game's physics moves them. Small findings on a character that was passed in the game are normal (Ennix and Remora have some). |
| `05-export` | `scripts/blender/export_game_review.py` | Centimetre FBX with the 100x applied into bones and vertices; textures by slot plus `textures.json`. When a look uses hair shading, also the hair's flow map (below). |
| `06-unreal` | `scripts/ue5/game_review_import.py` | Headless import to `<content_root>/<Name>/<Version>`, materials and look sets, the coat's physics when the mesh has coat chains (`import.json` `coat_physics`), and the animations by `unreal.animation_source`: `player` retargets what the player plays now (the player Blueprint's AnimBP with everything it references, and every montage and traversal slot) from the player Blueprint's own mesh; `manny` retargets Manny's combat AnimBP, montages and traversal clips. Player animations with no Manny source come through a second retargeter from the character that owns them (`unreal.secondary_source_mesh`; for The Aether Wars, Character02's Aether push, left push and recall), built the installer's way in the review's own folder. With `unreal.retarget_pose` the Manny retargeter is built here (the installer's way) and calibrated before the batch; `unreal.gait_style` then rewrites the matching retargeted clips (`scripts/ue5/retarget_calibration.py`, below). |
| `07-closeups` | `scripts/ue5/game_review_play.py` + `scripts/game_review_sheet.py` | In game: idle frozen at 1 s, face front / three-quarter / low per look, body front / three-quarter / side / back; labelled `closeups.jpg`. Both modes put the recipe's lip-sync gains on the player's face component and its `unreal.climb_reach` on the climbing component. |

`game-review.json` in the attempt is the receipt: per-step exit codes, times and logs, the rig gate's failures, the
finish report (chin height, neck chain, what carries the chin, masked vertices), FBX hash, import summary and the hash
of every closeup.

## Recipe

```json
{
  "schema": "reference-asset-compiler.game-review-recipe.v1",
  "name": "Remora",
  "version": "V2",
  "source": "../face89/skin/Remora_Skin.glb",
  "source_sha256": "<optional; refused if it differs>",
  "skin_materials": ["skin", "Remora_Neck15"],
  "looks": {
    "hair_matte": {"hair": {"roughness": 0.72, "specular": 0.1}}
  }
}
```

Optional fields, each with the default that Remora needed:

| Field | Default | Why |
|---|---|---|
| `hair_materials` | names containing `hair` or `scalp` | The scatter mask and hair look follow these. |
| `rigid_head_materials` | `hair scalp eyes Eye_Lashes Eye_Occlusion teeth tongue Mouth_Interior` (substrings) | Ride the head bone alone; expressions are morphs, so nothing is lost. |
| `hand_fit` | `true` | The landmark route drops Manny's hand in by forearm direction alone; Remora's finger joints sat 2-18 mm outside her hands. The fit never takes an ink outline for the hand (a second hand a few millimetres out, turned inside out): it did on Ennix, reported 24 of 24 joints inside while they hung in the air beside his hands, and he held the glider with his palms turned out (2026-12-21). Inside is now measured by the way the skin faces and checked again by rays (`enclosed_before`, `enclosed_after`). |
| `body_fit` | `"auto"` | Checks the landmarks against a human body fitted inside the mesh and rigs from the corrected ones ([BODY_FIT.md](BODY_FIT.md)): pelvis, spine and head, plus any limb joint well off. Runs before the hand fit, on the CPU, two to six minutes. Look at `02-landmarks/body/body-fit.png`. `"auto"` runs it when GNM is set up and carries on if it fails; `true` stops instead; `false` repeats a build from before 2026-12-23. |
| `arm_joints` | `measured_shoulder` | `measured` finds the elbow where the arm's centreline bends and the wrist just past the forearm's thinnest girth, the same share of the arm on both sides (below). `measured_shoulder` does that and also finds the shoulder joint in the shoulder instead of at a share of the height (below). `template` is the original placement, kept so earlier builds repeat: it put Remora's elbow joint 8 cm below her elbow and her shoulder joint 2 cm below the middle of her shoulder and 2 to 5 cm outside it. Mark passed `measured_shoulder` on Remora V25 and it is the default. A change needs a fresh rig (steps 01-04). |
| `bind` | `{"method": "voxel_heat", "voxel_m": 0.006}` plus the four weight fixes below (hip release, layer follow, armhole hold, limb enclosure) | The rig's own heat bind fails on a layered character and falls back to envelope capsules. `method: rig` keeps the rig's weights and none of the fixes below apply. |
| `bind.hole_cap_ratio` | 0.5 (0 turns it off) | The voxel remesh keeps only what a surface encloses, and an open piece encloses nothing. Ennix's hand-and-forearm skin is one tube, open at the elbow inside his rolled cuff and split by the export at its UV seams into 342 pieces: the remesh lost the forearm and left the hand a loose piece, which the outer-surface step dropped (90% of the skin more than 12 mm from the stand-in, median 8.9 cm). The skin copied the weights of the coat beside it: half the upper arm's all down the forearm, the wrist on the thumb tip, nothing on the hand bone. Every bent elbow squeezed the forearm into a string (the artist, attempt12's attack). On: the stand-in's seams are welded (0.1 mm), and each open loop is capped where the cap is at most this share of its piece's area: the open end of a limb, a sleeve or a neck (Ennix's: 0.01-0.4 of their pieces), not the outline of a patch or a cape (his embroidered insignia's: 0.88), whose cap would span the body. Ennix: 46 holes capped, 2 outlines left open, the hand skin a median 0.9 mm from the stand-in; the forearm rides the lower arm and its twist bones from the elbow down, the wrist half the hand, no thumb; the neck, which rode the collarbones, rides the neck (above the collar the finish step sets it anyway). `stand_in_gaps` in the bind report lists any material with over a quarter of its vertices more than two voxels from the stand-in. |
| `bind.shoulder_release_cm` | off (0), opt-in | The stand-in heat leaves the top of the upper arm on the collarbone (Remora: 63% in its first fifth, 21% in its second), so a raised arm lumps at the shoulder, sags at the armpit and stretches the upper arm thin ("stringy", Mark on V13). Past the shoulder joint, collarbone and upper-spine weight moves to the upper arm, faded in along the arm over this distance, by how much of the vertex is already arm and by distance from the arm's axis (a hard edge tore the tunic's armhole). Remora V14: 4. Bent elbows are unaffected. Evidence: `work/remora-run-20261109/shoulder/`. **It made up for a shoulder joint placed too low** (the top of the upper arm was above the joint, so it was the collarbone's): with `arm_joints: measured_shoulder` leave it off, as Remora V25 does. |
| `bind.armhole_hold_cm` | 4 (0 turns it off) | A sleeveless outfit modelled in one surface with the body takes the arm's weights around its armhole, so the armhole wings out with a raised arm and the flank tents up after it (Remora hanging from a ledge: the tunic's shoulders stood out like caps). On: the arm's own surface is told from the outfit by colour (what has the tint and brightness of the free upper arm and is joined to it), the outfit gives its arm weights back to the torso, and the arm's own skin is held where it lies against the held outfit and let go over this distance (below). A sleeved arm is detected and left alone. Mark passed it on Remora V25 ("Looks right", 2026-11-10) and it is the default. |
| `bind.hip_release_cm`, `bind.hip_release_take` | 20, 0.75 (0 turns it off) | The stand-in heat gives the buttock to the thigh (Remora: 69-98% thigh from 8 cm above the hip joint down, 6-23% pelvis), so it rides the leg: seen from behind in a run it balloons into a faceted lump when the knee lifts and creases when the leg goes back (Mark on V19; present with no hip sway at all, so not the gait layer). On the back of the hip, `take` of the thigh's weight moves to the pelvis at and above the hip joint, fading out over this distance down the thigh and toward the front of the hip. A 9 cm blend only moved the crease down; 16-22 cm bends smoothly. The release reaches 7 cm ahead of the hip joint (V20 stopped 3 cm ahead and the outer hip still bulged). Mark passed it on Remora V22 ("that looks really good", 2026-11-09) and it is the default. Evidence: `work/remora-run-20261109/hips/`. |
| `bind.waist_hold_cm` | 6 (0 turns it off, up to 15) | With the hip joints at their true height the heat gave the thigh weight up to the belt, and a high knee crumpled Remora's belt pouch and tilted Ennix's buckle. From this far above the hip joint up, the thigh's weight goes to the pelvis; the hold fades out two thirds as far below the joint. Evidence: `work/remora-legs-20261221/`, `work/ennix-gnm-body-20261221/waist/`. |
| `bind.layer_follow_mm` | 20 (0 turns it off) | Outfit layers a few millimetres apart get slightly different weights from the stand-in (each samples its own nearest point), and any leg lift pushes the under layer through the upper one: Remora's trousers came through the tunic's front panel as jagged dark triangles in every run frame (Mark on V20; there in V19 too). 11,700 of her outfit vertices sit under another outfit layer at a median 4 mm. On: an outfit vertex whose outward normal meets a covering outfit surface within this distance takes that surface's weights where it meets, so the two move as one. The cover is another connected piece, or the same piece wrapped over itself (her crossover tunic is one piece); the search passes through a flap's own lining and stops at skin. Covered vertices keep up to **eight** influences: trimming the copied blend to four put the marks straight back (V21). Dead ends: the cover riding the layer beneath (a flap has too few vertices to carry what it covers), and tucking covered vertices 3 mm inward (it also sank tunic that sits under the belt). Skin, hair and rigid head parts are left alone, and an ink outline is neither cover nor covered (as a cover it handed Ennix's thumb weights to the coat skirt under them) but the search passes through it: every piece of an inked character wears its own outline a few millimetres out, and a search that stopped there found a cover for 275 of Ennix's vertices (95% of every garment's searches met ink first), so his shirt kept its own weights under the coat's front panels and broke through them when he raised his arms (the artist, attempt12). Passing through, the search meets 1,943. A cover must also lie outward: two voxels past it is shallower inside the stand-in than two voxels behind the vertex, because a garment's inside faces into the body and its search finds what lies within (435 of the 1,943: the insides of Ennix's belt and collar taking his shirt's weights, his buckle's back the belt's, so one garment's two walls rode different bones). It keeps 1,211 of the 1,213 pairs whose surfaces both face out; Ennix: 1,508 (trousers 595, coat 311, shirt 281, belt 163, collar 62). Mark passed it on Remora V22 and it is the default. Test poses and renders: `work/remora-run-20261109/tools/hip_pose_test.py`. |
| `bind.limb_enclosure_cm` | 15 (0 turns it off) | A hand resting on a coat in the bind pose is one surface with it on the stand-in, so the heat weights flow both ways: Ennix's coat skirt took 8-9% of its weight from each hand and his trousers 5% (4,429 and 2,680 vertices with forearm or hand weight), his hands took weight from the thighs and pelvis, and in every stride the arms swung the skirt out into flaps and tore it round the hands. Run after the other fixes: a piece whose weight is mostly one forearm and hand (a hand, a glove) keeps only its arm's weights; elsewhere a forearm, hand or finger bone keeps its weight only where the vertex's piece wraps the bone (rays across the bone meet that piece on 13 of 16 sides) within this distance of a forearm, 6 cm of a hand and 2 cm of a finger. A sleeve keeps its forearm; so does one that ends at the elbow, as far out as it reaches round the arm just above it (`sleeve_ends_at_the_elbow`: the Raider's rolled cuffs bent away from the sleeves they are rolled from, and both elbows opened); a skirt beside the hand does not wrap it; and the folds of a skirt round a thumb pressed 6 mm into it lie farther out than a glove's. A finger keeps its weight only on a piece that also wraps the hand (a glove, a body that is one piece with its hands): Ennix's left thumb tip is pressed 5 mm into the skirt, whose folds wrap it within 2 cm. The weight taken away is made up from the vertex's other weights; a vertex left with none takes its neighbours' along the mesh, never across a gap, and the changed vertices are smoothed with the rest held (`weight_fill.refill`). Neither brings back a weight the pass took away: in attempt11 they carried the thumb's weight from 27 vertices of that fold to 1,490 across the coat's back, and the back panel swung through him with his left arm. A forearm or hand that only shed what it touched is renormalised, not smoothed (`weight_fill.points_to_refill`: smoothing emptied the palm bone of Remora's left hand, which is one piece with her body), the palm's bones use the hand's 6 cm, and a few vertices that lost a finger's weight in the middle of the hand get it back (`weight_fill.points_of_the_hand`: twelve at the root of her thumb and two fingertips took the thigh's weight and drew spikes from her hands to her hips; the receipt counts them as `given_back_to_the_hand`). What is still the hand's after all this keeps the hand weights it came with (`kept_whole_in_the_hand`): scaling up what was left moved the root of Remora's thumb onto the index's palm bone and opened a tear at her wrist on the glider (V27 attempt05, fixed in attempt06). Vertex normals are not used (a generated garment may face either way). Ennix (attempt11's rig): no coat vertex below 1 m and no trouser vertex with forearm, hand or finger weight (806 coat vertices keep the forearm's, all sleeve at 1.12-1.23 m), hands 0 thigh or pelvis. Not yet passed by the artist in the game. Evidence: `work/ennix-rigfix-20261219/`. |
| `bind.upperarm_reach_cm` | off (0), opt-in | A loose coat stands off the back, and the stand-in's heat gave its back the upper arms: Ennix's coat was 44-62% upper arm and 15-56% collarbone down its centre line at 1.20-1.35 m, where the shirt under it was 85-92% spine. With his arms overhead on a climb the coat's back folded in and the shirt and collar came through it. A vertex within this distance of its upper arm's bone (shoulder to elbow), as a sleeve or the shoulder's cap is, keeps all it has; beyond, its upper-arm share is capped, the cap falling smoothly to none over the next 6 cm, and the rest goes to its other bones (or, with none, the collarbone near the shoulder and the nearest spine bone below). A cap, not a factor, so it runs again after `limb_enclosure`, whose refill smooths neighbours' weights back in (as `layer_follow` copies a cover's). The upper arm is `upperarm_l` and its twist bones (`upperarm_twist_01_l`, ...): until 2026-12-19 the cap took only the groups named `upperarm_l` and `upperarm_r`, and Ennix's coat kept up to 53% `upperarm_twist_01` down its centre line at 1.15-1.40 m (17% on average within 4 cm of it), 24-30 cm from the arm; when he swung his arms to jump, his back ballooned with a dark fold across it (the artist; `work/ennix-motion-20261219/film10`). With the twist bones it holds none within 8 cm of the centre line (attempt23). Ennix (attempt18): 9; 16,513 vertices gave up 2,232 vertices' worth of upper-arm weight, and the second run took 2.4 more from 186 that the later passes had given some back. Climbing in the game, the coat's back stays over the shirt (`work/ennix-motion-20261219/climb-a16-vs-a18.jpg`). Not yet passed by the artist in the game. Evidence: `work/ennix-motion-20261219/coat/` (`renders/r9-*.jpg`, rendered from a first version that scaled the weight instead of capping it). |
| `bind.sleeve_hold_cm` | off (0), opt-in until it is passed in the game (Ennix: 9) | The sleeved arm's `armhole_hold`. An arm hanging against a coat gives the coat's side the upper arm's weight: Ennix's was 20-80% upper arm from the armpit to the belt, and with his arms out the side fanned from cuff to waist like a bat's wing (the artist, 2026-12-22). Sleeve and side touch in space but not along the cloth, so each point below the shoulder goes to what it reaches first along the surface, the outer sleeve or the chest and back; the side gives its arm weight to its own torso bones, and the join is evened out over this much cloth round the armpit. Edges stretched by over 6 cm with his arms out: 518 before, 13 after. Runs last, on the clothes and body; ink outlines follow in the finish step. A bare arm is `armhole_hold`'s and is skipped. Core: `src/reference_asset_compiler/sleeve_hold.py` (numpy only, no Blender or engine). |
| `bind.leg_split_cm` | off (0), opt-in (the Frastown porter: 7) | For an apron or skirt front hung across both legs. The stand-in's heat ties each half partly to the *other* leg, 12 cm past the middle on the porter's apron, so it moves less than the leg behind it and the trousers come through in every stride. On: each half rides its own leg, and the two blend only within this distance of the middle. The two thighs' sum is kept, so the hold on the pelvis is too. 4 made a hard step in the hem between the legs. |
| `bake_morphs` | `{}` | A face variant picked in review, baked into the basis and removed (`{"rac_lids_soft": 1}`). |
| `character_tier` | none | The tier in `profiles/triangle-budgets.json` (`hero`, `boss`, ...). Step 02's rig gate then holds the mesh to the top of that tier's range (hero 80,000) instead of the skeleton profile's flat 20,000. The gate counts every triangle the skeletal mesh ships, ink outline shells included; a failure is recorded, never waived. |
| `head_weights` | head 5 mm, neck_02 35 mm, neck_01 70 mm, untouched 90 mm below the chin (scaled by height / 1.7 m) | The envelope rig hung the chin a quarter on the spine; it stepped whenever the idle tilted the head. |
| `scatter_mask_m` | `[0.02, 0.05]` | No skin scatter within 2 cm of hair, full by 5 cm. |
| `skin_look` | subsurface, saturation 0.82, albedo 0.92, specular 0.35, scatter 1, scatter mask on | Flat orange paint read sunburnt in warm light; the mask stops the hairline glow. The skin profile holds measured human skin (red 3.67 mm, green 1.37, blue 0.68), not the engine's starting values. |
| `hair_look` | hair shading, roughness 0.55, specular 0.3, scatter 0.5 | Default-lit hair read plastic (and at Unreal's specular 0.5, wet); Mark picked hair shading along the strands on Remora. |
| `reshape` | none | Moves the head, neck and shoulders after the rig is fitted and before the voxel_heat bind makes its weights (`src/reference_asset_compiler/body_reshape.py`; needs `bind.method` voxel_heat). A smooth warp of space: each vertex, and each shape key, moves by a function of where it is, the same for every layer, so an outfit stays over the body and a face morph grows with the head; the rig's joints stay put (it places the spine, neck and head at Manny's fractions of the mesh's height, so a bigger head before the fit would lift the whole skeleton). `head`: `scale` about the midline at the head bone's depth and `centre_z_m`, then `lower_m` down; in full from `chin_z_m` up, fading to nothing at `from_z_m` down the neck. `neck`: `scale` about the neck's axis (neck_01), in full from `to_z_m` to the chin; a point past `radius_m` moves as far as the neck's surface, so a collar makes room and no more; below the chin both act only in a box round the neck (`half_width_m` to the sides, `half_depth_m` front and back, each fading out between its two numbers), which holds the face 11-13 cm in front of the neck. `shoulders`: `drop_m` down, ramping in from the neck over `slope_x_m` and fading out down the upper arm (`z_m`) and over 5 cm above `top_z_m`, so the collar drops with the shoulders it sits on and the head does not; the outer shoulder `narrow_m` in over `narrow_x_m`. Every field of a part is given: the heights are the character's own. A warp that would squeeze any bit of space to less than 0.3 of its volume is refused, as it could fold one layer through another. Ennix (the artist, 2026-12-19: neck long, shoulders hunched, head small; measured 8.2 heads tall, an 11.5 cm neck, and the coat's shoulder line level at 1.47-1.48 m from the neck out to 26 cm, 6.8 cm above the shoulder joint): head 1.14 about 1.62 m and 1.2 cm lower, neck 1.14, shoulders 5 cm lower at the tips and 2.5 cm in. Not yet passed by the artist in the game. |
| `coat` | none | Coat-tail bone chains for a long coat, simulated by the game (below, Coat motion). The same block as a character profile's (`scripts/coat_profile.py`): `chains` (name -> degrees round the body from the front), `bones_per_chain`, `top_below_pelvis_m`, `hem_above_knee_m` or `hem_z_m`, `leg_clearance_m`, `open_front`, `top_blend_m`. Checked when the job is made. Ennix: six chains (front 45, side 95, back 150 each side), open front, hem 0.42 m. |
| `hair_motion` | on; sway 3.5 cm, lift 2.5 cm, still within 1 cm of skin, free from 9 cm | Loose hair in front of the ears moves when she does (below). |
| `teeth_look` | albedo 1.6, roughness 0.35, specular 0.45 | The game installer's own teeth for Remora. The stock MakeHuman teeth texture at 1x read grey-brown with black gaps in the game's shadowed mouth. A face rig's teeth and tongue keep their own colour; a roughness or specular written here reaches them, an albedo the teeth only. |
| `clear_face_ink` | omitted: the mouth only, on a `rac face-rig` source with teeth | `true` (with `face_bones`) also clears the ink over the eyes; `false` keeps all of it. |
| `closed_lids` | `{"clear": "auto"}` | Repaints the lid skin a blink uncovers (below); Mark passed it on Remora. `auto` skips a head without closure morphs and records why; `true` requires it, `false` turns it off. Settings `stretch`, `seen_open`, `lash_band_m`. |
| `mouth` | `{"fit": "auto"}` | Seats the teeth and tongue (below); Mark passed it on Remora. `auto` skips a head without teeth or a jaw morph and records why; `true` requires it, `false` turns it off. Settings `show_m` (incisor edge below the lip line, 1 mm), `tongue_follow` (0.85), `max_shift_m` (8 mm), `rest_tolerance` (0.01). |
| `face` | `{"mouth_morph_gain": {}}` | This face's lip-sync gains (the face component's `MouthMorphGain`, morph -> gain); empty keeps the game's table, which was tuned on another face. Set at runtime, so a gain change reuses steps 01-04. A `rac face-rig` source also takes `aliases` (`"auto"`, `false`, or `{game name: {control: weight}}` overriding single entries) and `depth_offset_cm` (`teeth`, `eyes`, 0-2); see Face rigs below. |
| `material_look` | none | Settings for one slot by name, in every look: anything a look takes, and `cloth_tint` (`amount` 0-1, `tint` per unit of brightness), which recolours grey and blue cloth and leaves gold, leather and teal. |
| `two_sided_materials` | the source's own `doubleSided` | Slots to draw from both sides as well, when the surface check finds holes. |
| `looks` | none | Named alternatives (`skin`, `hair` or a slot name -> settings), shot side by side; at most six. |
| `height_cm` | `[150, 200]` | Refuses a 1.7 cm or 17 m import before anyone looks at it. Set it for a child or a creature. |
| `drawn_points` | none | For a cartoon or a creature: the `points.json` that `scripts/drawn_character` wrote. The shoulders, elbows, wrists, knees and ankles go where the drawing shows them and the spine is spaced between them; every finger joint too, and tall boots keep their soles level. Without it they sit at a grown person's shares of the height: a goblin with a big head had his shoulders at eye level. `arm_joints` is not used then. The human body check (`body_fit`) says `not_applicable` for such a body, so set it to `false`. |
| `manny_refpose` | `work/_unreal/manny_refpose.json` | |
| `unreal.animation_source` | `manny` | `player` gives the character the game hero's own animation set, retargeted from the player Blueprint's mesh. Since the game's Manny-first reset (2026-11-07) the hero plays Manny's clips too, and `player` falls back to `manny` while Character02's `library_anims` is off. Remora V12 (`player`, built before the reset) wore Character02's old library set copied twice: hunched run, flung arms, twisted walk (Mark, 2026-11-09). |
| `unreal.retarget_pose` | none (the installer's exact copy) | The character's own calibration of the Manny retargeter: `clavicles` (`manny` or `own_rest`), `clavicle_drop` (degrees), `pitch` (spine/neck bone -> degrees, + forward). Remora V13: `own_rest`, no drop, spine_01 -3, spine_03 -3, spine_05 -1, neck_01 -2. Manny source only. |
| `unreal.glider_grip` | `true` | The Sailwing hangs from `spine_03` at the flight offset the game placed for Character02's hands. On: the character's glide is retargeted from the clip the glider was posed with (`unreal.glider_reference`), the glider is moved for this character (the mean miss between their palms and the reference's grip points), brought nearer if an arm is too short (`retarget_calibration.nearest_reach`), and each fist is put on its handle (two-bone IK). The play script hangs the glider at the recorded offset. `import.json` says how far the glider moved and what reach is left over (`reach_left_cm`), and adds `check_the_pose` when it moved more than 25 cm: a fit can put both hands on the handles with the elbows folded behind the back, so look at it. A bar overhead is held overhand: when the reference's palms face back at the character (Character02's do), each hand is turned half round about the bar itself, measured on the glider's mesh (turned about the knuckles, the bar came out through the back of Remora's hand; `bar_measured` says whether it was found, and `check_the_pose` is added when it was not). The roll of the fist and the direction of the elbow are the pair that bends this character's wrist and twists the forearm least, and the forearm's twist bones share the twist. `import.json` records `turned_over` and the worst bend and twist before and after (Ennix 49 and 44 degrees, now 18 and 30). |
| `unreal.glider_reference` | Character02's glide clip and mesh | `clip` and `mesh`: whose hands are on the handles; `flight_offset`: where the glider hung for them (x, y, z in cm, then the turn as a quaternion x, y, z, w). Without `flight_offset` the player's own is used, which is right only until a character is installed with a glider offset of its own. Not the current hero by default: the game's `AW_Glide` and Ennix's copy were replaced on 2026-11-21 by an arms-out pose that holds nothing, and a character that copied it flew under an empty glider. A game with another glider names its own. |
| `unreal.climb_reach` | `"auto"` | Where the game's climbing component holds the body so the hands meet walls and ledges: `hang_feet_below_lip`, `hang_distance`, `wall_distance`. `"auto"` works them out from this character's own hang and climb clips at import (below; `import.json`, `climb_reach`). Numbers in the recipe override it, any left out keeping the hero's; `null` leaves the hero's. |
| `unreal.coat_physics` | none (the game's tuning) | Only with a `coat` block: replaces the game's coat physics tuning for this review's AnimBP (`Tools/CoatPhysics.py` builds it; no game file changes). `cone_deg` (how far each chain segment may turn from its parent, 3-45), `drag` and `inertia` (how much the pawn's velocity and acceleration reach the coat, 0-1), `spring` (0-1000) and `damping` (0-1) pulling each segment back down the chain, `acc_clamp` (cm/s^2). Any left out keep the game's (30, 0.5, 0.6, 40, 0.6, 2500). `groups` gives a chain group its own settings over those, by the group's name (`front` for `front_l` and `front_r`); a group the coat block has no chains for is refused. With `groups` the AnimBP is built in `scripts/ue5/coat_physics_build.py` from the game's own pieces, one chain at a time; without, the game's builder builds it as it is. Ennix: 15, 0.1, 0.2, 200, 0.9 (below, Coat motion). Not yet passed by the artist in play. |
| `unreal.gait_style` | none | Clip name pattern (first match wins) -> `hip_roll`, `hip_yaw`, `hip_shift` (scales, 0.5-3), `narrow_cm` (0-6), `swing_clear` (0-1), `arm_in` and `upright` (degrees), `elbow_bend` (scale, 0.5-1.2), `finger_relax` (0-1), `toe_in_l` and `toe_in_r` (degrees toward the midline, -30 to 45). Remora V13 is Mark's pick F (below). Manny source only. |
| `unreal.walk_speed` | the forward walk's speed on the locomotion blend space (Manny's: 300 cm/s) | The speed a held walk key (Left Alt) gives in play and in the motion film. The import reads where the retargeted blend space plays the forward walk on its speed axis and records it in `import.json` (`walk_speed`); there the walk's own stride meets the ground. Below it the blend space mixes in the idle: the old fixed 89.18 cm/s (Character02's calibrated walk from before the game's Manny-first reset) left Ennix 70% idle, a slow shuffle (the artist, 2026-12-19). A number (30-600) overrides it. Set at runtime. |
| `unreal` | The Aether Wars: project, level `/Game/MCP/L_AetherVault_MCP`, content root `/Game/RAC/GameReview`, player Blueprint, pawn class, walk key | Only this game is wired: its installer (`Tools/CharacterInstall.py`), animation slots and traversal clips. `project` defaults to `Documents/Unreal Projects/TheAetherWars/TheAetherWars.uproject` under the signed-in user's home and `engine_dir` to Epic's default UE 5.8 install; `RAC_GAME_PROJECT` and `RAC_UNREAL_ENGINE_DIR` move them for a workstation, and a recipe may name either. |

Look settings: `base_color` `[r,g,b]` (linear, 0-1: one colour in place of the slot's painted one; a translucent
texture's alpha still cuts it out, and `saturation`, `albedo` and `base_tint` still apply over it), `roughness`,
`specular`, `normal_strength` (0 drops the normal map), `saturation`, `albedo`,
`base_tint` `[r,g,b]`, `subsurface`, `scatter` (skin: scatter amount; hair shading: the hair model's scatter),
`scatter_mask`, `roughness_from_texture`, `specular_from_base` (specular scaled by each texel's brightness against
the map's mean, capped at 3x), and `shading: "hair"`.

**Hair shading.** `"shading": "hair"` gives a hair slot Unreal's hair shading model, whose highlights run along the
strands instead of spreading as one broad lobe (what made Remora's hair read plastic). It needs to know which way the
hair runs. The hair is a shell whose UV atlas is hundreds of small charts, so the export works the flow out on the
mesh (outward and down from the crown across the surface, smoothed over neighbours), writes it per face corner in the
UV tangent frame and bakes it into the hair's own UVs as `<slot>__flow.png`. The material flips its green for Unreal,
as with normal maps. A cloth (fuzz) look was tried and dropped: the cloth model's amount input is not reachable from
Unreal's Python, so it built with no fuzz at all.

**Hair motion.** Proper hair physics in Unreal is hair bones with a physics node in the animation blueprint, and
Unreal's Python cannot add nodes to an animation graph. So the road gives the loose hair in front of the ears five
sway shapes (left, right, forward, back, lift; still at the roots, free at the tips), and the play script runs a
damped spring per axis from the head bone's acceleration in the mesh's own axes: the tips lag when she starts,
stops, turns or lands, then settle (about 1.3 Hz, a little bouncy). It runs in the review's play session only, like
everything else here; for the shipped game the same idea belongs in the animation blueprint (hair bones plus a rigid
body or AnimDynamics node). The braid and the hair on the crown stay on the head.

**Face pass.** The game's face component (`UAetherFaceComponent`) drives expression morphs by name (MakeHuman names on
Remora's review; the installed hero head's three since 2026-12-11): random blinks, an expression per situation (idle,
combat, hurt, climb, hang, glide) and lip-sync from Rhubarb mouth shapes.
`-Face` uses the component itself, not a copy of its tables: an expression goes into its idle slot (the one it plays
at rest), the lids by a blink held open-ended, a mouth shape by a one-cue line a minute long; random blinks and eye
flutter are stopped for the shots. `done.json` records the weights each state settles on. Mouth shapes are shot over
the idle face, as the game speaks over it.

A player Blueprint tuned for an older head can leave an expression's table empty, and in the game that state then
looks like rest (Ennix attempt07: combat, hurt, climb, hang and glide were all empty on a Blueprint set up for a
three-morph head). On a face-rig head the pass fills an empty table from the face component's own defaults, keeping
the names the mesh has, and records it in `done.json` (`expressions_from_defaults`); the sheet prints it as a
problem, because installing the head must set the same tables. The sheet also flags any expression whose weights are
empty or the same as idle.

**Vertex paint.** Any glTF source whose COLOR_0 paints a material keeps that paint, though the FBX's one colour
layer is the scatter mask. The export (`vertex_paint_export.py`) bakes texture x colour into a copy of the texture,
spread 4 texels past each UV island. A material coloured by vertex colour alone takes its mean as the base factor.
Plain white paint is ignored, and `<fbx>.paint.json` reports each material. A glTF unlit material, such as an ink
outline, is exported as an unlit entry. Unreal draws it lit with no highlight: unlit emissive ignores the room's light,
and a dark tomb's exposure turned Ennix's brown ink pale lilac.

**Ink outlines.** A comic outline (`rac portrait-finish`, or rebuilt by `rac game-weight`) is a shell pushed 1-3 mm
out from its part and wound inward, so the game draws only its far side, a rim past the silhouette. The bind weights
it as its own surface, and step 04 then rewrote the neck's weights under it: when Ennix's head turned, the throat's
shell and the throat moved apart and the shell came through as black blotches under the jaw. Step 04 now gives every
shell vertex the weights and shape-key deltas of the nearest point that is not ink (`ink_shells.follow_outlined`;
the report's `ink_shells` gives the gaps, 2-3 mm on Ennix). Evidence: `neck-before-after.png` in the 2026-12-19
handoff entry. The shell also hangs across the mouth, and a talking Ennix showed black spikes instead of teeth. Step 04
removes the ink inside an opening measured from the character's own teeth (`ink_shells.clear_mouth`; the report's
`mouth_ink`), and leaves the line round the lips and jaw. An attempt from before 2026-12-22 cannot be reused for a face
rig, because its finish still has that ink.

**Two-sided materials.** The export writes each material's glTF `doubleSided` to `textures.json` (`two_sided`) and the
import sets it in Unreal. A thin garment has an inner and an outer wall, and where the inner one crosses in front the
game used to skip it: Ennix's shirt showed black flecks above the belt, the ink behind seen through the gap.

**Face rigs.** A source built by `rac face-rig` ([FACE_RIG.md](FACE_RIG.md)) is found from its glTF extras, and the road
changes four things on its own:

- *Game names.* The rig carries 68 OpenXR face controls; the game's face component drives MakeHuman names. At export,
  each MakeHuman name the component uses (blinks, slits, brows, nose wrinkle, the mouth shapes and the lip-sync
  units) is added as a morph mixed from the rig's own controls (`FACE_RIG_ALIASES` in `game_review.py`, left side
  written once and mirrored). The mixes were set against Remora's MakeHuman peak motion (`mouth-open` 41 mm,
  `mouth-corner-puller` 13 mm, `mouth-compression` 9 mm). Nostril flare has no OpenXR control and stays unset. Since
  2026-12-11 the player's face component drives the game's installed hero head instead: a shared `Blink`, `Speak`
  (the jaw) and `Ennix signature smirk`. The table carries both. `Blink` closes both lids and `Speak` is the jaw.
  A rig whose rest is an expression (Ennix's smirk) carries `rest_neutral`; the export makes `Ennix signature smirk`
  as minus that control and bakes the neutral rest into the basis (`face_rig_export.bake_rest`), so Unreal rests
  neutral and the game's own control brings the smirk. Baking `rest_neutral` in `bake_morphs` instead fixes the
  smirk at step 01 and leaves the game's control unmade (reported). `mouth-compression` (the closed M B P shape and
  combat's pressed lips) has no chin raiser: it pouts the lower lip forward, which from the front parted Ennix's
  lips and bared his teeth. The face pass flags whatever names the component drives that the mesh lacks. The OpenXR controls stay on the mesh for the
  webcam. A recipe override changes a mix without rerunning the rig steps.
- *Its own fits.* The rig already seated the teeth and repainted the lids, so `closed_lids` and `mouth` default off
  (an explicit `true` still runs them). The eyes, teeth, tongue and hair cards ride the head bone with the other
  rigid parts.
- *Mouth colour.* The rig paints enamel, gums and the back of the mouth as vertex colour. Unreal reads only the
  first colour layer, which the road uses for the scatter mask, so the export copies the mouth's colour into that
  layer on the teeth and tongue and drops the glTF layer. Their materials multiply their base by it.
- *Teeth behind lips.* The browser page masks teeth to the mouth bag; Unreal has no such mask on one skeletal mesh.
  The teeth material pushes them back by `depth_offset_cm.teeth` (default 0.2 cm) along the camera's line of sight, so
  a lip pressed that far through the teeth still covers them. Unreal hides Pixel Depth Offset from Python, so this is
  a world position offset away from the camera: the same depth difference, with the teeth unmoved on screen. It must exceed the pokes and stay under the room to the mouth
  bag behind, or the bag swallows molars and gums. On Ennix, front-view pokes stay under 1.3 mm and the bag is within
  2 mm behind 3-6% of the teeth. The eyes take no offset (their socket is under 1 mm behind 9% of the eye) and the
  tongue none (it comes out over the lips). Wide smiles with the jaw open put the upper canines 7-18 mm through the
  lip corners from three-quarter views, beyond any offset. `work/ennix-face-20261218/depthcheck.py` and
  `depthsplit.py` measure all of this. A face that is GNM's own sheet (`build.py` with `"face": "talking"`) keeps its teeth where GNM has
  them, behind its lips, and takes no push: 0.2 cm would put them into the tongue.

`-FaceLive` (implies `-Play`) drives the face from the webcam page. Start the game with it, then
`rac face-live <rig glb> --unreal` (add the GNM interpreter, `--python …`, and the tongue comes from the camera too;
[FACE_RIG.md](FACE_RIG.md#tongue-camera)). The page sends its weights about 30 times a second to its own server, which passes
them on over UDP on 127.0.0.1 (port 54777, `-FaceLivePort`). The play script sets the OpenXR morphs each frame. While
weights arrive the game's face component waits (it resumes a second after they stop) and the camera comes in on the
face; **O** toggles that close-up. The character's own tick reframes the camera every frame, so it waits while the
close-up lasts (the body keeps its animation). Head turn is not sent; the body's animation owns the head.
`06-unreal/face-live.json` records packets and rate, `face-live.png` is the face four seconds into the feed, and
`face-live-tongue.png` is the first moment the feed's tongue is out past 1.0.

**Closed lids.** A head painted from reference views carries the reference's lashes and liner on the lid margin. Open,
that skin is folded into the crease; a blink unfolds it across the eye and the paint stretches into a dark smear
(Remora V9). `clear_closed_lids.py` (on by default) finds that skin from the mesh: skin triangles that grow when the closure morphs
are at 1 (`stretch`, area shut over open) or that face the camera far more shut than open (`seen_open`, they slide
down edge-on). Their texels are refilled from the unmoving lid skin around them (darker texels such as brows and
liner wings are not sources); a band at the lid margin found from the lash-card roots (`lash_band_m`) keeps its paint.
What shows with the eye open is kept, so liner that shows open still shows shut, along the bottom of the lid. The lash
cards are not touched. It also removes lash strokes painted above the open lash line, which doubled the lash cards.

**Mouth fit.** A template head refitted to a picture keeps the template's teeth where they were. Remora's upper
incisor edge sat 4.5 mm above the line where her lips meet, so in every open mouth shape only the lower row showed,
under a dark gap, and the tongue (which no morph moved) hung under the upper lip as a jagged pink shape.
`fit_mouth.py` (on by default) measures, from the jaw morph itself, which teeth ride the jaw and where the lips part (the upper lip
stays, the lower lip drops), then moves the teeth and tongue by one vertical offset so the upper incisor edge sits
`show_m` under that line, in the basis and every key alike. The tongue takes the lower teeth's motion in every morph
that opens the jaw. It counts teeth and tongue seen past the lips at rest from the front and both three-quarters,
before and after, and refuses (mesh untouched) if the fit shows more than `rest_tolerance` of them.

## Retarget pose and gait style

The game's installer offsets the target retarget pose to Manny's reference rotations bone for bone, so a clip copies
Manny's joint angles exactly (its verification reports under 0.01 degrees). On a body built differently that exact
copy is the flaw: it shrugged Character02's shoulders about 10 degrees above his modelled rest and tipped Remora's
torso about 5 degrees further forward than Manny's, with her head jutting. `unreal.retarget_pose` corrects the
retargeter itself, so every clip, montage and traversal clip carries it:

- `clavicles: own_rest`: the collarbones keep the character's modelled rest (no offset) and the upper arms are
  re-offset so the arms still hang in Manny's direction (Character02's candidate B, 2026-11-07). `clavicle_drop`
  lowers them further. To pick it, compare shoulder joint height below neck_01 as a share of height with Manny's
  idle (-5.2%): Remora's own rest already gives -5.1% (drop 0); Character02 needed 8 degrees.
- `pitch`: tilts spine and neck bones back to Manny's lean. Remora: idle lean 10 -> 5.6 degrees (Manny 5.3), head
  25 degrees ahead of the neck (Manny 23).

`unreal.gait_style` is a per-frame layer on the retargeted clips whose source name matches a pattern, applied after
the blend space and montage repairs. The pelvis' side tilt and turn about their clip mean are scaled (`hip_roll`,
`hip_yaw`) and its side-to-side travel relative to the root (`hip_shift`), with the chest held; the legs are re-solved
by two-bone IK so each foot lands where it did, moved `narrow_cm` toward the midline, sole unchanged; `arm_in` turns
the upper arms toward the body; the IK bones the retargeter pins to hands and feet follow. Keep `narrow_cm` to the
straight forward walk and jog: side, diagonal and backward steps already cross, and narrowing them stacked
Remora's knees and crossed her boots (V15). A planted foot keeps the full offset; the foot in the air swings out by
the same amount as it passes the planted one (`swing_clear`, default 1), so the pair keep their stock gap at the
pass. Judge the gap against the footwear: Remora's boots are about 12 cm across; a constant 3 cm left 5.9 cm
between her feet at the pass (boots through each other), a constant 1.5 cm 8.7 cm, and 2.5 cm with the swing
11.0 cm (V17). `elbow_bend` scales the elbow's bend about its own hinge: Remora's short
forearms carry Manny's jog hands about 4 cm closer to her face than his, and from the front they covered her mouth;
0.85 on every jog puts them 6-7 cm further off, at chest height (V18). Measure before blaming a cause: the hand never
came nearer than 21 cm to her mouth, and `arm_in` was not involved. `upright` stands the chest back up where a stock
clip hunches (her backward walks leaned 10.5 degrees against the forward walk's 6: 4.5 on `MF_Unarmed_Walk_Bwd*`).
`finger_relax` blends the fingers toward the character's own relaxed hand, taken from her retargeted `MM_Idle`:
Manny's spread fingers in the jump and fall read as claws on her (0.7 on `MM_Jump`, `MM_Fall_Loop`, `MM_Land`, with
`arm_in` 14 and 22 lowering upper arms that sat 61-67 degrees off her sides; V19). `toe_in_l` and `toe_in_r` turn a
foot toward the midline about the vertical, sole as level as it was, and the thigh with it about the hip-ankle line,
so the hip and ankle stay put and the knee follows the toes (a negative value turns it out). The clip's receipt
(`import.json` `gait_style`) gives each foot's planted toe-out before and after and the angle the knee turned; the
import stops if the planted foot did not turn by what was asked, or, with no other leg operation on the clip, the
knee did not turn with it to within a degree. Each styled clip is tagged `RACGaitStyle`.

Measure toe-out on the clip before choosing where to turn it. Ennix's right foot toed out 35 degrees on his walk,
32 on the game's own hero, the left foot 3-4 degrees in on both; every walk and jog clip has both feet within 13 degrees of straight
ahead (`MF_Unarmed_Walk_Fwd` right 5, `MF_Unarmed_Jog_Fwd` right 13). The splay is Manny's idle, right foot 47
degrees out: the game blends it into the walk at walking speed. `toe_in_r` 35 on `MM_Idle` alone took the walk to
10 degrees and the standing foot to 12, with the run unchanged at 10 (2026-12-19, Ennix V4).

Remora V13, Mark's pick F (2026-11-09), from candidates S (calibration only) and F built and shot side by side in
`work/remora-run-20261109` (sheets, `remora-run-motion.mp4`, `tools/`): walks hips roll 1.8, yaw 1.2, shift 1.5,
arms in 5; jogs roll 1.6, yaw 1.15, shift 1.4, arms in 6; narrow 2.5 cm on the straight forward walk and jog only
(V17; V13-V15 narrowed every direction by 3 and 2.5 cm); idle narrow 2.5 cm, arms in 4.
Her run went from 36 to 18 degrees of lean and 37 to 15 degrees of arm spread; step width 21 -> 6 cm. Real feminine
gait differences are modest: from a third-person camera, a strong hip sway reads as parody. Raise the scales only
after watching it in motion.

The arm operations depend on where the arm joints are. `arm_in` on the idle, walks and jogs and `elbow_bend` on
the jogs were tuned on V13-V18's template arm joints, where the elbow joint sat mid-forearm ("short forearms"
above were a 17.5 cm forearm bone on a 22 cm forearm). With the joints measured (V24, below) the same numbers put
her hands on her thighs in the idle and against her hip in the jog, so V24 drops them on those clips; the jump's and
fall's `arm_in` stay. Shoot `-Poses` again after any change to the arm or shoulder joints, and look from the side
before believing a front view: from the front her forward-swinging jog hand lines up with her stomach while it is
20 cm in front of it.

## Arm joints

The landmark step's original arm placement never looks for the elbow. It takes the wrist as 10.5% of the height back
from the far end of the arm and puts the elbow halfway to a template shoulder. On an A-pose arm that is wrong by
centimetres: Remora's elbow joint sat 8 cm (left) and 4 cm (right) below her elbow, her left wrist joint was in her
palm and her right one up inside the bracer, and the two arms did not match (upper arm 27.5 and 25.5 cm, forearm 17.5
and 16.3; Manny's are 27.8 and 27.3). Every animation bent her forearm while the mesh's own elbow stayed as a fixed
kink above the bend. Mark, playing V23 on 2026-11-10: "like there's an extra bone, or they're just super long". Her arm
mesh is a normal length; only the joints were off.

`arm_joints: measured` (`derive_humanoid_landmarks.py --arm-joints measured`) measures both joints on the mesh:

- The arm is sliced every centimetre from the template shoulder joint to the fingertip, over points sampled across
  the faces (a low-poly limb has too few vertices per slice). Each slice keeps what is joined to the arm's outer
  surface, so the torso or a thigh beside it is left out; slices above the armpit, where there is no gap, are skipped.
- **Elbow:** where the centreline of those slices bends. A generated A-pose or T-pose mesh carries a slightly bent
  elbow (Remora's: 20 and 19 degrees), and the best split of the centreline into two straight pieces lands on it. An
  arm with no bend to find (under 5 degrees) takes a body's proportion instead, 56% of the way from shoulder joint to
  wrist, and the landmark file says so.
- **Wrist:** 1.8% of the height past the forearm's thinnest girth, which is where the hand starts to widen.
- **Both arms the same:** each joint is placed at the same share of its own arm's length on both sides, weighted
  toward the side with the clearer bend. Two separate measurements never quite agree, and unequal left and right
  bones play every animation lopsided.

**A bend is an elbow only where one can be.** It must fit two straight lines well (error ratio at most 0.25) and lie
40-62% of the way from the shoulder joint to the wrist. Remora's fit with 0.04 and 0.11 at 45%. Ennix's puffy right
sleeve bent at 67% with 0.32, which left him an 18 cm forearm and put most of each hand on the upper arm bone; a bend
that fails either test is noted and the body's proportion is used instead.

`humanoid-landmarks.json` and the receipt record, per arm, how each joint was found, the arm's own measurement and
the bone lengths. Remora V24: elbows at 19.4 and 19.6 cm from the shoulder joint, upper arm 20.0 and 20.3 cm, forearm
23.7 and 24.0 cm. The hand fit then starts from a hand that is already close; it now also refines from the incoming
joints and keeps the better result, and all 24 finger joints of each hand ended inside the hand (18 and 15 before).

What `measured` does not do: the shoulder joint is still a template position (Manny's height fraction and width).
`measured_shoulder` is the same measurement with the shoulder found too (next section). Check a new character's arms
with `work/remora-arms-20261110/tools/arm_check.py` (joints drawn on the arm, plus the arm bent 90 degrees and held in
a guard) and look at the overlays.

`measured_shoulder` is the default since Mark passed Remora V25 in the game (2026-11-10: "Looks right"). A recipe
that needs an earlier build's joints says `arm_joints: template` or `measured`; a job written before the setting
existed counts as a template rig, so `-ReuseFrom` will not hand a measured build an old rig. A change of setting
moves joints, so it needs a fresh rig, and anything tuned to the old arm lengths has
to be checked again: the gait style's arm operations (above), and by eye the climb reach and the glider grip, which
the import works out afresh. Remora's jogs are the example: the opened elbow that kept
her fists at chest height on the template arms (0.85) was dropped for V24 because it brought her hands to her hip,
and without it the true 24 cm forearm pumped her fists up to her face (knuckles 10 cm from her mouth). V25 refits it:
0.75 on the forward jog, measured in the game against V22, the build Mark passed.

## Hip height and the pelvis

The hips are measured on the mesh (`derive_humanoid_landmarks.py`). When they come out above the template's pelvis, the
pelvis now goes just above them and the lower spine is spaced evenly up to the chest (`spine_above_hips`); before,
the pelvis stayed at the template's height under the hips. Remora's hips sat at 0.764 m and her knees at 0.421 where
her legs join at about 0.87; they are now 0.954 and 0.516. A pelvis already above the hips is not moved.

## Legs and arms in a long coat

Slices of the point cloud cannot tell a limb from what hangs against it. Ennix wears a coat to the knee with a closed
back and an open front, and his hands rest on its skirt. The middle column was full of coat down to the back vent, so
the crotch was found at 0.57 m (0.84 m in fact); the leg centrelines averaged in the flaring skirt, 22 cm from the
middle instead of 10; his left arm merged with the coat, so its elbow took the other arm's share and was placed 6 cm
outside the forearm. Every animation then bent him mid-thigh, mid-shin and mid-forearm, with the coat dragged along.

The landmark step now also measures from inside the limbs: rays cast out from a point inside a limb meet the limb's
own surface first, whatever hangs beside it.

- **Crotch:** the first surface straight above the floor between the legs, at the legs' own depth (a coat's back
  panel or open front hangs behind or in front of that line). Nine rays; at least five must agree on a height a body
  could have (35-62% of the height), or the column measurement stands. A disagreement over 2% of the height is noted.
- **Legs:** each leg followed up from inside the ankle a centimetre at a time to just under the crotch, each
  cross-section re-centred on the leg's own surface. Fewer than 60% of the cross-sections found falls back to the
  cloud centreline, with a note.
- **Arms:** where the cloud slices leave too little of the arm clear of the body, the arm is followed from inside
  its wrist up to the shoulder joint and down to the fingertip, and the elbow and wrist are measured on that track.
- A ray counts where it leaves through a surface facing away from where it started and passes through surfaces
  facing it (a skirt that a hand is pressed into cuts through the hand), so a point between a hand and the coat is
  not inside a limb. Ink outlines are not cast against: a shell turned inside out faces inward.

The landmark file's `legs` says how the crotch and each leg were found. Ennix: crotch 0.842 m (0.574 from the column),
hip joints at x +-0.10, knees 0.50 m (0.36 before), elbows 1.11 and 1.13 m, upper arm 30-31 cm and forearm 22-24 cm
(36 and 18 before). Tests: `tests/test_landmark_helpers.py` (exact rays against cylinders and discs) and a capsule
figure in a coat in `tests/test_derive_humanoid_landmarks.py`.

## Coat motion

A knee-length coat skinned to the hips follows the thighs: Ennix's front panels were all thigh, so a lifted knee
lifted a flat disc of coat with it, and in strides, jumps and the mantle the trousers came through the skirt
(crossings measured with `work/ennix-motion-20261219/coat/crossing.py`: stride 100, tuck 305, mantle 767 trouser
and belt vertices inside the coat).

With a `coat` block the road gives the skirt bones of its own and the game moves them:

- `04b-coat` adds a chain per block entry under the pelvis (`coat_<group>_01_<side>` down to `_<NN>_` and a
  non-deforming `_end_`) and moves the coat's weights onto them below the belt (`scripts/blender/add_coat_chains.py`;
  the same step as the rebuild road's, without its export).
- `06-unreal` builds `ABP_<Name><Version>_CoatPhysics` with the game's own `Tools/CoatPhysics.py` and sets it as
  the mesh's post-process AnimBP: AnimDynamics per chain, a sphere round each thigh and calf so the coat cannot
  swing into a leg, and a plane at the pelvis per chain. It is the route the game ships for coats
  (`CharacterInstall.make_coat_physics`; Character02 has it switched off).

Ennix (attempt16, 2026-12-19): six chains of three bones, 15,641 coat vertices on them, the AnimBP built and
assigned. No trouser came through the skirt in the film's frames (`work/ennix-motion-20261219/film3/`), but on the
game's own tuning the skirt flipped up flat as a plate at a jump's take-off and flared off his hip on the climb. Each
of the three segments may turn 30 degrees from its parent, so a chain reaches horizontal, and the pawn's speed feeds
it as air drag. The film now records each chain's root and tip (`tools/motion_film.py`), and `tools/coat_lift.py`
gives each chain's angle from hanging straight down. On the game's tuning the side and back chains reached 79-106
degrees in the run and jumps and the chains moved 10 degrees with him standing still. Three tunings were filmed
(`tune-v1` to `tune-v3`); `unreal.coat_physics` `{"drag": 0.1, "inertia": 0.2, "cone_deg": 15, "spring": 200,
"damping": 0.9}` held the side and back chains to 33-47 degrees in the run and 40-61 in the jumps, kept the walk
under 58, and still swings behind him in a run (attempt19, `film5/`, `v2-vs-base.jpg`). `tools/coat_tune.ps1`
rebuilds only the AnimBP with trial tuning, and `tools/coat_sweep.ps1` films each of a set of tunings; both are in
`work/ennix-motion-20261219/tools/`.

On that one setting the front chains still reached 103-114 degrees in the jump's tuck and the climb, and as he stood
up after a mantle the skirt flared out like wings. `tools/coat_lift.py` now gives the worst angle per chain group and
how far the coat goes into a climbing wall while he climbs, hangs or mantles. Nine tunings were filmed (`tune-fA` to
`tune-fE`, then `tune-dLegs`, `tune-dPlane`, `tune-dStill`, `tune-gDamp`); every chain simulates on its own, so a
variant that changes one group leaves the others' numbers unchanged, and films of the same build repeat to the tenth
of a degree:

- A softer front spring alone (40 for 200) changed nothing. A tighter front cone alone (8) took 10-21 degrees off
  the jumps and the climb, none off the ledge pull-up, and added 6 in the run.
- Damping 1.0 did most of it: front cone 8, spring 60 and damping 1.0 took 29-46 degrees off the front in every
  move, and spring 80 with damping 1.0 (the cone left at 15) did nearly as well.
- Taking the leg spheres off the front lowered it further (the knee does lift the panels), but the spheres are what
  keep the trousers inside the coat, so they stay. Taking off the pelvis plane, or feeding the coat none of the
  pawn's motion, changed nothing.
- Damping 1.0 on the side and back (side spring 120) halved their lift on the climb and still trails the coat
  behind him in a run.

Ennix's `unreal.coat_physics` is now `{"drag": 0.1, "inertia": 0.2, "cone_deg": 15, "spring": 200, "damping": 1.0,
"groups": {"front": {"cone_deg": 8, "spring": 60}, "side": {"spring": 120}}}` (attempt20, `film6/`,
`ennix-walk-jump-climb-v3.mp4`). Worst angle from hanging, front / side / back, v2 then v3:

| Move | v2 (attempt19) | v3 (attempt20) |
| --- | --- | --- |
| Walk | 58 / 31 / 41 | 28 / 31 / 32 |
| Run | 63 / 33 / 50 | 31 / 17 / 39 |
| Jumps | 101-103 / 46-60 / 40-55 | 74-79 / 38-43 / 26-33 |
| 7 m climb and pull-up | 111-114 / 85 / 68 | 72 / 39 / 35 |
| Jump to a ledge, hang, pull up | 103 / 71 / 95 | 57 / 73 / 98 |

While he climbs the coat now stays 21 cm clear of the wall (v2 went up to 25 cm in, 16 of 163 frames). Two moments
remain. As he starts pulling up from a ledge hang his legs swing up behind him and the back chains kick to 93-98
degrees for about 0.15 s. Through a mantle, his hips pass over the lip while the coat hangs below it, so the front
panels go into the block (up to 67 cm, 21 of 30 mantle frames, in v2 too): the game's coat physics has no wall
collision, and AnimDynamics limits follow bones, not the level.

The shirt still came through the coat's upper back with the arms overhead; that was the bind's
(`bind.upperarm_reach_cm`, above).

Letting `layer_follow` reach further on the torso was tried first, so the shirt would copy the loose coat's weights
from 8 cm away. It made the hang worse: 345 crossings against 127, 338 when the search looked outward only, 201 with
only the shirt and collar reaching (the one-arm reach rose from 85 to 135). Copying the coat's weights onto the shirt
copies the fault too; capping upper-arm weight by distance from the arm's own bone is what cleared it.

Not yet passed by the artist in the game. Evidence: `work/ennix-motion-20261219/` (`film3` to `film5`, `tune-v*`,
`ennix-walk-jump-climb-v2.mp4`).

## Shoulders

Mark, playing on 2026-11-10: "there is a very clear issue here on her shoulder. when she raises her arms its more
pronounced. looks like its just bending wrong", and of the ledge hang "its not really supposed to bend like that,
right? and her arm is twisting back unnaturally". Two causes, two settings. Remora V25 uses both; Mark passed it in
the game the same day ("Looks right") and both are now the road's defaults.

**The joint was not in her shoulder.** The template puts the shoulder joint at Manny's share of the height and of the
width. On Remora that was 2 cm below the middle of her shoulder and 2 cm (right) to 5 cm (left) outside it, the left
one 1.5 cm under her skin, at the end of 16.7 cm collarbones. The whole cap of the shoulder was then the collarbone's (it lay above the joint), the arm hinged underneath
it, the upper arm bone (20 cm) was shorter than the forearm (24 cm), and the bone pointed up to 13 degrees away from
the arm it drives. `arm_joints: measured_shoulder` (`--arm-joints measured_shoulder`) finds the joint on the mesh:

- The upper arm's own centreline is fitted through the arm slices between the armpit and the elbow and carried up
  into the shoulder.
- Walking up it, the joint is the point that is **as far under the top of the shoulder as it is in from its outer
  side** (Remora: 5 cm and 5 cm, which is where a shoulder joint sits). A result under 2 cm or over 10 cm deep, or
  more than 8% of the height from the template, is refused and the template kept, with a note.
- Both shoulders are then set to one height and one depth, each at its own width; one that could not be measured
  takes the other's move from its template, mirrored. The collarbones start either side of the middle of the two
  shoulders, so they come out the same length.

Remora V25: shoulder joints 2.2 cm higher and 2.2 (right) and 4.8 cm (left) further in, upper arm 23.6 and 23.1 cm,
collarbones 13.2 cm each (16.7 before; the rig's midline sits 1.3 cm to one side of her arms, and roots left on it
would have made them 11 and 14 cm), and the upper arm bone within 7.5 (left) and 1.9 (right) degrees of the arm's
own centreline (12.8 and 5.2 before). The landmark file and the receipt record `under_top_cm`, `in_from_side_cm`, how far the joint moved and the
template's upper-arm length. Hair or a pauldron lying over the shoulder is read as its top; look at the numbers.

**The tunic took the arm's weights.** Her body, arms and tunic are one surface (a generated mesh), so heat weights
run smoothly across the armhole: its rim and the tunic beside it followed the upper arm, standing out like caps when
she hung from a ledge and tenting up her flank when she reached. `bind.armhole_hold_cm` holds the outfit to the torso:

- **Whose surface is it.** The mesh has one material for arm and outfit, so the arm's own surface is told by colour:
  the base colour's tint and brightness, read through a blurred copy of the texture, compared with the free upper
  arm (45% to 85% of the way to the elbow), and kept only where it is joined to that arm through more of the same.
  On Remora that is her bare skin, cleanly up to the armhole's edge; her face and neck look alike but are not joined.
  On a sleeved arm it is the sleeve and everything the sleeve joins, which the step detects and leaves alone
  (`bind.sleeve_hold_cm` is the fix for those).
- **The outfit gives its arm weights back** to its other bones (the collarbone if it has none): all of them around
  the shoulder, and anywhere else it stands 6 to 9 cm off the arm's bones (the flank beside a hanging forearm). A
  bracer or glove wraps the bones and keeps its weights; a hand beyond a bracer is all arm and keeps them too.
- **The arm's own skin is held where it lies against the held outfit** and let go over the setting's distance,
  measured straight through space. The armpit's skin then stretches as skin does. Two versions failed first: a hard
  edge tore dark spikes out of the armhole, and a band measured along the surface was used up by the groove under
  the armhole's rim and tore the same way.

It runs after the hip release and before the layer follow, so covered layers copy the held weights. The receipt
(`bind.armhole_hold`) gives, per arm, the size of the arm's surface, how many vertices were held and how much weight
moved, or why a side was skipped. `shoulder_release_cm` is the opposite correction for the low joint and is left off.

Test both before a build with `work/remora-shoulder-20261110/tools/`: `shoulder_check.py` (where the joints sit, who
owns the shoulder's skin, and the arm down, back, forward, out and overhead from four sides, same camera for every
rig), `build_rig.ps1` (the road's rig steps on a copy with the shoulder joints at chosen points), `armhole_hold.py`
and `hold_view.py` (the hold on a built blend, and what it holds in colour). Then judge it in the game on the hang,
the climb, the idle and a jog from behind: the pure overhead test pose is close to the hang (the upper arm swings
120 degrees there and the collarbone only 10).

Still open after V25: the upper arm's twist bones take none of its roll (25 to 30 degrees in the hang and climb, all
of it landing at the shoulder), because retargeted clips leave them at rest and her mesh has no post-process
animation. The skin band now absorbs it; spreading it down the arm needs twist keys baked into the clips and the
upper arm's weights re-split along its length.

## Climb reach

The game's climbing component (`UClimbingComponent`, rewritten 2026-11-09) does not fit hands to surfaces. It holds
the capsule at a fixed spot against the wall or under a ledge's lip, and the traversal clips were authored so the
hero's hands land on the surface from there. Three settings carry that match: `HangFeetBelowLip` 207 cm (feet below
the lip in a hang), `HangDistance` 82 (capsule centre off the face in a hang) and `WallDistance` 62 (the same on a
wall). A character's retargeted clips copy the hero's joint angles, so shorter arms and a shorter torso end short of
the surface: on the hero's numbers Remora's fists sat on the bare wall 13 cm under the lip and 7 cm off it in the
hang, the shimmy and the pull-up, and 5 cm off a wall when climbing (hard to see there).

`unreal.climb_reach: "auto"` (the default) works them out at import (`climb_reach.py`): the character's knuckles and
knees are measured in their own hang and climb idles, and the numbers put the knuckles where the authored clips'
contact is, with 3.5 cm left between a knee joint and the wall. Where long thighs would put the knees through the wall
first, the body stands further off and the climbing clips' arms are reached forward as far as they go
(`retarget_calibration.reach_forward`). The reference is the authored lip and wall, not the current hero's hands.
Against numbers found by hand: Remora V25 195.2, 75.6, 55.9 (by hand 195, 75.5, 56.5); V24 190.9, 75.9, 55.9 (191, 76,
55.5). Remora V27, with her true hips and knees: 196.6, 80.2, 66.2; in the gym her wall knuckles are 1 to 1.5 cm nearer
the wall than V25's and her knees within 3.5 cm of V25's distance from it. Look at the climb all the same.

Numbers can still be given. The play script sets them on the player's climbing
component for the session, like the glider's offset, and `06-unreal/ready.json` records the hero's number and the
one in force for each. Nothing is rebuilt or re-imported for a change, and no game file is touched.

Finding numbers by hand takes one hero run and one character run of the parkour test gym
(`work/parkour-revamp-20261109/tools`; frames are deleted when the sheets are built):

```powershell
.\run_gym.ps1 -Out hero -Scenarios climb_basic,hang_tap_up,hang_shimmy -Stretch 2
.\run_gym.ps1 -Out her -Scenarios climb_basic,hang_tap_up,hang_shimmy -Stretch 2 -Character <attempt>\job.json
python compare_bones.py hero her
```

`compare_bones.py` prints where the wrists, knuckles, elbows, knees, ankles, toes and head sit against the wall and
the lip in both runs. Lower `hang_feet_below_lip` by how far her knuckles hang under his, and the two distances by
how far hers sit further off the surface (knuckles, not wrists: a smaller hand reaches less far past the same
wrist); run her again (the rig reads `climb_reach` from the job, and `-Reach "name=value,..."` tries numbers
without a recipe change) and check two things: hands on the lip through the hang, shimmy and pull-up, and knees
and toes not through the wall, since the whole body moves in with the hands. The hero's own toe joints sit 3 cm
inside a wall and his knees touch it, so his numbers are the reference, not zero. The numbers also set how high a
lip she can reach from the ground, and all 17 gym moves kept their steps with timing within 0.07 s of the hero's.

Remora's first numbers (193.5, 74.5, 57) were matched on V23's wrist joints, which sat in the wrong places; Mark
approved them on 2026-11-10 from `work/parkour-revamp-20261109/sheets/remora_all.jpg` and found the climbing
"feeling good" in play. With her arm joints measured (V24, above) they were found again: 191 and 76 in the hang
put her knuckles within 1 cm of his, and on a wall 55.5 splits the difference between her hands 3 cm further off
it than his (at 57) and her left knee 4 cm closer to it than his (at 54, where her hands matched). With the shoulder
joints measured as well (V25) her upper arm grew from 20 to 23 cm and the numbers moved a third time: on V24's her
knuckles rode 4 cm above his in a hang, over the lip instead of on it, and her hands came onto a wall by themselves.
195, 75.5 and 56.5 put her hang knuckles within half a centimetre of his, her wall knuckles 1-2 cm further off than
his and her left knee 2 cm closer than his (`work/parkour-revamp-20261109/sheets/remora_09_v25_reach.jpg`). Every
change to an arm or shoulder joint moves these, which is why they are now worked out at import.

Ennix (attempt14, 2026-12-19): 214, 80.5, 63.5, found against the hero's run in `work/ennix-motion-20261219/`
(`hero`, `ennix-fit1`): hang knuckles within 1 cm of the hero's in height and depth, wall knuckles within 1 cm on the
left and 3 cm further off on the right, hands on a wall 4-6 cm higher and feet 4-5 cm lower than his (he is taller).
Not yet passed by the artist in play.

It is a review setting. An installed character needs the same three numbers set on its own pawn by the game (the
installer does not do it yet); the same goes for the glider offset.

## What Remora taught (and the road now does by default)

- **Unit scale.** An FBX at Blender's metre scale imported at 1.7 cm; a scale left on the armature node was reset by
  retargeted clips and she shrank to 1 cm in motion. Unit scale 0.01 with the 100x applied fixes both.
- **One mesh for the landmark rig.** The landmark route refuses several meshes; the join keeps morphs by name.
- **Rest morphs.** Unreal rests every morph at 0, so a glTF rest pose (her softened lids) must be in the basis.
- **Normal maps.** glTF is OpenGL (+Y); Unreal reads DirectX. Unflipped, every bump lit from the wrong side.
- **Red hairline glow.** With Substrate and virtual shadow maps, screen-space skin scatter smeared the hair's shadow
  edge into a red line at the temples. Transmission, boundary bleed, radius and strength were each tested and were
  not the cause. Masking scatter under the hair fixes it and keeps the hair's shadow. Runtime Python cannot add a
  separate hair component here, so splitting the hair off was not an option.
- **Blood-red shadow edges (the Raider, 2026-12-23).** A skin profile made by script holds the engine's raw starting
  values: red light spreads across the whole head, green a couple of millimetres. The import now writes measured skin
  into it, at full scatter. In another engine, check the same thing: red should spread under three times as far as green.
- **Gaunt face.** The lid pose plus narrowed cheeks under hard overhead light read as gaunt in game though fine in
  Framewright. Judge faces in the game's own light; that is why the closeups are taken in game.
- **Chin step.** Rig weights, not the mesh: fixed by the rigid head and chin-measured neck blend.
- **Closeup camera.** The character's tick rewrites boom length and FOV every frame; closeups pause the actor tick.
  Body and pose views turn the character, not the camera: orbiting put the back view's camera inside a wall.
- **Envelope weights.** Heat weights failed on the layered character and on a welded copy, and the rig fell back to
  envelope capsules: mid upper arm split evenly four ways (22% on the forearm), trousers stretched into sheets between
  the legs, the tunic flung out in the attack and jump. Heat on a voxel stand-in works once the stand-in is only its
  outer surface: the remesh also seals hollow pockets between outfit and body, and their walls, seeing no bone, left
  the heat equations without a solution for every bone (0% coverage). Decimating the stand-in had the same effect.
- **The buttock rides the leg.** The stand-in heat gives the back of the hip to the thigh, so from behind a run
  balloons each buttock into a faceted lump as the knee lifts. `bind.hip_release` moves most of it to the pelvis
  with a long blend down the thigh. Judge it from behind: that is the view the player has.
- **Layers part.** Outfit layers a few millimetres apart get slightly different weights and the lower one comes
  through the upper one in motion. `bind.layer_follow` makes a covered vertex copy its cover, keeping up to eight
  influences. A test that skips the road's own influence cap looks cleaner than the game: pose-test with the
  road's full post-processing.
- **A template joint is not her joint.** Elbow, wrist and shoulder placed by Manny's proportions were centimetres
  off her mesh, and each showed as a different fault in game (an "extra bone" in the forearm, a shoulder "bending
  wrong"). A weight fix made earlier for the shoulder (`shoulder_release`) was treating the symptom. Measure the
  joints on the mesh first (`arm_joints`), then look at weights.
- **One surface, two owners.** Where a generated mesh fuses bare skin and outfit, smooth weights drag the outfit's
  edge with the limb. `bind.armhole_hold` tells them apart by colour and gives the outfit back to the torso. Judge
  it on the ledge hang, from behind and from the front.
- **Hair plastic.** Roughness and specular alone only traded a broad sheen for a dull mass; the hair's normal map is
  flat and its roughness map one value. Hair shading along a baked flow map is what changed how it reads.
- **A misspelt gain does nothing.** The game's Remora (and Character02) configs scale `mouth-parting`; MakeHuman's
  unit is `mouth-parling`, so the jaw was opened 1.5x with the lips parted at the full table weight, baring both rows
  of teeth. The face pass now flags any name the mesh lacks.
- **Relative paths.** `[System.IO.Path]::GetFullPath` resolves against the process directory, not PowerShell's
  location; a relative `-OutputDirectory` landed in a nested copy of the work folder. The road resolves paths against
  the PowerShell location.

## Healthy-skin repaint (the companion road)

When the skin itself needs repainting, it goes through the registered reference route before this road
([REFERENCE_PATCH.md](REFERENCE_PATCH.md)): capture guides on the chosen face, have the image model repaint the guide
views (Remora's prompt: `work/remora-airship-20261106/face88/skin-request/prompt.txt`), then `reference-patch` with
`relief_m: 0` (no carved shading, which is what read gaunt) and `retain_normal: 1`.

Keep the patch's lower bound **above where the head mesh ends**. The guide pictures stop at that jagged edge, and a
bound reaching below it painted the zigzag onto the neck (Remora v1). `face89/skin_recipe.py` started at 1.29 m;
1.314 m with a 12 mm feather fixed it. Read the edge from the guide hit maps: the lowest hit row per column, converted
with the view's centre and width.

## Not covered

- A production body rig: the rebind is heat weights on a stand-in, good enough to judge in motion, not a reviewed
  skin. Loose garments (a tunic hem over the thighs) still follow the legs; the rig road is
  [CHARACTER_ANIMATION.md](CHARACTER_ANIMATION.md) and the rig stage in [PIPELINE.md](PIPELINE.md).
- Hands: the fit brings Remora's hands from 9 and 10 of 24 joints inside to 18 and 15 (right thumb now inside); her
  right pinky still sits about 1 cm out. A first unbounded fit put every joint inside by folding them all into the
  palm: inside-ness alone is not a hand, so the fit is bounded and must reach the fingertips. Look at the grip too:
  hands on the handles by the numbers can still be turned the wrong way round. Film them close, from in front,
  beside and behind.
- Loose garments: with heat weights Remora's tunic hem reads acceptably in the walk, jog, attack and jump; there is
  no hem rule. Revisit only if a review flags it.
- Other games: only The Aether Wars is wired (`unreal.game`).
- Production readiness: deformation evidence, a cooked build and the ledger's gates, as everywhere else.

## Fitting the review idle and forward movement

Start from a fresh, successfully imported game review in a new version under
`/Game/RAC/GameReview/<character>/V<number>`. The fitter requires the same body hierarchy, finger
axes, clip names and blend space as the Ennix review. Keep its input job and import receipt together
with the source FBX. The profile uses centimetres, seconds and degrees. Refit the measurements
for a different body. A profile cannot repair a misplaced knuckle or a shared nail weight.

From the repository root, set `$jobPath` to the new job.json. Run this once to hold the pose.

```powershell
$env:RAC_GAME_REVIEW_JOB = (Resolve-Path -LiteralPath $jobPath).Path
$job = Get-Content -Raw -LiteralPath $env:RAC_GAME_REVIEW_JOB | ConvertFrom-Json
$env:RAC_LOCOMOTION_PROFILE = (Resolve-Path profiles/animation/locomotion/ennix-v10.json).Path
$env:RAC_LOCOMOTION_HOLD = '1'
$editor = Join-Path $job.unreal.engine_dir 'UnrealEditor-Cmd.exe'
$entry = (Resolve-Path scripts/ue5/fit_review_locomotion.py).Path
& $editor $job.unreal.project -run=pythonscript "-script=$entry" -NullRHI -unattended -nop4 -nosplash
if ($LASTEXITCODE) { throw 'The stance needs attention before its first step.' }
```

Inspect the held stance from front and side, including the soles and the fingers against the
garments. Check evaluated poses as described in CHARACTER_ANIMATION.md. Once the held pose is
sound, restore motion and fit the forward steps in the same PowerShell session.

```powershell
$env:RAC_LOCOMOTION_HOLD = '0'
& $editor $job.unreal.project -run=pythonscript "-script=$entry" -NullRHI -unattended -nop4 -nosplash
if ($LASTEXITCODE) { throw 'The stride fit stumbled. Inspect the commandlet log.' }
$env:RAC_GAME_REVIEW_JOB = Join-Path $job.paths.unreal 'fitted-job.json'
```

The pass edits the review animations in place and saves source copies in BeforeFit for repeat fits.
Use a fresh version after any source change. The original job preserves input speed only. The fitted
job carries the revised walk speed. Look beside import.json for held.json and locomotion.json.
Check motion between endpoints, skinned clearance, the loop seam and actual pawn displacement at
each speed. The speed axis affects all directions. Only the forward walk and jog receive contact
corrections. Inspect turns and strafes separately. Keep the review isolated pending artist acceptance.

## V11 coat and speed review

The local TheAetherWars editor build supplies Aether Coat, its editor graph node and
AetherReviewMotion. Build the project with the matching runtime and editor sources before
loading V11. Only its duplicated review mesh uses the new post-process. The default player
and the original V10 review keep their prior graphs. The game exposes the active climb
surface to the node. The node takes the snapshot on the game thread and uses positions
in mesh space for the worker solve. A real discontinuity resets the drape. A continuous
climb can use TeleportPhysics every tick and must retain the previous hem direction.

To rebuild from a compatible successful review, set RAC_GAME_REVIEW_JOB to the source
job, RAC_COAT_OUT to a fresh output directory and RAC_COAT_VERSION to an unused V number.
Use the Unreal Python commandlet invocation above with scripts/ue5/build_coat_review.py.
It shares the prior animation library and skeleton. It requires three links and a tip on each
of the left and right front, side and back panels, in the Ennix coordinate convention.
The new job and receipt reference a derived mesh. The existing FBX stays unchanged.
Set RAC_COAT_WALL_FLARE (0 to 1) to choose how much of the skirt's sideways flare is kept while he is
on a climbing wall or ledge: 1, the default, keeps the standing flare and 0 lets the panels hang straight
down, with the legs still pushing them apart. It needs a game build whose Aether Coat node has WallFlare
(2026-12-22). On EnnixAuto the full flare stood out like a bell on the wall and 0 hung best.

The private fitted pull-up in work/ennix-coat-20261220/Reach13 is character specific.
See its job, import mapping, clearance receipt and the parent ledge.py. The standalone
player orders climbing, traversal and skeletal pose ticks, then applies the post-process
to that pose. Its optional unreal.review_speed_blend selects the review blend space for
in-memory speed-axis scaling. Never save this override into a rollback asset. The helper
refuses targets outside the game review directory.

Compare the same actions and rates, recording both the resolved skeletal chains and
the weighted surface, including sleeves. A chain can clear the wall while a sleeve clips.
The solver covers the active climbing surface and character legs. General world collision,
fabric self-contact and Framewright baking are separate work.
