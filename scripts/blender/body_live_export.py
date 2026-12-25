"""Export a rigged character (skeleton plus face shapes) as one light GLB for `rac body-live`.

    blender -b character_game.blend --python body_live_export.py -- out.glb [texture_px] [shine]

`shine` (0 to 1, default as in the file) is how much skin and hair reflect: the page's studio light is brighter than a game's,
and 0.35 keeps a cartoon's face from looking like wax.

The source file is only read. The mesh is split by material so that only the parts the face moves carry face shapes:
a browser keeps every shape of a part in graphics memory, and a whole body with 70 of them is hundreds of megabytes.
"""
import json
import re
import sys

import bpy
import numpy as np

args = sys.argv[sys.argv.index("--") + 1:]
out, size = args[0], int(args[1]) if len(args) > 1 else 2048
if len(args) > 2:
    for m in bpy.data.materials:
        if m.node_tree and re.search(r"skin|hair|face|brow", m.name, re.I) and not re.search(r"teeth|tongue", m.name, re.I):
            for n in m.node_tree.nodes:
                if n.type == "BSDF_PRINCIPLED":
                    for link in list(n.inputs["Specular IOR Level"].links):
                        m.node_tree.links.remove(link)
                    n.inputs["Specular IOR Level"].default_value = .5 * float(args[2])

armature = next(o for o in bpy.data.objects if o.type == "ARMATURE")
armature.data.pose_position = "REST"
if armature.animation_data:
    armature.animation_data_clear()
meshes = [o for o in bpy.data.objects if o.type == "MESH" and any(m.type == "ARMATURE" for m in o.modifiers)]
if not meshes:
    raise SystemExit("No mesh in this file follows a skeleton")

bpy.ops.object.select_all(action="DESELECT")
for o in meshes:
    o.hide_set(False)
    o.select_set(True)
bpy.context.view_layer.objects.active = meshes[0]
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.mesh.select_all(action="SELECT")
bpy.ops.mesh.separate(type="MATERIAL")
bpy.ops.object.mode_set(mode="OBJECT")



def moving(o):
    """Which points of a part any face shape moves."""
    keys, n = o.data.shape_keys, len(o.data.vertices)
    out, rest, here = np.zeros(n, bool), np.empty(n * 3, np.float32), np.empty(n * 3, np.float32)
    if keys:
        keys.reference_key.data.foreach_get("co", rest)
        for block in keys.key_blocks:
            block.data.foreach_get("co", here)
            out |= np.abs(here - rest).reshape(-1, 3).max(1) > 2e-5
    return out


# An ink outline runs over the whole body; its face half moves and the rest does not need to know about it.
for o in [o for o in bpy.data.objects if o.type == "MESH" and o.parent == armature]:
    live = moving(o)
    if not 0 < live.mean() < 0.7:
        continue
    corner = np.empty(len(o.data.loops), np.int32)
    o.data.loops.foreach_get("vertex_index", corner)
    first = np.empty(len(o.data.polygons), np.int32)
    o.data.polygons.foreach_get("loop_start", first)
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_mode(type="FACE")
    bpy.ops.mesh.select_all(action="DESELECT")
    bpy.ops.object.mode_set(mode="OBJECT")
    o.data.polygons.foreach_set("select", np.logical_or.reduceat(live[corner], first))
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.separate(type="SELECTED")
    bpy.ops.object.mode_set(mode="OBJECT")

parts, kept = [], set()
for o in [o for o in bpy.data.objects if o.type == "MESH" and o.parent == armature]:
    material = next((m for m in o.data.materials if m), None)
    o.name = o.data.name = material.name if material else o.name
    keys = o.data.shape_keys
    names = []
    if keys:
        n = len(o.data.vertices)
        rest = np.empty(n * 3, np.float32)
        keys.reference_key.data.foreach_get("co", rest)
        for block in list(keys.key_blocks):
            if block == keys.reference_key:
                continue
            block.value = 0
            here = np.empty(n * 3, np.float32)
            block.data.foreach_get("co", here)
            if np.abs(here - rest).max() < 2e-5:
                o.shape_key_remove(block)
            else:
                names.append(block.name)
        if not names:
            o.shape_key_clear()
    kept |= set(names)
    parts.append({"part": o.name, "points": len(o.data.vertices), "face_shapes": len(names)})

for image in bpy.data.images:
    if image.size[0] and max(image.size) > size:
        scale = size / max(image.size)
        image.scale(max(1, round(image.size[0] * scale)), max(1, round(image.size[1] * scale)))

bpy.ops.object.select_all(action="DESELECT")
armature.select_set(True)
for o in bpy.data.objects:
    if o.type == "MESH" and o.parent == armature:
        o.select_set(True)
bpy.ops.export_scene.gltf(
    filepath=out, export_format="GLB", use_selection=True, export_animations=False, export_yup=True,
    export_image_format="WEBP", export_image_quality=90, export_morph=True, export_morph_normal=False,
    export_try_sparse_sk=True, export_skins=True, export_all_influences=False, export_def_bones=False,
    export_rest_position_armature=True, export_vertex_color="MATERIAL",
    export_all_vertex_colors=False, export_active_vertex_color_when_no_material=False)
print("RESULT " + json.dumps({"out": out, "bones": len(armature.data.bones), "face_shapes": sorted(kept), "parts": parts}))
