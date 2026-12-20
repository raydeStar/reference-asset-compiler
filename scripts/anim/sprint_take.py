# SPDX-License-Identifier: MIT
"""Bounded local-model adapter for a calibrated forward sprint. Run from this checkout."""

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from reference_asset_compiler import sprint_fit as fit  # noqa: E402

EXPORTER = ROOT / "scripts/blender/animation_packet.py"
BINDINGS = {"blend", "library", "license", "mapping", "packet", "boots", "skeleton", "inspection"}


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def strict_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return obj


def parse_request(raw):
    if len(raw) > 1024:
        raise ValueError("Request exceeds 1024 bytes")
    return fit.sprint_spec(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=strict_object))


def bind(profile):
    config = read(profile)
    if config["schema"] != "rac.sprint.v1" or set(config["files"]) != BINDINGS:
        raise ValueError("Incomplete trusted sprint profile")
    files, hashes = {}, {}
    for key, entry in config["files"].items():
        path = (profile.parent / entry["path"]).resolve()
        digest = sha(path)
        if digest != entry["sha256"]:
            raise ValueError(f"{key} changed since setup")
        files[key], hashes[key] = path, digest
    packet = read(files["packet"])
    provenance = packet["provenance"]
    inspection = read(files["inspection"])
    if (
        inspection["source_sha256"] != hashes["blend"]
        or inspection["packet_sha256"] != hashes["packet"]
        or inspection["error"]
        or provenance["character_blend_sha256"] != hashes["blend"]
        or provenance["profile_sha256"] != hashes["mapping"]
        or provenance["libraries"]["ual1"]["sha256"] != hashes["library"]
        or packet["clips"][fit.SPRINT]["source"] != "ual1:Sprint_Loop"
    ):
        raise ValueError("Source, inspection and bake disagree")
    return config, files, packet, inspection


def export(blender, blend, out, inspected, count, clip_name=fit.SPRINT):
    dest = out / "portable"
    cmd = [
        blender,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        "--python-exit-code",
        "1",
        "--python",
        str(EXPORTER),
        "--",
        "--source",
        str(blend),
        "--packet",
        str(out / "clips.json"),
        "--out",
        str(dest),
        "--mode",
        "export",
        "--clips",
        clip_name,
    ]
    with (out / "blender.log").open("wb") as log:
        subprocess.run(cmd, check=True, stdout=log, stderr=subprocess.STDOUT, timeout=900)
    result = read(dest / "receipt.json")
    if (
        result["technical_passed"] is not True
        or result["error"]
        or result["packet_sha256"] != sha(out / "clips.json")
        or result["source_sha256"] != inspected["source_sha256"]
        or result["native_fingerprint_before"] != inspected["native_fingerprint"]
        or result["native_fingerprint_after"] != inspected["native_fingerprint"]
    ):
        raise ValueError("Export changed the binding or failed reimport")
    for kind in ("glb", "fbx"):
        check = result[kind + "_roundtrip"][clip_name]
        if check["passed"] is not True or check["samples"] != count:
            raise ValueError("Incomplete " + kind + " reimport")
    artifacts = {Path(item["path"]).name: item["sha256"] for item in result["exports"]}
    for ext in ("blend", "glb", "fbx"):
        name = "animated." + ext
        if sha(dest / name) != artifacts[name]:
            raise ValueError("Output hash mismatch for " + name)
    return artifacts


def run(profile, raw):
    # Only the trusted caller selects the rig. The model supplies bytes, never paths or switches.
    report = dict(
        status="blocked",
        human_approved=False,
        production_ready=False,
        gameplay_tested=False,
        next_action="inspect_inputs",
        reasons=[],
    )
    out = None
    try:
        spec = parse_request(raw)
        report["spec"] = spec
        config, files, packet, inspected = bind(profile)
        out = Path(tempfile.mkdtemp(dir=profile.parent, prefix="take-")).resolve()
        (out / ".rac-keep").write_text("Pending animation review\n")
        report.update(
            directory=str(out),
            profile_sha256=sha(profile),
            solver_sha256=sha(Path(fit.__file__)),
            runner_sha256=sha(Path(__file__)),
            exporter_sha256=sha(EXPORTER),
        )
        (out / "request.json").write_bytes(raw)
        skel, boots = read(files["skeleton"]), read(files["boots"])
        fitted, metrics = fit.fit_sprint(packet, skel, boots, spec)
        metrics["interpolated_240hz"] = fit.measure_sprint(fitted, skel, boots, spec)
        write(out / "metrics.json", metrics)
        (out / "clips.json").write_text(json.dumps(fitted, allow_nan=False), encoding="utf-8")
        report.update(
            packet_sha256=sha(out / "clips.json"), metrics_sha256=sha(out / "metrics.json")
        )
        failures = fit.sprint_failures(metrics["interpolated_240hz"])
        if failures:
            report.update(status="rejected", next_action="revise_request", reasons=failures)
        else:
            report.update(next_action="inspect_export")
            artifacts = export(
                config["blender"], files["blend"], out, inspected, spec["cycle_frames"] + 1
            )
            report.update(
                status="portable_verified", next_action="review_motion", exports=artifacts
            )
    except (
        ValueError,
        KeyError,
        OSError,
        TypeError,
        IndexError,
        RecursionError,
        subprocess.SubprocessError,
    ) as exc:
        report["reasons"] = [str(exc)[:500]]
    if out:
        write(out / "result.json", report)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rig", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.rig.resolve(), sys.stdin.buffer.read(1025))
    print(json.dumps(result, allow_nan=False))
    sys.exit(0 if result["status"] == "portable_verified" else 2)
