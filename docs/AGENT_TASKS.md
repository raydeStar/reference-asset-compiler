# Open tasks for agents and contributors

*Type: reference*

Well-scoped work with acceptance criteria, so a Claude Code or Codex session can
pick one up without chat history. Each task names what it touches, what "done"
means, and whether it needs a GPU. Record outcomes as a dated entry in
`docs/HANDOFF.md` and update `docs/STATUS.md` in place; add a lesson to
`docs/DECISIONS.md` if something surprising happened.

Read `CLAUDE.md` and `AGENTS.md` first. The non-negotiables there (image
conditions AI, one gate at a time, receipts with hashes, never auto-retry a
crash, never kill GPU processes) apply to every task below.

## No GPU needed

### Ennix in the game (2026-12-20)

Open `work/ennix-grounding-20261220/Review.html` for the V25 support gate.
Compare the lead foot, trailing heel and next step on the stairs, drop and
running jump at normal and half speed. Check the coat over the knee and
the return to gait. See [the terrain guide](TERRAIN.md). Use V25
`Play-Ennix.ps1 -Previous` for V23. Keep the calibration, clips, evidence
and original rig. No production switch or artist acceptance is recorded.

For the prior pass, open `work/ennix-recovery-20261220/Review.html`. Compare the sprint
stop to the jog, the rib lift and the return to quiet breathing. V23
`Play-Ennix.ps1 -Previous` returns to V22. Verify a held video end and a
moving shot with [the recovery guide](RECOVERY.md). Retain the V22 grid,
the V18 rollback and source dependencies. Keep visual acceptance open.

The earlier `work/ennix-upper-20261220/Review.html` and its sibling `Play-Ennix.ps1`
are for V22. Use `-Previous` for V18. Check the hand passing the hip on launch and recovery,
the brief head turn on reversal, the arm swing and wrist roll at jog and full sprint.
Check the [upper-body guide](UPPER_BODY.md) before regenerating. Weapon grips, climbs,
landings and idle are separate from this unarmed locomotion pass.

The earlier `work/ennix-pivots-20261220/Review.html` and its sibling `Play-Ennix.ps1` are
for V18. Use `-Previous` for V17. Inspect the double reversal in slow motion, especially
knee clearance, the support foot and the first outgoing stride. Try hand-driven irregular
timing and slopes. Review actual Framewright shot output separately from viewer playback.
See [running turns](RUNNING_TURNS.md) for the model contract and limitations.

