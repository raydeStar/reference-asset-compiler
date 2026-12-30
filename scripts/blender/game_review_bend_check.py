"""Game review step 4d: bend the finished character the way the game will, and find what comes apart.

blender -b <the blend the export reads> --python game_review_bend_check.py -- <job.json> <out-dir>

02-rig bends the first rig, but 02b-bind then gives the mesh new weights, and 04c looks at it standing still. So a sleeve
that tore at the elbow and a knee that came through an apron were both first seen in the game. This step bends the mesh
the game gets, with the weights it gets:

- poke_through: a surface that lies under cloth in the bind pose stands outside that cloth in a bend.
- torn: faces pulled to several times their length, the long spikes of a point that follows the wrong bone.
- opened: an edge of cloth that lies on another piece in the bind pose stands away from it, and the inside shows.

Writes bend-check.json, bend-check.jpg (every bend, the fault in red) and prints GAME_REVIEW_LOOK_AT with the fix for
each finding. A finding is a reason to look, not a verdict, and no finding does not make a bend look good: open the sheet.
Coat tails on their own bones hang still here (the game's physics moves them), so they are left out.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

FORWARD, BACK, UP = (0, -1, 0), (0, 1, 0), (0, 0, 1)      # the character faces -Y; her left is +X


def both(bone, way, degrees):
    return [(f"{bone}_{s}", way, degrees) for s in "lr"]


def step(front, rear):
    return [(f"thigh_{front}", FORWARD, 35), (f"calf_{front}", BACK, 20), (f"thigh_{rear}", BACK, 25), (f"calf_{rear}", BACK, 40)]


SPINE = [f"spine_0{i}" for i in range(1, 6)]
# (bone, the way its limb swings, degrees); a spine bone turns about an axis instead: ("turn", axis)
POSES = {
    "elbows bent": both("lowerarm", FORWARD, 100),
    "arms forward": both("upperarm", FORWARD, 70),
    "arms raised": both("clavicle", UP, 12) + both("upperarm", UP, 65),
    "stride, left leg": step("l", "r"),
    "stride, right leg": step("r", "l"),
    "sitting": both("thigh", FORWARD, 80) + both("calf", BACK, 85),
    "leaning forward": [(b, ("turn", (1, 0, 0)), 8) for b in SPINE],
    "turning": [(b, ("turn", (0, 0, 1)), 8) for b in SPINE],
}
NEXT = {"clavicle": "upperarm", "upperarm": "lowerarm", "lowerarm": "hand", "thigh": "calf", "calf": "foot"}

COVER_M = 0.12          # cloth up to this far off a surface covers it: an apron stands off the knee
CLEAR_M = 0.25          # nothing in front for this far: the fault can be seen
BURIED_M = (0.004, 0.08)
SAME_PLACE_M = 0.35
STRETCH, SPIKE_M = 4.0, 0.03
FAULT_CM2 = 15.0        # in one patch: scattered scraps are folds that touch
TOUCHING_M, OPENED_M, OPENED_POINTS = 0.004, 0.012, 6
# Measured 2026-12-30 on builds with a known fault and the same character without it: poke_through 113 -> 0 cm2 (the
# Porter's knee, V2 -> V3), torn 57 -> 0 (the Neighbor's side, V1 -> V6), opened 46 -> 0 points (the Raider's cuff).
FIX = {
    ("poke_through", "leg"): 'an apron or skirt: "bind": {"leg_split_cm": 7}; trousers through a coat or tunic: bind.layer_follow_mm 20',
    ("poke_through", "arm"): "bind.layer_follow_mm 20, the default; the arm through its own sleeve: rebuild without -ReuseFrom",
    ("poke_through", "body"): "bind.layer_follow_mm 20, the default",
    ("torn", "leg"): "between the legs, trousers stretch in a wide step and it hardly shows: compare the sheet. An apron or "
                     'skirt: change bind.leg_split_cm',
    ("torn", "arm"): 'the side of the body goes up with the arm: "bind": {"sleeve_hold_cm": 9}, and with bare forearms '
                     '"upperarm_reach_cm": 9; one side still torn, and that arm has a sleeve: "armhole_hold_cm": 0 as well, it was taken '
                     'for a bare arm; at the elbow: rebuild without -ReuseFrom',
    ("torn", "body"): "look at the joints first: 02-landmarks/overlay-front.png",
    ("opened", "arm"): "a sleeve that ends at the elbow keeps bending since 2026-12-23: rebuild without -ReuseFrom",
    ("opened", "leg"): "two pieces of clothing follow different bones: bind.layer_follow_mm 20, the default; or join them in the model",
    ("opened", "body"): "two pieces of clothing follow different bones: bind.layer_follow_mm 20, the default; or join them in the model",
}


def swing(armature, spec):
    """Turn each bone from its bind direction toward a way in the world, by degrees, its parents' turns kept."""
    bones = armature.data.bones
    world = armature.matrix_world.to_3x3().normalized()
    missing = [bone for bone, _, _ in spec if bone not in bones]
    for pose_bone in armature.pose.bones:
        pose_bone.matrix_basis = Matrix.Identity(4)
    for bone, way, degrees in spec:
        if bone in missing:
            continue
        if way[0] == "turn":
            axis = Vector(way[1])
        else:
            kind, side = bone.rsplit("_", 1)
            end = f"{NEXT[kind]}_{side}"
            if end not in bones:
                missing.append(bone)
                continue
            axis = (world @ (bones[end].head_local - bones[bone].head_local)).cross(Vector(way))
        rest = bones[bone].matrix_local.to_3x3()
        turn = Matrix.Rotation(np.radians(degrees), 3, (world.inverted() @ axis).normalized())
        armature.pose.bones[bone].matrix_basis = (rest.inverted() @ turn @ rest).to_4x4()
    bpy.context.view_layer.update()
    return missing


