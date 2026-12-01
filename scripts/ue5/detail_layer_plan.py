"""What the detail-layer scripts decide without the engine: the job, the coordinates and the guards.

Kept apart from `build_detail_material.py` and `capture_close_ups.py` so it
can be read, and tested, with no Unreal in the room. Nothing here imports
`unreal`.
"""

from __future__ import annotations

import hashlib
import json
import re
import struct
from pathlib import Path

JOB_SCHEMA = "rac.detail-layer-job.v1"
TILES_SCHEMA = "rac.detail-tiles.v1"
ASSIGNMENTS_SCHEMA = "rac.surface-assignments.v1"
LEVEL_NAME = "L_DetailLayer"
MATERIAL_NAME = "M_RacDetailLayer"
# The light the close-ups were first judged under: from the upper left, well
# off the wall's normal, so relief reads. A direction of travel, in glTF axes.
LIGHT_TRAVELS = (0.62, -0.64, -0.45)
ARM_LENGTH_M = 0.6
FIELD_OF_VIEW = 39.6             # a 50 mm lens on a 36 mm sensor


def gltf_to_unreal(point):
    """A glTF point in metres (x right, y up, z towards the viewer) as Unreal centimetres.

    Measured on an Interchange import in 5.8: x stays x, glTF's z becomes y,
    and up becomes z. The builder checks it against the imported mesh's own
    bounds before trusting it.
    """
    return [point[0] * 100.0, point[2] * 100.0, point[1] * 100.0]


def unreal_bounds(low, high):
    a, b = gltf_to_unreal(low), gltf_to_unreal(high)
    return [min(a[i], b[i]) for i in range(3)], [max(a[i], b[i]) for i in range(3)]


def bounds_agree(expected, measured, tolerance_cm=1.5) -> bool:
    return all(abs(expected[side][axis] - measured[side][axis]) <= tolerance_cm for side in (0, 1) for axis in range(3))


def _matrix(node):
    """A node's own transform as sixteen numbers, column-major as glTF writes them."""
    if "matrix" in node:
        return [float(value) for value in node["matrix"]]
    tx, ty, tz = node.get("translation", (0.0, 0.0, 0.0))
    qx, qy, qz, qw = node.get("rotation", (0.0, 0.0, 0.0, 1.0))
    sx, sy, sz = node.get("scale", (1.0, 1.0, 1.0))
    return [(1 - 2 * (qy * qy + qz * qz)) * sx, (2 * (qx * qy + qz * qw)) * sx, (2 * (qx * qz - qy * qw)) * sx, 0.0,
            (2 * (qx * qy - qz * qw)) * sy, (1 - 2 * (qx * qx + qz * qz)) * sy, (2 * (qy * qz + qx * qw)) * sy, 0.0,
            (2 * (qx * qz + qy * qw)) * sz, (2 * (qy * qz - qx * qw)) * sz, (1 - 2 * (qx * qx + qy * qy)) * sz, 0.0,
            tx, ty, tz, 1.0]


def _times(a, b):
    return [sum(a[k * 4 + row] * b[column * 4 + k] for k in range(4)) for column in range(4) for row in range(4)]


def glb_bounds(path):
    """The lowest and highest corner of a GLB as it stands in its scene, in metres.

    Read from each position accessor's own min and max, carried through the
    nodes above it: a compiler payload keeps its mesh in a frame of its own
    (CT-08.1-B's is turned a quarter about x), and the bare accessor bounds
    put the cameras on the wrong side of the wall. Plain Python, because the
    engine's interpreter has no numpy.
    """
    data = Path(path).read_bytes()
    if data[:4] != b"glTF":
        raise ValueError("Not a GLB: {0}".format(path))
    length = struct.unpack_from("<I", data, 12)[0]
    document = json.loads(data[20:20 + length])
    nodes = document.get("nodes", [])
    scenes = document.get("scenes") or [{"nodes": list(range(len(nodes)))}]
    roots = scenes[document.get("scene", 0)].get("nodes", [])
    low, high = [float("inf")] * 3, [float("-inf")] * 3
    identity = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
    pending = [(index, identity) for index in roots]
    while pending:
        index, above = pending.pop()
        node = nodes[index]
        world = _times(above, _matrix(node))
        pending += [(child, world) for child in node.get("children", [])]
        if "mesh" not in node:
            continue
        for primitive in document["meshes"][node["mesh"]].get("primitives", []):
            accessor = document["accessors"][primitive["attributes"]["POSITION"]]
            if "min" not in accessor or "max" not in accessor:
                raise ValueError("A position accessor without min and max; the GLB's size cannot be read")
            for corner in range(8):
                x, y, z = (accessor["max" if corner >> axis & 1 else "min"][axis] for axis in range(3))
                point = [world[0] * x + world[4] * y + world[8] * z + world[12],
                         world[1] * x + world[5] * y + world[9] * z + world[13],
                         world[2] * x + world[6] * y + world[10] * z + world[14]]
                low = [min(low[i], point[i]) for i in range(3)]
                high = [max(high[i], point[i]) for i in range(3)]
    if low[0] == float("inf"):
        raise ValueError("No mesh in the scene of {0}".format(path))
    return low, high


