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


def triangles(obj) -> int:
    return sum(len(polygon.vertices) - 2 for polygon in obj.data.polygons)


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
    modifier = obj.modifiers.new("RAC_Decimate", "DECIMATE")
    modifier.decimate_type = "COLLAPSE"
    modifier.ratio = min(1.0, goal / max(before, 1))
    modifier.use_collapse_triangulate = True
    modifier.delimit = {"UV", "MATERIAL", "SEAM"}
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=modifier.name)
    after = triangles(obj)
    tangents = any(layer.name for layer in obj.data.uv_layers)
    bpy.ops.export_scene.gltf(filepath=output, export_format="GLB", export_yup=True, export_apply=False,
                              export_tangents=tangents, export_materials="EXPORT")
    with open(report_path, "w", encoding="utf-8") as handle:
        json.dump(dict(schema="reference-asset-compiler.decimated-part.v1", source=source, goal=goal,
                       triangles_before=before, triangles_after=after,
                       delimit=["MATERIAL", "SEAM", "UV"],
                       blender=bpy.app.version_string), handle, indent=2)
    print("[DECIMATE] {0} -> {1} triangles".format(before, after))
    return 0


if __name__ == "__main__":
    sys.exit(main())