def corners(obj):
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    me = evaluated.to_mesh()
    points = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", points)
    evaluated.to_mesh_clear()
    world = np.array(obj.matrix_world)
    return points.reshape(-1, 3).astype(float) @ world[:3, :3].T + world[:3, 3]


def measured(points, faces):
    a, b, c = (points[faces[:, i]] for i in range(3))
    cross = np.cross(b - a, c - a)
    size = np.linalg.norm(cross, axis=1)
    return (a + b + c) / 3, cross / np.maximum(size, 1e-12)[:, None], size / 2


def through(bvh, normals, origin, way, reach, start=5e-4, limit=16):
    """Every face along a ray that looks the same way as the ray's own surface: (face, distance), nearest first."""
    origin, unit, travelled = Vector(origin), Vector(way[0]), start
    outward = way[1]
    for _ in range(limit):
        hit, _, face, distance = bvh.ray_cast(origin + unit * travelled, unit, reach - travelled)
        if hit is None:
            return
        travelled += distance
        if normals[face] @ outward > 0.2:
            yield face, travelled
        travelled += 1e-5


def layers(points, faces, centres, normals):
    """How many outward-facing surfaces lie over each face in the bind pose."""
    bvh = BVHTree.FromPolygons(points.tolist(), faces.tolist())
    return np.array([sum(1 for _ in through(bvh, normals, c, (n, n), COVER_M)) for c, n in zip(centres, normals)])


def poked(points, faces, layer, rest_centres):
    """Faces that were under cloth and now stand outside it with nothing in front of them."""
    centres, normals, _ = measured(points, faces)
    bvh = BVHTree.FromPolygons(points.tolist(), faces.tolist())
    found = np.zeros(len(faces), bool)
    for i in np.flatnonzero(layer > 0):
        c, n = Vector(centres[i]), Vector(normals[i])
        if bvh.ray_cast(c + n * 5e-4, n, CLEAR_M)[0] is not None:
            continue
        for face, depth in through(bvh, normals, c, (-n, normals[i]), BURIED_M[1]):
            if depth > BURIED_M[0] and layer[face] < layer[i] and np.linalg.norm(rest_centres[face] - rest_centres[i]) < SAME_PLACE_M:
                found[i] = True
                break
    return found