The earlier `work/ennix-transitions-20261220/Review.html` and its sibling `Play-Ennix.ps1`
for V17. Add `-Previous` for V15. See [ground motion](GROUND_MOTION.md).
Check the quick sprint reversal at the pivot and first outgoing step, the shoulder lead
in both directions, boot contact and the coat settling after the stop. Compare the centered
Framewright clip with the Unreal replay. Retest mid-stride input changes and slopes separately.
The older `work/animation-pilot-20261220/Play-Ennix.ps1` opens the V15 sprint on V11.
Add `-Previous` for the V11 jog-based sprint. See [sprint takes](SPRINT_TAKES.md).
Review the two recorded paths and test grabs from a hang, braking, landing, corners and uneven ground.
Judge the dedicated sprint at normal speed and inspect its hand clearance at half speed.
Check touchdown at 30 and 120 fps before generalising the 60 Hz result.
Review the relaxed wrists, walk speed and jog transitions, then test weapon grips and side steps.
The shorter neck comparison is in `work/ennix-refine-20261219/Ennix-neck.png`.
Check the idle, both head turns, the jaw and eye controls, and the long
coat on landing and at a wall. V11 uses the active climb plane and lip. Check other level contacts separately. The
current webcam path uses morphs. Inspect the eyelid edge and lip corners before considering
any switch to bone-driven gaze or speech. See [the review procedure](GAME_REVIEW.md#neck-face-and-long-coat-review).

The game review's build `work/ennix-game-20261219/game/attempt14` has his body rig measured from inside the limbs,
his hands kept off the coat, his forearms kept in the stand-in and his shirt under the coat
([GAME_REVIEW.md](GAME_REVIEW.md)). These remain:

- **The artist's pass on hands and coat.** Play it (`run_game_review.ps1 -Recipe work/ennix-game-20261219/game-review-v4.json -OutputDirectory <a new
  attempt> -ReuseFrom <attempt14> -Play`) and judge the
  hands, the forearms, the coat in attack and the Aether powers, and the idle. Accept: the artist's word; record it in
  HANDOFF.
- **Coat motion.** Built (2026-12-19, PR #61, merged): the game review's `coat` block adds chains in
  `04b-coat`, `06-unreal` builds the game's AnimDynamics coat physics with the recipe's `unreal.coat_physics` tuning,
  and `bind.upperarm_reach_cm` keeps the coat's back off the upper arms
  ([GAME_REVIEW.md](GAME_REVIEW.md#coat-motion)). `unreal.coat_physics.groups` tunes a chain group on its own. Ennix
  attempt20: no trouser through the skirt in the film's frames; the front panels at most 79 degrees from hanging (a
  jump's tuck), the side and back at most 43 outside the ledge pull-up. Left: the artist judges the coat in play
  (`work/ennix-motion-20261219/ennix-walk-jump-climb-v3.mp4`); the coat has no wall collision (the mantle, and the
  back's kick at the start of a ledge pull-up); and the installer (`CharacterInstall`) does not take the tuning yet.
  Accept: the artist passes the coat in play.
- **Walk feet.** Built (2026-12-19): `unreal.gait_style` `toe_in_r` 35 on `MM_Idle` took his right foot from 35 to
  10 degrees out on the walk and 47 to 12 standing (attempt22,
  `work/ennix-motion-20261219/ennix-walk-toe-in-v4.mp4`). Left: the artist judges the walk in play; the game's own
  hero has the same splay (32 degrees on the walk), from the same idle, and the game's installer does not take a
  gait style. Accept: the artist's word.
- **Coat back, walk speed, hair and proportions.** Built (2026-12-19, attempt25): the upper-arm cap takes the twist
  bones, so the coat's back holds no upper-arm weight within 8 cm of the centre line and no longer balloons in a jump;
  the walk key plays the blend space's walk (3 m/s, was 0.9); the hair is one black; and `reshape` gives him a 14%
  larger head, a thicker neck and shoulders that slope from the neck. Left: the artist judges all four in play; the
  game's installer does not take a reshape or a walk speed. Accept: the artist's word.
- **`shoulder_release` and twist bones.** `bind.shoulder_release_cm` (Remora's) finds the arm by names that start
  `upperarm_l` and `lowerarm_l`, so it misses the twist bones as the upper-arm cap did. Left alone, as fixing it moves
  Remora's weights unreviewed. Accept: matched as `upperarm_reach` now is, with Remora rebuilt and compared.

### Face rig follow-ups (2026-12-18)

[`rac face-rig`](FACE_RIG.md) and `rac face-live` work for Ennix. The game review road takes a face rig into The
Aether Wars ([GAME_REVIEW.md](GAME_REVIEW.md), Face rigs): bridge names for the game's face component, a 2 mm teeth
push, vertex paint kept, and `-FaceLive` from the webcam page. These remain:

- **Smirk as a control.** Done 2026-12-19: `rest_neutral` makes "Ennix signature smirk" the inverse of the neutral
  control and the neutral rest is baked ([GAME_REVIEW.md](GAME_REVIEW.md), Face rigs). It reached Unreal as
  "signature smirk" until the export stopped naming the mesh after a prefix of its morphs (the FBX import strips
  it); the game review's face pass reports a missing morph under `unknown_morphs`.
- **Outline budget.** Ennix at game weight is 73,840 solid triangles plus 63,172 of ink outline shells, 137,012 in
  all against the hero ceiling of 80,000, and the rig gate refuses it without a `tri_budget_waiver`. The artist
  chooses: a waiver, coarser or fewer shells, or an outline drawn by the game (a post-process or material pass) in
  place of shells. Accept: the rig gate passes at the hero tier with the outline the artist approves in the game.
- **Teeth without masks.** Add corrective shapes for smiles with an open jaw. From three-quarter views the upper
  canines come 7-18 mm through the lip corners (`work/ennix-face-20261218/depthsplit.py`), beyond any depth push.
  Accept: the check reaches zero, and the closed smirk and the grin look unchanged at the fixed views.
- **Eyes without masks.** At rest the eye cap shows up to 3 mm past the lid corners from the front (5 mm from the
  side), and the socket is under 1 mm behind 9% of the eye, so no depth push fits. Accept: no eye white outside the
  lids in the game's face pass, front and three-quarter.
- **Live Link.** `-FaceLive` is a review path (UDP into the play script). A shipped game would map Live Link Face's
  ARKit curves onto the OpenXR names (the page's `MAP` in `scripts/face_live/live.js`) in an Anim Blueprint.
- **Tongue camera on a real webcam.** `rac face-live … --python <GNM>` reads the tongue with GNM's landmark
  uncertainty ([FACE_RIG.md](FACE_RIG.md#tongue-camera)); it is measured on GNM's sample clips and a fake webcam only.
  Accept: on Mark's camera, tongue out and in follow within about a quarter second at sensitivity 1, and talking,
  smiling and a wide-open mouth do not set it off; if not, tune `face_tongue.FLOOR`/`RATIO` from his crops. Later,
  `tongue_up` (tip above the upper lip's inner edge) and a working LiteRT GPU path (`dxcompiler.dll` failed here).
- **Size.** Keep the rig under Framewright's 65 MiB, for example by using resized atlases, so it can be posted for
  review.

Nothing is approved until the artist has seen it in the game and tested it live.

### Pictures the stretch guard stops in models already made (2026-12-01)

`sharpen-reference` now stops a picture whose detail runs much finer one way
than the other (see [REFERENCE_PATCH.md](REFERENCE_PATCH.md#a-picture-flattened-out-of-an-angled-view)).
Measured over the registered pictures of models already made, it stops five
besides CT-04.3-B's walls, whose redraw is under way. None of them was changed.
Paths are under the Frastown run's `work/pixal/<model>/hunyuan-s41/`.

| Model | Picture | Down over across | Looks |
|---|---|---|---|
| CT-01.1-B | `slate-projection/left-donor.png` | 3.00 | slates smeared sideways |
| CT-01.1-C | `slate-projection/right-donor.png` | 2.67 | slates smeared sideways |
| CT-08.2-B | `registered-deck/deck-boards-board.png` | 3.12 | the same deck on CT-08.2-A measures 1.08 |
| CT-04.3-C | `fascia-reference/views/front.png` | 2.38 | long boards; may run one way |
| CT-07.1-A | `registered-oak/left-inner-west.png` | 0.49 | oak grain; probably runs one way |

Accept: each looked at on its model at the fixed views beside the stopped
picture, and the owner decides which are redrawn face-on. Nothing is redone
without his word.

### Close-up follow-ups (2026-11-30)

From the CT-08.1-B work (`sharpen-reference`, `detail-tiles`,
[DETAIL_LAYER.md](DETAIL_LAYER.md)). See also [close inspection](CLOSE_INSPECTION.md).

- **Class relief follow-up.** The masked bake now separates the two gains.
  Check the resulting normal map under a moving light on more mixed
  surfaces, particularly narrow trim and small islands.
- **A material boundary that follows triangles.** The oak/limestone line on
  the window's top edge wanders 2.7 mm RMS (14 mm peak to valley) because the
  label is per triangle and the triangles there are 20 mm; the mesh edge is
  straight to 1.2 mm. Projection and relief can now respect a reviewed
  per-texel cut. Finding the actual crease automatically is still open.
  Accept: the boundary cut per texel along the crease, the
  colour, the response and the relief all following it, measured the way
  `Close-Blur-20261130` measured it.
- **Tiles for more than pitted stone.** `detail-tiles` knows `pores`. Wood
  (`fibres`), cloth (`weave`) and metal have none. Accept: a generator per
  pattern with the same tests (seamless, physical, seeded), judged on a model.
- **More than one layered class.** `M_RacDetailLayer` lays one tile on one
  class. Accept: a layer per tiled class, driven by the same mask.
- **One picture on every face.** All four faces of that wall carry the same
  stone picture, mirrored on two. Accept: a registered picture per face, or a
  recorded decision that it does not matter.
- **Half the sheet is empty.** 48% of the 8192 sheet is covered on that wall
  (zero overlap, Smart Project at 66°). Accept: a packing that raises the
  share without changing the density's evenness, on new models only.
- **The response map imports twice into Unreal**, one copy flagged sRGB.
  Accept: find why (the specular extension, most likely) and either stop it or
  say in `UE5_VALIDATION.md` which copy a material must read.

### Frastown West Berth follow-ups (2026-11-23)
- **Acquire, do not script.** The kit's geometry was built by script from scene measurements. The owner wants assets to
  go through the normal route: reference image, image-conditioned geometry, then cleanup and surfacing. Start with the
  pieces a viewer stands at (gunwale, deck plates). The scripted kit gives the dimensions, pivots and sockets to hold
  the acquired pieces to. Needs a GPU for the acquisition itself. Done when a piece acquired that way passes the same
  bounds, socket and collision checks and the owner's review.
- **Unreal import of surface pass B02.** `Unreal/import_batch.py` in the kit folder follows batch 01's verified script
  and has not been run. Done when it writes `ue-import.json` with every assertion passing in UE 5.8.4.
- **Headset review.** Look for shimmer on the tread and rivet edges under head movement. The import script folds
  normal variance into roughness for this; confirm it took effect.
- **Arm's-length sharpness.** The rail is 0.66 mm a texel at 4K. Add a tiling detail-normal layer in the engine
  material and judge it at 30 cm.
- **One painter.** The kit folder still has its own copy of the painter. Point its runner at the registered stages
  (the ladder already reproduces texel for texel) and delete the copy.

### Game review road follow-ups (2026-11-07)
- **Delivered:** `scripts/run_game_review.ps1` ([GAME_REVIEW.md](GAME_REVIEW.md)): recipe to playable review in The
  Aether Wars with in-game face/body closeups, named looks, a pose sheet and before/after sheets. Remora's attempts:
  `work/remora-airship-20261106/game90/`.
- **Hand landmarks:** delivered as road step 02a (`fit_hand_landmarks.py`); Remora 18/24 and 15/24 joints inside,
  right pinky still ~1 cm out. Remaining: per-finger refinement for the pinky, and a hand closeup angle that the
  attack's crossed forearm does not hide. Done when Mark passes the hands in game.
- **Loose garments:** with heat weights Remora's tunic hem reads acceptably; revisit only if a review flags it.
- **Hair look:** delivered; Mark picked hair shading along a baked flow map, now the default `hair_look`.
- **Animations do not pass (Mark, 2026-11-07).** The motion pass shows all 20 player animations deforming without
  tearing, but Mark judged the animations in game and they do not pass. Ask him what fails (timing, poses, blends, the
  powers' Character02 hand-on-hip ending, feet) before tuning; the motion sheet is evidence, not the verdict.
- **Face:** delivered; Mark passed Remora V11's face in game (2026-11-07). The closed-lid repaint and mouth fit are
  road defaults (`auto`). The shut lid still shows the open eye's liner along its bottom
  edge, patchy where painted lash strokes cross it. The game repo's `Tools/Characters/Remora.json` and `Character02.json` still name
  `mouth-parting` (should be `mouth-parling`); fix there only with Mark's go-ahead. Expressions are subtle at the
  game's table weights; a per-face expression gain is not built.

### Surface finishing reuse after the Raider port (2026-11-06)
- **Delivered:** `rac polish-init` / `rac polish`; inspected/restored acquired
  surfaces, UV/map transport, registered guides, explicit AI handoff, material
  finishing, bounds and packed fixed-view review. The real collar replay matches
  Candidate05 byte for byte. Candidate06 ear finishing also replays exactly,
  with retained AI references and explicit guide material subsets. See `docs/POLISH_WORKFLOW.md` and
  `docs/evidence/raider-polish-pipeline-20261106.json`.
- **Second-asset evidence:** Remora has retained AI hair/face lineage, actual
  Framewright review, a reusable acquired-hair runner and a byte-identical
  local face/collar replay (`work/remora-airship-20261106/checkpoint67.json`).
  The exposed-tunic repair now runs through `rac polish`, with retained actual AI
  inputs/prompt, packed multiview review, byte-identical fresh replay and actual
  Framewright acceptance (`docs/evidence/remora-surface-canon-20261106.json`).
  [Canonical surface workflow](CHARACTER_SURFACE_WORKFLOW.md) is the entry point.
  No new generic anatomy inference is claimed by this completed second-asset proof.
- **Next reusable work:** generalize the reviewed Remora component selections
  and bounded anatomy/weight repairs without assuming its mask fits another
  character; keep the frozen local replay as the comparison authority. Keep selection and
  visual acceptance explicit. Do not treat a repaired collar as a full automatic
  character reconstruction.
- **Done when:** a second source has retained acquisition lineage, explicit
  region/camera choices, a completed AI request/response, repeated finishing
  output, and visual review under its actual consumer lighting. No production
  promotion from a successful CLI run or packed render alone. AI generation is a
  separate provider/GPU action; the deterministic finishing and checks use CPU.

### Ennix sharp-turn contact review (2026-10-23; rejected and set aside)
- **User direction:** the current Ennix character was rejected during manual
  gameplay and the user requested Character02 instead. Preserve all evidence;
  do not continue Ennix polish without a new request. The feedback does not
  identify a specific mesh, animation or gameplay defect.
- **Technical status:** correction and paired game panels are complete
  in `work/ennix-turn-contact-20261023/`. TurnV1 has <0.001 cm measured planted
  ankle excursion at both rates, positive observed sole clearance, unchanged
  path/leg lengths and 212 preserved original game files. These measurements do
  not override the user's rejection. Cooked/performance work is separate.
  Evidence: `docs/evidence/ennix-turn-20261023.json`.
- **Why:** the current idle/walk candidate clears observed terrain at 30/60 Hz,
  but its planted ankle yields up to 10.445/9.414 cm during sharp turns. Ground
  clearance and planted-foot sliding are separate acceptance gates.
- **Start with:** `docs/ENNIX_ANIMATION_POLISH.md`,
  `docs/evidence/ennix-polish-20261023.json` and the paired movies in
  `work/ennix-idle-walk-20261023/presentation/`. Human rejection is recorded in
  `work/ennix-turn-contact-20261023/manual-verdict-20261023.json`.
- **Touches:** a separate Ennix turn/transition candidate and its review profile;
  preserve Character02 assets, shared game code and default player.
- **Done when:** approved turning behavior reduces the measured plant excursion
  without introducing knee/hip jumps, ground penetration or hand/scarf clipping;
  fresh saved-asset reload and all eight actual-game cases pass at both rates,
  with four-view/moving evidence and explicit human visual acceptance. No claim
  of completion from the positive sole-gap score alone.

### 1. Export skeletons at unit root scale
- **Why:** every compiled skeleton arrives in UE with a 100x scale on the root
  and bone offsets in metres (`docs/DECISIONS.md`, "Compiled skeletons carry a
  100x root scale"). Retargeting and physics tools that write centimetres into
  that local space break; `setup_gallery_playable.py` compensates today.
- **Touches:** `scripts/blender/normalize_ue5.py`,
  `scripts/blender/bind_texture_payload.py`, `scripts/blender/rig_from_landmarks.py`
  export settings; possibly bake a 100x into data before export.
- **Done when:** a re-exported field-scout male imports into UE with root scale
  1.0 and bone offsets in centimetres (probe with a spawned
  `SkeletalMeshComponent`), `gate_rig.py` and `deform_test.py` still pass, the
  UE import verifier still reports the manifest height, and
  `setup_gallery_playable.py` measures `ancestor scale 1.0` and skips the
  compensation. Update the DECISIONS entry.

### 2. Linux and macOS drivers
- **Why:** the Blender stages are plain Python, but every driver is PowerShell.
- **Touches:** a `scripts/*.sh` twin for `compile_asset.ps1`,
  `run_rig_candidate.ps1`, `setup_ue5_project.ps1`, `verify.ps1`; `rac_env.py`
  discovery paths for Blender and Unreal on those platforms.
- **Done when:** `verify.sh` passes on a Linux runner in CI and the prop route
  compiles a mesh end to end without PowerShell.

### 3. Hand roll offsets in the gallery retarget
- **Why:** chain alignment cannot fix roll about the bone axis; the ninja's
  hands twist under the retargeted idle.
- **Touches:** `scripts/ue5/setup_gallery_playable.py`; the retargeter
  controller's `set_rotation_offset_for_retarget_pose_bone` API.
- **Done when:** a per-skeleton optional offset table (degrees per bone) is
  applied to the target retarget pose, recorded in `work/ue5-gallery-idle.json`,
  and the ninja hands read correctly in the gallery. Needs UE 5.8 headless, not a GPU.

### 4. Tests for the new scripts
- **Why:** `clamp_region_roughness.py`, `package_character_texture.py`,
  `derive_*_landmarks.py` and `rig_from_landmarks.py` have no unit coverage.
- **Touches:** `tests/`. Blender-side code can only be syntax-checked off-host
  (`scripts/check_stage_syntax.py` already does that); the pure-Python parts can
  be tested with synthetic atlases and meshes.
- **Done when:** `verify.ps1` runs at least one test per new pure-Python script
  and the tests fail on a deliberately broken mask or missing input.
- **Status (2026-09-08):** partly done. `clamp_region_roughness.py` is covered
  end to end against a synthetic atlas (`tests/test_clamp_region_roughness.py`);
  the numpy helpers of `derive_humanoid_landmarks.py` and
  `derive_mascot_landmarks.py` run under a stubbed `bpy`
  (`tests/test_landmark_helpers.py`); `package_character_texture.py` has
  argument-contract tests. `rig_from_landmarks.py` is still uncovered: every
  function takes a live Blender object, so it needs a fake-object harness.

### 5. Coherent semantic UVs for unrigged meshes
- **Why:** Smart Project produces confetti islands (783 on the cat), which caps
  texel density and puts a seam every few centimetres.
- **Touches:** `scripts/blender/semantic_uv.py` needs skin weights today; a
  landmark-region variant could use the landmark-derived skeleton from
  `rig_from_landmarks.py` to label regions before the texture stage.
- **Done when:** the cat's UV transport has under 100 islands with the head
  chart at two to three times body density, the geometry-lock gate still
  reports zero vertex motion, and the texture gate's island count passes without
  a waiver. A repaint (GPU) is a separate follow-up.

### 6. Setup script for the AI stages
- **Why:** `docs/AI_STAGES_SETUP.md` describes the studio tree by hand.
- **Touches:** a new `scripts/setup_ai_stages.ps1` that clones the two upstream
  repositories at the pinned commits, creates the two virtual environments,
  applies `patch_hy3d21_windows.py`, and downloads the weights with
  `huggingface_hub`.
- **Done when:** `workflow_doctor.ps1` reports every `hy3d21.*`, `hy3d2mv.*`
  and `hy3d2.runner_exact` line `[OK]` on a machine that started with none of
  them. Network and about 40 GiB of disk; no GPU until the first run.

## GPU needed

### 7. Second character through the whole route
- **Why:** the cat is one data point. A humanoid from an image would exercise
  the free humanoid rig on generated geometry and the Manny retarget.
- **Done when:** a new asset id has every stage through `ue5_import` passed in
  its ledger with the same receipt discipline, and the differences from the cat
  are written up in `docs/HANDOFF.md`.

### 9. The Raider's character build, for the next character
- **Why:** Mark wants the v7 route reproducible on the next test character. The new stages are already
  character-agnostic: `finish_materials.py` with `profiles/materials/character-finish.json`, `recut_labels.py`,
  `build_parts.py --clean-edges --budget-scale`, `part_uv.py`, `rigid_parts.py`, `plate_check.py`, `manny_axes.py`,
  `save_textures.py`. What still ties the build to CH-03 Raider (`scripts/revamp/raider/`):
  1. Part segmentation: done 2026-11-03 with `scripts/auto_part_map.py` and
     `profiles/segmentation/humanoid-gear.json` (Grounding DINO + SAM, both Apache-2.0), wired in as
     `build_raider.ps1 -From labels`. It scores 0.889 pixel agreement with the Raider's hand map and labels the
     Guard, Scout and Bulwark looks without changes. Open: the vocabulary has no bracer part, and a cloth wrap on a
     forearm reads as skin (see `docs/WORKFLOW_PLAYBOOK.md`, "Automatic part map"). Adding a part also means adding
     it to the downstream scripts' palettes and part sets (item 4).
  2. Measured landmarks: `refine_labels.py` hard-codes collar, belt and knee heights in the Raider's normalised
     space. Derive them from `derive_humanoid_landmarks.py` instead.
  3. Reference colours: `tone_metal.py` and `tone_skin.py` carry colours measured on the Raider's reference.
     Sample them from the reference inside each part's 2D mask.
  4. Names: about 17 scripts hard-code `raider`, `painted`, `Material.001` and `raider_body/head/hand`. Move names,
     part vocabulary, budgets and material classes into a character profile (`profiles/characters/`).
  5. One-off fixes: `fill_holes.py` (a box round the jacket's back slit), `place_head.py` and `place_hands.py`
     specifics, the face wrap and bake paths.
  6. The Unreal import and play scripts live in the git-ignored `build/v5/ue` and target the Raider's review slot.
- **Done when:** `build_character.ps1 -Profile <character>` (the Raider build, generalised) runs a second
  humanoid from its dense acquisition, reference and head/hand acquisitions through parts, paint, rig, Manny,
  finish and the UE import with no script edits, the Raider rebuilds identically from its own profile, and the
  differences are written up in `docs/HANDOFF.md`.

### 8. Higher-resolution texture paint
- **Note (2026-09-05):** a head-only second paint on the same UVs is now a
  two-command route (`scripts/blender/extract_head_transport.py`, then
  `scripts/composite_head_paint.py`). It raised head resolution tenfold on
  the Ayric body but doubled facial features on that shallow head; see
  `docs/WORKFLOW_PLAYBOOK.md`, Stage 4. A candidate for the cat, whose head
  has real sockets, remains open.
- **Why:** 19.5 texels/cm² against a 120 floor. Hunyuan3D-Paint supports 768
  and more views; each needs more VRAM.
- **Done when:** one recorded attempt at 768 or 12 views on the cat's UV
  transport, validated by the same topology gate, with its VRAM peak and
  outcome in `docs/evidence/`. Record a crash once; do not retry it.

## Conventions

- One attempt directory per run; never overwrite one.
- Every new script writes a JSON receipt with input and output SHA-256 values.
- Human gates stay human: `modeling_approval`, `production_retopology`,
  `texture_approval`, `ue5_runtime_review`, `ue5_motion_review`, `cook`. The
  full stage table with receipt schemas is in
  [PIPELINE.md](PIPELINE.md#ledger-stages).
- Prefer a versioned derivative over an in-place fix.
- Run `scripts\verify.ps1` before committing; it shares the CI test, lint,
  syntax, wheel-build and isolated installed-CLI checks. No inference is launched.
