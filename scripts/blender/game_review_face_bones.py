"""Opt-in game review step after finish. Keep the head's morphs, add three weighted child joints."""
import json
import sys
from pathlib import Path

import bpy
import bmesh
import numpy as np
from mathutils import Vector

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
sys.path.insert(0, str(Path(job["repo_root"]) / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from reference_asset_compiler.face_bones import eye_fit, jaw_fit, neck_drop, rim_weight  # noqa: E402
from ink_shells import follow_outlined  # noqa: E402

arm, = [o for o in bpy.data.objects if o.type == "ARMATURE"]
obj, = [o for o in bpy.data.objects if o.type == "MESH"]
mesh = obj.data
keys = mesh.shape_keys.key_blocks
face = job["face_rig"]
world = np.array(obj.matrix_world)
slots = [m.name for m in mesh.materials]
parts = {name: set() for name in slots}
for poly in mesh.polygons:
    parts[slots[poly.material_index]].update(poly.vertices)


def indices(names):
    return np.array(sorted(set().union(*(parts[name] for name in names))), dtype=int)


def position(key):
    xyz = np.empty(len(mesh.vertices) * 3, np.float32)
    keys[key].data.foreach_get("co", xyz)
    return xyz.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]


base = position(0)
lower = indices([s for s in face["teeth_materials"] if "lower" in s.lower()])
eyes = indices(face["eye_materials"])
skin = indices(job["skin_materials"])
jaw, w, quality = jaw_fit(base, position("jaw_drop"), lower)
shares = np.zeros(len(base))
shares[skin] = w[skin]
shares[lower] = 1
shares[indices(face.get("tongue_materials", []))] = 1
if not np.any(shares[skin] > 0.5):
    raise ValueError("The jaw has no chin to carry")
controls = {"jaw": (jaw, shares, quality)}
assigned = np.zeros(len(eyes), int)
for side in "lr":
    left = position("eyes_look_left_" + side)[eyes]
    up = position("eyes_look_up_" + side)[eyes]
    moved = np.maximum(np.linalg.norm(left - base[eyes], axis=1), np.linalg.norm(up - base[eyes], axis=1)) > 1e-6
    assigned += moved
    centre, quality = eye_fit(base[eyes[moved]], left[moved], up[moved])
    weights = np.zeros(len(base))
    weights[eyes[moved]] = 1
    controls["eye_" + side] = (centre, weights, quality)
if not np.all(assigned == 1):
    raise ValueError("Every eye vertex must follow exactly one gaze control")

fit = job.get("portrait_fit", {})
drop = fit.get("shorten_neck_m", 0.)
delta = np.zeros_like(base)
local = np.linalg.inv(world[:3, :3])
if drop:
    finish = json.loads(Path(job["paths"]["finish"] + ".json").read_text(encoding="utf-8"))
    # The collar belongs to the jacket. Moving a whole box of space would lower it along with the chin.
    delta[skin, 2] = -neck_drop(base[skin, 2], finish["chain_z_m"], drop)
    rigid = indices(finish["rigid_materials"])
    delta[rigid, 2] = -drop
    for centre, _, _ in controls.values():
        centre[2] -= drop


def correct(name, ids, shift):
    values = np.empty(len(base) * 3)
    keys[name].data.foreach_get("co", values)
    values.reshape(-1, 3)[ids] += shift @ local.T
    keys[name].data.foreach_set("co", values)


for side in "lr":
    cap = np.flatnonzero(controls["eye_" + side][1])
    if fit.get("eye_rim_m"):
        delta[cap, 1] = rim_weight(base[cap], .42) * fit["eye_rim_m"]
    if fit.get("blink_m"):
        correct("eyes_closed_" + side, cap, np.array([0., fit["blink_m"], 0.]))

upper = indices([s for s in face["teeth_materials"] if "upper" in s.lower()])
if fit.get("canine_inset_m"):
    # Let each raised lip draw its own side of the dental arch in. Keep incisors and closed rest fixed.
    x = base[upper, 0] - jaw[0]
    inset = rim_weight(base[upper], .26) * fit["canine_inset_m"]
    for side, sign in (("l", 1), ("r", -1)):
        shift = (inset * (sign * x > 0))[:, None] * np.array([-sign, .45, 0.])
        correct("lip_corner_puller_" + side, upper, shift)

bpy.context.view_layer.objects.active = arm
arm.hide_set(False)
arm.hide_viewport = False
inverse = arm.matrix_world.inverted()
bpy.ops.object.mode_set(mode="EDIT")
edit = arm.data.edit_bones
if drop:
    for name, fraction in (("neck_02", .5), ("head", 1.)):
        joint = edit[name]
        if joint.use_connect:
            raise ValueError("Neck shortening requires independent Manny joint origins")
        joint.translate(inverse.to_3x3() @ Vector((0, 0, -drop * fraction)))
for name, (centre, _, _) in controls.items():
    if name in edit or name in obj.vertex_groups:
        raise ValueError(f"Refusing to replace existing face control {name}")
    bone = edit.new(name)
    bone.head = inverse @ Vector(centre)
    bone.tail = inverse @ Vector(centre + [0, -0.025, 0])
    bone.parent = edit["head"]
    bone.use_deform = True
bpy.ops.object.mode_set(mode="OBJECT")

report = {}
head = obj.vertex_groups["head"]
for name, (centre, weights, fit_quality) in controls.items():
    group = obj.vertex_groups.new(name=name)
    affected = 0
    for index in np.flatnonzero(weights > 0.01).tolist():
        # Only split the skull's share. The neck keeps its vote in the matter.
        current = next((g.weight for g in mesh.vertices[index].groups if g.group == head.index), 0)
        transfer = current * weights[index]
        if transfer < 0.001:
            continue
        if current - transfer < 1e-6:
            head.remove([index])
            transfer = current
        else:
            head.add([index], current - transfer, "REPLACE")
        group.add([index], transfer, "REPLACE")
        affected += 1
    if not affected:
        raise ValueError(f"{name} has no weighted vertices")
    report[name] = dict(pivot_m=centre.tolist(), vertices=affected, fit=fit_quality)

ink = {i for i, m in enumerate(slots) if "ink outline" in m.lower()}
report["ink"] = follow_outlined(obj, ink, delta @ local.T if fit else None)
report["portrait_fit"] = fit
if job.get("clear_face_ink"):
    # An inverted hull can bridge an opening when the lip or lid unfolds. Trim only the internal ink.
    if not ink or not len(upper):
        raise ValueError("Clearing inner face ink requires an ink material and upper teeth")
    centres = np.empty(len(mesh.polygons) * 3, np.float32)
    mesh.polygons.foreach_get("center", centres)
    centres = centres.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    material = np.empty(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("material_index", material)
    target = np.zeros(len(material), bool)
    for name, (_, weights, _) in controls.items():
        points = (base + delta)[np.r_[lower, upper] if name == "jaw" else np.flatnonzero(weights)]
        half = np.ptp(points[:, 0]) / 2
        centre = (points.min(0) + points.max(0)) / 2
        centre[1] = points[:, 1].min()
        radii = [1.12, .92, .57] if name == "jaw" else [1.22, .92, .83]
        target |= np.sum(((centres - centre) / (half * np.array(radii))) ** 2, axis=1) < 1
    remove = target & np.isin(material, list(ink))
    if not remove.any():
        raise ValueError("No inner ink found around the lids or lips")
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if remove[f.index]], context="FACES")
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()
    report["inner_ink_faces_removed"] = int(remove.sum())
out = Path(job["paths"]["facial"])
bpy.ops.wm.save_as_mainfile(filepath=str(out))
Path(str(out) + ".json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("FACE_BONES The eyes have it.", report)