class Hems:
    """The open edges of the cloth that lie on another piece in the bind pose, and where on it."""

    def __init__(self, points, faces):
        place = np.unique(np.round(points / 2e-5).astype(np.int64), axis=0, return_inverse=True)[1].ravel()      # seam copies
        pairs = np.sort(np.concatenate([place[faces[:, [i, (i + 1) % 3]]] for i in range(3)]), axis=1)
        pairs, count = np.unique(pairs, axis=0, return_counts=True)
        open_ = np.isin(place, np.unique(pairs[count == 1]))
        used = np.unique(faces)
        one = {int(place[v]): int(v) for v in used[open_[used]]}
        bvh = BVHTree.FromPolygons(points.tolist(), faces.tolist())
        rows = []
        for spot, v in one.items():
            for hit, _, face, _ in bvh.find_nearest_range(Vector(points[v]), TOUCHING_M):
                if (place[faces[face]] != spot).all():
                    a, b, c = points[faces[face]]
                    share = np.linalg.lstsq(np.array([b - a, c - a]).T, np.array(hit) - a, rcond=None)[0]
                    rows.append((v, *faces[face], 1 - share.sum(), *share))
        rows = np.array(rows).reshape(-1, 7)
        self.hem, self.on, self.share = rows[:, 0].astype(int), rows[:, 1:4].astype(int), rows[:, 4:]
        self.place = place
        used = used[np.argsort(place[used], kind="stable")]      # points at one spot are one point to the eye
        first = np.r_[True, np.diff(place[used]) != 0]
        self.copy, self.of = used[~first], used[np.maximum.accumulate(np.where(first, np.arange(len(used)), 0))][~first]

    def opened(self, points):
        """{vertex: metres to the nearest thing it lay on} for the edges that stand away from all of it, or from their own copy."""
        away = np.linalg.norm(points[self.hem] - (points[self.on] * self.share[:, :, None]).sum(1), axis=1)
        nearest = {}
        for v, d in zip(self.hem.tolist(), away.tolist()):
            nearest[v] = min(nearest.get(v, 9.0), d)
        for v, d in zip(self.copy.tolist(), np.linalg.norm(points[self.copy] - points[self.of], axis=1).tolist()):
            nearest[v] = max(nearest.get(v, 0.0), d)
        return {v: d for v, d in nearest.items() if d > OPENED_M}


def largest_patch(found, faces, place, area):
    """The faces of the largest connected patch among those found, and its area."""
    ids = np.flatnonzero(found)
    root = {}

    def top(x):
        while root.setdefault(x, x) != x:
            root[x] = x = root[root[x]]
        return x
    for a, b, c in place[faces[ids]].tolist():
        root[top(a)] = root[top(b)] = top(c)
    patch = np.array([top(a) for a in place[faces[ids, 0]].tolist()])
    if not len(ids):
        return ids, 0.0
    size = {p: area[ids[patch == p]].sum() for p in set(patch.tolist())}
    best = max(size, key=size.get)
    return ids[patch == best], float(size[best])


def edges(points, faces):
    return np.linalg.norm(points[faces] - points[np.roll(faces, 1, 1)], axis=2)


def clay(name, colour, glow=0.0):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    bsdf = material.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*colour, 1)
    bsdf.inputs["Roughness"].default_value = 0.7
    bsdf.inputs["Emission Color"].default_value = (*colour, 1)
    bsdf.inputs["Emission Strength"].default_value = glow
    return material


