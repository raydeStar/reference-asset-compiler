"""Prepare a separate terrain profile and a bounded two-bone heel sample set."""

import argparse
import os
from pathlib import Path

import numpy as np

import sprint_take as tools
from reference_asset_compiler.animation_motion import matrices


def heel_samples(skeleton, boots, side):
    """Pick each grid cell's lowest vertex, retaining calf twist as part of the shin."""
    names = skeleton["bones"]
    bind = matrices([skeleton["rest_local"][n] for n in names])
    for i, parent in enumerate(skeleton["parents"]):
        if parent >= 0:
            bind[i] = bind[parent] @ bind[i]
    foot, calf, twist = [n + "_" + side for n in ("foot", "calf", "calf_twist_02")]
    if names[skeleton["parents"][names.index(twist)]] != calf:
        raise ValueError("Expected a shin twist joint parented to the calf")
    frames = [np.linalg.inv(bind[names.index(n)]) for n in (foot, calf)]
    cells = {}
    for mesh in boots["meshes"]:
        for i in mesh["sides"][side]:
            point = mesh["points_cm"][i]
            if point[2] > 6:
                continue
            influences = dict(
                zip(
                    (boots["bones"][j] for j in mesh["indices"][i]), mesh["weights"][i], strict=True
                )
            )
            lower = influences.get(calf, 0) + influences.get(twist, 0)
            if lower < 0.05 or abs(influences.get(foot, 0) + lower - 1) > 0.001:
                continue
            cell = tuple(np.floor(point[:2]).astype(int))
            if cell not in cells or point[2] < cells[cell][0]:
                cells[cell] = (point[2], point, lower)
    if not 4 <= len(cells) <= 512:
        raise ValueError("Missing or unexpected heel coverage")
    points = []
    for _, point, lower in cells.values():
        for matrix, w in zip(frames, (1 - lower, lower), strict=True):
            local = matrix @ np.array([*point, 1])
            points.append([*local[:3], w])
    return points


def prepare(rig, inspection, hulls, out):
    config, files, _, _ = tools.bind(rig)
    full = tools.read(inspection / "boots.json")
    if not full.get("full_soles") or full["source_sha256"] != tools.sha(files["blend"]):
        raise ValueError("Inspect full soles on the bound master")
    skeleton = tools.read(files["skeleton"])
    if tools.read(inspection / "skeleton.json") != skeleton:
        raise ValueError("Mismatched skeleton")
    hull = tools.read(hulls)
    for key, side in (("left", "l"), ("right", "r")):
        hull[key + "_heel"] = heel_samples(skeleton, full, side)
    files.update(boots=inspection / "boots.json", inspection=inspection / "receipt.json")
    for key, path in files.items():
        link = os.path.relpath(path, out) if path.drive == out.drive else str(path)
        config["files"][key] = dict(path=link, sha256=tools.sha(path))
    hull["boots_sha256"] = config["files"]["boots"]["sha256"]
    if any((out / key).exists() for key in ("rig.json", "hulls.json")):
        raise ValueError("Choose a fresh calibration")
    out.mkdir(parents=True, exist_ok=True)
    tools.write(out / "rig.json", config)
    tools.write(out / "hulls.json", hull)
    tools.bind(out / "rig.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("rig", "inspection", "hulls", "out"):
        parser.add_argument("--" + key, required=True, type=Path)
    args = parser.parse_args()
    prepare(**{key: path.resolve() for key, path in vars(args).items()})
