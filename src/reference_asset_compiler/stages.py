"""Run one named pipeline stage, so a consumer binds to a name not a file path.

The installed wheel carries the ledger; the pipeline scripts live in a
checkout. A studio driving this compiler should not have to know that, nor
where a stage's script sits, nor how Blender wants its arguments. It names a
stage and reads a receipt.

Stages are a registry rather than an arbitrary path, for two reasons: a
consumer asking for a name cannot ask this compiler to execute anything else,
and the files can move without breaking anyone downstream.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .geometry_stage import (
    GeometryStageError,
    geometry_missing,
    paint_missing,
    prepare_single_view_request,
    resolve_legacy_root,
)
from .glass_colours import GlassColourError, named_colours, resolve_colour
from .material_recipes import MaterialRecipeError, named_recipes, named_tones, parse_assignment
from .human_scale import HumanScaleError, named_sizes, resolve_height
from .placed_joints import SCHEMA as PLACED_JOINTS_SCHEMA, PlacedJointsRefused, read_request as read_placed_joints, sha256
from .rebake import MESH_SUFFIXES, RebakeError, check_binding, read_reduction
from .processes import run_bounded
from .resources import checkout_root
from .pixal import pixal_missing
from .segmentation import segmentation_missing

BLENDER_ENVIRONMENT = "RAC_BLENDER"
"""Where the Blender executable is named, matching workflow_doctor."""

POWERSHELL = "powershell.exe"
"""Windows PowerShell 5.1, which the launchers are written against."""

DEFAULT_TIMEOUT_SECONDS = 3600

# How a stage's command is run: like subprocess.run, except that a timeout stops
# everything the stage started, not only the process it launched. A name of its
# own so a test can stand in for the launch.
run_command = run_bounded
"""An hour. A stage that has not finished by then is a stage to investigate."""

STAGES: dict[str, dict[str, Any]] = {
    "animation-recipe": {
        "runner": "python", "script": "scripts/anim/animation_recipe.py",
        "arguments": ("source", "output", "report"), "options": (), "output_suffix": ".json",
        "prepare": "interaction", "needs": ("blender",),
        # The recipe interaction-candidate reads, built from a licensed library GLB,
        # so a studio sends hashes and clip names rather than native files.
        "accepts": ("reference-asset-compiler.animation-recipe-request.v1",),
        "summary": "Bind one licensed library GLB as a native authority and inspect its animation recipe.",
        "produces": "reference-asset-compiler.animation-recipe-receipt.v1",
    },
    "animation-sequence": {
        "runner": "python", "script": "scripts/anim/animation_sequence.py",
        "arguments": ("source", "output", "report"), "options": (), "output_suffix": ".json",
        "prepare": "interaction", "needs": ("blender",),
        # One continuous clip from a studio's ordered plan of spans, bound as a new
        # inspected recipe so interaction-candidate can hold a contact on it.
        "accepts": ("reference-asset-compiler.animation-sequence-request.v1",),
        "summary": "Assemble a recipe's clips into one continuous clip from an ordered plan of spans; "
                   "measure every transition, export and reopen it.",
        "produces": "reference-asset-compiler.animation-sequence-receipt.v1",
    },
    "interaction-candidate": {
        "runner": "python", "script": "scripts/anim/interaction_candidate.py",
        "arguments": ("source", "output", "report"), "options": (), "output_suffix": ".glb",
        "prepare": "interaction", "needs": ("blender",),
        # A studio checks this before it writes a request: a compiler that accepts
        # another version is a version skew, not a stage to run anyway.
        "accepts": ("reference-asset-compiler.interaction-request.v1",),
        "summary": "Hold one effector on a calibrated anchor between two declared events; export, reopen and measure it.",
        "produces": "reference-asset-compiler.interaction-receipt.v1",
    },
    "motion-package": {
        "runner": "python", "script": "scripts/anim/motion_package_stage.py",
        "arguments": ("source", "output", "report"), "options": (), "output_suffix": "",
        "prepare": "interaction", "needs": ("blender",),
        # One interaction candidate, bound by its receipt's hash, packaged for a game
        # engine as framewright.motion-package/1. The output is a folder.
        "accepts": ("reference-asset-compiler.motion-package-request.v1",),
        "summary": "Package one interaction candidate for a game engine: a rest-pose rig FBX, the clip as FBX and GLB, "
                   "exact events, the contact and its weight curve, path-free receipts.",
        "produces": "reference-asset-compiler.motion-package-receipt.v1",
    },
    "repack-surface": {
        "runner": "python", "script": "scripts/repack_surface.py",
        "arguments": ("source", "output", "report"), "options": ("textures",), "output_suffix": ".glb",
        "summary": "Isolate an acquired primitive's UV atlas and transport its PBR maps, weights and morphs.",
        "produces": "reference-asset-compiler.repack-surface.v1",
    },
    "polish-review": {
        "runner": "blender", "script": "scripts/blender/review_polished_asset.py",
        "arguments": ("source", "output", "report"), "options": ("textures",), "output_suffix": ".blend",
        "needs": ("blender",),
        "summary": "Render four views, moving light and explicit poses; pack and reopen a review-native copy.",
        "produces": "reference-asset-compiler.polish-review.v1",
    },
    "inspect-surface": {
        "runner": "python", "script": "scripts/inspect_surface.py",
        "arguments": ("source", "output", "report"), "options": ("textures",), "output_suffix": ".json",
        "summary": "Inspect UVs and boundaries. With --textures, check named close-ups for material and projection faults.",
        "produces": "reference-asset-compiler.surface-inspection.v1",
    },
    "repair-bounds": {
        "runner": "python", "script": "scripts/repair_position_bounds.py",
        "arguments": ("source", "output", "report"), "options": (), "output_suffix": ".glb",
        "summary": "Compute valid POSITION min/max while retaining every binary payload byte.",
        "produces": "reference-asset-compiler.position-bounds.v1",
    },
    "restore-surface": {
        "runner": "python", "script": "scripts/restore_acquired_surface.py",
        "arguments": ("source", "output", "report"), "options": ("textures",), "output_suffix": ".glb",
        "summary": "Close a reviewed hole with explicitly selected acquired triangles and inherited skin data.",
        "produces": "reference-asset-compiler.restore-surface.v1",
    },
    "capture-reference": {
        "runner": "python", "script": "scripts/capture_reference_guides.py",
        "arguments": ("source", "output", "report"), "options": ("textures",), "output_suffix": ".json",
        "summary": "Capture deterministic mesh-local color, clay and visibility guides for AI reference editing.",
        "produces": "reference-asset-compiler.reference-guides.v1",
    },
    "reference-patch": {
        "runner": "python",
        "script": "scripts/project_reference_patch.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Project registered reference repairs onto scoped material regions, preserving geometry and rig data.",
        "produces": "reference-asset-compiler.reference-patch.v1",
    },
    "sharpen-reference": {
        "runner": "python",
        "script": "scripts/sharpen_reference.py",
        "arguments": ("source", "output", "report"),
        "options": ("torch_python", "detail_runs_one_way", "detail_region"),
        "prepare": "sharpen-reference",
        "needs": ("paint-stack",),
        # A registered picture that is a crop of the reference is a few hundred
        # pixels laid over metres: CT-08.1-B's limestone was 1440 pixels over
        # 3.5 m on a sheet with 843 a metre, and read as soft dunes at arm's
        # length. This enlarges the picture four times with the RealESRGAN
        # weights the painter already ships, in the painter's Python, and puts
        # the picture's own tone back, because the upscaler moves colour. A
        # picture whose detail runs much finer one way than the other (a wall
        # flattened out of an angled view, as CT-04.3-B's were) is stopped
        # before the GPU is asked for, unless the material runs that way.
        "output_suffix": ".png",
        "timeout": 1200,
        "summary": "Enlarge a registered picture four times before reference-patch projects it, with its own tone "
                   "put back: the same marks, cut instead of smudged. About 20 seconds and 3 GiB of card.",
        "produces": "reference-asset-compiler.sharpened-reference.v1",
        "estimate": {"unit": "picture", "minutes": 0.4, "free_vram_mib": 4096},
    },
    "detail-tiles": {
        "runner": "python",
        "script": "scripts/detail_tiles.py",
        "arguments": ("source", "output", "report"),
        "options": ("resolution", "seed"),
        "prepare": "detail-tiles",
        # An 8192 sheet over a wall is about a millimetre a texel, and a pore is
        # smaller than that. The finest layer is a tile the engine repeats by
        # world position, made here from the surface profile material-sweep
        # reads. The source is that profile; the output is a manifest with the
        # tiles in a folder beside it.
        "output_suffix": ".json",
        "summary": "Make seamless detail tiles (height, normal, roughness; 4096 pixels a metre) for the surface "
                   "classes of a profile whose fine pattern a sheet cannot hold, for the engine's material to repeat.",
        "produces": "reference-asset-compiler.detail-tiles.v1",
    },
    "hair-detail": {
        "runner": "python",
        "prepare": "hair-detail",
        "script": "scripts/hair_detail.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Bake directional hair maps and trace sparse flyaways on an acquired static portrait.",
        "produces": "reference-asset-compiler.hair-detail.v1",
    },
    "eye-detail": {
        "runner": "python",
        "script": "scripts/eye_detail.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Append lid-margin lash cards and an eye-occlusion shell that follow the head's morphs, changing nothing else.",
        "produces": "reference-asset-compiler.eye-detail.v1",
    },
    "prune-payload": {
        "runner": "python",
        "script": "scripts/prune_glb_payload.py",
        "arguments": ("source", "output", "report"),
        "options": (),
        "output_suffix": ".glb",
        "summary": "Discard replaced material images without re-encoding reachable geometry or textures.",
        "produces": "rac.glb-payload-prune.v1",
    },
    "hybrid-finish": {
        "runner": "python",
        "script": "scripts/hybrid_finish.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Layer metre-scaled wear on an acquired prop, reusing its baked geometry and AO.",
        "produces": "reference-asset-compiler.hybrid-finish.v1",
    },
    "material-sweep": {
        "runner": "python",
        "script": "scripts/material_sweep.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Finish a painted GLB from assigned material classes, preserving original geometry, rig and colour.",
        "produces": "reference-asset-compiler.material-sweep.v1",
    },
    "bake-surface-maps": {
        "runner": "blender",
        "script": "scripts/blender/bake_surface_maps.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "needs": ("blender",),
        "output_suffix": ".npz",
        "summary": "Bake position, facing, occlusion, edge and class maps off a part's own geometry, for a painter to read.",
        "produces": "rac.surface-maps.v1",
    },
    "hard-surface-finish": {
        "runner": "python",
        "script": "scripts/hard_surface_finish.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "output_suffix": ".glb",
        "summary": "Paint a hard-surface part from its baked maps: metal, primer, paint, rust and wear that follow the geometry.",
        "produces": "rac.hard-surface-finish.v1",
    },
    "adopt-mesh": {
        "runner": "blender",
        "script": "scripts/blender/adopt_reviewed_mesh.py",
        "arguments": ("source", "output", "report"),
        "options": ("require_uvs",),
        "prepare": "adopt-mesh",
        "needs": ("blender",),
        # A .blend for the same reason staging writes one: the reduction stage
        # opens a .blend and insists on exactly one mesh object, and glTF is
        # transport that may split shared vertices at face-corner normals.
        "output_suffix": ".blend",
        "summary": "Take a reviewed transport mesh into a .blend a reduction can open, changing nothing.",
        "produces": "reference-asset-compiler.adopted-mesh.v1",
    },
    "assign-surfaces": {
        "runner": "blender",
        "script": "scripts/blender/assign_material_recipes.py",
        "arguments": ("source", "output", "report"),
        "options": ("assign", "minimum_share"),
        "prepare": "assign-surfaces",
        "summary": "Give the parts a painter painted the kind of surface they are supposed to be.",
        "produces": "reference-asset-compiler.material-recipes.v1",
    },
    "survey-surfaces": {
        "runner": "blender",
        "script": "scripts/blender/survey_surfaces.py",
        "arguments": ("source", "output", "report"),
        "options": ("minimum_share",),
        "prepare": "survey-surfaces",
        # A survey, not a model: what comes out is the description a proposal
        # gets made against.
        "output_suffix": ".json",
        "summary": "Say what a model is made of, part by part, in the words used to change it.",
        "produces": "reference-asset-compiler.surface-survey.v1",
    },
    "bake-detail": {
        "runner": "blender",
        "script": "scripts/blender/bake_derived_maps.py",
        "arguments": ("source", "output", "report"),
        "options": ("resolution", "samples", "distance", "edge_wear", "relief_from_paint", "relief_tilt",
                    "no_occlusion", "textures"),
        "prepare": "bake-detail",
        "needs": ("blender",),
        "summary": "Bake occlusion and curvature. With --textures and --relief-tilt, calibrate each surface class separately.",
        "produces": "reference-asset-compiler.derived-maps.v1",
    },
    "bake-shape": {
        "runner": "blender",
        "script": "scripts/blender/bake_dense_shape.py",
        "arguments": ("source", "output", "report"),
        "options": ("dense", "cage", "fallback_cages", "max_ray"),
        "prepare": "bake-shape",
        "needs": ("blender",),
        # After paint and bake-detail, onto the game mesh's own UVs: the dense
        # mesh a generator made (Pixal3D's million triangles) gives the normal
        # map its bolts, seams and bevels, under the paint's relief.
        "summary": "Bake a dense mesh's shape onto a painted game mesh's normal map, under its relief.",
        "produces": "reference-asset-compiler.dense-shape.v1",
    },
    "cull-unseen": {
        "runner": "blender",
        "script": "scripts/blender/cull_unseen_faces.py",
        "arguments": ("source", "output", "report"),
        "options": ("directions", "most", "largest_part", "ignore_transparency"),
        "prepare": "cull-unseen",
        "needs": ("blender",),
        "summary": "Delete the faces nothing outside the model can see.",
        "produces": "reference-asset-compiler.culled-faces.v1",
    },
    "compress-textures": {
        "runner": "python",
        "script": "scripts/compress_textures.py",
        "arguments": ("source", "output", "report"),
        "options": ("colour_size", "data_size", "quality", "texture_format"),
        "prepare": "compress-textures",
        # No Blender and no GPU: it reads image bytes and writes image bytes,
        # and the file is rewritten chunk by chunk around them.
        "summary": "Re-encode a model's textures, without touching anything else about it.",
        "produces": "reference-asset-compiler.compressed-textures.v1",
    },
    "browser-payload": {
        "runner": "blender",
        "script": "scripts/blender/export_browser_payload.py",
        "arguments": ("source", "output", "report"),
        "options": ("textures",),
        "summary": "Export the staged asset as a self-contained browser GLB, +Y up and metric.",
        "produces": "reference-asset-compiler.browser-payload.v1",
    },
    "geometry": {
        "runner": "powershell",
        "script": "scripts/run_hy3d_geometry.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("asset_name", "seed", "steps", "octree_resolution", "chunks"),
        "prepare": "geometry",
        "needs": ("studio-tree",),
        "summary": "Turn one reference image into a candidate mesh with Hunyuan3D. Needs a GPU.",
        "produces": "reference-asset-compiler.geometry-candidate.v1",
    },
    "stage-mesh": {
        "runner": "blender",
        "script": "scripts/blender/stage_generated_mesh.py",
        "arguments": ("source", "output", "report"),
        "options": ("size", "size_adjust"),
        "prepare": "staged-mesh",
        "needs": ("blender",),
        # A .blend, not transport: the reduction stage opens one and is right
        # to insist, because glTF may split shared vertices at face-corner
        # normals and is not an editable topology authority.
        "output_suffix": ".blend",
        "summary": "Give a generated mesh its real size, as a .blend a reviewed stage can open.",
        "produces": "reference-asset-compiler.staged-mesh.v1",
    },
    "reduce-mesh": {
        "runner": "powershell",
        "script": "scripts/run_feature_qem_reduction.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("triangle_budget", "weight_factor", "maximum_p99_m", "maximum_max_m",
                    "runtime_derivative", "asset_name", "role", "asset_notes"),
        "prepare": "reduction",
        "needs": ("blender",),
        "summary": "Collapse a staged mesh to a runtime budget, and measure what that cost.",
        "produces": "reference-asset-compiler.production-retopology-candidate.v1",
    },
    "rebake-maps": {
        "runner": "python",
        "script": "scripts/rebake_maps.py",
        "arguments": ("source", "output", "report"),
        "options": ("dense", "reduction_report", "appearance_reference", "reference_views",
                    "uv_layout", "normal_resolution", "samples", "resolution", "threads",
                    "no_climb"),
        "prepare": "rebake-maps",
        "needs": ("blender",),
        # Chained after reduce-mesh on anything painted before it was reduced.
        # The reduction moved the UVs with the collapse and the paint slid; this
        # bakes it back from the dense original, then judges the result by its
        # fixed views, because surface deviation cannot see paint. CPU only.
        "summary": "Re-bake a reduced painted mesh's maps from its dense original, and hold it "
                   "to the original's fixed views, climbing the budget ladder if it fails.",
        "produces": "reference-asset-compiler.rebake-maps.v1",
    },
    "rig": {
        "runner": "powershell",
        "script": "scripts/run_rig_stage.ps1",
        "arguments": ("source", "output", "report"),
        # Joints a person placed, laid over the joints of the rig being
        # corrected. A studio checks "accepts" before it offers to move one.
        "options": ("joints",),
        "accepts": (PLACED_JOINTS_SCHEMA,),
        "prepare": "rig",
        "needs": ("blender",),
        # The portable landmark route against ue5_manny_browser only. Auto-Rig
        # Pro needs a licence and reviewed hand landmarks, and non-humanoids
        # need reviewed guides; neither belongs behind a one-call stage.
        "summary": "Rig a prepared humanoid to the UE5 Manny browser skeleton, gate it, and render its pose suite.",
        "produces": "reference-asset-compiler.rig-candidate.v1",
    },
    "remesh": {
        "runner": "powershell",
        "script": "scripts/run_voxel_qem_reduction.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("triangle_budget", "target_triangles", "voxel_resolution",
                    "smooth_iterations", "smooth_lambda", "preserve_components",
                    "asset_name", "role", "asset_notes"),
        "prepare": "remesh",
        "needs": ("blender",),
        "summary": "Rebuild a generated surface on a uniform grid, then collapse it to a runtime budget.",
        "produces": "reference-asset-compiler.production-retopology-candidate.v1",
    },
    "uv-unwrap": {
        "runner": "powershell",
        "script": "scripts/run_texture_uv_prep.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("allow_triangulated_glb",),
        "prepare": "uv-unwrap",
        "needs": ("blender",),
        "output_suffix": ".obj",
        "summary": "Unfold a mesh onto a map, moving no vertex, so it can be painted.",
        "produces": "reference-asset-compiler.texture-uv-transport.v1",
    },
    "glass": {
        "runner": "blender",
        "script": "scripts/blender/assign_transparent_material.py",
        "arguments": ("source", "output", "report"),
        "options": ("colour", "transmission", "minimum_share"),
        "prepare": "glass",
        "summary": "Give the faces painted a named colour a material that transmits.",
        "produces": "reference-asset-compiler.transparent-material.v1",
    },
    "review-views": {
        "runner": "powershell",
        "script": "scripts/run_review_views.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("resolution",),
        "prepare": "review-views",
        "needs": ("blender",),
        # A directory, not a file: the evidence is four views in two passes,
        # and a consumer naming one of them would be choosing which side of
        # the asset counted.
        "output_suffix": "",
        "summary": "Render the fixed views a person judges a derivative by, and list them with their hashes.",
        "produces": "reference-asset-compiler.review-views.v1",
    },
    "texture": {
        "runner": "powershell",
        "script": "scripts/run_hy3d21_texture.ps1",
        "arguments": ("source", "output", "report"),
        "options": ("reference", "views", "resolution", "atlas"),
        "prepare": "texture",
        "needs": ("paint-stack",),
        # The painter's own teardown can fault after it has written everything
        # and passed its geometry and UV gate. The launcher says so in as many
        # words -- process health is separate from whether the paint is sound --
        # so what this stage produced is the verdict, not how its runner died.
        "verdict": "produced",
        "summary": "Paint a UV-mapped mesh from its reference image. With --atlas (the studio painter) it needs "
                   "10.5 GiB free, a 12 GB card, at any sheet up to 8192; without, 21 GiB.",
        "produces": "reference-asset-compiler.paint-validation.v1",
    },
    "paint-head": {
        "runner": "python",
        "script": "scripts/paint_head_detail.py",
        "arguments": ("source", "output", "report"),
        "options": ("reference", "views", "resolution", "atlas", "head_from", "head_end", "feather",
                    "roughness_floor", "metallic"),
        "prepare": "paint-head",
        "needs": ("paint-stack",),
        # A full-body paint gives a face ninety pixels of each view. This cuts
        # the head out, paints it alone with the reference cropped to match,
        # and lays it back over the body's atlas -- same UVs, so it lands where
        # the first paint did. No Blender: the mesh is read from the GLB.
        "summary": "Paint the head again on its own, at head scale, and lay it over the body's paint. "
                   "Needs 10.5 GiB free, a 12 GB card.",
        "produces": "reference-asset-compiler.head-detail-paint.v1",
    },
    "paint-sections": {
        "runner": "python",
        "script": "scripts/paint_sections.py",
        "arguments": ("source", "output", "report"),
        "options": ("reference", "views", "resolution", "atlas", "section", "overlap", "context",
                    "keep_colour", "keep_tone", "min_length", "max_sections", "min_free_vram",
                    "reuse_sections", "focus_faces", "bake_scale", "inpaint_reach", "separate_runs", "no_upscale",
                    "skip_views"),
        # A section took about 2.5 minutes at 4096 and 3.5 at 8192, and the
        # finer cut paints up to 48: the hour every other stage gets killed the
        # skiff's pass at section 20 of 32. Four hours, as Framewright already
        # passes. One painter run with the near-mesh fill is about a minute a section.
        "timeout": 14400,
        "prepare": "paint-sections",
        "needs": ("paint-stack",),
        # The painter sees a whole model in 768 pixels whatever its size, so a
        # 45 cm fitting gets 0.6 mm of surface a painted pixel and a 2.2 m skiff
        # 3 mm. This cuts a large model into sections of about half a metre,
        # paints each alone with the reference cropped to match, and lays them
        # back over the first paint on the same UVs, the first paint's tone kept.
        # A model under the minimum length is passed through unchanged.
        "summary": "Paint a large model again in sections of about half a metre and lay them over "
                   "its first paint. One painter run for every section; needs 10.5 GiB free, a 12 GB card.",
        "produces": "reference-asset-compiler.section-detail-paint.v1",
        # Measured on an RTX 4090: on 2026-11-24 six mast sections in 11.6
        # minutes and forty-five skiff sections at about two and a half each,
        # one painter run a section; on 2026-11-26 the WK-04.1 stair's 33 in 42
        # minutes, one run for them all on an idle machine (a busy CPU adds
        # about 35 s a section). A consumer quotes a cost from this, not from a guess.
        "estimate": {"unit": "section", "minutes": 1.5, "free_vram_mib": 10752},
    },
    "check-socket-layout": {
        "runner": "python",
        "script": "scripts/check_socket_layout.py",
        "arguments": ("source", "output", "report"),
        "output_suffix": ".png",
        "summary": "Compare marked socket heights with their assembly dimensions before acquiring or painting a part.",
        "produces": "reference-asset-compiler.socket-layout.v1",
    },
    "pixal-geometry": {
        "runner": "python",
        "script": "scripts/run_pixal_geometry.py",
        "arguments": ("source", "output", "report"),
        "options": ("size", "size_adjust", "size_m", "size_is", "seed", "pixal_resolution", "vertex_target",
                    "up", "flip", "topology", "game_export", "geometry", "mounts", "check_outline"),
        "prepare": "pixal-geometry",
        "needs": ("blender", "pixal"),
        # The prop route the owner chose on 24 November: Pixal3D keeps rivets,
        # straps and seams as geometry. One picture in; the game mesh (a .blend
        # for uv-unwrap) and beside it the dense mesh for bake-shape, both from
        # one generation and levelled by one transform at their real size.
        "output_suffix": ".blend",
        "timeout": 3600,
        "summary": "Turn one picture into a levelled game mesh and dense mesh with Pixal3D (a Linux "
                   "environment; WSL on Windows). About 3 minutes and 9 GiB free.",
        "produces": "reference-asset-compiler.pixal-geometry.v1",
        # Measured on an RTX 4090 on 2026-11-24: 157 s, 7.7 GiB allocated and
        # 8.5 GiB reserved at --pixal-resolution 1024.
        "estimate": {"unit": "seed", "minutes": 3, "free_vram_mib": 9216},
    },
    "project-reference": {
        "runner": "python",
        "script": "scripts/project_reference.py",
        "arguments": ("source", "output", "report"),
        "options": ("geometry", "reference", "minimum_fit"),
        "prepare": "project-reference",
        "needs": ("blender",),
        # The painter smooths fine wear away (the WK-04.3 landing kept none of
        # its scratches through 21 sections at 8192), but Pixal3D builds its mesh
        # in the picture's camera, so the picture itself is laid on the faces it
        # shows and the paint kept for the rest. Only the picture the geometry
        # was made from: a revised one doubled every bolt by 2 cm.
        "timeout": 3600,
        "summary": "Lay the reference picture onto the faces of a Pixal3D model it shows, over the paint: the "
                   "picture's own scratches and colour. The geometry must be made from the same picture.",
        "produces": "reference-asset-compiler.reference-projection.v1",
    },
    "label-parts": {
        "runner": "python",
        "script": "scripts/label_parts.py",
        "arguments": ("source", "output", "report"),
        "options": ("vocab", "reference", "torch_python", "detector", "sam"),
        "prepare": "label-parts",
        "needs": ("blender", "segmentation"),
        # The labelling paint-parts paints by: one part index a face, and the
        # same parts in the reference picture. 24 renders with the face under
        # every pixel, Grounding DINO and SAM in a torch Python, votes carried
        # onto the faces, and fixed views in part colours for a person to check.
        "output_suffix": ".npz",
        "timeout": 7200,
        "summary": "Find a painted model's parts face by face, and in its reference, from a vocabulary of "
                   "parts. Renders, a detector and SAM; needs a GPU for a few minutes.",
        "produces": "reference-asset-compiler.part-labels.v1",
    },
    "paint-parts": {
        "runner": "python",
        "script": "scripts/paint_parts.py",
        "arguments": ("source", "output", "report"),
        "options": ("parts", "reference", "views", "resolution", "atlas", "together", "surface",
                    "reuse_parts", "min_free_vram", "inpaint_reach", "separate_runs", "no_upscale"),
        "timeout": 7200,
        "prepare": "paint-parts",
        "needs": ("paint-stack",),
        # Painted whole, a model's parts bleed: the skiff's fin red landed on
        # the strut holding it. This paints each part alone, from the reference
        # with the other parts masked out, and lays each on its own faces, the
        # colour changing at the edge where parts meet. paint-sections goes on
        # top afterwards, its finished sections reused.
        "summary": "Paint a model again part by part, each from the reference with the other parts masked "
                   "out, and lay each on its own faces. One painter run for every piece; needs 10.5 GiB free, "
                   "a 12 GB card.",
        "produces": "reference-asset-compiler.part-paint.v1",
        # Measured on an RTX 4090: on 2026-11-24 the skiff's hull (2.2 m) in
        # 3.4 minutes, its seat in 3.2 and both fins together in 2.6, one painter
        # run a piece; on 2026-11-26 the PR-02.3 counter's four pieces in 5.9
        # minutes together (60-91 s each on the card), one run for them all.
        "estimate": {"unit": "piece", "minutes": 1.5, "free_vram_mib": 10752},
    },
}


class StageError(ValueError):
    """A stage cannot be run, and nothing is half-run in its place."""


def describe_stages(repo_root: Path | None = None, blender: str | None = None,
                    legacy_root: Path | None = None) -> dict[str, Any]:
    """What can be run here, and what is missing if it cannot.

    A consumer calls this before queueing work, so that a missing tool is a
    refusal with a reason rather than a job that fails an hour later.
    """
    root = repo_root or checkout_root()
    runner = resolve_blender(blender, required=False)
    legacy = resolve_legacy_root(legacy_root, required=False)
    stages = []
    for name, stage in sorted(STAGES.items()):
        script = (root / stage["script"]) if root else None
        missing = []
        if root is None:
            missing.append("checkout")
        elif script is None or not script.is_file():
            missing.append("script")
        # A Blender-run stage needs Blender by definition. Stages say what they
        # need *beyond* their runner -- reduce-mesh runs a PowerShell launcher
        # that drives Blender itself, and geometry needs weights instead.
        needs = set(stage.get("needs", ()))
        if stage["runner"] == "blender":
            needs.add("blender")
        if "blender" in needs and runner is None:
            missing.append("blender")
        if "studio-tree" in needs:
            # The weights and their environment are a separate install from
            # this checkout, and most machines running the studio have neither.
            missing += [item for item in geometry_missing(root, legacy) if item not in missing]
        if "paint-stack" in needs:
            # A second install again: painting has its own environment, its own
            # upstream checkout and its own weights, and a machine that can
            # generate geometry often cannot paint it.
            missing += [item for item in paint_missing(legacy) if item not in missing]
        if "pixal" in needs:
            # Pixal3D runs in its own Linux environment, WSL on Windows.
            missing += [item for item in pixal_missing() if item not in missing]
        if "segmentation" in needs:
            # A third: the part labeller's detector and SAM run in a Python
            # with torch, which this compiler's own environment does not carry.
            missing += [item for item in segmentation_missing() if item not in missing]
        described = {
            "stage": name,
            "runner": stage["runner"],
            "summary": stage["summary"],
            "produces": stage["produces"],
            "arguments": list(stage["arguments"]),
            "options": list(stage.get("options", ())),
            "available": not missing,
            "missing": missing,
            # What this stage writes. A consumer chaining stages has to name
            # the file before the stage runs, and a staged mesh is a .blend
            # where everything else is a .glb.
            "output_suffix": stage.get("output_suffix", ".glb"),
            # How long run-stage waits before abandoning it, unless told otherwise.
            "timeout_seconds": int(stage.get("timeout", DEFAULT_TIMEOUT_SECONDS)),
        }
        if "accepts" in stage:
            described["accepts"] = list(stage["accepts"])
        if "estimate" in stage:
            # How long one unit of the stage's work takes, where that varies by
            # model: a consumer multiplies it out rather than hard-coding it.
            described["estimate"] = dict(stage["estimate"])
        if "assign" in stage.get("options", ()) and root is not None:
            # The surfaces a caller may ask for, offered from the one table the
            # stage itself applies, so nobody is ever choosing from a stale list.
            try:
                described["surfaces"] = named_recipes(root)
                described["tones"] = named_tones(root)
            except MaterialRecipeError:
                described["surfaces"] = []
        if "colour" in stage.get("options", ()) and root is not None:
            # Offered from the one table the stage itself reads, so a consumer
            # presenting these choices is never presenting a stale list.
            try:
                described["colours"] = named_colours(root)
            except GlassColourError:
                described["colours"] = []
        if "size" in stage.get("options", ()):
            # The vocabulary belongs here, with the table that turns a landmark
            # into metres. A consumer offering these as choices reads them;
            # keeping its own copy would be two lists to maintain and one day
            # two different answers.
            described["sizes"] = named_sizes()
        stages.append(described)
    return {
        "ok": True,
        "checkout": str(root) if root else None,
        "blender": runner,
        "legacy_root": str(legacy) if legacy else None,
        "stages": stages,
    }


def resolve_blender(blender: str | None, required: bool = True) -> str | None:
    """The Blender to run, named explicitly or through the environment.

    No filesystem hunting: a guessed executable is a different Blender than the
    one an asset was gated with, and that difference is invisible in a receipt.
    """
    candidate = blender or os.environ.get(BLENDER_ENVIRONMENT)
    if candidate and Path(candidate).is_file():
        return str(Path(candidate))
    if not required:
        return None
    raise StageError(
        "This stage needs Blender. Pass --blender or set {0} to its executable.".format(
            BLENDER_ENVIRONMENT))


def run_stage(
    stage_name: str,
    source: Path,
    output: Path,
    report: Path,
    repo_root: Path | None = None,
    blender: str | None = None,
    timeout: int | None = None,
    textures: Path | None = None,
    legacy_root: Path | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run one stage to completion and return what it produced."""
    stage = STAGES.get(stage_name)
    if stage is None:
        raise StageError("Unknown stage {0}. Known stages: {1}".format(
            stage_name, ", ".join(sorted(STAGES))))

    if timeout is None:
        timeout = int(stage.get("timeout", DEFAULT_TIMEOUT_SECONDS))
    root = repo_root or checkout_root()
    if root is None:
        raise StageError(
            "Running a stage needs the pipeline scripts: pass --repo-root pointing to a "
            "Reference Asset Compiler checkout.")
    script = root / stage["script"]
    if not script.is_file():
        raise StageError("This checkout has no {0}.".format(stage["script"]))
    if not Path(source).is_file():
        raise StageError("The stage source does not exist: {0}".format(source))

    arguments = [
        str(Path(source).resolve()), str(Path(output).resolve()), str(Path(report).resolve()),
    ]
    if textures is not None:
        if "textures" not in stage.get("options", ()):
            raise StageError("Stage {0} takes no texture manifest.".format(stage_name))
        if not Path(textures).is_file():
            raise StageError("The named texture manifest does not exist: {0}".format(textures))
        arguments += ["--textures", str(Path(textures).resolve())]
    # A stage that needs more than the three paths prepares it here. Nothing a
    # prepare step does touches hardware: it writes what a launcher insists on
    # and works out what a caller asked for, so a run that could never have
    # been accepted is refused before anything is queued.
    context: dict[str, Any] = {}
    prepare = stage.get("prepare")
    if prepare == "hair-detail":
        if textures is None:
            raise StageError("hair-detail requires a bound recipe via --textures")
        executable = resolve_blender(blender)
        context = {"arguments": ["--blender", executable], "payload": {"blender": executable}}
    elif prepare == "interaction":
        # The stage runs Blender itself (to bind, inspect, export or reopen); it is told which.
        executable = resolve_blender(blender)
        context = {"arguments": ["--blender", executable], "payload": {"blender": executable}}
    elif prepare == "compress-textures":
        context = prepare_compress_textures(options or {})
    elif prepare == "cull-unseen":
        context = prepare_cull_unseen(options or {})
    elif prepare == "bake-shape":
        context = prepare_bake_shape(options or {})
    elif prepare == "bake-detail":
        context = prepare_bake_detail(options or {})
    elif prepare == "survey-surfaces":
        context = prepare_survey_surfaces(options or {})
    elif prepare == "assign-surfaces":
        context = prepare_assign_surfaces(root, options or {})
    elif prepare == "adopt-mesh":
        context = prepare_adopt_mesh(options or {})
    elif prepare == "geometry":
        context = prepare_geometry(Path(source), root, legacy_root, options or {})
    elif prepare == "staged-mesh":
        context = prepare_staged_mesh(options or {})
    elif prepare == "reduction":
        context = prepare_reduction(
            Path(source), Path(output), options or {}, resolve_blender(blender, required=False))
    elif prepare == "rebake-maps":
        context = prepare_rebake_maps(Path(source), Path(output), options or {},
                                      resolve_blender(blender))
    elif prepare == "rig":
        context = prepare_rig(Path(source), Path(output), resolve_blender(blender, required=False), options or {})
    elif prepare == "remesh":
        context = prepare_remesh(
            Path(source), Path(output), options or {}, resolve_blender(blender, required=False))
    elif prepare == "review-views":
        context = prepare_review_views(
            Path(source), Path(output), options or {}, resolve_blender(blender, required=False))
    elif prepare == "glass":
        context = prepare_glass(root, options or {})
    elif prepare == "uv-unwrap":
        context = prepare_uv_unwrap(
            Path(source), Path(output), options or {}, resolve_blender(blender, required=False))
    elif prepare == "texture":
        context = prepare_texture(
            Path(source), Path(output), options or {}, resolve_legacy_root(legacy_root))
    elif prepare == "paint-head":
        context = prepare_paint_head(options or {}, resolve_legacy_root(legacy_root))
    elif prepare == "paint-sections":
        context = prepare_paint_sections(options or {}, resolve_legacy_root(legacy_root))
    elif prepare == "pixal-geometry":
        context = prepare_pixal_geometry(options or {}, resolve_blender(blender),
                                         resolve_legacy_root(legacy_root, required=False))
    elif prepare == "label-parts":
        context = prepare_label_parts(root, options or {}, resolve_blender(blender))
    elif prepare == "sharpen-reference":
        context = prepare_sharpen_reference(options or {}, resolve_legacy_root(legacy_root))
    elif prepare == "detail-tiles":
        context = prepare_detail_tiles(options or {})
    elif prepare == "project-reference":
        context = prepare_project_reference(options or {}, resolve_blender(blender))
    elif prepare == "paint-parts":
        context = prepare_paint_parts(options or {}, resolve_legacy_root(legacy_root))
    extra = [str(item) for item in context.get("arguments", ())]

    if stage["runner"] == "blender":
        runner = resolve_blender(blender)
        # Blender's own argument convention: its flags, then the script, then a
        # bare -- after which the arguments belong to the script.
        command = [runner, "-b", "--factory-startup", "--python", str(script), "--",
                   *arguments, *extra]
    elif stage["runner"] == "powershell":
        # These launchers take named parameters and decide their own output
        # paths, so the prepare step builds the whole argument list.
        runner = POWERSHELL
        command = [
            runner, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(script), *extra,
        ]
    else:
        # This interpreter, not whatever Blender a caller happened to name. A
        # studio passes --blender on every call, so a python-run stage would
        # otherwise be handed to Blender as though it were a .blend.
        runner = sys.executable
        # With the options as well. Without `extra` here, everything a caller
        # chose for a python-run stage was silently dropped and the stage ran
        # on its own defaults: a studio asking the re-encoder for one size and
        # quality got another, and nothing said so.
        command = [runner, str(script), "--", *arguments, *extra]

    environment = None
    if stage["runner"] == "powershell":
        # A Python child of pwsh inherits its Core module search path. Windows
        # PowerShell then tries Core's Utility module and loses Get-FileHash.
        # Let 5.1 build its own standard path; all other configuration survives.
        environment = {key: value for key, value in os.environ.items()
                       if key.upper() != "PSMODULEPATH"}
    gpu_stages = ("geometry", "texture", "label-parts", "paint-parts", "paint-sections", "paint-head",
                  "sharpen-reference")
    if stage_name in (*gpu_stages, "pixal-geometry"):
        environment = dict(os.environ if environment is None else environment)
        wait_file = Path(str(report) + ".gpu-wait").resolve()
        wait_file.parent.mkdir(parents=True, exist_ok=True)
        wait_file.unlink(missing_ok=True)
        environment["RAC_GPU_WAIT_FILE"] = str(wait_file)
        if os.name == "nt":
            bridge = environment.get("WSLENV", "").split(":")
            for setting in ("RAC_GPU_WAIT_FILE/p", "RAC_MIN_FREE_VRAM_MIB"):
                if setting not in bridge:
                    bridge.append(setting)
            environment["WSLENV"] = ":".join(filter(None, bridge))
    started = time.monotonic()
    # Wall-clock times as well as the seconds, so `rac time-to-model` can lay a
    # model's stages out in order from their receipts alone.
    started_utc = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        finished = run_command(
            command, capture_output=True, text=True, errors="replace", timeout=timeout,
            **({"gpu_mib": max(int(os.environ.get("RAC_MIN_FREE_VRAM_MIB", 0)),
                                stage.get("estimate", {}).get("free_vram_mib", 0))}
               if stage_name in gpu_stages else {}),
            env=environment,
            # Nothing here may ever wait to be typed at. A stage is run by a
            # queue worker whose own input is whatever its parent happened to
            # hand it -- under a service that is a pipe nobody will ever write
            # to -- and a child that reads it waits for ever, holding a lease
            # and spending no CPU, which looks exactly like slow work.
            stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise StageError("Stage {0} did not finish within {1} seconds, and everything it started "
                         "was stopped.".format(stage_name, timeout))
    seconds = round(time.monotonic() - started, 3)

    payload: dict[str, Any] = {
        "ok": finished.returncode == 0,
        "schema": "reference-asset-compiler.stage-run.v1",
        "stage": stage_name,
        "runner": stage["runner"],
        "blender": runner,
        "exit_code": finished.returncode,
        "seconds": seconds,
        "started_utc": started_utc,
        "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "report": str(report),
    }

    payload.update(context.get("payload", {}))

    # Most stages are judged by their exit code. One is judged by what it left
    # behind, because its painter can fault during teardown after writing
    # everything and passing its own gate -- and a run whose promised output
    # and validated receipt are both on disk did the work, however it died.
    delivered = bool(context.get("produced")) and all(
        Path(item).is_file() for item in context["produced"].values())
    survivable = stage.get("verdict") == "produced" and delivered

    if finished.returncode != 0 and not survivable:
        # The failure travels with the payload. Hunting a log on another
        # machine is not diagnosis.
        # PowerShell can wrap the actual refusal ahead of a long owner list.
        # Bring the reason, not merely the final process on the guest list.
        payload["error"] = refusal(finished.stdout) or refusal(finished.stderr) or last_words(
            finished.stderr, stage_name, finished.returncode)
        payload["stdout_tail"] = tail(finished.stdout)
        payload["stderr_tail"] = tail(finished.stderr)
        return payload
    if finished.returncode != 0:
        # Recorded rather than hidden: the next person reading this receipt
        # should know the process died even though the work stands.
        payload["ok"] = True
        payload["runner_exit_code"] = finished.returncode
        payload["runner_exit_note"] = (
            "The runner exited abnormally after producing and validating its output.")
        payload["stderr_tail"] = tail(finished.stderr)

    if context.get("produced"):
        try:
            collect_produced(context["produced"], Path(output), Path(report))
        except (OSError, GeometryStageError) as problem:
            payload["ok"] = False
            payload["error"] = "The run finished but its result could not be collected: {0}".format(
                problem)
            payload["stdout_tail"] = tail(finished.stdout)
            return payload

    report_path = Path(report)
    if not report_path.is_file():
        payload["ok"] = False
        payload["error"] = "The stage exited cleanly but wrote no report."
        payload["stdout_tail"] = tail(finished.stdout)
        # Blender can print a Python exception to stderr and still exit zero.
        payload["stderr_tail"] = tail(finished.stderr)
        return payload
    try:
        payload["receipt"] = json.loads(report_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as problem:
        payload["ok"] = False
        payload["error"] = "The stage's report could not be read: {0}".format(problem)
    return payload


def prepare_geometry(source: Path, root: Path, legacy_root: Path | None,
                     options: dict[str, Any]) -> dict[str, Any]:
    """Everything a geometry run needs, written before the GPU is asked for."""
    legacy = resolve_legacy_root(legacy_root)
    missing = geometry_missing(root, legacy)
    if missing:
        raise StageError(
            "This machine cannot run geometry; it is missing: {0}".format(", ".join(missing)))
    prepared = prepare_single_view_request(
        source, root,
        asset_name=options.get("asset_name"),
        parameters={key: options.get(key) for key in
                    ("seed", "steps", "octree_resolution", "chunks")},
    )
    return {
        "arguments": [
            "-Request", str(prepared["request"]),
            "-LegacyRoot", str(legacy),
            "-RepoRoot", str(root),
        ],
        "produced": {"output": prepared["candidate"], "report": prepared["receipt"]},
        "payload": {
            "asset_id": prepared["asset_id"],
            "workspace": str(prepared["workspace"]),
            "attempt_directory": str(prepared["attempt_directory"]),
            "attempt_report": str(prepared["attempt_report"]),
            "request_path": str(prepared["request"]),
            "source_sha256": prepared["source_sha256"],
            "parameters": prepared["parameters"],
        },
    }


def prepare_staged_mesh(options: dict[str, Any]) -> dict[str, Any]:
    """Work out the real-world height a named size means, before Blender runs.

    The size is a landmark on a person rather than a number of metres, because
    that is the question an artist can answer. Resolving it here means an
    unknown one is refused in the caller's own terms rather than inside a
    Blender process whose stderr somebody has to go and read.
    """
    size = options.get("size")
    if not size:
        raise StageError(
            "Staging a mesh needs its real size: say where it comes up to on a person "
            "with --size, for example --size knee.")
    try:
        resolved = resolve_height(str(size), float(options.get("size_adjust") or 1.0))
    except HumanScaleError as problem:
        raise StageError(str(problem)) from problem
    return {
        "arguments": ["--height-m", repr(resolved["height_m"]), "--size", resolved["size"]],
        "payload": {"scale": resolved},
    }


def prepare_compress_textures(options: dict[str, Any]) -> dict[str, Any]:
    """What a re-encode may be told, checked before anything is read.

    Colour and data sizes are separate because they are separate questions: a
    base colour is looked at, and a roughness or normal map is read as numbers
    by a shader.
    """
    arguments: list[str] = []
    for flag, name in (("--colour-size", "colour_size"), ("--data-size", "data_size"),
                       ("--quality", "quality"), ("--format", "texture_format")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    return {"arguments": arguments}


def prepare_bake_detail(options: dict[str, Any]) -> dict[str, Any]:
    """What a bake is allowed to be told, checked before Blender starts.

    Occlusion distance is in metres and means something: it is how far a ray
    looks for something to be shadowed by. On a mesh that has not been given
    its real size it would mean nothing at all, which is why staging comes
    first in every route that reaches here.
    """
    arguments: list[str] = []
    for flag, name in (("--resolution", "resolution"), ("--samples", "samples"),
                       ("--distance", "distance"), ("--edge-wear", "edge_wear"),
                       ("--relief-from-paint", "relief_from_paint"), ("--relief-tilt", "relief_tilt")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("no_occlusion"):
        arguments.append("--no-occlusion")
    return {"arguments": arguments}


def prepare_bake_shape(options: dict[str, Any]) -> dict[str, Any]:
    """The dense mesh the shape comes from, refused here if it is missing or no mesh file."""
    dense = options.get("dense")
    if not dense:
        raise StageError("Baking a shape needs the dense mesh it comes from: pass --dense.")
    dense = Path(dense).resolve()
    if not dense.is_file():
        raise StageError("The dense mesh does not exist: {0}".format(dense))
    if dense.suffix.lower() not in (".blend", ".glb", ".gltf"):
        raise StageError("The dense mesh must be .blend, .glb or .gltf, not {0}.".format(
            dense.suffix or "a file without an extension"))
    arguments = ["--dense", str(dense)]
    for flag, name in (("--cage", "cage"), ("--fallback-cages", "fallback_cages"), ("--max-ray", "max_ray")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    return {"arguments": arguments, "payload": {"dense": str(dense)}}


def prepare_cull_unseen(options: dict[str, Any]) -> dict[str, Any]:
    """What the cull is allowed to be told, checked before Blender starts.

    Refused here rather than inside Blender because these are the mistakes a
    caller makes: a direction count so low the sphere is barely sampled, or a
    share so large the stage would hand back a hollow. The stage checks them
    again for itself, since it can be run by hand.

    One guard is deliberately not offered. How much of a model may be hidden by
    a *different* object in the file is what caught a probe sphere wrapped
    around a character, and a studio has no business turning that off.
    """
    arguments: list[str] = []
    if options.get("directions") is not None:
        directions = int(options["directions"])
        if not 8 <= directions <= 512:
            raise ValueError("directions runs from 8 to 512")
        arguments += ["--directions", str(directions)]
    for name, flag in (("most", "--most"), ("largest_part", "--largest-part")):
        if options.get(name) is None:
            continue
        share = float(options[name])
        if not 0.0 < share <= 1.0:
            raise ValueError("{0} runs above 0 up to 1".format(flag))
        arguments += [flag, str(share)]
    # A model with glass is refused unless somebody says in so many words that
    # nothing behind it matters, because a ray cannot see through anything.
    if options.get("ignore_transparency"):
        arguments += ["--ignore-transparency"]
    return {"arguments": arguments}


def prepare_survey_surfaces(options: dict[str, Any]) -> dict[str, Any]:
    """Nothing to resolve. A survey reads what is there and names it."""
    arguments: list[str] = []
    if options.get("minimum_share") is not None:
        arguments += ["--minimum-share", str(options["minimum_share"])]
    return {"arguments": arguments}


def prepare_assign_surfaces(root: Path, options: dict[str, Any]) -> dict[str, Any]:
    """Resolve every part and surface before Blender starts.

    Refusing here names the colour, the tone or the surface in the caller's own
    terms. Refusing inside Blender names it in a line of stderr somebody has to
    go and find.
    """
    requested = options.get("assign")
    if isinstance(requested, str):
        requested = [requested]
    if not requested:
        raise StageError(
            "Name at least one part and the surface it should be, for example "
            "--assign blue:dark=crystal.")

    arguments: list[str] = []
    resolved = []
    seen = set()
    for text in requested:
        try:
            entry = parse_assignment(str(text), root)
        except MaterialRecipeError as problem:
            raise StageError(str(problem)) from problem
        key = (entry["colour"], entry["tone"], tuple(entry["band"] or ()))
        if key in seen:
            raise StageError(
                "The same part is named twice, so which surface wins would be an accident: "
                "{0}.".format(entry["colour"] + (":" + entry["tone"] if entry["tone"] else "")))
        seen.add(key)
        resolved.append(entry)
        arguments += ["--assign", "{0}{1}{2}={3}".format(
            entry["colour"],
            ":" + entry["tone"] if entry["tone"] else "",
            "@{0}-{1}".format(*entry["band"]) if entry["band"] else "",
            entry["recipe"])]

    if options.get("minimum_share") is not None:
        arguments += ["--minimum-share", str(options["minimum_share"])]
    return {"arguments": arguments, "payload": {"assigned": resolved}}


def prepare_adopt_mesh(options: dict[str, Any]) -> dict[str, Any]:
    """Nothing to resolve, and one thing worth insisting on.

    Adoption exists so a reduction can preserve what a reviewed mesh already
    has. A caller who says the UVs matter gets a refusal naming that, up front,
    instead of a derivative that passes every gate and arrives unpaintable.
    """
    return {"arguments": ["--require-uvs"] if options.get("require_uvs") else []}


def prepare_reduction(source: Path, output: Path, options: dict[str, Any],
                      blender: str | None = None) -> dict[str, Any]:
    """Claim an attempt directory for a reducer that refuses to overwrite one.

    Attempts are kept rather than replaced, for the same reason generation
    attempts are: a rejected reduction and the settings that produced it are
    the record of what was tried, and the next budget is chosen by reading it.
    """
    output = Path(output).resolve()
    for number in range(1, 1000):
        attempt = output.parent / "{0}-reduction-attempt{1:03d}".format(output.stem, number)
        if not attempt.exists():
            break
    else:
        raise StageError("There are already 999 reduction attempts beside {0}".format(output))

    arguments = ["-InputMesh", str(Path(source).resolve()), "-OutputDirectory", str(attempt)]
    # Switches before free text, so nothing a note says can stand between a
    # switch and the launcher.
    if options.get("runtime_derivative"):
        arguments.append("-RuntimeDerivative")
    if blender:
        # Otherwise the launcher finds its own, which may not be the Blender
        # the studio named -- a difference nothing in a receipt would show.
        arguments += ["-Blender", str(blender)]
    for flag, name in (("-TriangleBudget", "triangle_budget"),
                       ("-WeightFactor", "weight_factor"),
                       ("-MaximumP99M", "maximum_p99_m"),
                       ("-MaximumMaxM", "maximum_max_m")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    for flag, name in (("-AssetName", "asset_name"), ("-Role", "role"),
                       ("-AssetNotes", "asset_notes")):
        if options.get(name) is not None:
            arguments += [flag, launcher_text(options[name])]
    return {
        "arguments": arguments,
        "produced": {
            "output": attempt / "feature-qem-candidate.glb",
            "report": attempt / "reduction-report.json",
        },
        "payload": {"attempt_directory": str(attempt)},
    }


def prepare_rebake_maps(source: Path, output: Path, options: dict[str, Any],
                        blender: str) -> dict[str, Any]:
    """Refuse a re-bake that pairs the wrong files, before anything is baked.

    A bake between two meshes that are not the same object transfers paint
    without any error at all, so the pairing is proved here when it can be: a
    reduction receipt names both files by hash, and a dense mesh or candidate
    that does not match is refused in the caller's own terms.
    """
    for path, role in ((Path(source), "reduced candidate"),):
        if path.suffix.lower() not in MESH_SUFFIXES:
            raise StageError("The {0} must be .blend, .glb or .gltf, not {1}.".format(
                role, path.suffix or "a file without an extension"))
    dense = options.get("dense")
    if not dense:
        raise StageError(
            "Re-baking needs the dense, painted original the reduction was made from: "
            "pass --dense.")
    dense = Path(dense).resolve()
    if not dense.is_file():
        raise StageError("The dense original does not exist: {0}".format(dense))
    if dense.suffix.lower() not in MESH_SUFFIXES:
        raise StageError("The dense original must be .blend, .glb or .gltf, not {0}.".format(
            dense.suffix or "a file without an extension"))
    if dense == Path(source).resolve():
        raise StageError("The dense original and the reduced candidate are the same file.")

    payload: dict[str, Any] = {"dense": str(dense)}
    arguments = ["--dense", str(dense), "--blender", str(blender)]
    if options.get("reduction_report") is not None:
        report = Path(options["reduction_report"]).resolve()
        try:
            binding = check_binding(read_reduction(report), dense, Path(source))
        except RebakeError as problem:
            raise StageError(str(problem)) from problem
        payload["reduction_binding"] = binding
        arguments += ["--reduction-report", str(report)]
    if options.get("appearance_reference") is not None:
        reference = Path(options["appearance_reference"]).resolve()
        if not reference.is_file():
            raise StageError("The appearance reference does not exist: {0}".format(reference))
        arguments += ["--appearance-reference", str(reference)]
    if options.get("reference_views") is not None:
        views = Path(options["reference_views"]).resolve()
        if not (views / "views.json").is_file():
            raise StageError("{0} holds no views.json to reuse.".format(views))
        arguments += ["--reference-views", str(views)]
    layout = options.get("uv_layout")
    if layout is not None:
        if layout not in ("auto", "keep", "fresh"):
            raise StageError("The UV layout is auto, keep or fresh, not {0!r}.".format(layout))
        arguments += ["--uv-layout", str(layout)]
    threads = options.get("threads")
    if threads is not None:
        if not 1 <= int(threads) <= 64:
            raise StageError("Threads run from 1 to 64.")
        arguments += ["--threads", str(int(threads))]
    for flag, name in (("--normal-resolution", "normal_resolution"), ("--samples", "samples"),
                       ("--resolution", "resolution")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("no_climb"):
        arguments.append("--no-climb")
    attempt = _attempt(output, "rebake")
    arguments += ["--attempt-directory", str(attempt)]
    payload["attempt_directory"] = str(attempt)
    return {"arguments": arguments, "payload": payload}


def launcher_text(value: Any) -> str:
    """Free text for a PowerShell launcher's parameter, made safe to forward.

    The launchers hand these on to Blender, and Windows PowerShell 5.1 passes
    an argument to a native program without escaping the double quotes inside
    it. A note with an odd number of them -- Aether Wars notes quote their
    socket names, [{"name": "SOCKET_LeftHinge", ...}], and were cut at 400
    characters -- runs on into the arguments after it. On three props that
    swallowed --runtime-derivative, so they were reduced as production
    authorities: holes filled, judged as closed, one refused for it. Names and
    notes are read for their words, so a double quote becomes a single one and
    nothing else changes. (The launchers do the same, for direct callers.)
    """
    return str(value).replace('"', "'")


def _attempt(output: Path, label: str) -> Path:
    """The next unused attempt directory beside a caller's chosen output.

    These launchers all refuse to overwrite an attempt, for the same reason:
    a rejected result and the settings that produced it are the record by which
    the next settings are chosen.
    """
    output = Path(output).resolve()
    for number in range(1, 1000):
        attempt = output.parent / "{0}-{1}-attempt{2:03d}".format(output.stem, label, number)
        if not attempt.exists():
            return attempt
    raise StageError("There are already 999 {0} attempts beside {1}".format(label, output))


def prepare_rig(source: Path, output: Path, blender: str | None = None,
                options: dict[str, Any] | None = None) -> dict[str, Any]:
    """Claim an attempt directory for the humanoid rig route.

    The route keeps everything it wrote -- landmarks, the native .blend, the
    FBX, the gate and deformation reports -- in its attempt, and the caller is
    handed the browser GLB and the receipt. The pose suite stays in the
    attempt's evidence directory, which the receipt names, because a rig is
    judged by looking at it bend rather than by any number here.

    With ``joints``, a placed-joints request, the rig is built from the joints a
    person corrected (placed_joints.py). It is read here first, so a request
    for another mesh is refused before Blender starts.
    """
    if Path(source).suffix.lower() not in (".glb", ".gltf", ".fbx"):
        raise StageError("The rig stage takes a GLB, glTF or FBX mesh, not {0}.".format(
            Path(source).suffix or "a file without an extension"))
    joints = (options or {}).get("joints")
    if joints is not None:
        try:
            read_placed_joints(Path(joints), sha256(Path(source)))
        except PlacedJointsRefused as problem:
            raise StageError(str(problem)) from problem
    attempt = _attempt(output, "rig")
    arguments = ["-InputMesh", str(Path(source).resolve()), "-OutputDirectory", str(attempt)]
    if blender:
        arguments += ["-Blender", str(blender)]
    if joints is not None:
        arguments += ["-Joints", str(Path(joints).resolve())]
    return {
        "arguments": arguments,
        "produced": {
            "output": attempt / "rigged.glb",
            "report": attempt / "rig-stage-report.json",
        },
        "payload": {"attempt_directory": str(attempt)},
    }


def prepare_remesh(source: Path, output: Path, options: dict[str, Any],
                   blender: str | None = None) -> dict[str, Any]:
    """Rebuild a generated surface before collapsing it.

    A generator's output is a marching-cubes surface: no edge loops, no flat
    regions, nothing an edge collapse can hold on to. Collapsing it directly
    keeps every bit of that noise as slivers and spikes -- the lantern came back
    creased and pocked at 20,000 triangles, and the fault was never the budget.

    Rebuilding on a uniform grid first throws the noise away rather than
    compressing it, and what is then collapsed is an even surface. Same budget,
    same silhouette, a mesh somebody would accept.

    `reduce-mesh` remains the right stage for an already-clean authority, where
    rebuilding would discard topology a person chose on purpose.
    """
    attempt = _attempt(output, "remesh")
    arguments = ["-InputMesh", str(Path(source).resolve()), "-OutputDirectory", str(attempt)]
    if options.get("preserve_components"):
        arguments += ["-PreserveComponents"]
    if blender:
        arguments += ["-Blender", str(blender)]
    for flag, name in (("-TriangleBudget", "triangle_budget"),
                       ("-TargetTriangles", "target_triangles"),
                       ("-VoxelResolution", "voxel_resolution"),
                       ("-SmoothIterations", "smooth_iterations"),
                       ("-SmoothLambda", "smooth_lambda")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    for flag, name in (("-AssetName", "asset_name"), ("-Role", "role"),
                       ("-AssetNotes", "asset_notes")):
        if options.get(name) is not None:
            arguments += [flag, launcher_text(options[name])]
    return {
        "arguments": arguments,
        "produced": {
            "output": attempt / "voxel-qem-candidate.glb",
            "report": attempt / "reduction-report.json",
        },
        "payload": {"attempt_directory": str(attempt)},
    }


def prepare_review_views(source: Path, output: Path, options: dict[str, Any],
                         blender: str | None = None) -> dict[str, Any]:
    """Render into the directory the caller named, and hand back the manifest.

    This is the one stage whose output is a directory. Evidence is four views
    in two passes, and naming a single file for it would be choosing in advance
    which side of the asset counted -- which is exactly what fixed views exist
    to stop.
    """
    directory = Path(output).resolve()
    arguments = ["-InputMesh", str(Path(source).resolve()), "-OutputDirectory", str(directory)]
    if blender:
        arguments += ["-Blender", str(blender)]
    if options.get("resolution") is not None:
        arguments += ["-Resolution", str(options["resolution"])]
    return {
        "arguments": arguments,
        # The views stay where they were rendered; only the manifest is copied
        # to where the caller asked for its receipt.
        "produced": {"report": directory / "views.json"},
        "payload": {"views_directory": str(directory)},
    }


def prepare_glass(root: Path, options: dict[str, Any]) -> dict[str, Any]:
    """Resolve the named colour before Blender starts.

    Refusing here names the colour in the caller's own terms. Refusing inside
    Blender names it in a line of stderr somebody has to go and find.
    """
    colour = options.get("colour")
    if not colour:
        raise StageError(
            "Glazing needs the colour the glass was painted: pass --colour, for example --colour teal.")
    try:
        resolved = resolve_colour(str(colour), root)
    except GlassColourError as problem:
        raise StageError(str(problem)) from problem

    arguments = ["--colour", resolved["colour"]]
    for flag, name in (("--transmission", "transmission"), ("--minimum-share", "minimum_share")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    return {"arguments": arguments, "payload": {"colour": resolved}}


def prepare_uv_unwrap(source: Path, output: Path, options: dict[str, Any],
                      blender: str | None = None) -> dict[str, Any]:
    """Unfold a mesh onto a map so a painter can read it.

    A generated mesh has no UVs at all: nothing in generation makes them and
    nothing in reduction keeps them. The painter needs them and says so in the
    least helpful way available, by failing on a missing attribute deep inside
    a library, so this runs first and refuses in its own terms.
    """
    attempt = _attempt(output, "uv")
    arguments = ["-InputMesh", str(Path(source).resolve()), "-OutputDirectory", str(attempt)]
    if blender:
        arguments += ["-Blender", str(blender)]
    if options.get("allow_triangulated_glb"):
        # An already-approved static triangle mesh is accepted as it stands
        # rather than welded or remeshed, which is what a generated prop is.
        arguments.append("-AllowTriangulatedGlb")
    return {
        "arguments": arguments,
        "produced": {
            "output": attempt / "texture-transport.obj",
            "report": attempt / "uv-transport-report.json",
        },
        "payload": {"attempt_directory": str(attempt)},
    }


def prepare_texture(source: Path, output: Path, options: dict[str, Any],
                    legacy: Path) -> dict[str, Any]:
    """Everything the painter insists on, including the picture it paints from.

    The painter conditions on the same reference the geometry came from, which
    is a second input and the only stage here that takes one. Naming it is the
    caller's job because only the caller knows which picture an asset is of.
    """
    reference = options.get("reference")
    if not reference:
        raise StageError(
            "Painting needs the reference image it paints from: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The paint reference does not exist: {0}".format(reference))

    missing = paint_missing(legacy)
    if missing:
        raise StageError(
            "This machine cannot paint; it is missing: {0}".format(", ".join(missing)))

    attempt = _attempt(output, "paint")
    attempt.mkdir(parents=True, exist_ok=True)
    arguments = [
        "-Mesh", str(Path(source).resolve()),
        "-Reference", str(reference),
        # The launcher insists on an .obj path and derives every other name
        # from it, including the GLB a browser studio actually wants.
        "-OutputObj", str(attempt / "painted.obj"),
        "-LegacyRoot", str(legacy),
    ]
    for flag, name in (("-Views", "views"), ("-Resolution", "resolution")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("atlas") is not None:
        # Naming an atlas names the runner that can write it. The legacy one
        # halves every map on the way out and writes them as JPEG; a caller who
        # cares what size the sheet is cares about both.
        arguments += ["-Atlas", str(options["atlas"]), "-RunnerKind", "studio"]
    return {
        "arguments": arguments,
        "produced": {
            "output": attempt / "painted.glb",
            "report": attempt / "painted.validation.json",
        },
        "payload": {
            "attempt_directory": str(attempt),
            "reference": str(reference),
            "execution_receipt": str(attempt / "painted.execution.json"),
        },
    }


def prepare_paint_head(options: dict[str, Any], legacy: Path) -> dict[str, Any]:
    """What the head pass insists on: the same picture, and the same stack.

    The reference is the whole picture the body was painted from; the stage
    crops the head out of it itself, from the figure's silhouette, because a
    caller cropping by hand is how a strip of armour once got into a head
    paint and spread its colour over the whole face.
    """
    reference = options.get("reference")
    if not reference:
        raise StageError(
            "The head pass needs the reference the body was painted from: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The paint reference does not exist: {0}".format(reference))
    missing = paint_missing(legacy)
    if missing:
        raise StageError(
            "This machine cannot paint; it is missing: {0}".format(", ".join(missing)))
    arguments = ["--reference", str(reference), "--legacy-root", str(legacy)]
    for flag, name in (("--views", "views"), ("--resolution", "resolution"), ("--atlas", "atlas"),
                       ("--head-from", "head_from"), ("--head-end", "head_end"), ("--feather", "feather"),
                       ("--roughness-floor", "roughness_floor"), ("--metallic", "metallic")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    return {"arguments": arguments, "payload": {"reference": str(reference)}}


def prepare_paint_sections(options: dict[str, Any], legacy: Path) -> dict[str, Any]:
    """What the section pass insists on: the same picture, and the same stack.

    As with the head pass, the reference is the whole picture the model was
    painted from. The stage works out where each section sits in it from the
    model's own outline; a caller does not crop it.
    """
    reference = options.get("reference")
    if not reference:
        raise StageError(
            "Painting in sections needs the reference the model was painted from: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The paint reference does not exist: {0}".format(reference))
    missing = paint_missing(legacy)
    if missing:
        raise StageError(
            "This machine cannot paint; it is missing: {0}".format(", ".join(missing)))
    arguments = ["--reference", str(reference), "--legacy-root", str(legacy)]
    for flag, name in (("--views", "views"), ("--resolution", "resolution"), ("--atlas", "atlas"),
                       ("--section", "section"), ("--overlap", "overlap"), ("--context", "context"),
                       ("--bake-scale", "bake_scale"),
                       ("--keep-colour", "keep_colour"),
                       ("--keep-tone", "keep_tone"),
                       ("--min-length", "min_length"), ("--max-sections", "max_sections"),
                       ("--min-free-vram", "min_free_vram"), ("--inpaint-reach", "inpaint_reach")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("separate_runs"):
        arguments.append("--separate-runs")
    if options.get("no_upscale"):
        arguments.append("--no-upscale")
    if options.get("skip_views"):
        # True is the bare switch, which takes the stage's own rule; a string names another.
        arguments.append("--skip-views")
        if options["skip_views"] is not True:
            arguments.append(str(options["skip_views"]))
    if options.get("focus_faces") is not None:
        selection = Path(options["focus_faces"]).resolve()
        if not selection.is_file():
            raise StageError("The face selection does not exist: {0}".format(selection))
        arguments += ["--focus-faces", str(selection)]
    if options.get("reuse_sections") is not None:
        earlier = Path(options["reuse_sections"]).resolve()
        if not earlier.is_dir():
            raise StageError("There is no earlier section attempt at {0}.".format(earlier))
        arguments += ["--reuse-sections", str(earlier)]
    return {"arguments": arguments, "payload": {"reference": str(reference)}}


PIXAL_UP = ("shortest", "middle", "longest")


def prepare_pixal_geometry(options: dict[str, Any], blender: str, legacy: Path | None) -> dict[str, Any]:
    """The real size, the seed and how the piece stands, settled before a GPU is asked for.

    The size is given as a landmark on a person (--size knee, the way the rest of
    the compiler and Framewright ask it), which is the piece's height, or as
    metres with --size-m, which is its longest side unless --size-is height says
    otherwise. The painter's environment is passed on when there is one: it
    removes the background of a picture that still has one.
    """
    if options.get("size") and options.get("size_m"):
        raise StageError("Give the real size once: --size (a landmark on a person) or --size-m (metres).")
    if options.get("size"):
        try:
            resolved = resolve_height(str(options["size"]), float(options.get("size_adjust") or 1.0))
        except HumanScaleError as problem:
            raise StageError(str(problem)) from problem
        size_m, size_is, scale = resolved["height_m"], "height", resolved
    elif options.get("size_m"):
        size_m, size_is, scale = float(options["size_m"]), options.get("size_is") or "longest", None
        if size_is not in ("height", "width", "longest"):
            raise StageError("--size-is is height, width or longest.")
    else:
        raise StageError("Pixal3D geometry needs the piece's real size: --size knee (a landmark on a person) "
                         "or --size-m 2.2 (metres along its longest side).")
    if not 0.01 <= size_m <= 50.0:
        raise StageError("A real size of {0} m is not plausible.".format(size_m))
    up = options.get("up") or "shortest"
    if up not in PIXAL_UP:
        raise StageError("--up is shortest (a boat, a bench), longest (a lantern, a column) or middle "
                         "(a panel standing on its edge).")
    arguments = ["--size-m", repr(float(size_m)), "--size-is", size_is, "--up", up, "--blender", blender]
    topology = options.get("topology") or "closed"
    if topology not in ("closed", "open"):
        raise StageError("Topology must be closed or open.")
    arguments += ["--topology", topology]
    game_export = options.get("game_export") or "remesh"
    if game_export not in ("remesh", "clean", "solid"):
        raise StageError("Pixal3D game export must be remesh, clean or solid.")
    if game_export == "solid" and topology != "closed":
        raise StageError("Solid retopology needs a closed shell.")
    if options.get("mounts"):
        if topology != "open" or size_is != "width" or options.get("flip"):
            raise StageError("Mounting landmarks require an open frame measured by horizontal run.")
        arguments += ["--mounts", options["mounts"]]
    if options.get("check_outline"):
        arguments.append("--check-outline")
    if options.get("geometry"):
        if game_export != "solid" and not (options.get("mounts") or options.get("check_outline")):
            raise StageError("Reusing a Pixal acquisition requires the solid game export.")
        arguments += ["--geometry", str(Path(options["geometry"]).resolve())]
    arguments += ["--game-export", game_export]
    for flag, name in (("--seed", "seed"), ("--resolution", "pixal_resolution"), ("--vertex-target", "vertex_target")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("flip"):
        arguments.append("--flip")
    if legacy is not None:
        arguments += ["--legacy-root", str(legacy)]
    payload = {"size_m": size_m, "size_is": size_is, "up": up}
    if scale:
        payload["scale"] = scale
    return {"arguments": arguments, "payload": payload}


def prepare_project_reference(options: dict[str, Any], blender: str) -> dict[str, Any]:
    """The geometry report and its own picture, checked before anything runs."""
    geometry = options.get("geometry")
    if not geometry:
        raise StageError("Projecting a reference needs the pixal-geometry report of the mesh it was painted on: "
                         "pass --geometry.")
    geometry = Path(geometry).resolve()
    try:
        made = json.loads(geometry.read_text(encoding="utf-8"))
    except (OSError, ValueError) as problem:
        raise StageError("The geometry report {0} could not be read: {1}".format(geometry, problem))
    if made.get("schema") != "reference-asset-compiler.pixal-geometry.v1":
        raise StageError("{0} is not a pixal-geometry report; projection needs Pixal3D's camera.".format(geometry))
    reference = options.get("reference")
    if not reference:
        raise StageError("Projecting a reference needs the picture: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The reference does not exist: {0}".format(reference))
    if hashlib.sha256(reference.read_bytes()).hexdigest() != made.get("picture_sha256"):
        raise StageError("The reference is not the picture this geometry was made from ({0}). A revised picture "
                         "puts its details a little elsewhere; make the geometry again from it with "
                         "pixal-geometry, then paint and project.".format(made.get("picture")))
    arguments = ["--geometry", str(geometry), "--reference", str(reference), "--blender", blender]
    if options.get("minimum_fit") is not None:
        fit = float(options["minimum_fit"])
        if not 0.5 <= fit <= 1.0:
            raise StageError("--minimum-fit is an outline overlap between 0.5 and 1. Got {0}.".format(fit))
        arguments += ["--minimum-fit", repr(fit)]
    return {"arguments": arguments, "payload": {"geometry": str(geometry), "reference": str(reference)}}


def prepare_detail_tiles(options: dict[str, Any]) -> dict[str, Any]:
    """A tile's size and seed, refused here if the script would refuse them anyway."""
    arguments: list[str] = []
    size = options.get("resolution")
    if size is not None:
        if size not in (512, 1024, 2048, 4096):
            raise StageError("A detail tile is 512, 1024, 2048 or 4096 pixels across (always 4096 to the metre).")
        arguments += ["--resolution", str(size)]
    if options.get("seed") is not None:
        arguments += ["--seed", str(int(options["seed"]))]
    return {"arguments": arguments}


def prepare_sharpen_reference(options: dict[str, Any], legacy: Path) -> dict[str, Any]:
    """What sharpening a picture insists on: the painter's Python and the upscaler it ships.

    Both are found in the studio tree and nowhere else, for the reason nothing
    here is searched for: the weights are checked against one hash by the
    stage, and a different interpreter is a different torch.
    """
    python = options.get("torch_python") or (
        legacy / ".venv-hy3d21" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    weights = legacy / "upstream" / "Hunyuan3D-2.1" / "hy3dpaint" / "ckpt" / "RealESRGAN_x4plus.pth"
    if not Path(python).is_file():
        raise StageError("Sharpening a picture runs in the painter's Python, and there is none at {0}. "
                         "Name one with --torch-python.".format(python))
    if not weights.is_file():
        raise StageError("Sharpening a picture needs RealESRGAN_x4plus.pth, which Hunyuan3D-Paint ships, "
                         "and it is not at {0}.".format(weights))
    arguments = ["--torch-python", str(Path(python).resolve()), "--weights", str(weights.resolve())]
    if options.get("detail_runs_one_way"):
        arguments += ["--detail-runs-one-way", str(options["detail_runs_one_way"])]
    for region in options.get("detail_region") or ():
        if not isinstance(region, (list, tuple)) or len(region) != 5:
            raise StageError("Each --detail-region needs NAME X0 Y0 X1 Y1")
        arguments += ["--detail-region", *map(str, region)]
    return {"arguments": arguments}


def prepare_label_parts(root: Path, options: dict[str, Any], blender: str) -> dict[str, Any]:
    """What the part labeller insists on: a vocabulary, the picture, Blender and a segmenter.

    A vocabulary may be named as a file or by its name under
    profiles/segmentation (skiff-parts). It is checked here, before a GPU is
    asked for: one base part, at least one part to find, every part named once.
    """
    vocab = options.get("vocab")
    if not vocab:
        raise StageError("Labelling parts needs a vocabulary: pass --vocab, e.g. skiff-parts or a JSON file.")
    path = Path(vocab)
    if not path.is_file():
        named = root / "profiles" / "segmentation" / "{0}.json".format(vocab)
        if not named.is_file():
            raise StageError("There is no part vocabulary {0}, as a file or under profiles/segmentation.".format(
                vocab))
        path = named
    try:
        parts = json.loads(path.read_text(encoding="utf-8"))["parts"]
        names = [part["name"] for part in parts]
    except (OSError, ValueError, KeyError, TypeError) as problem:
        raise StageError("The part vocabulary {0} could not be read: {1}".format(path, problem))
    if sum(1 for part in parts if part.get("base")) != 1 or len(parts) < 2 or len(set(names)) != len(names):
        raise StageError("A part vocabulary names one base part, at least one part to find, and each part once.")
    for part in parts:
        if not part.get("base") and not part.get("prompts"):
            raise StageError("The part {0} has no prompts to look for it with.".format(part["name"]))
    reference = options.get("reference")
    if not reference:
        raise StageError("Labelling parts needs the reference the model was painted from: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The reference does not exist: {0}".format(reference))
    missing = segmentation_missing(options.get("torch_python"), options.get("detector"), options.get("sam"))
    if missing:
        raise StageError(
            "This machine cannot label parts; it is missing: {0}. Name them with --torch-python, --detector "
            "and --sam, or RAC_TORCH_PYTHON, RAC_GROUNDING_DINO and RAC_SAM_CHECKPOINT.".format(", ".join(missing)))
    arguments = ["--vocab", str(path.resolve()), "--reference", str(reference), "--blender", blender]
    for flag, name in (("--torch-python", "torch_python"), ("--detector", "detector"), ("--sam", "sam")):
        if options.get(name):
            arguments += [flag, str(options[name])]
    return {"arguments": arguments, "payload": {"reference": str(reference), "vocab": str(path.resolve())}}


def prepare_paint_parts(options: dict[str, Any], legacy: Path) -> dict[str, Any]:
    """What the part painter insists on: the labelling, the same picture, and the paint stack."""
    labelling = options.get("parts")
    if not labelling:
        raise StageError("Painting by parts needs the labelling label-parts made: pass --parts <labels.npz>.")
    labelling = Path(labelling).resolve()
    if not labelling.is_file():
        raise StageError("The part labelling does not exist: {0}".format(labelling))
    reference = options.get("reference")
    if not reference:
        raise StageError("Painting by parts needs the reference the model was painted from: pass --reference.")
    reference = Path(reference).resolve()
    if not reference.is_file():
        raise StageError("The paint reference does not exist: {0}".format(reference))
    if options.get("surface") not in (None, "first", "parts"):
        raise StageError("--surface is first (keep the first paint's roughness and metal) or parts.")
    missing = paint_missing(legacy)
    if missing:
        raise StageError(
            "This machine cannot paint; it is missing: {0}".format(", ".join(missing)))
    arguments = ["--parts", str(labelling), "--reference", str(reference), "--legacy-root", str(legacy)]
    for flag, name in (("--views", "views"), ("--resolution", "resolution"), ("--atlas", "atlas"),
                       ("--surface", "surface"), ("--min-free-vram", "min_free_vram"),
                       ("--inpaint-reach", "inpaint_reach")):
        if options.get(name) is not None:
            arguments += [flag, str(options[name])]
    if options.get("separate_runs"):
        arguments.append("--separate-runs")
    if options.get("no_upscale"):
        arguments.append("--no-upscale")
    if options.get("together") is not None:
        arguments += ["--together", *[str(name) for name in options["together"]]]
    if options.get("reuse_parts") is not None:
        earlier = Path(options["reuse_parts"]).resolve()
        if not earlier.is_dir():
            raise StageError("There is no earlier part attempt at {0}.".format(earlier))
        arguments += ["--reuse-parts", str(earlier)]
    return {"arguments": arguments, "payload": {"reference": str(reference), "parts": str(labelling)}}


def collect_produced(produced: dict[str, Path], output: Path, report: Path) -> None:
    """Put what a launcher wrote where the caller asked for it.

    These launchers write into their own attempt directories and will not be
    told otherwise, which is deliberate: an attempt stays beside the settings
    that produced it. Copying rather than moving keeps that record intact while
    still answering the caller in the terms it asked the question.
    """
    for key, destination in (("output", output), ("report", report)):
        # A stage whose output is a directory it filled in place names only its
        # report here; there is nothing to copy for the other.
        if key not in produced:
            continue
        source = Path(produced[key])
        if not source.is_file():
            raise GeometryStageError(
                "The run reported success but did not write {0}".format(source))
        Path(destination).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)


def last_words(stderr: str, stage_name: str, code: int) -> str:
    """What a stage said as it died, when it never refused by tag.

    Prefer a PowerShell script's wrapped error message over its metadata or
    the final line of an attached process list. Other runners retain their
    last meaningful stderr line.
    """
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    messages: list[str] = []
    current: list[str] = []
    explicit_header = False
    for line in lines:
        match = re.match(r"^(?!At ).+\.ps1\s*:\s*(.+)$", line, re.IGNORECASE)
        if match:
            if explicit_header and current:
                messages.append(" ".join(current))
            current = [match.group(1)]
            explicit_header = True
        elif re.match(r"^At .+:\d+ char:\d+", line):
            # -File errors can start directly with a wrapped message, without
            # a script-name prefix. Its location line still bounds the block.
            if current:
                messages.append(" ".join(current))
            current = []
            explicit_header = False
        elif line.startswith(("+", "CategoryInfo", "FullyQualifiedErrorId")):
            if explicit_header and current:
                messages.append(" ".join(current))
            current = []
            explicit_header = False
        else:
            current.append(line)
    if explicit_header and current:
        messages.append(" ".join(current))
    if messages:
        said = messages[-1]
        if len(said) > 600:
            said = said[:597] + "..."
        return "The {0} stage exited with code {1}: {2}".format(stage_name, code, said)
    lines = [line for line in lines
             if not line.startswith(("+ ", "At line:", "At C:", "CategoryInfo", "FullyQualifiedErrorId"))]
    if not lines:
        return "The {0} stage exited with code {1} without saying why.".format(stage_name, code)
    said = lines[-1]
    return "The {0} stage exited with code {1}: {2}".format(stage_name, code, said)


def refusal(text: str) -> str | None:
    """The reason a stage gave for stopping, pulled out of what it printed.

    Every stage here refuses the same way: it prints "[TAG] FAILED: " and then
    the reason, in words meant for the person who asked. Without this, all of
    that lands in a stdout tail that only a developer reading a receipt ever
    sees, and the caller is told "the stage exited with code 1" -- which is
    true, useless, and the thing every one of those messages was written to
    avoid.

    The last one wins: a stage that gets further before giving up has said
    something more specific than the one before it.
    """
    found = None
    for line in (text or "").splitlines():
        marker = line.find("FAILED:")
        if marker >= 0:
            reason = line[marker + len("FAILED:"):].strip()
            if reason:
                found = reason
    return found


def tail(text: str, lines: int = 20) -> list[str]:
    return [line for line in (text or "").splitlines() if line.strip()][-lines:]
