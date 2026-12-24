"""blender -b --python render_views.py -- <model.glb> <out prefix> <height_m> '{"face": [angle, [x, y, z], height_m, pixels], ...}' : lit pictures

The model is stood on the floor, centred, at <height_m>, so an earlier one at another size lines up."""
import json
import math
import sys

import bpy
from mathutils import Vector

src, out, height_m, views = sys.argv[sys.argv.index('--') + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
S = bpy.context.scene
bpy.context.view_layer.update()
pts = []
for o in S.objects:                                     # as posed; an importer's bone shapes do not count
    if o.type == 'MESH' and o.data.materials and not o.hide_get():
        e = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
        pts += [e.matrix_world @ v.co for v in e.data.vertices]
lo, hi = [min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)]
k = float(height_m) / (hi[2] - lo[2])
if abs(k - 1) > .005 or abs(lo[2]) > .005:
    root = bpy.data.objects.new('root', None)
    S.collection.objects.link(root)
    for o in list(S.objects):
        if o.parent is None and o is not root:
            o.parent = root
    root.scale, root.location = (k, k, k), (-(lo[0] + hi[0]) / 2 * k, -(lo[1] + hi[1]) / 2 * k, -lo[2] * k)
S.render.engine, S.view_settings.view_transform = 'BLENDER_EEVEE', 'Standard'
S.world = bpy.data.worlds.new('w')
S.world.use_nodes = True
bg = S.world.node_tree.nodes.get('Background') or S.world.node_tree.nodes.new('ShaderNodeBackground')
bg.inputs[0].default_value, bg.inputs[1].default_value = (.62, .64, .62, 1), .75
for name, rot, energy in (('key', (50, 0, 25), 2.6), ('fill', (60, 0, -50), .8)):
    d = bpy.data.lights.new(name, 'SUN')
    d.energy, d.angle = energy, .2
    o = bpy.data.objects.new(name, d)
    o.rotation_euler = [math.radians(r) for r in rot]
    S.collection.objects.link(o)
cam = bpy.data.objects.new('c', bpy.data.cameras.new('c'))
S.collection.objects.link(cam)
S.camera, cam.data.clip_start, cam.data.sensor_fit = cam, .05, 'VERTICAL'
for name, (angle, at, height, px) in json.loads(views).items():
    far, r = 3. if height < 1 else 7., math.radians(angle)
    cam.location = Vector(at) + Vector((math.sin(r) * far, -math.cos(r) * far, 0))
    cam.rotation_euler = (math.pi / 2, 0, r)
    cam.data.angle = 2 * math.atan(height / 2 / far)
    S.render.resolution_y, S.render.resolution_x = px, px if height < 1 else int(px * .62)
    S.render.filepath = f'{out}-{name}.png'
    bpy.ops.render.render(write_still=True)
