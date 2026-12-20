"""Re-open the exported game FBX and move one facial joint at a time without driving any shape."""
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix

job = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text(encoding="utf-8"))
fbx = Path(job["paths"]["fbx"])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=str(fbx), use_anim=False, use_image_search=False)
arm, = [o for o in bpy.data.objects if o.type == "ARMATURE"]
mesh, = [o for o in bpy.data.objects if o.type == "MESH"]
face = job["face_rig"]
blocks = mesh.data.shape_keys.key_blocks
for key in blocks:
    key.value = 0
parts = {m.name: set() for m in mesh.data.materials}
for poly in mesh.data.polygons:
    parts[mesh.data.materials[poly.material_index].name].update(poly.vertices)


def vertices(names):
    return np.array(sorted(set().union(*(parts[name] for name in names))), dtype=int)


def evaluated():
    bpy.context.view_layer.update()
    obj = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
    xyz = np.empty(len(obj.data.vertices) * 3, np.float32)
    obj.data.vertices.foreach_get("co", xyz)
    return xyz.reshape(-1, 3) @ np.array(obj.matrix_world)[:3, :3].T


rest = evaluated()
eyes = vertices(face["eye_materials"])
skin = vertices(job["skin_materials"])
upper = vertices([m for m in face["teeth_materials"] if "upper" in m.lower()])
lower = vertices([m for m in face["teeth_materials"] if "lower" in m.lower()])
receipt = json.loads(Path(str(fbx) + ".face.json").read_text(encoding="utf-8"))
baked = {k for k, v in receipt["rest"]["baked"].items()
         if v["weight"] == (face.get("export_rest") or {}).get(k)}
expected = (set(face["controls"]) - baked) | set(job.get("face_aliases") or {})
missing = sorted(expected - set(blocks.keys()))
report = {"sha256": hashlib.sha256(fbx.read_bytes()).hexdigest(), "missing_controls": missing,
          "baked_rest": sorted(baked), "morphs": len(blocks) - 1, "bones": len(arm.data.bones), "probes": {}}
failures = []
mesh.data.calc_loop_triangles()
report["triangles"] = len(mesh.data.loop_triangles)
if drop := job.get("portrait_fit", {}).get("shorten_neck_m", 0.):
    finish = json.loads(Path(job["paths"]["finish"] + ".json").read_text(encoding="utf-8"))
    facial = json.loads(Path(job["paths"]["facial"] + ".json").read_text(encoding="utf-8"))
    expected_z = {name: finish["bones_z_m"][name] - drop * fraction
                  for name, fraction in (("neck_01", 0.), ("neck_02", .5), ("head", 1.))}
    expected_z.update({name: facial[name]["pivot_m"][2] for name in ("jaw", "eye_l", "eye_r")})
    report["joint_error_mm"] = {}
    for name, z in expected_z.items():
        actual = (arm.matrix_world @ arm.data.bones[name].head_local).z
        error = 1000 * (actual - z)
        report["joint_error_mm"][name] = round(error, 4)
        # The input receipt records heights to a tenth of a millimetre.
        if not math.isfinite(error) or abs(error) > .1:
            failures.append(name + " height")
if missing:
    failures.append("missing source controls")
for name, axis in (("jaw", "X"), ("eye_l", "Z"), ("eye_r", "Z")):
    bone = arm.pose.bones[name]
    if bone.parent.name != "head":
        failures.append(name + " parent")
    original = bone.matrix.copy()
    pivot = Matrix.Translation(original.translation)
    bone.matrix = pivot @ Matrix.Rotation(math.radians(8), 4, axis) @ pivot.inverted() @ original
    delta = np.linalg.norm(evaluated() - rest, axis=1) * 1000
    bone.matrix = original
    bpy.context.view_layer.update()
    if name == "jaw":
        active, fixed = lower, np.r_[eyes, upper]
        if not np.any(delta[skin] > 1):
            failures.append("jaw skin")
    else:
        group = mesh.vertex_groups[name].index
        active = np.array([i for i in eyes if any(g.group == group and g.weight > .99
                                                  for g in mesh.data.vertices[int(i)].groups)], dtype=int)
        fixed = np.r_[np.setdiff1d(eyes, active), upper, lower, skin]
    peak = float(np.max(delta[active], initial=0.0))
    leak = float(delta[fixed].max())
    if peak < 0.5 or leak > 0.01 or not np.isfinite(delta).all():
        failures.append(name + " isolation")
    report["probes"][name] = dict(active_count=len(active), peak_mm=peak, unrelated_peak_mm=leak,
                                  skin_over_1mm=int(np.count_nonzero(delta[skin] > 1)))
report["failures"] = failures
Path(str(fbx) + ".bones.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
if failures:
    raise ValueError(f"Face joint check failed: {failures}")
print("FACE_BONE_CHECK The jaw answers to its own name.", report)
