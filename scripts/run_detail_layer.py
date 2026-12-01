"""Lay the detail layer on finished models in an Unreal project, and photograph it.

One command for the two engine runs `scripts/ue5/build_detail_material.py` and
`scripts/ue5/capture_close_ups.py` need, with the things that are easy to get
wrong done here: the job file, the launch flags each script needs (they are
different), the GPU's turn for the capture, and a lock on the rest of the
project -- every other level is hashed before and after each run of the
engine, and a change stops the run with the level's name.

    python scripts/run_detail_layer.py --project work/ue5-validate/RacValidate.uproject \\
        --content-root /Game/DetailLayer/CT081B --out work/detail-layer/ct081b \\
        --model shipped=finish/model.glb --mask finish/surface-ids.png \\
        --assignments finish/surface-assignments.json --tiles finish/detail-tiles.json --capture

The level it makes stays in the project (`<content root>/L_DetailLayer`) to be
opened by hand. The raw frames are deleted once the sheets are built unless
--keep-frames is given.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "scripts" / "ue5"))
import detail_layer_plan as plan  # noqa: E402

BUILD_SCRIPT = REPO / "scripts" / "ue5" / "build_detail_material.py"
CAPTURE_SCRIPT = REPO / "scripts" / "ue5" / "capture_close_ups.py"
RESERVATION = REPO / "src" / "reference_asset_compiler" / "gpu_reservation.py"
CAPTURE_VRAM_MIB = 8000
# With brightness taken out, settled frames differed by about half a level; a missing texture is tens.
STILL_ARRIVING_LEVELS = 4.0


def make_job(content_root, models, mask, assignments, tiles_manifest, out, shots=None) -> dict:
    """The job both engine scripts read. `models` is {label: glb path}."""
    out = Path(out).resolve()
    tiles_path = Path(tiles_manifest).resolve()
    tiles = json.loads(tiles_path.read_text(encoding="utf-8"))
    surface = plan.detail_surface(tiles, json.loads(Path(assignments).read_text(encoding="utf-8")))
    files = tiles["classes"][surface["class"]]["files"]
    job = {
        "schema": plan.JOB_SCHEMA, "content_root": str(content_root),
        "models": {label: {"glb": str(Path(glb).resolve()), "mask": str(Path(mask).resolve()),
                           "detail_label": surface["label"]} for label, glb in models.items()},
        "tiles": {"normal": str((tiles_path.parent / files["normal"]).resolve()),
                  "roughness_srgb": str((tiles_path.parent / files["roughness_srgb"]).resolve()),
                  "tile_m": tiles["tile_m"], "class": surface["class"], "manifest": str(tiles_path)},
        "classes_not_layered": surface["not_layered"],
        "build_report": str(out / "build-report.json"), "capture_dir": str(out / "captures"),
    }
    if shots:
        job["shots"] = shots
    problems = plan.check_job(job)
    if problems:
        raise ValueError("; ".join(problems))
    return job


def build_command(unreal_cmd, project) -> list:
    """Headless, no renderer: it imports, builds the material and saves a level of its own."""
    return [str(unreal_cmd), str(Path(project).resolve()), "-ExecutePythonScript={0}".format(BUILD_SCRIPT.as_posix()),
            "-nullrhi", "-unattended", "-nop4", "-nosplash", "-stdout"]


def capture_command(python, unreal_editor, project, log) -> list:
    """The full editor, off screen, behind the GPU reservation. The script quits the editor itself."""
    script = CAPTURE_SCRIPT.as_posix()
    if " " in script:
        raise ValueError("The capture script's path has a space in it, which -ExecCmds cannot carry: {0}".format(script))
    return [str(python), str(RESERVATION), str(CAPTURE_VRAM_MIB), str(unreal_editor), str(Path(project).resolve()),
            "-ExecCmds=py {0}".format(script), "-RenderOffscreen", "-unattended", "-nosplash", "-nop4",
            "-abslog={0}".format(Path(log).resolve().as_posix())]


def guarded(command, project, outside, environment, log, timeout, run=subprocess.run) -> float:
    """Run the engine once; stop if any level outside this run's folder is different afterwards."""
    before = plan.level_hashes(project, outside)
    started = time.monotonic()
    with open(log, "w", encoding="utf-8", errors="replace") as handle:
        finished = run(command, stdout=handle, stderr=subprocess.STDOUT, env=environment, timeout=timeout,
                       stdin=subprocess.DEVNULL)
    changed = plan.changed_levels(before, plan.level_hashes(project, outside))
    if changed:
        raise RuntimeError("The engine run changed levels it had no business with: {0}. Restore them before anything "
                           "else; this run's own level is under {1}.".format(", ".join(changed), outside))
    if finished.returncode != 0:
        raise RuntimeError("The engine exited {0}; see {1}".format(finished.returncode, log))
    return round(time.monotonic() - started, 1)


