"""Command-line entry point for the Reference Asset Compiler."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .cohort import audit_cohort
from .cleanup import record_cleanup_receipt, validate_cleanup_input
from .animation_export import select_animations
from . import animation_workflow, artwork_match, body_fit, body_live, face_rig, game_weight, gnm_fit, live_finish, paint_match
from . import polish_workflow, retention
from .budgets import decide as decide_budget
from .contracts import ARTICULATION_MODES, ASSET_KINDS
from .geometry_request import validate_geometry_request
from .io import read_json, write_json
from .planner import plan
from .retopology import record_retopology_receipt
from .resources import checkout_root, load_registry
from .run_times import models_under, render as render_times, summarise as summarise_times
from .stages import STAGES, describe_stages, run_stage
from .workspace import audit_workspace, create_workspace, promote_stage

def print_payload(payload: dict) -> None:
    print(json.dumps(payload, indent=2))


def _budget_argument(value: str) -> int | str:
    """A whole number of triangles, or 'auto' to let the asset decide."""
    if str(value).strip().lower() == "auto":
        return "auto"
    try:
        return int(value)
    except ValueError:
        raise argparse.ArgumentTypeError("a triangle budget is a whole number or 'auto'")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rac", description="Reference-image to 3D gate ledger")
    subcommands = parser.add_subparsers(dest="command", required=True)
    animation_workflow.add_cli(subcommands)
    gnm_fit.add_cli(subcommands)
    body_fit.add_cli(subcommands)
    face_rig.add_cli(subcommands)
    body_live.add_cli(subcommands)
    live_finish.add_cli(subcommands)
    game_weight.add_cli(subcommands)
    paint_match.add_cli(subcommands)
    artwork_match.add_cli(subcommands)
    portrait = subcommands.add_parser(
        "portrait-finish", help="Review a fitted face, jaw or ink outline"
    )
    portrait.add_argument("source", type=Path)
    portrait.add_argument("recipe", type=Path)
    portrait.add_argument("output", type=Path, help="New review directory")
    portrait.add_argument("--layers", type=Path, help="Private directory of hash-pinned surface layers")
    polish_workflow.add_cli(subcommands)
    retained = subcommands.add_parser(
        "retention", help="Preview game-review scratch sizes without changing any files"
    )
    retained.add_argument("series", type=Path, help="Parent directory of attemptNN reviews")

    animation_export = subcommands.add_parser(
        "export-animations", help="Export selected named GLB clips without changing model data"
    )
    animation_export.add_argument("source", type=Path)
    animation_export.add_argument("output", type=Path)
    animation_export.add_argument("--clip", action="append", default=[])

    new = subcommands.add_parser("new", help="Create an immutable-reference asset workspace")
    new.add_argument("asset_id")
    new.add_argument("reference", type=Path)
    new.add_argument("--kind", required=True, choices=sorted(ASSET_KINDS))
    new.add_argument("--articulation", default="auto", choices=sorted(ARTICULATION_MODES))
    new.add_argument("--workspace-root", type=Path, default=Path("work"))
    new.add_argument("--adapter", action="append", dest="adapters")
    new.add_argument("--rig-backbone")
    new.add_argument("--skeleton-profile")
    new.add_argument("--maximum-vertices", type=int, default=15_000)
    new.add_argument("--maximum-triangles", type=int, default=20_000)

    route = subcommands.add_parser("plan", help="Generate a routing decision from an intake JSON")
    route.add_argument("manifest", type=Path)
    route.add_argument("--output", type=Path)

    promote = subcommands.add_parser(
        "promote", help="Record a reviewed stage and immutable evidence"
    )
    promote.add_argument("job", type=Path)
    promote.add_argument("stage")
    promote.add_argument("--evidence", action="append", type=Path, default=[])
    promote.add_argument("--note", required=True)
    promote.add_argument("--approved-by", required=True)
    promote.add_argument(
        "--status", choices=("passed", "rejected", "blocked", "in_progress"), default="passed"
    )
    promote.add_argument(
        "--replace", action="store_true",
        help="Supersede an already passed stage; the prior ledger is snapshotted first",
    )

    audit = subcommands.add_parser(
        "audit", help="Verify source and evidence hashes plus stage order"
    )
    audit.add_argument("job", type=Path)
    audit.add_argument("--output", type=Path)

    cohort_audit = subcommands.add_parser(
        "cohort-audit", help="Require every asset in a release cohort to be production-ready"
    )
    cohort_audit.add_argument("manifest", type=Path)
    cohort_audit.add_argument("--workspace-root", type=Path, default=Path("work"))
    cohort_audit.add_argument("--output", type=Path)

    times = subcommands.add_parser(
        "time-to-model",
        help="How long a model took front to back, from the stage receipts under its folder")
    times.add_argument("folders", type=Path, nargs="+",
                       help="A model's folder; every stage-run receipt under it counts")
    times.add_argument("--each", action="store_true",
                       help="Each folder holds models: report every folder directly under it")
    times.add_argument("--pause-minutes", type=float, default=30.0,
                       help="A wait between stages longer than this is a pause and left out (default: 30)")
    times.add_argument("--json", action="store_true", help="Print the JSON instead of text")
    times.add_argument("--brief", action="store_true", help="With several models, only the table")
    times.add_argument("--output", type=Path, help="Also write the JSON here")

    geometry_preflight = subcommands.add_parser(
        "geometry-preflight", help="Validate a one-attempt Hunyuan multiview request"
    )
    geometry_preflight.add_argument("request", type=Path)
    geometry_preflight.add_argument("--legacy-root", type=Path, required=True)
    geometry_preflight.add_argument("--repo-root", type=Path,
                                    help="Pipeline checkout; required outside a source installation")
    geometry_preflight.add_argument("--workspace-root", type=Path,
                                    help="Directory holding asset workspaces (default: <repo-root>/work)")
    geometry_preflight.add_argument("--output", type=Path)

    stage = subcommands.add_parser(
        "run-stage", help="Run one named pipeline stage and return its receipt"
    )
    stage.add_argument("stage", nargs="?", choices=sorted(STAGES),
                       help="The stage to run; omit with --list to see what is available")
    stage.add_argument("--source", type=Path, help="The staged asset the stage reads")
    stage.add_argument("--output", type=Path, help="Where the stage writes its artifact")
    stage.add_argument("--report", type=Path, help="Where the stage writes its receipt")
    stage.add_argument("--textures", type=Path,
                       help="A texture manifest to bind instead of the one beside the source")
    stage.add_argument("--legacy-root", type=Path,
                       help="Studio tree holding Hunyuan; defaults to $RAC_LEGACY_ROOT")
    stage.add_argument("--asset-name",
                       help="Names the workspace a generated asset lives in; defaults to the image")
    stage.add_argument("--seed", type=int, help="Geometry seed (default: 42)")
    stage.add_argument("--steps", type=int, help="Geometry steps, 20..60 (default: 30)")
    stage.add_argument("--octree-resolution", type=int, choices=(256, 384, 512),
                       help="Geometry octree resolution (default: 512)")
    stage.add_argument("--chunks", type=int, help="Geometry chunks, 1000..50000 (default: 20000)")
    stage.add_argument("--size", help="Real size as a landmark on a person, e.g. knee, waist, head")
    stage.add_argument("--size-adjust", type=float,
                       help="Nudge the named size, e.g. 0.85 for a little under it")
    stage.add_argument("--triangle-budget", type=_budget_argument,
                       help="Runtime triangle budget for reduction, or 'auto' (the default) "
                            "to decide from the asset's name and real size; see 'rac budget'")
    stage.add_argument("--role", help="Budget role for reduction: prop, modular, vegetation, "
                                      "hero or character; omit it and the name decides")
    stage.add_argument("--asset-notes", help="Text that may promote the budget role")
    stage.add_argument("--weight-factor", type=float, help="How much reduction protects detail")
    stage.add_argument("--maximum-p99-m", type=float, help="Reduction p99 surface deviation ceiling")
    stage.add_argument("--maximum-max-m", type=float, help="Reduction maximum surface deviation ceiling")
    stage.add_argument("--runtime-derivative", action="store_true",
                       help="Reduce a reviewed mesh for runtime use rather than judging it "
                            "as a candidate production authority")
    stage.add_argument("--samples", type=int, help="Bake quality in samples (default: 64)")
    stage.add_argument("--distance", type=float, help="How far occlusion looks for a shadower, in metres")
    stage.add_argument("--edge-wear", type=float, help="How hard curvature lifts edges in the albedo, 0..1")
    stage.add_argument("--colour-size", type=int,
                       help="Longest side for maps that are looked at (default: 2048)")
    stage.add_argument("--data-size", type=int,
                       help="Longest side for maps a shader reads as numbers (default: 1024)")
    stage.add_argument("--quality", type=int, help="Re-encode quality, 1..100 (default: 90)")
    stage.add_argument("--texture-format", choices=("jpeg", "webp", "png"),
                       help="jpeg is core glTF; webp is smaller but needs an extension")
    stage.add_argument("--directions", type=int,
                       help="How many viewpoints the cull looks from, 8..512 (default: 64)")
    stage.add_argument("--most", type=float,
                       help="The share of a model the cull may remove, 0..1 (default: 0.6)")
    stage.add_argument("--largest-part", type=float,
                       help="The largest connected part that may vanish whole, 0..1 (default: 0.1)")
    stage.add_argument("--ignore-transparency", action="store_true",
                       help="Cull a model with see-through materials anyway. A ray cannot see "
                            "through glass, so this deletes what is behind it.")
    stage.add_argument("--relief-from-paint", type=float,
                       help="Raise the relief somebody painted into a normal map, 0..2")
    stage.add_argument("--no-occlusion", action="store_true",
                       help="Bake detail: leave the occlusion map out (Pixal3D game meshes, whose "
                            "interior shells darken visible triangles in an occlusion bake)")
    stage.add_argument("--relief-tilt", type=float,
                       help="Relief from paint, calibrated: the steepness in degrees one texel in ten "
                            "reaches, whatever the paint's contrast (try 6)")
    stage.add_argument("--assign", action="append",
                       help="A part and the surface it should be, as colour[:tone]=surface. "
                            "Repeatable, for example --assign blue:dark=crystal")
    stage.add_argument("--require-uvs", action="store_true",
                       help="Refuse to adopt a mesh that has no UV layer to preserve")
    stage.add_argument("--allow-triangulated-glb", action="store_true",
                       help="Accept an approved static triangle mesh for UV unwrapping as it stands")
    stage.add_argument("--reference", type=Path, help="The image a paint stage paints from")
    stage.add_argument("--joints", type=Path,
                       help="Joints placed by hand for the rig stage (reference-asset-compiler.placed-joints.v1)")
    stage.add_argument("--geometry", type=Path,
                       help="Project reference: the pixal-geometry report of the mesh the model was painted on")
    stage.add_argument("--minimum-fit", type=float,
                       help="Project reference: the least outline overlap the fitted camera must reach (default 0.97)")
    stage.add_argument("--views", type=int, help="Paint views, 6..12 (default: 6)")
    stage.add_argument("--resolution", type=int,
                       help="Paint resolution, 512 or 768; or fixed-view render size")
    stage.add_argument("--head-from", type=float,
                       help="Height, as a fraction of the model's, above which a face is head "
                            "(default: 0.78)")
    stage.add_argument("--head-end", choices=("top", "left", "right"),
                       help="Where the head is in the picture: top for a standing figure, left or right "
                            "for a quadruped seen from the side (default: top)")
    stage.add_argument("--feather", type=float,
                       help="Blend band above the head cut, as a fraction of height (default: 0.03)")
    stage.add_argument("--roughness-floor", type=float,
                       help="The least rough the head paint may leave a texel (default: 0.55)")
    stage.add_argument("--metallic", type=float,
                       help="What the head's metallic channel is set to (default: 0; negative keeps the paint's)")
    stage.add_argument("--section", type=float,
                       help="Paint in sections: how far across a section may be, in metres (default: 0.6)")
    stage.add_argument("--overlap", type=float,
                       help="Paint in sections: overlap between neighbours, as a fraction of a section "
                            "(default: 0.25)")
    stage.add_argument("--context", type=float,
                       help="Paint in sections: how much more of the model each section's painter "
                            "sees past the overlap, as a fraction of a section (default: 0.1)")
    stage.add_argument("--cage", type=float,
                       help="Bake shape: how far out the rays start, in metres (default: 0.008)")
    stage.add_argument("--fallback-cages",
                       help="Bake shape: closer cages, comma-separated metres, for texels the first cage "
                            "bakes facing in, or 'none' (default: 0.003,0.001)")
    stage.add_argument("--max-ray", type=float,
                       help="Bake shape: how far a ray may travel, in metres (default: 0.02)")
    stage.add_argument("--focus-faces", type=Path, help="Mesh-bound boolean face selection for paint-sections")
    stage.add_argument("--reuse-sections", type=Path,
                       help="Paint in sections: an earlier attempt directory whose finished sections "
                            "are reused where the mesh and crop are the same")
    stage.add_argument("--keep-colour", type=float,
                       help="Paint in sections: keep the first paint's colour as painted and add the "
                            "sections' light and dark finer than this many metres (default: 0.01; 0 "
                            "takes the sections' own colour)")
    stage.add_argument("--keep-tone", type=float,
                       help="Paint in sections: tone coarser than this many metres stays the first "
                            "paint's (default: 0, the sections' own colour, matched to each other)")
    stage.add_argument("--min-length", type=float,
                       help="Paint in sections: a model shorter than this is passed through (default: 1.2)")
    stage.add_argument("--max-sections", type=int,
                       help="Paint in sections: the most sections a model is cut into (default: 12)")
    stage.add_argument("--min-free-vram", type=int,
                       help="MiB of GPU memory the painter must find free before it starts")
    stage.add_argument("--atlas", type=int, choices=(2048, 4096, 8192),
                       help="Paint atlas size. Naming one selects the studio runner, which "
                            "writes lossless maps; unnamed, the legacy runner writes 2048 JPEG")
    stage.add_argument("--bake-scale", type=float,
                       help="Paint in sections: bake each section's views at about this many pixels a "
                            "texel (default: 1; 0 bakes them as upstream does)")
    stage.add_argument("--inpaint-reach", type=int,
                       help="Paint in sections or by parts: fill the texels no view saw only within at "
                            "least this many texels of each section's or piece's faces, wider where the "
                            "views left deeper gaps (default: 32; 0 fills the whole sheet, as before)")
    stage.add_argument("--separate-runs", action="store_true",
                       help="Paint in sections or by parts: start the painter once for each section or "
                            "piece instead of once for them all")
    stage.add_argument("--no-upscale", action="store_true",
                       help="Paint in sections or by parts: skip the painter's 4x upscale of each view "
                            "(each is resized to its bake size anyway; about 10 s a section saved)")
    stage.add_argument("--skip-views", nargs="?", const=True, metavar="ALONE,PART",
                       help="Paint in sections: leave a view out of a section's paint when it adds next "
                            "to nothing, under ALONE of the section's area painted from it alone and under "
                            "PART of the blend (bare: 0.01,0.10). About 6 s a view; a section that loses "
                            "one is painted differently in detail")
    stage.add_argument("--vocab",
                       help="Label parts: the part vocabulary, a JSON file or a name under "
                            "profiles/segmentation (e.g. skiff-parts)")
    stage.add_argument("--torch-python",
                       help="Label parts: a Python with torch, transformers and segment_anything "
                            "(default: $RAC_TORCH_PYTHON, then ComfyUI's portable Python). Sharpen-reference: "
                            "the painter's Python, when it is not the studio tree's own")
    stage.add_argument("--detail-runs-one-way", metavar="WHY",
                       help="Sharpen-reference: go ahead with a picture whose detail runs much finer one way "
                            "than the other because the material does (e.g. 'oak grain runs along the boards'). "
                            "Without it such a picture is stopped: it is what a wall flattened out of an angled "
                            "view looks like")
    stage.add_argument("--detail-region", action="append", nargs=5, metavar=("NAME", "X0", "Y0", "X1", "Y1"),
                       help="Sharpen-reference: check one non-directional area independently in source "
                            "pixels (right and bottom excluded). Repeat for multiple areas.")
    stage.add_argument("--detector", help="Label parts: the grounding-dino-base folder (default: $RAC_GROUNDING_DINO)")
    stage.add_argument("--sam", help="Label parts: sam_vit_b_01ec64.pth (default: $RAC_SAM_CHECKPOINT)")
    stage.add_argument("--parts", type=Path, help="Paint by parts: the labelling label-parts made (.npz)")
    stage.add_argument("--together", nargs="+",
                       help="Paint by parts: parts painted as one piece however far apart (default: the "
                            "vocabulary's own 'together' parts)")
    stage.add_argument("--surface", choices=("first", "parts"),
                       help="Paint by parts: roughness and metal from the first paint (default) or the part paints")
    stage.add_argument("--reuse-parts", type=Path,
                       help="Paint by parts: an earlier attempt whose pieces are reused where mesh and crop match")
    stage.add_argument("--target-triangles", type=int, help="Remesh target before the budget check")
    stage.add_argument("--voxel-resolution", type=int, help="Remesh grid resolution (default: 420)")
    stage.add_argument("--smooth-iterations", type=int, help="Remesh smoothing passes (default: 5)")
    stage.add_argument("--preserve-components", action="store_true", help="Keep separate substantive parts during remeshing")
    stage.add_argument("--smooth-lambda", type=float, help="Remesh smoothing strength (default: 0.28)")
    stage.add_argument("--dense", type=Path,
                       help="The dense original: the painted mesh a reduction is re-baked from, or the dense shape bake-shape bakes from")
    stage.add_argument("--reduction-report", type=Path,
                       help="The reduction's receipt: proves the re-bake pairs the right files "
                            "and offers the budget ladder to climb")
    stage.add_argument("--appearance-reference", type=Path,
                       help="What a re-baked candidate must look like (default: the dense mesh)")
    stage.add_argument("--reference-views", type=Path,
                       help="Fixed views of the appearance reference rendered earlier, reused "
                            "when they match it exactly")
    stage.add_argument("--uv-layout", choices=("auto", "keep", "fresh"),
                       help="Bake onto the reduction's own UVs (keep), a fresh unwrap, or keep "
                            "them unless the reduction damaged them (auto, the default)")
    stage.add_argument("--normal-resolution", type=int,
                       help="Re-baked normal map size (default: 2048)")
    stage.add_argument("--threads", type=int,
                       help="CPU threads for a re-bake's Blender runs (default: 8)")
    stage.add_argument("--no-climb", action="store_true",
                       help="Judge one re-baked candidate; do not reduce and re-bake the next "
                            "budget rung when it fails")
    stage.add_argument("--colour", help="The colour a model's glass was painted, e.g. teal")
    stage.add_argument("--transmission", type=float, help="How much the glass transmits, 0..1 (default: 0.85)")
    stage.add_argument("--minimum-share", type=float,
                       help="Refuse if the colour covers less of the model than this (default: 0.005)")
    stage.add_argument("--size-m", type=float,
                       help="Pixal3D geometry: the real size in metres, the longest side unless --size-is height")
    stage.add_argument("--mounts", help="Open-frame reference coordinates and foot spacing, as a JSON object")
    stage.add_argument("--check-outline", action="store_true", help="Measure the unpainted Pixal silhouettes at source resolution")
    stage.add_argument("--topology", choices=("closed", "open"),
                       help="Pixal3D game mesh: require a closed shell or preserve intentional open boundaries")
    stage.add_argument("--size-is", choices=("height", "width", "longest"),
                       help="Pixal3D geometry: whether --size-m is the height or the longest side (default: longest)")
    stage.add_argument("--pixal-resolution", type=int, choices=(512, 1024, 1536),
                       help="Pixal3D geometry: the generation's resolution (default: 1024)")
    stage.add_argument("--game-export", choices=("remesh", "clean", "solid"),
                       help="Pixal game mesh: native remeshing, native two-pass cleanup or closed-volume retopology")
    stage.add_argument("--vertex-target", type=int,
                       help="Pixal3D geometry: the game mesh's vertices, from Pixal's own simplifier "
                            "(default: 100000)")
    stage.add_argument("--up", choices=("shortest", "middle", "longest"),
                       help="Pixal3D geometry: which principal axis stands up (default: shortest, a boat; "
                            "longest for a lantern or column; middle for a panel on its edge)")
    stage.add_argument("--flip", action="store_true",
                       help="Pixal3D geometry: turn the levelled piece upside down")
    stage.add_argument("--repo-root", type=Path,
                       help="Pipeline checkout; required outside a source installation")
    stage.add_argument("--blender", help="Blender executable; defaults to $RAC_BLENDER")
    stage.add_argument("--timeout", type=int,
                       help="Seconds before the stage is abandoned (default: the stage's own; "
                            "3600 for most, 14400 for paint-sections, 7200 for label-parts and paint-parts)")
    stage.add_argument("--list", action="store_true",
                       help="Report the runnable stages and what is missing, and run nothing")

    budget = subcommands.add_parser(
        "budget", help="Decide a runtime triangle budget from what an asset is and its real size")
    budget.add_argument("--name", required=True,
                        help="The asset's name; words like 'throne', 'rail' or 'vines' decide its role")
    budget.add_argument("--dims", type=float, nargs=3, required=True, metavar=("X", "Y", "Z"),
                        help="Real dimensions in metres")
    budget.add_argument("--role", help="prop, modular, vegetation, hero or character; "
                                       "omit it and the name decides")
    budget.add_argument("--tier", help="A character's tier: hero, boss, elite, regular or npc; "
                                       "implies --role character")
    budget.add_argument("--notes", default="",
                        help="Free text that may promote the role, e.g. 'toppled giant statue'")
    budget.add_argument("--source-triangles", type=int,
                        help="The mesh's current count, so a source already in budget is kept")
    budget.add_argument("--repo-root", type=Path, help="A checkout whose budget table to use")

    cleanup_preflight = subcommands.add_parser(
        "cleanup-preflight", help="Verify an approved modeling mesh before cleanup"
    )
    cleanup_preflight.add_argument("job", type=Path)
    cleanup_preflight.add_argument("input_mesh", type=Path)

    cleanup_receipt = subcommands.add_parser(
        "cleanup-receipt", help="Record a conservative semantic-cleanup derivative"
    )
    cleanup_receipt.add_argument("job", type=Path)
    cleanup_receipt.add_argument("input_mesh", type=Path)
    cleanup_receipt.add_argument("output_mesh", type=Path)
    cleanup_receipt.add_argument("topology_report", type=Path)
    cleanup_receipt.add_argument("--output", type=Path)

    retopology_receipt = subcommands.add_parser(
        "retopology-receipt", help="Record a reviewed production-retopology derivative"
    )
    retopology_receipt.add_argument("job", type=Path)
    retopology_receipt.add_argument("input_mesh", type=Path)
    retopology_receipt.add_argument("output_mesh", type=Path)
    retopology_receipt.add_argument("report", type=Path)
    retopology_receipt.add_argument("--view", action="append", type=Path, required=True)
    retopology_receipt.add_argument("--topology-view", action="append", type=Path)
    retopology_receipt.add_argument("--approved-by", required=True)
    retopology_receipt.add_argument("--note", required=True)
    retopology_receipt.add_argument("--output", type=Path)
    retopology_receipt.add_argument("--authorization", type=Path,
                                    help="Hash-bound user delegation for an automation reviewer")
    retopology_receipt.add_argument(
        "--deformation-topology-reviewed", action="store_true",
        help="Attest that joint edge flow was inspected; required for articulated kinds")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "body-fit" and args.check:
            why = body_fit.not_ready()
            print(why or "ready")
            return 1 if why else 0
        if args.command == "body-fit":
            print_payload(body_fit.run(args))
            return 0
        if args.command == "gnm-fit":
            print_payload(gnm_fit.run(args))
            return 0
        if args.command == "face-rig":
            print_payload(face_rig.run(args))
            return 0
        if args.command == "face-live":
            face_rig.live(args)
            return 0
        if args.command == "body-live":
            body_live.live(args)
            return 0
        if args.command == "live-finish":
            print_payload(live_finish.run(args))
            return 0
        if args.command == "body-take":
            print_payload(body_live.bake_take(args))
            return 0
        if args.command == "game-weight":
            print_payload(game_weight.run(args))
            return 0
        if args.command == "paint-match":
            print_payload(paint_match.run_cli(args))
            return 0
        if args.command == "match-artwork":
            print_payload(artwork_match.run_cli(args))
            return 0
        if args.command == "portrait-finish":
            from . import portrait_finish

            print_payload(portrait_finish.run(args))
            return 0
        if args.command == "retention":
            print_payload(retention.preview(args.series))
            return 0
        if args.command == "polish-init":
            print_payload(polish_workflow.initialize(args))
            return 0
        if args.command == "polish":
            payload = polish_workflow.dispatch(args)
            print_payload(payload)
            return 3 if payload['status'] == 'awaiting_reference' else 0
        if args.command == "animation":
            payload = animation_workflow.dispatch(args)
            print_payload(payload)
            # A measurement with no baseline is None, not a failure.
            return 1 if isinstance(payload, dict) and payload.get("checks_passed") is False else 0
        if args.command == "export-animations":
            source, output = args.source.resolve(), args.output.resolve()
            if source == output or output.exists():
                raise ValueError("Choose a new output path; the source and earlier exports are immutable")
            content = select_animations(source.read_bytes(), args.clip)
            output.write_bytes(content)
            print_payload({"output": str(output), "clips": args.clip, "bytes": len(content)})
            return 0
        if args.command == "budget":
            print_payload(decide_budget(
                args.name, args.dims, args.role, args.notes, args.source_triangles,
                args.repo_root, args.tier))
            return 0
        if args.command in {"new", "plan"}:
            registry = load_registry()
        if args.command == "new":
            job = create_workspace(
                args.workspace_root,
                args.reference,
                args.asset_id,
                args.kind,
                args.articulation,
                registry,
                args.adapters,
                args.rig_backbone,
                args.skeleton_profile,
                args.maximum_vertices,
                args.maximum_triangles,
            )
            print(f"RAC_WORKSPACE_OK {job}")
            return 0
        if args.command == "plan":
            payload = plan(read_json(args.manifest), registry)
            if args.output:
                write_json(args.output, payload)
                print(f"RAC_PLAN_OK {args.output.resolve()}")
            else:
                print_payload(payload)
            return 0
        if args.command == "promote":
            state = promote_stage(
                args.job, args.stage, args.evidence, args.note, args.approved_by, args.status,
                replace=args.replace,
            )
            print(f"RAC_STAGE_RECORDED {args.stage}={state['stages'][args.stage]['status']}")
            return 0
        if args.command == "audit":
            payload = audit_workspace(args.job)
            if args.output:
                write_json(args.output, payload)
            print_payload(payload)
            return 0 if payload["ok"] else 1
        if args.command == "time-to-model":
            folders: list[Path] = []
            for folder in args.folders:
                if not folder.is_dir():
                    raise ValueError("There is no folder at {0}".format(folder))
                folders += models_under(folder) if args.each else [folder]
            summaries = [summarise_times(folder, args.pause_minutes * 60.0) for folder in folders]
            payload = {"schema": "reference-asset-compiler.time-to-model-set.v1", "models": summaries}
            if args.output:
                write_json(args.output, payload)
            if args.json:
                print_payload(payload)
            else:
                print(render_times(summaries, detail=not args.brief), end="")
            return 0
        if args.command == "cohort-audit":
            payload = audit_cohort(args.manifest, args.workspace_root)
            if args.output:
                write_json(args.output, payload)
            print_payload(payload)
            return 0 if payload["ok"] and payload["production_ready"] else 1
        if args.command == "geometry-preflight":
            repo_root = args.repo_root or checkout_root()
            if repo_root is None or not (repo_root / "workflows" / "geometry").is_dir():
                raise ValueError("Geometry preflight needs pipeline scripts: pass --repo-root "
                                 "pointing to a Reference Asset Compiler checkout")
            payload = validate_geometry_request(
                args.request, args.legacy_root, repo_root, args.workspace_root)
            if args.output:
                write_json(args.output, payload)
            print_payload(payload)
            return 0
        if args.command == "run-stage":
            if args.list or not args.stage:
                # Capability preflight: what could run here, and what is
                # missing if it could not. Nothing is executed.
                payload = describe_stages(args.repo_root, args.blender, args.legacy_root)
                print_payload(payload)
                return 0
            for required, name in ((args.source, "--source"), (args.output, "--output"),
                                   (args.report, "--report")):
                if required is None:
                    raise ValueError("Running a stage needs {0}".format(name))
            payload = run_stage(
                args.stage, args.source, args.output, args.report,
                args.repo_root, args.blender, args.timeout, args.textures,
                args.legacy_root, {
                    "asset_name": args.asset_name,
                    "seed": args.seed,
                    "steps": args.steps,
                    "octree_resolution": args.octree_resolution,
                    "chunks": args.chunks,
                    "size": args.size,
                    "size_adjust": args.size_adjust,
                    "triangle_budget": args.triangle_budget,
                    "role": args.role,
                    "asset_notes": args.asset_notes,
                    "weight_factor": args.weight_factor,
                    "maximum_p99_m": args.maximum_p99_m,
                    "maximum_max_m": args.maximum_max_m,
                    "allow_triangulated_glb": args.allow_triangulated_glb or None,
                    "require_uvs": args.require_uvs or None,
                    "assign": args.assign or None,
                    "samples": args.samples,
                    "distance": args.distance,
                    "edge_wear": args.edge_wear,
                    "relief_from_paint": args.relief_from_paint,
                    "relief_tilt": args.relief_tilt,
                    "geometry": args.geometry,
                    "minimum_fit": args.minimum_fit,
                    "no_occlusion": args.no_occlusion,
                    "directions": args.directions,
                    "most": args.most,
                    "largest_part": args.largest_part,
                    "ignore_transparency": args.ignore_transparency or None,
                    "colour_size": args.colour_size,
                    "data_size": args.data_size,
                    "quality": args.quality,
                    "texture_format": args.texture_format,
                    "runtime_derivative": args.runtime_derivative or None,
                    "reference": args.reference,
                    "joints": args.joints,
                    "views": args.views,
                    "resolution": args.resolution,
                    "atlas": args.atlas,
                    "head_from": args.head_from,
                    "head_end": args.head_end,
                    "feather": args.feather,
                    "roughness_floor": args.roughness_floor,
                    "metallic": args.metallic,
                    "section": args.section,
                    "overlap": args.overlap,
                    "context": args.context,
                    "bake_scale": args.bake_scale,
                    "inpaint_reach": args.inpaint_reach,
                    "separate_runs": args.separate_runs or None,
                    "no_upscale": args.no_upscale or None,
                    "skip_views": args.skip_views,
                    "reuse_sections": args.reuse_sections,
                    "focus_faces": args.focus_faces,
                    "keep_colour": args.keep_colour,
                    "keep_tone": args.keep_tone,
                    "min_length": args.min_length,
                    "max_sections": args.max_sections,
                    "min_free_vram": args.min_free_vram,
                    "target_triangles": args.target_triangles,
                    "voxel_resolution": args.voxel_resolution,
                    "smooth_iterations": args.smooth_iterations,
                    "preserve_components": args.preserve_components,
                    "smooth_lambda": args.smooth_lambda,
                    "colour": args.colour,
                    "transmission": args.transmission,
                    "minimum_share": args.minimum_share,
                    "dense": args.dense,
                    "cage": args.cage,
                    "fallback_cages": args.fallback_cages,
                    "max_ray": args.max_ray,
                    "reduction_report": args.reduction_report,
                    "appearance_reference": args.appearance_reference,
                    "reference_views": args.reference_views,
                    "uv_layout": args.uv_layout,
                    "normal_resolution": args.normal_resolution,
                    "threads": args.threads,
                    "no_climb": args.no_climb or None,
                    "vocab": args.vocab,
                    "torch_python": args.torch_python,
                    "detail_runs_one_way": args.detail_runs_one_way,
                    "detail_region": args.detail_region,
                    "detector": args.detector,
                    "sam": args.sam,
                    "parts": args.parts,
                    "together": args.together,
                    "surface": args.surface,
                    "reuse_parts": args.reuse_parts,
                    "size_m": args.size_m,
                    "size_is": args.size_is,
                    "topology": args.topology,
                    "pixal_resolution": args.pixal_resolution,
                    "vertex_target": args.vertex_target,
                    "game_export": args.game_export, "mounts": args.mounts, "check_outline": args.check_outline,
                    "up": args.up,
                    "flip": args.flip or None,
                })
            print_payload(payload)
            return 0 if payload["ok"] else 1
        if args.command == "cleanup-preflight":
            print_payload(validate_cleanup_input(args.job, args.input_mesh))
            return 0
        if args.command == "cleanup-receipt":
            print_payload(record_cleanup_receipt(
                args.job,
                args.input_mesh,
                args.output_mesh,
                args.topology_report,
                args.output,
            ))
            return 0
        if args.command == "retopology-receipt":
            print_payload(record_retopology_receipt(
                args.job, args.input_mesh, args.output_mesh, args.report,
                args.view, args.approved_by, args.note, args.topology_view, args.output,
                args.authorization, args.deformation_topology_reviewed,
            ))
            return 0
    except (OSError, KeyError, ValueError, TypeError) as error:
        print(f"RAC_ERROR {error}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