class Studio:
    """An empty scene with a light and a camera; the character's own scene is left as it was."""

    def __init__(self, slots):
        self.scene = bpy.data.scenes.new("bend check")
        # the same greys for the same material in every picture, and red for the fault
        self.greys = [clay(f"part {i}", [0.22 + 0.45 * (i * 0.381966 % 1)] * 3) for i in range(slots)]
        self.red = clay("fault", (0.9, 0.02, 0.01), 0.6)
        self.dark = clay("words", (0.01, 0.01, 0.01))
        world = bpy.data.worlds.new("bend check")
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs[0].default_value = (0.8, 0.85, 0.9, 1)
        world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
        self.scene.world = world
        light = bpy.data.lights.new("sun", "SUN")
        light.energy, light.angle = 2.5, 0.1
        sun = bpy.data.objects.new("sun", light)
        sun.rotation_euler = (0.7, 0.0, 0.5)
        self.scene.collection.objects.link(sun)
        self.camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
        self.camera.data.type = "ORTHO"
        self.scene.collection.objects.link(self.camera)
        self.scene.camera = self.camera
        render = self.scene.render
        render.engine = "CYCLES"
        self.scene.cycles.device, self.scene.cycles.samples, self.scene.cycles.use_denoising = "CPU", 12, False
        self.scene.cycles.max_bounces = 1
        self.scene.view_settings.view_transform = "Standard"

    def figure(self, points, faces, material, fault):
        me = bpy.data.meshes.new("figure")
        me.vertices.add(len(points))
        me.vertices.foreach_set("co", points.astype(np.float32).ravel())
        me.loops.add(faces.size)
        me.loops.foreach_set("vertex_index", faces.astype(np.int32).ravel())
        me.polygons.add(len(faces))
        me.polygons.foreach_set("loop_start", np.arange(len(faces), dtype=np.int32) * 3)
        me.update(calc_edges=True)
        for m in (*self.greys, self.red):
            me.materials.append(m)
        me.polygons.foreach_set("material_index", np.where(fault, len(self.greys), material).astype(np.int32))
        me.shade_smooth()
        obj = bpy.data.objects.new("figure", me)
        self.scene.collection.objects.link(obj)
        return obj

    def words(self, text, x, z, size):
        curve = bpy.data.curves.new("words", "FONT")
        curve.body, curve.size, curve.align_x = text, size, "CENTER"
        obj = bpy.data.objects.new("words", curve)
        obj.data.materials.append(self.dark)
        obj.location, obj.rotation_euler = (x, -3, z), (np.radians(90), 0, 0)
        self.scene.collection.objects.link(obj)

    def shoot(self, path, target, way, width, height, pixels):
        """way: from the target to the camera. pixels: across; width and height in metres."""
        way = Vector(way).normalized()
        self.camera.location = Vector(target) + way * 20
        self.camera.rotation_euler = way.to_track_quat("Z", "Y").to_euler()
        self.camera.data.clip_end, self.camera.data.sensor_fit, self.camera.data.ortho_scale = 100, "HORIZONTAL", width
        render = self.scene.render
        render.resolution_x, render.resolution_y = pixels, int(pixels * height / width)
        render.resolution_percentage = 100
        render.image_settings.file_format = "JPEG" if path.suffix == ".jpg" else "PNG"
        render.filepath = str(path)
        bpy.ops.render.render(write_still=True, scene=self.scene.name)


def turned(points, centre, degrees):
    a = np.radians(degrees)
    return (points - centre) @ np.array([[np.cos(a), np.sin(a), 0], [-np.sin(a), np.cos(a), 0], [0, 0, 1]])