def default_shots(low, high) -> dict:
    """Two views of the front of anything: the whole of it from three metres, and arm's length at its middle."""
    centre = [(low[i] + high[i]) / 2.0 for i in range(3)]
    front = [centre[0], centre[1], high[2]]
    return {"1-three-metres": {"eye": [centre[0], centre[1], high[2] + 3.0], "target": front, "fov": FIELD_OF_VIEW},
            "2-arm-length": {"eye": [centre[0], centre[1], high[2] + ARM_LENGTH_M], "target": front, "fov": FIELD_OF_VIEW}}


def detail_surface(tiles: dict, assignments: dict) -> dict:
    """Which class of the model gets the tile, and the value the surface mask holds for it.

    The material lays one tile on one class. Where a profile gives tiles for
    several classes the first in name order is used and the rest are named, so
    nobody reads their absence as a decision.
    """
    if tiles.get("schema") != TILES_SCHEMA:
        raise ValueError("Expected a {0} manifest from the detail-tiles stage".format(TILES_SCHEMA))
    if assignments.get("schema") != ASSIGNMENTS_SCHEMA:
        raise ValueError("Expected the {0} manifest material-sweep was run with".format(ASSIGNMENTS_SCHEMA))
    materials = assignments.get("materials", {})
    if len(materials) != 1:
        raise ValueError("The detail layer handles a model with one material; this one has {0}".format(len(materials)))
    labels = next(iter(materials.values())).get("labels", {})
    by_name = {name: int(value) for value, name in labels.items()}
    with_tiles = sorted(name for name in tiles.get("classes", {}) if name in by_name)
    if not with_tiles:
        raise ValueError("None of the tiled classes ({0}) is a surface of this model ({1})".format(
            ", ".join(sorted(tiles.get("classes", {}))) or "none", ", ".join(sorted(by_name)) or "none"))
    return {"class": with_tiles[0], "label": by_name[with_tiles[0]], "not_layered": with_tiles[1:]}


def content_folder(project, content_root) -> Path:
    """Where a /Game/... folder lives on disk."""
    if not re.fullmatch(r"/Game(/[A-Za-z0-9_]+)+", str(content_root)):
        raise ValueError("A content root looks like /Game/DetailLayer/CT081B: letters, digits and underscores under /Game "
                         "(got {0!r}; Git Bash rewrites a leading /Game into a Windows path unless MSYS_NO_PATHCONV=1 "
                         "is set)".format(str(content_root)))
    return Path(project).resolve().parent / "Content" / Path(*str(content_root).split("/")[2:])


def level_is(world_path, level_path) -> bool:
    """Is the open world the level this run made? `/Game/A/L.L` against `/Game/A/L`."""
    return bool(world_path) and str(world_path).split(".")[0] == str(level_path)


def level_hashes(project, outside) -> dict:
    """SHA-256 of every level in the project that is not under `outside`.

    On 30 November 2026 a build script whose own level failed to open cleared
    and saved the project's startup map. The script now refuses to; this is the
    second lock, held by the launcher: every other level is hashed before and
    after each run of the engine.
    """
    content = Path(project).resolve().parent / "Content"
    outside = Path(outside).resolve()
    found = {}
    for path in sorted(content.rglob("*.umap")):
        resolved = path.resolve()
        if outside == resolved or outside in resolved.parents:
            continue
        found[path.relative_to(content).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return found


def changed_levels(before: dict, after: dict) -> list:
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


def check_job(job: dict) -> list:
    """Everything wrong with a job, as sentences; an empty list is a job that can run."""
    problems = []
    if job.get("schema") != JOB_SCHEMA:
        problems.append("the job is not a {0}".format(JOB_SCHEMA))
    if not re.fullmatch(r"/Game(/[A-Za-z0-9_]+)+", str(job.get("content_root", ""))):
        problems.append("content_root must be a folder under /Game")
    models = job.get("models") or {}
    if not models:
        problems.append("the job names no model")
    for label, model in models.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", str(label)):
            problems.append("the label '{0}' must be letters, digits and underscores".format(label))
        for key in ("glb", "mask"):
            if not Path(str(model.get(key, ""))).is_file():
                problems.append("{0}: no {1} at {2}".format(label, key, model.get(key)))
        if not isinstance(model.get("detail_label"), int):
            problems.append("{0}: detail_label must be the mask's value for the tiled class".format(label))
    tiles = job.get("tiles") or {}
    for key in ("normal", "roughness_srgb"):
        if not Path(str(tiles.get(key, ""))).is_file():
            problems.append("no detail tile {0} at {1}".format(key, tiles.get(key)))
    if not float(tiles.get("tile_m", 0)) > 0:
        problems.append("the tile needs its size in metres")
    for name, shot in (job.get("shots") or {}).items():
        if len(shot.get("eye", ())) != 3 or len(shot.get("target", ())) != 3:
            problems.append("the shot {0} needs an eye and a target, three numbers each".format(name))
    return problems
