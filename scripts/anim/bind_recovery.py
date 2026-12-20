"""Bind a new, local recovery review to the verified movement grid it inherits."""

import argparse
import os
import shutil
from pathlib import Path

import running_take
import sprint_take as tools


def bind(previous: Path, job: Path, terrain_runtime: Path | None = None):
    paths, prior, _, _ = running_take.binding(previous)
    spec = tools.read(previous)
    if spec["schema"] != "rac.running-take.v2":
        raise ValueError("Start with the fitted upper-body profile")
    current = tools.read(job)
    ue, version = current["unreal"], current["version"]
    root = job.parent.parent
    profile = root / "release.json"
    if (
        profile.exists()
        or job.parent.name != version
        or job.name != "job.json"
        or not ue.get("review_recovery")
        or ue.get("review_terrain", False) is not (terrain_runtime is not None)
        or ue["review_animation_version"] != paths["job"].parent.name
        or ue["review_speed_blend"] != prior["review_speed_blend"]
        or ue["project"] != prior["project"]
        or any((root / paths[k].name).exists() for k in ("runner", "runtime"))
    ):
        raise ValueError("Expected a fresh recovery review of the bound project and grid")
    assets = Path(ue["project"]).parent / "Content/RAC/GameReview/Ennix" / version
    paths.update(
        job=job,
        mesh=assets / f"SK_Ennix{version}.uasset",
        graph=assets / f"ABP_Ennix{version}_Drape.uasset",
    )
    paths["import"] = job.with_name("import.json")
    if terrain_runtime is not None:
        if terrain_runtime.name != "runtime.py" or not terrain_runtime.is_file():
            raise ValueError("Use the reviewed terrain runtime.py from Tools/RunningReview")
        paths["runtime"] = terrain_runtime
        paths["rig"] = root / "rig.json"
        terrain_files = tools.bind(paths["rig"])[1]
        prior_files = tools.bind((previous.parent / spec["rig"]["path"]).resolve())[1]
        if any(
            tools.sha(terrain_files[k]) != tools.sha(path)
            for k, path in prior_files.items()
            if k not in ("inspection", "boots")
        ):
            raise ValueError("Terrain calibration changed the source rig")
    for k in ("runner", "runtime"):
        paths[k] = Path(shutil.copyfile(paths[k], root / paths[k].name))
    spec["schema"] = "rac.running-take.v4" if terrain_runtime else "rac.running-take.v3"
    for k, path in paths.items():
        link = os.path.relpath(path, root) if path.drive == root.drive else str(path)
        spec[k] = dict(path=link, sha256=tools.sha(path))
    candidate = root / "candidate.json"
    if candidate.exists():
        raise ValueError("Keep the previous candidate for review")
    tools.write(candidate, spec)
    running_take.binding(candidate)
    candidate.rename(profile)
    return profile


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, required=True)
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--terrain-runtime", type=Path)
    args = parser.parse_args()
    print(
        "Bound for review. The tailor kept the pattern.",
        bind(args.previous.resolve(), args.job.resolve(), args.terrain_runtime),
    )