def write_sheets(capture_dir, out, columns, shots) -> dict:
    """Shrink the last pass and lay each shot's versions side by side; say how far the last two passes differ."""
    import cv2
    import numpy as np

    capture_dir, out = Path(capture_dir), Path(out)
    passes = sorted(path.name for path in capture_dir.iterdir() if path.is_dir() and path.name.startswith("pass"))
    if len(passes) < 2:
        raise RuntimeError("The capture wrote fewer than two passes; nothing to compare for settling")

    def frame(folder, name):
        image = cv2.imread(str(capture_dir / folder / (name + ".png")), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise RuntimeError("missing frame {0}/{1}".format(folder, name))
        return image[..., :3]

    width = 1200 if len(columns) <= 2 else 2400 // len(columns)
    settled, rows = {}, []
    for shot in shots:
        tiles = []
        for key in columns:
            name = "{0}-{1}".format(key, shot)
            last = frame(passes[-1], name)
            earlier = frame(passes[-2], name).astype(np.float64)
            # Exposure keeps settling for a while (two or three per cent a pass on the wall this was proved
            # on), which is one number for the whole frame. What matters is what is left once it is taken out:
            # a texture or shader that arrived between the passes changes the picture, not its brightness.
            brighter = float(last.mean()) / max(float(earlier.mean()), 1e-6)
            settled[name] = {"mean_level": round(float(last.mean()), 1), "brightness_ratio_to_pass_before": round(brighter, 4),
                             "difference_from_pass_before": round(float(np.abs(last - earlier * brighter).mean()), 3)}
            small = cv2.resize(last, (width, int(last.shape[0] * width / last.shape[1])), interpolation=cv2.INTER_AREA)
            bar = np.full((48, width, 3), 24, np.uint8)
            cv2.putText(bar, "{0}  {1}".format(key, shot)[: width // 13], (10, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                        (240, 240, 240), 2, cv2.LINE_AA)
            tiles.append(np.vstack([bar, small]))
        rows.append(np.hstack(tiles))
    sheet = out / "sheet-detail-layer.jpg"
    cv2.imwrite(str(sheet), np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 93])
    dark = [name for name, value in settled.items() if value["mean_level"] < 4]
    if dark:
        raise RuntimeError("These frames are black, which is what a capture with no renderer writes: {0}".format(", ".join(dark)))
    moving = [name for name, value in settled.items()
              if value["difference_from_pass_before"] > STILL_ARRIVING_LEVELS or abs(value["brightness_ratio_to_pass_before"] - 1) > 0.2]
    if moving:
        raise RuntimeError("These frames were still changing between the last two passes, so something was still "
                           "compiling; capture again: {0}".format(", ".join(moving)))
    return {"sheet": str(sheet), "passes": passes, "frames": settled,
            "largest_difference_between_last_two_passes": max(v["difference_from_pass_before"] for v in settled.values()),
            "largest_brightness_change_between_last_two_passes": round(max(
                abs(v["brightness_ratio_to_pass_before"] - 1) for v in settled.values()), 4)}


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", required=True, type=Path, help="The .uproject to build in")
    parser.add_argument("--content-root", required=True, help="A new folder under /Game for this run, e.g. /Game/DetailLayer/CT081B")
    parser.add_argument("--out", required=True, type=Path, help="Where the job, logs, reports and sheets go")
    parser.add_argument("--model", action="append", required=True, metavar="LABEL=GLB", help="A finished model; repeat to compare")
    parser.add_argument("--mask", required=True, type=Path, help="The surface mask the finish wrote (surface-ids.png)")
    parser.add_argument("--assignments", required=True, type=Path, help="The surface-assignments.json material-sweep ran with")
    parser.add_argument("--tiles", required=True, type=Path, help="The manifest from `rac run-stage detail-tiles`")
    parser.add_argument("--shots", type=Path, help="Optional JSON of {name: {eye, target, fov}} in the model's own metres")
    parser.add_argument("--capture", action="store_true", help="Also photograph it (needs the GPU; waits its turn)")
    parser.add_argument("--keep-frames", action="store_true", help="Keep the raw capture frames after the sheets are built")
    args = parser.parse_args(argv)
    try:
        import rac_env
        models = dict(item.split("=", 1) for item in args.model)
        folder = plan.content_folder(args.project, args.content_root)
        if folder.exists():
            raise ValueError("{0} already exists on disk ({1}); give this run a new content root".format(args.content_root, folder))
        if not args.project.is_file():
            raise ValueError("There is no project at {0}".format(args.project))
        args.out.mkdir(parents=True, exist_ok=True)
        shots = json.loads(args.shots.read_text(encoding="utf-8")) if args.shots else None
        job = make_job(args.content_root, models, args.mask, args.assignments, args.tiles, args.out, shots)
        job_path = args.out.resolve() / "job.json"
        job_path.write_text(json.dumps(job, indent=2) + "\n", encoding="utf-8")
        environment = dict(os.environ, RAC_DETAIL_JOB=str(job_path))
        result = {"schema": "reference-asset-compiler.detail-layer-run.v1", "job": str(job_path),
                  "content_root": args.content_root, "other_levels_untouched": True, "seconds": {}}
        result["seconds"]["build"] = guarded(build_command(rac_env.find_unreal_cmd(), args.project), args.project, folder,
                                             environment, args.out / "build.log", 1200)
        built = json.loads(Path(job["build_report"]).read_text(encoding="utf-8"))
        if not built.get("ok"):
            raise RuntimeError("The build reported problems: {0}".format("; ".join(built.get("problems", []))[:1500]))
        result.update(level=built["level"], material=built["material"], detailed_class=job["tiles"]["class"])
        if args.capture:
            result["seconds"]["capture_with_waiting"] = guarded(
                capture_command(sys.executable, rac_env.find_unreal_editor(), args.project, args.out / "capture-editor.log"),
                args.project, folder, environment, args.out / "capture.log", 3600)
            captured = json.loads((Path(job["capture_dir"]) / "capture-report.json").read_text(encoding="utf-8"))
            if not captured.get("ok"):
                raise RuntimeError("The capture reported: {0}".format(captured.get("log")))
            columns = list(built["placed"])
            names = sorted({name[len(key) + 1:] for name in built["shots"] for key in columns if name.startswith(key + "-")})
            result["sheets"] = write_sheets(job["capture_dir"], args.out, columns, names)
            if not args.keep_frames:
                for path in sorted(Path(job["capture_dir"]).glob("pass*/*.png")):
                    path.unlink()
                result["raw_frames"] = "deleted once the sheet was built"
        (args.out / "detail-layer-run.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (ValueError, RuntimeError, OSError, KeyError, SystemExit, subprocess.TimeoutExpired) as problem:
        if isinstance(problem, SystemExit) and problem.code in (0, None):
            raise
        parser.exit(1, "RAC_ERROR {0}\n".format(problem))
    print(json.dumps(result, indent=2))
    print("DETAIL_LAYER_COMPLETE -- open {0} to stand in front of it.".format(result.get("level")))


if __name__ == "__main__":
    main()
