"""Game review step 4c: the two surface faults a game shows and Blender hides, found without a person looking.

blender -b <the blend the export reads> --python game_review_surface_check.py -- <job.json> <out-dir>

- holes: a single-sided material seen from behind. The game skips those triangles and shows whatever is behind them
  (Ennix's shirt: black flecks of ink outline). Rays from eight sides, as the game would draw them.
- mouth_ink: with the jaw open, the share of the teeth and tongue covered by the ink outline (Ennix talking: spikes).

Writes surface-check.json and marked pictures (red: the fault), and prints GAME_REVIEW_LOOK_AT with the fix for each
finding. A finding is a reason to look, not a verdict: hair cards and a deliberately open sleeve can be harmless.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

VIEWS = {"front": 0, "front_left": 45, "left": 90, "back_left": 135, "back": 180, "back_right": 225, "right": 270,
         "front_right": 315}
GRID_M = 0.005
HOLE_CM2 = 1.0          # one view's holes in one material: Ennix's flecked shirt had 15, his fixed build has none
MOUTH_SHARE = 0.15      # of the teeth and tongue in view: 1.0 on Ennix before the trim


def drawn(bvh, origin, way, material, one_sided, limit=24):
    """What the game draws along a ray: (material index or None, the materials it skipped on the way, distance)."""
    skipped, travelled = [], 0.0
    point, way = Vector(origin), Vector(way)
    for _ in range(limit):
        hit, normal, face, distance = bvh.ray_cast(point, way)
        if hit is None:
            return None, skipped, travelled
        travelled += distance
        index = int(material[face])
        if normal.dot(way) < 0 or not one_sided[index]:
            return index, skipped, travelled
        skipped.append(index)
        point = hit + way * 1e-5
        travelled += 1e-5
    return None, skipped, travelled


def grid(low, high, step):
    return np.arange(low + step / 2, high, step)


def holes(points, faces, material, one_sided, ignore, step=GRID_M):
    """Per view, the square centimetres in which each solid material was skipped before anything was drawn.

    ignore: materials whose back is meant to be skipped (the ink outline). Returns ({view: {index: cm2}}, pictures).
    """
    bvh = BVHTree.FromPolygons([Vector(p) for p in points], faces)
    centre = (points.min(0) + points.max(0)) / 2
    reach = float(np.linalg.norm(points.max(0) - points.min(0)))
    found, pictures = {}, {}
    for view, degrees in VIEWS.items():
        angle = np.radians(degrees)
        way = np.array([-np.sin(angle), np.cos(angle), 0.0])        # the character faces -Y; her left is +X
        side = np.array([np.cos(angle), np.sin(angle), 0.0])
        across = (points - centre) @ side
        xs, zs = grid(across.min(), across.max(), step), grid(points[:, 2].min(), points[:, 2].max(), step)
        picture = np.full((len(zs), len(xs), 3), 0.12)
        count = Counter()
        for a, x in enumerate(xs):
            for b, z in enumerate(zs):
                origin = centre + side * x - way * reach
                origin[2] = z
                index, skipped, _ = drawn(bvh, origin, way, material, one_sided)
                seen = next((i for i in skipped if i not in ignore), None)
                if seen is not None and index != seen:              # its own cloth behind it fills the gap unnoticed
                    count[seen] += 1
                    picture[b, a] = (1, 0, 0)
                elif index is not None:
                    picture[b, a] = 0.35 + 0.5 * (index * 0.381966 % 1)
        found[view] = {i: n * (step * 100) ** 2 for i, n in count.items()}
        pictures[view] = picture
    return found, pictures


def mouth_cover(points, faces, material, one_sided, ink, inside, step=0.0005):
    """The share of the teeth and tongue (materials in inside) that the ink covers, seen from the front."""
    bvh = BVHTree.FromPolygons([Vector(p) for p in points], faces)
    # The ink's own back faces are skipped as the game does; without_ink asks what would be there.
    clear = [f for f, m in zip(faces, material) if m not in ink]
    kept = np.array([m for m in material if m not in ink])
    without_ink = BVHTree.FromPolygons([Vector(p) for p in points], clear)
    own = points[sorted({i for f, m in zip(faces, material) if m in inside for i in f})]
    xs, zs = grid(own[:, 0].min(), own[:, 0].max(), step), grid(own[:, 2].min(), own[:, 2].max(), step)
    picture = np.full((len(zs), len(xs), 3), 0.12)
    open_, covered = 0, 0
    for a, x in enumerate(xs):
        for b, z in enumerate(zs):
            origin = (x, points[:, 1].min() - 0.1, z)
            behind, _, _ = drawn(without_ink, origin, (0, 1, 0), kept, one_sided)
            if behind not in inside:
                continue
            open_ += 1
            index, _, _ = drawn(bvh, origin, (0, 1, 0), material, one_sided)
            covered += index in ink
            picture[b, a] = (1, 0, 0) if index in ink else (0.9, 0.9, 0.85)
    return {"seen_cm2": round(open_ * (step * 100) ** 2, 2), "covered": round(covered / open_, 3) if open_ else 0.0}, picture


def save_picture(picture, path, scale=1):
    picture = np.repeat(np.repeat(picture, scale, 0), scale, 1)
    height, width = picture.shape[:2]
    image = bpy.data.images.new(path.stem, width, height)
    image.pixels.foreach_set(np.concatenate([picture, np.ones((height, width, 1))], 2).astype(np.float32).ravel())
    image.filepath_raw, image.file_format = str(path), "PNG"
    image.save()
    bpy.data.images.remove(image)


def check(job, out):
    obj = max((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: len(o.data.polygons))
    me = obj.data
    names = [m.name if m else "" for m in me.materials]
    forced = set(job.get("two_sided_materials") or ())
    one_sided = [bool(m) and m.use_backface_culling and m.name not in forced for m in me.materials]
    ink = {i for i, name in enumerate(names) if "ink outline" in name.lower()}
    hair = {i for i, name in enumerate(names) if name in (job.get("hair_materials") or ())
            or not job.get("hair_materials") and any(k in name.lower() for k in ("hair", "scalp", "lash"))}
    world = np.array(obj.matrix_world)

    def placed(values):
        return values.reshape(-1, 3).astype(float) @ world[:3, :3].T + world[:3, 3]

    rest = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", rest)
    faces = [tuple(p.vertices) for p in me.polygons]
    material = np.array([p.material_index for p in me.polygons])
    out = out.resolve()      # Blender reads a relative image path from the blend's own folder
    out.mkdir(parents=True, exist_ok=True)
    look_at = []

    found, pictures = holes(placed(rest), faces, material, one_sided, ink)
    report = {"holes_cm2": {view: {names[i]: round(a, 2) for i, a in sorted(areas.items(), key=lambda x: -x[1])}
                            for view, areas in found.items() if areas}}
    worst = {}
    for view, areas in found.items():
        for i, area in areas.items():
            if i not in hair and area >= HOLE_CM2 and area > worst.get(i, (0, ""))[0]:
                worst[i] = (area, view)
    for i, (area, view) in sorted(worst.items(), key=lambda x: -x[1][0]):
        path = out / f"holes-{view}.png"
        save_picture(pictures[view], path, 2)
        look_at.append({"fault": "holes", "material": names[i], "cm2": round(area, 2), "view": view, "picture": str(path),
                        "fix": f"add {json.dumps(names[i])} to the recipe's two_sided_materials"})

    teeth = (job.get("face_rig") or {}).get("teeth_materials") or []
    tongue = (job.get("face_rig") or {}).get("tongue_materials") or []
    inside = {i for i, name in enumerate(names) if name in teeth or name in tongue}
    keys = me.shape_keys.key_blocks if me.shape_keys else {}
    if ink and inside and "jaw_drop" in keys:
        open_jaw = np.empty(len(me.vertices) * 3, np.float32)
        keys["jaw_drop"].data.foreach_get("co", open_jaw)
        report["mouth_ink"], picture = mouth_cover(placed(open_jaw), faces, material, one_sided, ink, inside)
        if report["mouth_ink"]["covered"] > MOUTH_SHARE:
            path = out / "mouth-ink.png"
            save_picture(picture, path, 6)
            look_at.append({"fault": "mouth_ink", "covered": report["mouth_ink"]["covered"], "picture": str(path),
                            "fix": "remove clear_face_ink: false from the recipe, or rebuild without -ReuseFrom"})
    report["look_at"] = look_at
    (out / "surface-check.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    for item in look_at:
        print("GAME_REVIEW_LOOK_AT", json.dumps(item))
    print("GAME_REVIEW_SURFACE", json.dumps(report))
    return report


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:]
    check(json.loads(Path(arguments[0]).read_text(encoding="utf-8")), Path(arguments[1]))
