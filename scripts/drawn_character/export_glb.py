"""blender -b --python export_glb.py -- <character folder> <out.glb> : the painted character, three materials with their colour, relief and response"""
import os
import sys

import bpy
import numpy as np

W, out = sys.argv[sys.argv.index('--') + 1:]
bpy.ops.wm.open_mainfile(filepath=W + '/body/build.blend')
bpy.ops.object.select_all(action='DESELECT')
z = np.load(W + '/body/pieces.npz')
lids = [k[:-5] for k in z.files if k.startswith('lid') and k.endswith('_open')]
if lids:                                                 # painted shut and out of the way; the character looks at you
    shut, opened = (np.concatenate([z[k + e] for k in lids]) for e in ('_V', '_open'))
    me = bpy.data.objects['Skin'].data
    V = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get('co', V)
    V = V.reshape(-1, 3)
    i = np.flatnonzero(V[:, 2] > shut[:, 2].min() - 1e-3)
    d = np.linalg.norm(V[i, None] - shut[None], axis=2)
    if d.min(1).max() > 1e-4:
        raise SystemExit('the lids of the reduced model are not the lids of face.py: build again from pieces')
    V[i] = opened[d.argmin(1)]
    me.vertices.foreach_set('co', V.ravel())
    me.update()
for M in ('Skin', 'Hair', 'Outfit'):
    o = bpy.data.objects[M]
    m = o.data.materials[0]
    t = m.node_tree
    t.nodes.clear()
    end, b = t.nodes.new('ShaderNodeOutputMaterial'), t.nodes.new('ShaderNodeBsdfPrincipled')
    t.links.new(b.outputs[0], end.inputs[0])
    tex = {}
    for k in ('C', 'N', 'ORM'):
        tex[k] = t.nodes.new('ShaderNodeTexImage')
        tex[k].image = bpy.data.images.load(W + f'/tex/final/{M}_{k}.jpg')
        if k != 'C':
            tex[k].image.colorspace_settings.name = 'Non-Color'
    bump, split = t.nodes.new('ShaderNodeNormalMap'), t.nodes.new('ShaderNodeSeparateColor')
    t.links.new(tex['C'].outputs[0], b.inputs['Base Color'])
    t.links.new(tex['N'].outputs[0], bump.inputs['Color'])
    t.links.new(bump.outputs[0], b.inputs['Normal'])
    t.links.new(tex['ORM'].outputs[0], split.inputs[0])
    t.links.new(split.outputs['Green'], b.inputs['Roughness'])
    t.links.new(split.outputs['Blue'], b.inputs['Metallic'])
    # the exporter reads occlusion from a group of this name
    g = bpy.data.node_groups.get('glTF Material Output') or bpy.data.node_groups.new('glTF Material Output', 'ShaderNodeTree')
    if not g.interface.items_tree:
        g.interface.new_socket('Occlusion', in_out='INPUT', socket_type='NodeSocketFloat')
    ao = t.nodes.new('ShaderNodeGroup')
    ao.node_tree = g
    t.links.new(split.outputs['Red'], ao.inputs['Occlusion'])
    if 'part' in o.data.attributes:
        o.data.attributes.remove(o.data.attributes['part'])
    o.select_set(True)
if os.path.exists(W + '/face/parts.npz') and 'talk_V' in np.load(W + '/body/pieces.npz'):        # a face that talks: eyes, teeth, tongue
    z = np.load(W + '/face/parts.npz')
    for k, colour, rough in (('Eyes', None, .12), ('Teeth_upper', (.78, .72, .6), .4), ('Teeth_lower', (.78, .72, .6), .4), ('Tongue', (.45, .14, .13), .45)):
        me = bpy.data.meshes.new(k)
        me.from_pydata(z[k + '_V'].tolist(), [], z[k + '_T'].tolist())
        me.shade_smooth()
        o = bpy.data.objects.new(k, me)
        bpy.context.scene.collection.objects.link(o)
        m = bpy.data.materials.new(k)
        m.use_nodes = True
        t = m.node_tree
        b = next(n for n in t.nodes if n.type == 'BSDF_PRINCIPLED')
        b.inputs['Roughness'].default_value = rough
        if colour:
            b.inputs['Base Color'].default_value = (*colour, 1)
        else:
            at = me.uv_layers.new(name='UVMap').data
            for i, q in enumerate(me.loops):
                at[i].uv = z[k + '_uv'][q.vertex_index]
            im = t.nodes.new('ShaderNodeTexImage')
            im.image = bpy.data.images.load(W + '/tex/Eyes_C.jpg')
            t.links.new(im.outputs[0], b.inputs['Base Color'])
        me.materials.append(m)
        o.select_set(True)
bpy.ops.export_scene.gltf(filepath=out, use_selection=True, export_format='GLB', export_yup=True,
                          export_image_format='AUTO')
