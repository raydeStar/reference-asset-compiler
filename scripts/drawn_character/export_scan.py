"""blender -b --python export_scan.py -- in.glb out.npz : a scan's welded triangles"""
import sys

import bmesh
import bpy
import numpy as np

src, out = sys.argv[sys.argv.index('--') + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
o = next(o for o in bpy.context.scene.objects if o.type == 'MESH')
bpy.context.view_layer.objects.active = o
o.select_set(True)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
b = bmesh.new()
b.from_mesh(o.data)
bmesh.ops.remove_doubles(b, verts=b.verts, dist=1e-6)
bmesh.ops.triangulate(b, faces=b.faces)
b.to_mesh(o.data)
m = o.data
V, T = np.empty(len(m.vertices) * 3, np.float32), np.empty(len(m.polygons) * 3, np.int32)
m.vertices.foreach_get('co', V)
m.polygons.foreach_get('vertices', T)
np.savez(out, V=V.reshape(-1, 3), T=T.reshape(-1, 3))
