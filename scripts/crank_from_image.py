"""Run the reference-image pipeline without an AI coding agent.

The command is deliberately resumable. It advances deterministic stages until
it reaches a visual gate, prints the evidence to inspect, and exits cleanly.
Run the same command again with the matching ``--approve-*-by`` option after a
person has reviewed those images.

Static props can advance from one image through a packaged UE5 payload. The
articulated route currently stops after modeling approval because generic,
deformation-aware retopology and rig export are not production-complete.

Example:
  python scripts/crank_from_image.py brass-lantern D:/art/lantern.png \
      --kind static_prop --height 0.55 \
      --height-reason "Measured against the 0.9 m table in the concept sheet."
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import meshy_geometry  # noqa: E402
import rac_env  # noqa: E402
from reference_asset_compiler.approvals import (  # noqa: E402
    MODELING_VIEW_NAMES,
    record_modeling_derivative,
    texture_evidence_paths,
)
from reference_asset_compiler.io import read_json, sha256_file  # noqa: E402
from reference_asset_compiler.retopology import record_retopology_receipt  # noqa: E402
from reference_asset_compiler.prop_publication import normalization_report  # noqa: E402
from reference_asset_compiler.workspace import (  # noqa: E402
    audit_workspace,
    create_workspace,
    promote_stage,
)

OPERATOR_SCHEMA = "reference-asset-compiler.operator-run.v1"
SUPPORTED_COMPLETE_KINDS = {"static_prop"}
ARTICULATED_KINDS = {"humanoid", "mascot"}
HUNYUAN_ADAPTER = "hunyuan3d_2_1"


def child_env(studio_root: Path | None = None) -> dict[str, str]:
    env = rac_env.child_env(studio_root)
    env.pop("MESHY_API_KEY", None)
    return env


def geometry_adapter(args: argparse.Namespace) -> str:
    return getattr(args, "geometry_adapter", HUNYUAN_ADAPTER)


def load_json(path: Path) -> dict[str, Any]:
    """Receipts written by the PowerShell launchers may carry a UTF-8 BOM."""
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def run(command: list[Any], label: str, studio_root: Path | None = None) -> None:
    print("\n[OPERATOR] {0}".format(label), flush=True)
    # Bound short direct Blender steps; inference wrappers keep their own lifecycle.
    timeout = (rac_env.BLENDER_STEP_TIMEOUT if "--python-exit-code" in command else None)
    completed = subprocess.run(
        [str(value) for value in command], cwd=ROOT, env=child_env(studio_root), timeout=timeout,
    )
    if completed.returncode:
        raise RuntimeError("{0} failed with exit code {1}".format(label, completed.returncode))


def run_stage(command: list[Any], label: str, outputs: list[Path],
              studio_root: Path | None = None) -> None:
    """Run a stage that must leave every path in `outputs` behind.

    Blender exits 0 when it is not told otherwise, so the exit code alone is
    not evidence that a report was written; require the files back.
    """
    run(command, label, studio_root)
    missing = [str(path) for path in outputs if not Path(path).is_file()]
    if missing:
        raise RuntimeError("{0} exited 0 without writing: {1}".format(label, ", ".join(missing)))


def powershell() -> str:
    executable = shutil.which("pwsh") or shutil.which("powershell")
    if not executable:
        raise RuntimeError("PowerShell 5.1 or 7 is required on the current Windows route")
    return executable


def powershell_command(script: Path, *arguments: Any) -> list[Any]:
    """Launch one wrapper the same way on every machine.

    -NoProfile keeps a user's profile out of the launch; -ExecutionPolicy
    Bypass keeps a machine's default Restricted policy from refusing a script
    the repository ships. Neither changes what the wrapper does.
    """
    return [powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            script, *arguments]


def require_source_match(job: Path, image: Path) -> dict[str, Any]:
    intake = read_json(job / "intake.json")
    if intake.get("source", {}).get("sha256") != sha256_file(image):
        raise ValueError("existing workspace belongs to a different reference image")
    report = audit_workspace(job)
    if not report["ok"]:
        raise ValueError("workspace audit failed: {0}".format("; ".join(report["failures"])))
    return intake


def ensure_workspace(args: argparse.Namespace) -> tuple[Path, dict[str, Any]]:
    job = ROOT / "work" / args.asset_id
    image = args.image.resolve()
    if job.exists() and any(job.iterdir()):
        return job, require_source_match(job, image)
    registry = read_json(ROOT / "configs" / "model-adapters.json")
    articulation = "static" if args.kind == "static_prop" else "required"
    backbone = "auto_rig_pro" if args.kind == "humanoid" else None
    created = create_workspace(
        ROOT / "work",
        image,
        args.asset_id,
        args.kind,
        articulation,
        registry,
        ([meshy_geometry.ADAPTER, HUNYUAN_ADAPTER]
         if geometry_adapter(args) == meshy_geometry.ADAPTER else [HUNYUAN_ADAPTER]),
        backbone,
        args.skeleton_profile,
        args.maximum_vertices,
        args.maximum_triangles,
    )
    print("[OPERATOR] workspace {0}".format(created))
    return created, read_json(created / "intake.json")


def attempt_paths(args: argparse.Namespace, job: Path) -> tuple[str, Path, Path]:
    if geometry_adapter(args) == meshy_geometry.ADAPTER:
        attempt_name = "meshy-single-attempt{0:03d}".format(args.attempt)
    else:
        attempt_name = "hy3d-single-seed{0}-attempt{1:03d}".format(args.seed, args.attempt)
    output = job / "candidates" / attempt_name
    request = job / "requests" / (attempt_name + ".json")
    return attempt_name, output, request


def require_ledgered_attempt(args: argparse.Namespace, job: Path) -> None:
    """A second geometry attempt cannot join a ledger that already passed.

    `generate_candidates` is recorded once, hash-bound to one candidate. Every
    later stage hangs off that hash, so `--attempt 2` after attempt 1 passed
    would generate a mesh nothing downstream can ever reference -- GPU time
    spent on a dead end. Refuse up front, before a request file is written.
    """
    state = read_json(job / "state.json")
    stage = state["stages"].get("generate_candidates") or {}
    if stage.get("status") != "passed":
        return
    _, output, _ = attempt_paths(args, job)
    candidate = (output / "candidate.glb").resolve()
    try:
        display = str(candidate.relative_to(job.resolve())).replace("\\", "/")
    except ValueError:
        display = str(candidate)
    recorded = [row.get("path") for row in stage.get("evidence", [])]
    if display in recorded:
        return
    seed = (" (seed {0})".format(args.seed)
            if geometry_adapter(args) == HUNYUAN_ADAPTER else "")
    raise ValueError(
        "generate_candidates already passed for this asset with {0}; --attempt {1}{2} "
        "can never be ledgered here. Use a new asset id to generate "
        "another candidate.".format(
            ", ".join(path for path in recorded if path and path.endswith(".glb")) or
            "a retained candidate",
            args.attempt, seed))


def generation_request(
    args: argparse.Namespace, job: Path, intake: dict[str, Any]
) -> tuple[Path, Path, Path]:
    attempt_name, output, request = attempt_paths(args, job)
    payload = {
        "schema": "reference-asset-compiler.hy3d-geometry-request.v1",
        "mode": "single_view",
        "asset_id": args.asset_id,
        "workspace": "${{RAC_REPO_ROOT}}/work/{0}".format(args.asset_id),
        "source_authority": {
            "path": "${{RAC_REPO_ROOT}}/work/{0}/{1}".format(
                args.asset_id, intake["source"]["path"]
            ),
            "sha256": intake["source"]["sha256"],
        },
        "inputs": [
            {
                "view": "primary",
                "path": "${{RAC_REPO_ROOT}}/work/{0}/{1}".format(
                    args.asset_id, intake["source"]["path"]
                ),
                "sha256": intake["source"]["sha256"],
            }
        ],
        "parameters": {
            "seed": args.seed,
            "steps": args.steps,
            "octree_resolution": args.octree_resolution,
            "chunks": args.chunks,
        },
        "output_directory": "${{RAC_REPO_ROOT}}/work/{0}/candidates/{1}".format(
            args.asset_id, attempt_name
        ),
    }
    if geometry_adapter(args) == meshy_geometry.ADAPTER:
        payload["schema"] = "reference-asset-compiler.meshy-geometry-request.v1"
        payload["parameters"] = {
            **meshy_geometry.PARAMETERS,
            "ai_model": meshy_geometry.validate_model(args.meshy_model),
        }
    encoded = json.dumps(payload, indent=2) + "\n"
    request.parent.mkdir(parents=True, exist_ok=True)
    if request.exists() and request.read_text(encoding="utf-8") != encoded:
        raise ValueError("attempt request already exists with different settings: {0}".format(request))
    request.write_text(encoded, encoding="utf-8")
    return request, output / "candidate.glb", output / "candidate-receipt.json"


def ensure_geometry(
    args: argparse.Namespace, job: Path, request: Path, candidate: Path, receipt: Path
) -> None:
    state = read_json(job / "state.json")
    use_meshy = geometry_adapter(args) == meshy_geometry.ADAPTER
    if candidate.is_file() and receipt.is_file():
        retained = load_json(receipt)
        if retained.get("candidate_sha256") != sha256_file(candidate):
            raise ValueError("retained geometry candidate no longer matches its receipt")
        if use_meshy and retained.get("request_sha256") != sha256_file(request):
            raise ValueError("retained Meshy candidate no longer matches its request")
    elif use_meshy:
        if meshy_geometry.ADAPTER not in read_json(job / "routing.json")["geometry_candidates"]:
            raise ValueError("this workspace does not allow Meshy geometry; use a new asset id")
        source = read_json(job / "intake.json")["source"]
        meshy_geometry.run_candidate(job / source["path"], source["sha256"], request,
                                     candidate, receipt)
    elif candidate.exists() or receipt.exists() or candidate.parent.exists():
        raise ValueError(
            "geometry attempt is partial; preserve it and choose --attempt {0}".format(args.attempt + 1)
        )
    else:
        run_stage(
            powershell_command(
                ROOT / "scripts" / "run_hy3d_geometry.ps1",
                "-Request", request,
                "-LegacyRoot", args.studio_root,
                "-CompilerPython", sys.executable,
            ),
            "direct Hunyuan3D single-view geometry",
            [candidate, receipt],
            args.studio_root,
        )
    if state["stages"]["generate_candidates"]["status"] == "pending":
        promote_stage(
            job,
            "generate_candidates",
            [candidate, receipt],
            "Hash-bound single-image {0} candidate retained.".format(
                "Meshy" if use_meshy else "Hunyuan3D"
            ),
            "crank_from_image.py",
        )


def blender(script: str, *values: Any) -> list[Any]:
    """The argv for one Blender stage; `--python-exit-code 1` comes with it."""
    return rac_env.blender_command(script, *values)


def write_static_recipe(
    args: argparse.Namespace,
    job: Path,
    intake: dict[str, Any],
    candidate: Path,
    receipt: Path,
    description: dict[str, Any],
) -> Path:
    recipe = job / "operator" / "static-prop-recipe.json"
    adapter = load_json(receipt)["adapter"]
    materials = description.get("materials") or []
    renames = {
        name: "M_{0}_{1}".format(
            "".join(part.capitalize() for part in args.asset_id.split("-")),
            "Body" if index == 0 else "Part{0}".format(index),
        )
        for index, name in enumerate(materials)
    }
    payload = {
        "asset_id": args.asset_id,
        "kind": "static_prop",
        "articulation": "static",
        "skeleton_profile": None,
        "source": {
            "authority_fbx": str(candidate),
            "reference_authority": str((job / intake["source"]["path"]).resolve()),
            "candidate_lineage_report": str(receipt),
            "candidate_lineage_sha256": sha256_file(receipt),
            "geometry_adapter": adapter,
            "candidate_sha256": sha256_file(candidate),
            "reference_sha256": intake["source"]["sha256"],
            "note": ("Single-image Meshy geometry; texture is authored after retopology."
                     if adapter == meshy_geometry.ADAPTER else
                     "Direct single-image Hunyuan geometry; texture is authored after retopology."),
        },
        "material_textures": {},
        "normalize": {
            "mesh_name": "SM_" + "".join(
                part.capitalize() for part in args.asset_id.split("-")
            ),
            "target_height_m": args.height,
            "target_height_reason": args.height_reason,
            "recenter": True,
            "yaw_degrees": 0.0,
            "material_renames": renames,
        },
    }
    encoded = json.dumps(payload, indent=2) + "\n"
    recipe.parent.mkdir(parents=True, exist_ok=True)
    if recipe.exists() and recipe.read_text(encoding="utf-8") != encoded:
        raise ValueError("operator recipe changed; use a new asset id rather than overwriting it")
    recipe.write_text(encoded, encoding="utf-8")
    return recipe


def ensure_modeling_review(
    args: argparse.Namespace,
    job: Path,
    intake: dict[str, Any],
    candidate: Path,
    receipt: Path,
) -> tuple[Path, Path]:
    if args.kind == "static_prop":
        describe = job / "operator" / "candidate-description.json"
        texture_dir = job / "operator" / "candidate-textures"
        if not describe.is_file():
            run_stage(blender("describe_mesh.py", candidate, texture_dir, describe),
                      "measure geometry", [describe])
        description = read_json(describe)
        if description.get("has_armature"):
            raise ValueError("generated candidate unexpectedly contains an armature")
        recipe = write_static_recipe(args, job, intake, candidate, receipt, description)
        normalized = ROOT / "out" / args.asset_id / (args.asset_id + ".fbx")
        manifest = normalized.with_suffix(".ue5import.json")
        if not normalized.is_file() or not manifest.is_file():
            run([sys.executable, ROOT / "scripts" / "compile_prop.py", recipe], "normalize prop")
        artifact = normalization_report(job, manifest)
        modeling = normalized
        operations = ["normalize_scale_origin"]
        artifacts = [artifact]
    else:
        modeling = candidate
        operations = ["direct_ai_candidate"]
        artifacts = []

    views = job / "modeling" / "fixed-views"
    if not all((views / name).is_file() for name in MODELING_VIEW_NAMES):
        if views.exists() and any(views.iterdir()):
            raise ValueError("modeling review directory is partial; preserve it and use a new asset id")
        run_stage(blender("render_turnaround.py", modeling, views, 1024), "render modeling review",
                  [views / name for name in MODELING_VIEW_NAMES])
    lineage, lineage_artifacts = record_modeling_derivative(
        job, candidate, modeling, operations, artifacts
    )
    if args.approve_modeling_by:
        state = read_json(job / "state.json")
        if state["stages"]["modeling_approval"]["status"] == "pending":
            promote_stage(
                job,
                "modeling_approval",
                [modeling, lineage, *lineage_artifacts,
                 *(views / name for name in MODELING_VIEW_NAMES)],
                args.modeling_note,
                args.approve_modeling_by,
            )
    return modeling, views


def write_passthrough_retopology(
    cleaned: Path, topology: dict[str, Any], description: dict[str, Any], output: Path
) -> None:
    after = topology.get("roundtrip") or topology.get("after") or {}
    failures = []
    if after.get("boundary_edges") != 0:
        failures.append("boundary edges remain")
    if after.get("non_manifold_edges") != 0:
        failures.append("non-manifold edges remain")
    payload = {
        "schema": "reference-asset-compiler.production-retopology-candidate.v1",
        "status": "mechanical_pass" if not failures else "failed",
        "backend": "under-budget semantic-cleanup passthrough",
        "source": {"path": str(cleaned), "sha256": sha256_file(cleaned)},
        "output": {
            "path": str(cleaned),
            "sha256": sha256_file(cleaned),
            "vertices": int(description["verts"]),
            "triangles": int(description["tris"]),
            "quad_fraction": 0.0,
            "boundary_edges": int(after.get("boundary_edges", -1)),
            "nonmanifold_edges": int(after.get("non_manifold_edges", -1)),
        },
        "failures": failures,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def ensure_retopology(
    args: argparse.Namespace, job: Path, modeling: Path
) -> tuple[Path, Path, Path]:
    cleanup_dir = job / "cleanup" / "operator-attempt001"
    cleaned = cleanup_dir / "cleaned.blend"
    cleanup_report = cleanup_dir / "topology.json"
    if not cleaned.is_file() or not cleanup_report.is_file():
        if cleanup_dir.exists() and any(cleanup_dir.iterdir()):
            raise ValueError("cleanup attempt is partial; preserve it and use a new asset id")
        run_stage(
            powershell_command(
                ROOT / "scripts" / "run_semantic_cleanup.ps1",
                "-Job", job, "-InputMesh", modeling,
                "-OutputDirectory", cleanup_dir,
                "-CompilerPython", sys.executable,
            ),
            "semantic cleanup",
            [cleaned, cleanup_report],
        )

    description_path = cleanup_dir / "description.json"
    if not description_path.is_file():
        run_stage(
            blender("describe_mesh.py", cleaned, cleanup_dir / "textures", description_path),
            "measure cleaned geometry",
            [description_path],
        )
    description = read_json(description_path)
    retopo_dir = job / "retopology" / "operator-attempt001"
    if description["tris"] > args.maximum_triangles:
        retopo = retopo_dir / "voxel-qem-candidate.glb"
        report = retopo_dir / "reduction-report.json"
        if not retopo.is_file() or not report.is_file():
            if retopo_dir.exists() and any(retopo_dir.iterdir()):
                raise ValueError("retopology attempt is partial; preserve it and choose a new asset id")
            run_stage(
                powershell_command(
                    ROOT / "scripts" / "run_voxel_qem_reduction.ps1",
                    "-InputMesh", cleaned, "-OutputDirectory", retopo_dir,
                    "-TriangleBudget", args.maximum_triangles,
                    "-TargetTriangles", args.target_triangles,
                    "-CompilerPython", sys.executable,
                ),
                "voxel/QEM runtime reduction",
                [retopo, report],
            )
    else:
        retopo = cleaned
        report = retopo_dir / "passthrough-report.json"
        if not report.is_file():
            write_passthrough_retopology(cleaned, load_json(cleanup_report), description, report)

    review = retopo_dir / "fixed-views"
    if not all((review / name).is_file() for name in MODELING_VIEW_NAMES):
        if review.exists() and any(review.iterdir()):
            raise ValueError("retopology review is partial; preserve it and use a new asset id")
        run_stage(blender("render_turnaround.py", retopo, review, 1024), "render topology review",
                  [review / name for name in MODELING_VIEW_NAMES])

    if args.approve_retopology_by:
        state = read_json(job / "state.json")
        if state["stages"]["production_retopology"]["status"] == "pending":
            receipt = record_retopology_receipt(
                job,
                cleaned,
                retopo,
                report,
                [review / name for name in MODELING_VIEW_NAMES],
                args.approve_retopology_by,
                args.retopology_note,
            )
            receipt_path = Path(receipt["receipt"])
            promote_stage(
                job,
                "production_retopology",
                [cleaned, retopo, report, receipt_path,
                 *(review / name for name in MODELING_VIEW_NAMES)],
                args.retopology_note,
                args.approve_retopology_by,
            )
    return retopo, report, review


def recovered_paint_maps(directory: Path, paint_obj: Path, uv_obj: Path, reference: Path):
    receipt = read_json(directory / "recovery.json")
    if (receipt.get("schema") != "reference-asset-compiler.fullsize-paint-recovery.v1"
            or receipt.get("source_validation_sha256") != sha256_file(paint_obj.with_suffix(".validation.json"))
            or receipt.get("source_obj_sha256") != sha256_file(paint_obj)
            or receipt.get("source_uv_transport_sha256") != sha256_file(uv_obj)
            or receipt.get("reference_sha256") != sha256_file(reference)):
        raise ValueError("Recovered maps do not belong to this exact paint/UV/reference authority")
    selected = {}
    for channel in ("BaseColor", "Metallic", "Roughness"):
        path = directory / (channel + ".png")
        if receipt["output_maps"][channel]["sha256"] != sha256_file(path):
            raise ValueError("Recovered map hash changed: " + channel)
        selected[channel] = path
    return selected


def require_matching_texture_package(
    prod: Path, uv_blend: Path, maps: dict[str, Path], package_name: str
) -> None:
    """A retained package is reused only if it was built from THESE inputs.

    retopo.json records the UV authority hash and the source map hashes it was
    bound to. If the current UV attempt or paint maps differ, the retained
    package belongs to a different texture and must not be promoted as this one.
    """
    retopo = load_json(prod / "retopo.json")
    mismatched = []
    if retopo.get("source_uv_authority_sha256") != sha256_file(uv_blend):
        mismatched.append("UV authority")
    sources = (retopo.get("texture_lineage") or {}).get("sources") or {}
    for channel, path in maps.items():
        recorded = (sources.get(channel) or {}).get("sha256")
        if not path.is_file() or recorded != sha256_file(path):
            mismatched.append(channel)
    if mismatched:
        raise ValueError(
            "retained texture package {0} was built from a different {1}; preserve it and "
            "pick a new --texture-package-name".format(prod, ", ".join(mismatched)))


def ensure_texture(
    args: argparse.Namespace, job: Path, intake: dict[str, Any], retopo: Path
) -> Path:
    uv_dir = job / "texture" / ("operator-uv-attempt{0:03d}".format(args.uv_attempt))
    uv_blend = uv_dir / "uv-authority.blend"
    uv_obj = uv_dir / "texture-transport.obj"
    uv_report = uv_dir / "uv-transport-report.json"
    if not all(path.is_file() for path in (uv_blend, uv_obj, uv_report)):
        if uv_dir.exists() and any(uv_dir.iterdir()):
            raise ValueError("UV attempt is partial; preserve it, diagnose, then explicitly choose a new --uv-attempt")
        run_stage(
            powershell_command(
                ROOT / "scripts" / "run_texture_uv_prep.ps1",
                "-InputMesh", retopo, "-OutputDirectory", uv_dir,
                "-CompilerPython", sys.executable,
                *(["-AllowTriangulatedGlb"] if args.kind == "static_prop" else []),
            ),
            "geometry-locked UV preparation",
            [uv_blend, uv_obj, uv_report],
        )

    paint_dir = job / "texture" / "operator-hy3d21-attempt001"
    paint_obj = paint_dir / "painted.obj"
    validation = paint_dir / "painted.validation.json"
    if not validation.is_file():
        if paint_dir.exists() and any(paint_dir.iterdir()):
            raise ValueError("paint attempt is partial; preserve it and use a new asset id")
        paint_dir.mkdir(parents=True, exist_ok=True)
        run_stage(
            powershell_command(
                ROOT / "scripts" / "run_hy3d21_texture.ps1",
                "-Mesh", uv_obj,
                "-Reference", (job / intake["source"]["path"]).resolve(),
                "-OutputObj", paint_obj,
                "-LegacyRoot", args.studio_root,
                "-Views", args.texture_views,
                "-Resolution", args.texture_resolution,
                "-DiagnosticsDir", paint_dir / "diagnostics",
            ),
            "direct Hunyuan3D-Paint PBR texturing",
            [validation],
            args.studio_root,
        )

    maps = {"BaseColor": paint_obj.with_suffix(".jpg"),
            "Metallic": paint_obj.with_name(paint_obj.stem + "_metallic.jpg"),
            "Roughness": paint_obj.with_name(paint_obj.stem + "_roughness.jpg")}
    if args.paint_map_directory:
        maps = recovered_paint_maps(args.paint_map_directory, paint_obj, uv_obj,
                                    (job / intake["source"]["path"]).resolve())
    prod = job / args.texture_package_name
    if (prod / "retopo.json").is_file():
        require_matching_texture_package(prod, uv_blend, maps, args.texture_package_name)
    else:
        run(
            [
                sys.executable,
                ROOT / "scripts" / "package_character_texture.py",
                args.asset_id,
                "--uv-authority", uv_blend,
                "--base-color", maps["BaseColor"],
                "--metallic", maps["Metallic"],
                "--roughness", maps["Roughness"],
                "--profile", ROOT / "profiles" / "skeletons" / "static_prop.json",
                "--output-name", args.texture_package_name,
                "--target-height", args.height,
                "--height-reason", args.height_reason,
            ],
            "package PBR texture payload",
        )

    retopo_payload = read_json(prod / "retopo.json")
    if not retopo_payload.get("ok"):
        raise ValueError(
            "retained texture package did not pass its mechanical gate; "
            "inspect {0} and do not approve it".format(prod / "gate-tex.json")
        )
    state = read_json(job / "state.json")
    if state["stages"]["unwrap_and_bake"]["status"] == "pending":
        evidence = [uv_blend, uv_obj, uv_report, validation, prod / "retopo.json",
                    prod / "gate-tex.json"]
        execution_receipt = paint_obj.with_suffix(".execution.json")
        if execution_receipt.is_file():
            evidence.append(execution_receipt)
        if args.paint_map_directory:
            evidence.append(args.paint_map_directory / "recovery.json")
        evidence.extend(prod / value for value in retopo_payload["baked"].values())
        promote_stage(
            job,
            "unwrap_and_bake",
            evidence,
            "UV transport and topology-locked Hunyuan PBR maps passed mechanical gates.",
            "crank_from_image.py",
        )
    if args.approve_texture_by:
        state = read_json(job / "state.json")
        if state["stages"]["texture_approval"]["status"] == "pending":
            promote_stage(
                job,
                "texture_approval",
                texture_evidence_paths(prod, retopo_payload),
                args.texture_note,
                args.approve_texture_by,
            )
    return prod


def import_ue5(args: argparse.Namespace) -> None:
    project = (args.ue5_project or (ROOT / "work" / "ue5-validate" / "RacValidate.uproject"))
    if not project.is_file():
        raise FileNotFoundError(
            "UE5 validation project is missing; run scripts/setup_ue5_project.ps1 first"
        )
    unreal = Path(rac_env.find_unreal_cmd())
    env = child_env(args.studio_root)
    env["RAC_ROOT"] = str(ROOT)
    # Import this asset's production payload alone, and keep its verification
    # report inside its own workspace. import_and_verify.py otherwise walks every
    # manifest under out/ and writes one shared work/ue5-verify.json, so two
    # assets imported in turn would each overwrite the other's evidence.
    env["RAC_ASSET_IDS"] = args.asset_id + "-production"
    verify_report = ROOT / "work" / args.asset_id / "ue5-verify.json"
    if verify_report.is_file():
        verify_report.unlink()
    env["RAC_VERIFY_REPORT"] = str(verify_report)
    completed = subprocess.run(
        [
            str(unreal), str(project),
            "-ExecutePythonScript=" + str(ROOT / "scripts" / "ue5" / "import_and_verify.py"),
            "-unattended", "-nop4", "-nosplash", "-stdout",
        ],
        cwd=ROOT,
        env=env,
    )
    if completed.returncode:
        raise RuntimeError("UE5 import and verification failed")
    if not verify_report.is_file():
        raise RuntimeError("UE5 exited 0 without writing {0}".format(verify_report))
    run([sys.executable, ROOT / "scripts" / "record_ue5_import.py", args.asset_id,
         "--report", verify_report],
        "record manifest-bound UE5 import")


def write_operator_receipt(
    args: argparse.Namespace, job: Path, request: Path, status: str, next_gate: str | None
) -> None:
    path = job / "operator" / "operator-run.json"
    payload = {
        "schema": OPERATOR_SCHEMA,
        "asset_id": args.asset_id,
        "source_image": str(args.image.resolve()),
        "source_sha256": sha256_file(args.image.resolve()),
        "geometry_request": str(request),
        "geometry_request_sha256": sha256_file(request),
        "uv_attempt": args.uv_attempt,
        "texture_package_name": args.texture_package_name,
        "paint_map_directory": str(args.paint_map_directory.resolve()) if args.paint_map_directory else None,
        "status": status,
        "next_gate": next_gate,
        "codex_required": False,
        "comfyui_required": False,
        "complete_route_supported": args.kind in SUPPORTED_COMPLETE_KINDS,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def print_gate(gate: str, directory: Path, option: str) -> None:
    print("\n[OPERATOR] PAUSE -- {0}".format(gate))
    print("[OPERATOR] Review the four views in {0}".format(directory))
    print("[OPERATOR] Then rerun the same command with {0} \"Your Name\".".format(option))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("asset_id")
    parser.add_argument("image", type=Path)
    parser.add_argument("--kind", choices=("static_prop", "humanoid", "mascot"),
                        default="static_prop")
    parser.add_argument("--height", type=float)
    parser.add_argument("--height-reason")
    parser.add_argument("--skeleton-profile")
    parser.add_argument("--studio-root", type=Path,
                        default=Path(os.environ["RAC_LEGACY_ROOT"])
                        if os.environ.get("RAC_LEGACY_ROOT") else None)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--geometry-adapter", choices=(HUNYUAN_ADAPTER, meshy_geometry.ADAPTER),
                        default=HUNYUAN_ADAPTER)
    parser.add_argument("--meshy-model", default=meshy_geometry.PARAMETERS["ai_model"],
                        help="Meshy geometry model (default: %(default)s)")
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--uv-attempt", type=int, default=1)
    parser.add_argument("--texture-package-name", default="prod-v2")
    parser.add_argument("--paint-map-directory", type=Path,
                        help="Full-size maps from recover_fullsize_paint_maps.py, with hash-bound recovery.json")
    parser.add_argument("--steps", type=int, default=40)
    parser.add_argument("--octree-resolution", type=int, choices=(256, 384, 512), default=512)
    parser.add_argument("--chunks", type=int, default=20000)
    parser.add_argument("--maximum-vertices", type=int, default=15000)
    parser.add_argument("--maximum-triangles", type=int, default=20000)
    parser.add_argument("--target-triangles", type=int, default=18000)
    parser.add_argument("--texture-views", type=int, choices=range(6, 13), default=6)
    parser.add_argument("--texture-resolution", type=int, choices=(512, 768), default=512)
    parser.add_argument("--approve-modeling-by")
    parser.add_argument("--modeling-note", default="Approved against the source in four views.")
    parser.add_argument("--approve-retopology-by")
    parser.add_argument("--retopology-note", default="Runtime topology approved in four views.")
    parser.add_argument("--approve-texture-by")
    parser.add_argument("--texture-note", default="PBR texture approved in four calibrated views.")
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--import-ue5", action="store_true")
    parser.add_argument("--ue5-project", type=Path)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", args.asset_id):
        print("[OPERATOR] FAILED: asset_id must be lower-case-hyphenated")
        return 2
    if not args.image.resolve().is_file():
        print("[OPERATOR] FAILED: image does not exist: {0}".format(args.image.resolve()))
        return 2
    if args.attempt < 1 or args.uv_attempt < 1:
        print("[OPERATOR] FAILED: --attempt and --uv-attempt must be at least 1")
        return 2
    if not re.fullmatch(r"prod-[a-z0-9]+(?:-[a-z0-9]+)*", args.texture_package_name):
        print("[OPERATOR] FAILED: --texture-package-name must be a local prod-* name")
        return 2
    if args.kind == "static_prop" and (not args.height or not args.height_reason):
        print("[OPERATOR] FAILED: static props require --height and --height-reason")
        return 2
    if args.height is not None and args.height <= 0:
        print("[OPERATOR] FAILED: --height must be greater than zero")
        return 2
    if (args.maximum_vertices <= 0 or args.maximum_triangles <= 0
            or args.target_triangles <= 0
            or args.target_triangles > args.maximum_triangles):
        print("[OPERATOR] FAILED: topology budgets must be positive and target triangles "
              "cannot exceed the maximum")
        return 2
    if args.kind == "mascot" and not args.skeleton_profile:
        print("[OPERATOR] FAILED: mascots require --skeleton-profile")
        return 2
    try:
        job, intake = ensure_workspace(args)
        require_ledgered_attempt(args, job)
        request, candidate, candidate_receipt = generation_request(args, job, intake)
        if args.prepare_only:
            write_operator_receipt(args, job, request, "prepared", "geometry")
            print("[OPERATOR] PREPARED {0}".format(request))
            print("[OPERATOR] No GPU work was launched. The spellbook remains closed.")
            return 0
        if args.studio_root is None and geometry_adapter(args) == HUNYUAN_ADAPTER:
            raise ValueError("set RAC_LEGACY_ROOT or pass --studio-root")
        ensure_geometry(args, job, request, candidate, candidate_receipt)
        modeling, modeling_views = ensure_modeling_review(
            args, job, intake, candidate, candidate_receipt
        )
        state = read_json(job / "state.json")
        if state["stages"]["modeling_approval"]["status"] != "passed":
            write_operator_receipt(args, job, request, "waiting_for_review", "modeling_approval")
            print_gate("modeling approval", modeling_views, "--approve-modeling-by")
            return 0

        if args.kind not in SUPPORTED_COMPLETE_KINDS:
            write_operator_receipt(args, job, request, "blocked", "articulated_retopology")
            print("\n[OPERATOR] STOP -- articulated automation is not production-complete.")
            print("[OPERATOR] The approved AI mesh is retained at {0}".format(modeling))
            print("[OPERATOR] Generic joint-loop retopology, rig export, and deformation gates remain.")
            return 3

        retopo, _, retopo_views = ensure_retopology(args, job, modeling)
        state = read_json(job / "state.json")
        if state["stages"]["production_retopology"]["status"] != "passed":
            write_operator_receipt(
                args, job, request, "waiting_for_review", "production_retopology"
            )
            print_gate("production retopology", retopo_views, "--approve-retopology-by")
            return 0

        if args.studio_root is None:
            raise ValueError("set RAC_LEGACY_ROOT or pass --studio-root for texturing")
        prod = ensure_texture(args, job, intake, retopo)
        state = read_json(job / "state.json")
        if state["stages"]["texture_approval"]["status"] != "passed":
            write_operator_receipt(args, job, request, "waiting_for_review", "texture_approval")
            print_gate("texture approval", prod / "turn", "--approve-texture-by")
            return 0

        production_manifest = (
            ROOT / "out" / (args.asset_id + "-production")
            / (args.asset_id + "-production.ue5import.json")
        )
        if not production_manifest.is_file():
            run([sys.executable, ROOT / "scripts" / "promote_production.py", args.asset_id,
                 "--production-name", args.texture_package_name],
                "publish production payload")
        if args.import_ue5:
            import_ue5(args)
        write_operator_receipt(args, job, request, "packaged", None)
        print("\n[OPERATOR] READY {0}".format(production_manifest))
        if not args.import_ue5:
            print("[OPERATOR] Add --import-ue5 to import and verify it in the UE5 project.")
        return 0
    except (FileExistsError, FileNotFoundError, KeyError, OSError, RuntimeError, ValueError) as error:
        print("[OPERATOR] FAILED: {0}".format(error))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
