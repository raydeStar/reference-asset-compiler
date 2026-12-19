"""Reduce one part to a triangle goal with Blender's collapse, keeping its UV seams.

Used by ``rac game-weight`` for parts whose paint depends on their own UV layout and
that carry no morph targets: card hair with anisotropy maps, for example. Blender's
collapse is delimited by UV seams, materials and marked seams, so it can collapse
*along* a seam while keeping the UV on each side of it; a triangle never comes to
span two islands. It moves vertices to the best place for the shape, so unlike the
MeshLab route the result's vertices are not the source's, which is why parts with
morph targets never come here.

Usage:
  blender -b --factory-startup --python scripts/blender/decimate_part.py -- \
      <part.glb> <out.glb> <report.json> <triangle goal>
"""

import json
import sys

import bpy
import numpy as np


def triangles(obj) -> int:
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


def uv_bounds(obj):
    """Per-layer (low, high) of every UV the part uses."""
    out = {}
    for layer in obj.data.uv_layers:
        uv = np.empty(len(layer.data) * 2)
        layer.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        out[layer.name] = (uv.min(0), uv.max(0)) if len(uv) else None
    return out


def clamp_uvs(obj, bounds) -> int:
    """Hold each UV layer inside the range the source part used; returns the loops moved.

    A collapse places a merged vertex and interpolates its UV, and on curved card hair that can land a little past the
    island it came from (Ennix's crown: u 1.0085). With the texture repeating, that corner samples the far side of the
    atlas, so it is held to the source's own range instead.
    """
    moved = 0
    for layer in obj.data.uv_layers:
        if bounds.get(layer.name) is None:
            continue
        low, high = bounds[layer.name]
        uv = np.empty(len(layer.data) * 2)
        layer.data.foreach_get("uv", uv)
        uv = uv.reshape(-1, 2)
        held = np.clip(uv, low, high)
        changed = np.any(held != uv, axis=1)
        moved += int(changed.sum())
        if changed.any():
            layer.data.foreach_set("uv", held.ravel())
    return moved


def main() -> int:
    argv = sys.argv[sys.argv.index("--") + 1:]
    source, output, report_path, goal = argv[0], argv[1], argv[2], int(argv[3])
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=source)
    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    if len(meshes) != 1:
        print("[DECIMATE] FAILED: a part file holds exactly one mesh; this one has {0}".format(len(meshes)))
        return 1
    obj = meshes[0]
    if obj.data.shape_keys is not None:
        print("[DECIMATE] FAILED: this part has shape keys; reduce it on the vertex-keeping route")
        return 1
    before = triangles(obj)
    bounds = uv_bounds(obj)
    modifier = obj.modifiers.new("RAC_Decimate", "DECIMATE")
    modifier.decimate_type = "COLLAPSE"
    modifier.ratio = min(1.0, goal / max(before, 1))
    modifier.use_collapse_triangulate = True
    modifier.delimit = {"UV", "MATERIAL", "SEAM"}
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    after = triangles(obj)
    clamped = clamp_uvs(obj, bounds)
    tangents = any(layer.name for layer in obj.data.uv_layers)
    bpy.ops.export_scene.gltf(filepath=output, export_format="GLB", export_yup=True, export_apply=False,
                              export_tangents=tangents, export_materials="EXPORT")
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(dict(schema="reference-asset-compiler.decimated-part.v1", source=source, goal=goal,
                       triangles_before=before, triangles_after=after,
                       delimit=["MATERIAL", "SEAM", "UV"], uv_clamped_loops=clamped,
                       blender=bpy.app.version_string), handle, indent=2)
    print("[DECIMATE] {0} -> {1} triangles, {2} UV loops held to the source's range".format(before, after, clamped))
    return 0


if __name__ == "__main__":
    sys.exit(main())