def check(job, out):
    obj = max((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: len(o.data.polygons))
    armature = obj.find_armature()
    me = obj.data
    names = [m.name if m else "" for m in me.materials]
    me.calc_loop_triangles()
    faces = np.array([t.vertices for t in me.loop_triangles])
    slot = np.array([t.material_index for t in me.loop_triangles])
    # hair hangs on the head and is drawn as loose cards; the ink outline is a shell a hair's breadth off everything
    ink = np.array(["ink outline" in n.lower() for n in names] or [False])
    hair = np.array([n in (job.get("hair_materials") or ()) or any(k in n.lower() for k in ("hair", "scalp", "lash"))
                     for n in names] or [False])
    chains = {g.index for g in obj.vertex_groups if g.name.startswith("coat_")}
    swinging = np.array([sum(g.weight for g in v.groups if g.group in chains) > 0.1 for v in me.vertices])
    shown = ~ink[slot]
    faces, slot = faces[shown], slot[shown]
    judged = ~hair[slot] & ~swinging[faces].any(1)
    cloth, cloth_slot = faces[judged], slot[judged]

    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    swing(armature, [])
    rest = corners(obj)
    rest_centres, rest_normals, _ = measured(rest, cloth)
    layer = layers(rest, cloth, rest_centres, rest_normals)
    hems = Hems(rest, cloth)
    rest_edges = np.maximum(edges(rest, cloth), 1e-4)

    report = {"bends": {}, "left_out": {"coat_on_its_own_bones_faces": int(swinging[faces].any(1).sum())}}
    bent, worst = {}, {}
    for pose, spec in POSES.items():
        missing = swing(armature, spec)
        points = corners(obj)
        centres, normals, area = measured(points, cloth)
        length = edges(points, cloth)
        faults = {"poke_through": poked(points, cloth, layer, rest_centres),
                  "torn": ((length > STRETCH * rest_edges) & (length > SPIKE_M)).any(1)}
        opened = hems.opened(points)
        entry = {}
        part = "leg" if pose.startswith("stride") or pose == "sitting" else "arm" if "arms" in pose or "elbows" in pose else "body"
        marked = np.zeros(len(faces), bool)
        seen = {}
        for name, f in faults.items():
            patch, size = largest_patch(f, cloth, hems.place, area)
            entry[f"{name}_cm2"], entry[f"{name}_largest_patch_cm2"] = (round(float(x) * 1e4, 1) for x in (area[f].sum(), size))
            if size * 1e4 >= FAULT_CM2:
                seen[name] = (patch, size * 1e4, {"cm2": round(size * 1e4, 1)})
        entry["opened_points"] = len(opened)
        if len(opened) >= OPENED_POINTS:
            entry["opened_cm"] = round(max(opened.values()) * 100, 1)
            faults["opened"] = np.isin(cloth, list(opened)).any(1)
            seen["opened"] = (np.flatnonzero(faults["opened"]), len(opened), {"cm": entry["opened_cm"]})
        if missing:
            entry["bones_missing"] = missing
        report["bends"][pose] = entry
        marked[np.flatnonzero(judged)] = np.any(list(faults.values()), axis=0)
        bent[pose] = (points, marked)
        for name, (patch, size, told) in seen.items():
            if size > worst.get((name, part), {"size": 0})["size"]:
                w = area[patch][:, None]
                look = (normals[patch] * w).sum(0) + (0, -1e-3, 0)
                look[2] = np.clip(look[2], *(np.array([-0.3, 0.5]) * np.linalg.norm(look[:2])))      # as a player stands
                most = np.bincount(cloth_slot[patch], weights=area[patch], minlength=len(names))
                worst[name, part] = {"size": size, "told": told, "bend": pose, "material": names[int(most.argmax())],
                                     "at": (centres[patch] * w).sum(0) / w.sum(), "way": look}
    swing(armature, [])

    studio = Studio(len(names))
    tall = float(np.ptp(rest[:, 2]))
    middle = (rest.min(0) + rest.max(0)) / 2
    wide, high = tall * 0.78, tall * 1.18
    report["look_at"] = []
    for (name, part), w in sorted(worst.items(), key=lambda x: -x[1]["size"]):
        path = out / f"{name.replace('_', '-')}-{part}.png"
        figure = studio.figure(bent[w["bend"]][0], faces, slot, bent[w["bend"]][1])
        studio.shoot(path, w["at"], w["way"], tall * 0.45, tall * 0.45, 700)
        bpy.data.objects.remove(figure)
        report["look_at"].append({"fault": name, "bend": w["bend"], "material": w["material"], **w["told"],
                                  "picture": str(path), "fix": FIX[name, part]})
    for column, (pose, (points, marked)) in enumerate(bent.items()):
        for row, degrees in enumerate((-35, 145)):
            figure = studio.figure(turned(points, middle, degrees), faces, slot, marked)
            figure.location = (column * wide, 0, -row * high)
        studio.words(pose, column * wide, high * 0.5 - tall * 0.04, tall * 0.05)
    sheet = out / "bend-check.jpg"
    across = len(bent) * wide
    studio.shoot(sheet, ((len(bent) - 1) * wide / 2, 0, -high / 2), FORWARD, across, 2 * high + tall * 0.06, 2000)
    report["sheet"] = str(sheet)
    (out / "bend-check.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    for item in report["look_at"]:
        print("GAME_REVIEW_LOOK_AT", json.dumps(item))
    print("GAME_REVIEW_BENDS", json.dumps(report))
    return report


if __name__ == "__main__":
    arguments = sys.argv[sys.argv.index("--") + 1:]
    check(json.loads(Path(arguments[0]).read_text(encoding="utf-8")), Path(arguments[1]))
