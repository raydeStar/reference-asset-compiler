"""blender -b --python render_faces.py -- <character-face.glb> <out prefix> <head middle z> <head height> '{"smile": {"lip_corner_puller_l": 1, ...}, ...}'

One lit picture from the front and one from the side of every expression, as the finished model wears it."""
import json
import math
import sys

import bpy
from mathutils import Vector

src, out, z, height, poses = sys.argv[sys.argv.index('--') + 1:]
z, height = float(z), float(height)
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=src)
S = bpy.context.scene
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
for o in S.objects:                                     # teeth, gums and tongue wear their colours on their corners
    if o.type == 'MESH' and o.data.color_attributes and any(k in o.name.lower() for k in ('teeth', 'tongue')):
        for m in o.data.materials:
            t = m.node_tree
            b = next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED')
            a = t.nodes.new('ShaderNodeVertexColor')
            a.layer_name = o.data.color_attributes[0].name
            t.links.new(a.outputs['Color'], b.inputs['Base Color'])
cam = bpy.data.objects.new('c', bpy.data.cameras.new('c'))
S.collection.objects.link(cam)
S.camera, cam.data.clip_start, cam.data.sensor_fit = cam, .05, 'VERTICAL'
S.render.resolution_x = S.render.resolution_y = 520
keys = [k for k in bpy.data.shape_keys if k.key_blocks]
for name, pose in json.loads(poses).items():
    for k in keys:
        for b in k.key_blocks[1:]:
            b.value = pose.get(b.name, 0)
    missing = [p for p in pose if not any(p in k.key_blocks for k in keys)]
    if missing:
        print('POSE', name, 'has no', missing)
    for view, angle in (('front', 0), ('turned', 42)):
        far, r = 3., math.radians(angle)
        cam.location = Vector((math.sin(r) * far, -math.cos(r) * far, z))
        cam.rotation_euler = (math.pi / 2, 0, r)
        cam.data.angle = 2 * math.atan(height / 2 / far)
        S.render.filepath = f'{out}-{name}-{view}.png'
        bpy.ops.render.render(write_still=True)
