"""blender -b --python export_glb.py -- <character folder> <out.glb> : the painted character, three materials"""
import sys

import bpy

W, out = sys.argv[sys.argv.index('--') + 1:]
bpy.ops.wm.open_mainfile(filepath=W + '/body/build.blend')
bpy.ops.object.select_all(action='DESELECT')
for M, rough in (('Skin', .6), ('Hair', .78), ('Outfit', .85)):
    o = bpy.data.objects[M]
    t = o.data.materials[0].node_tree
    t.nodes.clear()
    end, b = t.nodes.new('ShaderNodeOutputMaterial'), t.nodes.new('ShaderNodeBsdfPrincipled')
    t.links.new(b.outputs[0], end.inputs[0])
    b.inputs['Roughness'].default_value, b.inputs['Metallic'].default_value = rough, 0
    c, n, k = t.nodes.new('ShaderNodeTexImage'), t.nodes.new('ShaderNodeTexImage'), t.nodes.new('ShaderNodeNormalMap')
    c.image, n.image = bpy.data.images.load(W + f'/tex/{M}_C.png'), bpy.data.images.load(W + f'/tex/{M}_N.png')
    n.image.colorspace_settings.name = 'Non-Color'
    t.links.new(c.outputs[0], b.inputs['Base Color'])
    t.links.new(n.outputs[0], k.inputs['Color'])
    t.links.new(k.outputs[0], b.inputs['Normal'])
    o.data.attributes.remove(o.data.attributes['part'])
    o.select_set(True)
bpy.ops.export_scene.gltf(filepath=out, use_selection=True, export_format='GLB', export_yup=True)
