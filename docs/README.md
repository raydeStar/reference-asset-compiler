# Documentation index

*Type: reference*

Every document under `docs/` carries a one-line `*Type: ...*` header under its
title. Reference documents describe how things work today and are corrected in
place. Logs are dated and appended, never rewritten. Experiments and
escalations are retained verbatim so nobody repeats them. Start with
[STATUS.md](STATUS.md) if you are resuming work.

## Reference

- [STATUS.md](STATUS.md) — current asset matrix, artifact paths, next gate per asset, what awaits the user.
- [GETTING_STARTED.md](GETTING_STARTED.md) — what a machine needs; fresh clone to a walkable UE5 gallery.
- [AGENT_TASKS.md](AGENT_TASKS.md) — scoped open work with acceptance criteria, split by GPU need.
- [PIPELINE.md](PIPELINE.md) — the ledger stage table, human gates, receipt schemas, and promotion rules.
- [WORKFLOW_PLAYBOOK.md](WORKFLOW_PLAYBOOK.md) — stage-by-stage commands from approved image to UE proof.
- [COMPILER.md](COMPILER.md) — what the compile, gate, production and UE import scripts do and why.
- [PROPS.md](PROPS.md) — the static-prop route and how it differs from characters.
- [AI_STAGES_SETUP.md](AI_STAGES_SETUP.md) — the studio tree the two AI stages need, measured sizes, geometry modes.
- [UE5_VALIDATION.md](UE5_VALIDATION.md) — the UE import, skeleton and runtime validation contract.
- [SCENE_TOOLS.md](SCENE_TOOLS.md) — atmosphere recipes, protected UE derivatives, portable review pages.
- [CHARACTER_HEAD_AND_NECK.md](CHARACTER_HEAD_AND_NECK.md) — source-locked head fit and repeatable neck transition.
- [CHARACTER_REBUILD.md](CHARACTER_REBUILD.md) — rebuild a rigged, groomed, painted character from frozen inputs, a recipe and a character profile; what is still tuned to the first character.
- [CHARACTER_FRONT_END.md](CHARACTER_FRONT_END.md) — from reference pictures to that frozen input bundle and recipe, step by step, each step marked CPU or GPU.
- [ENNIX_REBUILD.md](ENNIX_REBUILD.md) — Ennix's case study: each recipe's change, the reviews and the remaining gates.
- [CHARACTER_ANIMATION.md](CHARACTER_ANIMATION.md) — pose-first authoring, relaxed-idle checks, exported-clip review and rejection handling.
- [ANIMATION_WORKFLOW.md](ANIMATION_WORKFLOW.md) — open-source motion recipes, bounded edits, calibrated retargeting, round-trip exports, measurements and human review.
- [ANIMATION_REUSE.md](ANIMATION_REUSE.md) — portable profiles, complete Blender runs, clean-checkout verification and the independent Unreal contact plugin.
- [REGIONAL_CHARACTER_TEXTURES.md](REGIONAL_CHARACTER_TEXTURES.md) — rig-preserving regional UVs, independent head/clothing paint and seam-normal repair.
- [CHARACTER_SURFACE_WORKFLOW.md](CHARACTER_SURFACE_WORKFLOW.md) - canonical character finishing standard: diagnosis, registered AI paint, semantic PBR, exposed-surface checks, consumer review and replay.
- [POLISH_WORKFLOW.md](POLISH_WORKFLOW.md) - retained finishing recipes, AI handoffs, UV/map transport and packed review.
- [HARD_SURFACE_FINISH.md](HARD_SURFACE_FINISH.md) - static hard-surface parts: maps baked off the geometry, then layered paint, rust and wear.
- [EYE_DETAIL.md](EYE_DETAIL.md) - lid-margin lashes (pronounced/subtle/none presets) and eye occlusion that follow face morphs; append-only.
- [HAIR_DETAIL.md](HAIR_DETAIL.md) covers the local directional finish for static hair sculpts and the Remora and Ennix replays.
- [FACE_RIG.md](FACE_RIG.md) — facial expressions for GNM-built heads: `rac face-rig` bakes 68 OpenXR-named morphs, gaze, teeth fit and masks; `rac face-live` drives them from a webcam, locally.
- [BODY_FIT.md](BODY_FIT.md) — `rac body-fit`: check a rig's joints against a human body fitted inside the mesh, and correct the wrong ones. CPU only, any engine.
- [BODY_LIVE.md](BODY_LIVE.md) — `rac body-live`: a local page where a webcam drives a rigged character's body, hands and face, or just the face when that is all it sees; it can record a take as an animation. `rac live-finish` first repairs a neck, lips or eyes that only go wrong in motion.
- [RAIDER_POLISH_REPLAY.md](RAIDER_POLISH_REPLAY.md) - exact Raider replay and the boundary between shared stages and artistic decisions.
- [DRAWN_CHARACTER.md](DRAWN_CHARACTER.md) — one command from a front drawing to a painted character with real hands: people, cartoon people and creatures, with a talking face if you ask for one; what to look at after each step.
- [TRELLIS2.md](TRELLIS2.md) — the other scanner for drawn characters, and one picture to a painted model with a single command: when to use it, setup, licences, what is blocked and why, drafts.
- [MATCH_ARTWORK.md](MATCH_ARTWORK.md) — `rac match-artwork` fits a finished character to its drawing, paints it from that drawing, and shows artwork / before / after with self-explaining checks; face shapes, rigs and animations carried through.
- [PAINT_MATCH.md](PAINT_MATCH.md) — `rac paint-match` grades garment textures to colours measured on the authority artwork (or to another material as seen); geometry and other maps untouched.
- [GAME_WEIGHT.md](GAME_WEIGHT.md) — `rac game-weight` reduces a finished many-part character to a game budget, part by part: morphs and seams kept on the face, garments re-baked, card hair's UVs held.
- [GAME_REVIEW.md](GAME_REVIEW.md) — the paved road from a polished character GLB to a playable, closeup-checked review in the game: one recipe, one command, Remora's fixes as defaults.
- [GAME_REVIEW_FIXES.md](GAME_REVIEW_FIXES.md) — start here when a character looks wrong in the game: what you see, the setting that fixes it, how to install and undo.
- [CLOSE_INSPECTION.md](CLOSE_INSPECTION.md) — close material checks, distance renders, class relief and protected repairs.
- [REFERENCE_PATCH.md](REFERENCE_PATCH.md) — registered concept-conditioned surface repairs, UV coverage, payload cleanup and the Raider quality checkpoint.
- [DETAIL_LAYER.md](DETAIL_LAYER.md) — detail tiles for what a sheet cannot hold, the Unreal material that repeats them, and the guards around the engine runs.
- [CHARACTER_SHOWCASE.md](CHARACTER_SHOWCASE.md) — how the workshop captures and GIF (the README's until 2026-12-23) are reproduced with provenance.
- [ADAPTERS.md](ADAPTERS.md) — adapter registry policy: capabilities, not quality rankings.
- [SKELETON-COMPATIBILITY.md](SKELETON-COMPATIBILITY.md) — measured compatibility of compiled skeletons with Epic's Manny.
- [BROWSER_STUDIO_CONTRACT.md](BROWSER_STUDIO_CONTRACT.md) — what a browser studio consumes: profiles, payload, receipts, clips, and the skeleton fingerprint.
- [CLEANUP.md](CLEANUP.md) — retention and cleanup rules for large generated trees.
- [LEGACY_MIGRATION.md](LEGACY_MIGRATION.md) — what may be copied from the `${RAC_LEGACY_ROOT}` studio, and what may not.
- [PRODUCTION-READINESS.md](PRODUCTION-READINESS.md) — the end-to-end readiness measurement of 2026-08-31 and what it does not prove.
- [FROM-IMAGE.md](FROM-IMAGE.md) — the one-image-to-compiled-prop route and its recorded corrections.
- [CLAUDE_RESUME_TEXTURES.md](CLAUDE_RESUME_TEXTURES.md) — the exact agent instruction for the texture stage.

### Materials, props and scenes

- [MATERIAL_SWEEP.md](MATERIAL_SWEEP.md) — the optional finish for a painted GLB: name the real materials, then change how each answers light.
- [GLSL_STUDIES.md](GLSL_STUDIES.md) — skin, leather, cloth and metal baked together in one sweep.
- [HYBRID_FINISH.md](HYBRID_FINISH.md) — a material variation on an existing prop, reusing its paint, normal and occlusion.
- [MODULAR_SCENE_ASSETS.md](MODULAR_SCENE_ASSETS.md) — editable architecture from separately acquired pieces.

### Character parts

- [CHARACTER_HEAD_FINISH.md](CHARACTER_HEAD_FINISH.md) — a template head and its hair shell to a painted, reviewable head.
- [CHARACTER_MESH_HAIR.md](CHARACTER_MESH_HAIR.md) — hair as sculpted locks cut from a generated head.
- [CHARACTER_GARMENT_PAINT_CLEAN.md](CHARACTER_GARMENT_PAINT_CLEAN.md) — cleaning up spotty garment paint on the body surface.

### Motion

- [CHARACTER_LIBRARY_ANIMATION.md](CHARACTER_LIBRARY_ANIMATION.md) — open-library animation on a character with its own proportions and a long coat.
- [ANIMATION_RECIPE.md](ANIMATION_RECIPE.md) — one licensed clip library, bound to a character and inspected.
- [ANIMATION_INTERACTION.md](ANIMATION_INTERACTION.md) — hold one hand contact on a clip.
- [ANIMATION_SEQUENCE.md](ANIMATION_SEQUENCE.md) — one continuous clip from a planned performance.
- [MOTION_PACKAGE.md](MOTION_PACKAGE.md) — hand a set of clips to an engine with its rig, events and licence.
- [ANIMATION_CONTACT_TOOLS.md](ANIMATION_CONTACT_TOOLS.md) — idle and handoff relaxation, and measured sole contact.

These cover Ennix's locomotion. They depend on files on the review workstation, so a
clean checkout cannot rebuild him:
[SPRINT_TAKES.md](SPRINT_TAKES.md), [GROUND_MOTION.md](GROUND_MOTION.md),
[RUNNING_TURNS.md](RUNNING_TURNS.md), [UPPER_BODY.md](UPPER_BODY.md),
[RECOVERY.md](RECOVERY.md), [TERRAIN.md](TERRAIN.md).

## Logs (dated, append-only)

- [HANDOFF.md](HANDOFF.md) — the operational log: every attempt, acceptance, rejection and path since 2026-08-30.
- [INNKEEPER_FACE_STUDY.md](INNKEEPER_FACE_STUDY.md) — selected face texture correction, rejected geometry trials and remaining limits.
- [DECISIONS.md](DECISIONS.md) — accepted decisions, rejected approaches and retained lessons.
- [AYRIC_REPAIR_2026-09-06.md](AYRIC_REPAIR_2026-09-06.md) — the rig repair and bounded face work of 2026-09-06.
- [SUNSET_WORKSHOP.md](SUNSET_WORKSHOP.md) — the workshop scene study, prop jobs and demo status.
- [SUNSET_NIGHT.md](SUNSET_NIGHT.md) — the night lighting variant v026 and its evidence.
- [SUNSET_DEMO_COMPLETION.md](SUNSET_DEMO_COMPLETION.md) — the demo completion contract and its dated closure.
- [SHOWCASE_HISTORY.md](SHOWCASE_HISTORY.md) — status paragraphs and showcase notes moved out of the README.
- [ENNIX_ANIMATION_POLISH.md](ENNIX_ANIMATION_POLISH.md) — Ennix's idle and walk polish, October 2026.
- [CHARACTER_SLEEVE_REPAIR.md](CHARACTER_SLEEVE_REPAIR.md) — Character02's sleeve repair, 2026-10-12.
- [CHARACTER_POSTURE_REPAIR.md](CHARACTER_POSTURE_REPAIR.md) — Character02's baked posture pass, 2026-10-12; later retired.
- [RAIDER_SEAM_REPAIR.md](RAIDER_SEAM_REPAIR.md) — the Raider's seam repair, and when to recut equipment.

## Experiments and escalations (retained verbatim)

- [EXPERIMENT-hy3d21-female.md](EXPERIMENT-hy3d21-female.md) — Hunyuan3D-Paint 2.1 on the female; rejected on quality.
- [EXPERIMENT-retopo-ninja.md](EXPERIMENT-retopo-ninja.md) — every ninja reduction fails head review; retopology rejected.
- [DEFECTS-CLOSEUP-REVIEW.md](DEFECTS-CLOSEUP-REVIEW.md) — three close-up defects, their causes and the false starts.
- [ESCALATE-textures.md](ESCALATE-textures.md) — the texture stage escalation shared by the four 2026-08 characters.
- [ESCALATE-sunset-face.md](ESCALATE-sunset-face.md) — why paint repair could not fix the Ayric face.
- [ESCALATE-sunset-lighting.md](ESCALATE-sunset-lighting.md) — the stopped IntrinsicAnything lighting route.

## Drafts

- [BLOG_DRAFT.md](BLOG_DRAFT.md) — a write-up of the cat's route; images reference `docs/images/`.

## Releases

- [releases/portrait-studies.md](releases/portrait-studies.md), [releases/material-coverage.md](releases/material-coverage.md) and [releases/material-studies.md](releases/material-studies.md) — notes for work on `main` since v0.5.0.
- [releases/v0.1.1.md](releases/v0.1.1.md) — reliability maintenance release notes, 2026-09-11. Root `CHANGELOG.md` lists every tag.
- [releases/v0.1.2.md](releases/v0.1.2.md) — stronger evidence, safer reruns and the first compile example.
- [releases/v0.2.0.md](releases/v0.2.0.md) — the full pipeline on a 12 GB GPU.
- [releases/v0.2.1.md](releases/v0.2.1.md) — geometry about 3× faster, paint about 40 s faster, same output.
- [releases/v0.3.0.md](releases/v0.3.0.md) — large models as sharp as small ones: paint in sections, calibrated relief, hard-surface finishing.
- [releases/v0.4.0.md](releases/v0.4.0.md) — props that hold up at arm's length: Pixal3D end to end, texel-scale section bakes, 8192 sheets, the first paint's colour kept.
- [releases/v0.5.0.md](releases/v0.5.0.md) — paint by parts: label-parts and paint-parts, so one part's colour no longer bleeds onto another.
- [RAIDER_REVAMP.md](RAIDER_REVAMP.md) — rebuilding CH-03 Raider as a modular, speaking, open-source character; plan, diagnosis and progress.
- [MAINTENANCE_REVIEW_2026-09-11.md](MAINTENANCE_REVIEW_2026-09-11.md) — the accepted review mapped to implementation and verification.

## Evidence and media

- `evidence/*.json` — compact, hash-bound checkpoints per asset; treat as data, do not edit by hand.
- `images/` — the README media, with `provenance.json` beside each showcase set.
