"""Pieces -> three game meshes (Skin, Hair, Outfit): reduced, unwrapped, the scan's relief baked into normal maps.

  blender -b --factory-startup --python reduce.py -- <character folder>

Writes body/low.npz, body/low-parts.json, body/build.blend and tex/*_N.png. CPU only.
"""
import json
import math
import sys

import bpy
import numpy as np

W = sys.argv[sys.argv.index('--') + 1]
GROUPS = {'Skin': {'face': 9000, 'chest': 250, 'arm_l': 900, 'arm_r': 900, 'hand_l': 0, 'hand_r': 0},     # 0 keeps the template's
          'Hair': {'hair': 17000}, 'Outfit': {'outfit': 20000, 'collar': 3600}}
SIZE = 4096
z = np.load(W + '/body/pieces.npz')
bpy.ops.wm.read_factory_settings(use_empty=True)
C, S = bpy.context, bpy.context.scene
res, names = {}, {}


def make(k, suffix):
    m = bpy.data.meshes.new(k + suffix)
    m.from_pydata(z[k + '_V'].tolist(), [], z[k + '_T'].tolist())
    m.validate()
    m.shade_smooth()
    o = bpy.data.objects.new(k + suffix, m)
    S.collection.objects.link(o)
    return o


def only(o):
    bpy.ops.object.select_all(action='DESELECT')
    o.select_set(True)
    C.view_layer.objects.active = o


def mode(m):
    bpy.ops.object.mode_set(mode=m)


for M, parts in GROUPS.items():
    parts = {k: t for k, t in parts.items() if k + '_T' in z and len(z[k + '_T'])}
    names[M] = list(parts)
    low, high = [], []
    for i, (k, t) in enumerate(parts.items()):
        high.append(make(k, '_hi'))
        o = make(k, '_lo')
        n = len(o.data.polygons)
        if t:
            only(o)
            d = o.modifiers.new('d', 'DECIMATE')
            d.ratio, d.use_collapse_triangulate = min(1, t / n), True
            bpy.ops.object.modifier_apply(modifier='d')
        o.data.attributes.new('part', 'INT', 'FACE').data.foreach_set('value', [i] * len(o.data.polygons))
        low.append(o)
    for g in (low, high):
        only(g[0])
        for o in g:
            o.select_set(True)
        if len(g) > 1:
            bpy.ops.object.join()
    L, H = low[0], high[0]
    L.name, H.name = M, M + '_hi'
    only(L)
    mode('EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(62), island_margin=0, area_weight=.2)
    S.tool_settings.use_uv_select_sync = True
    for angle in (40, 20):                               # folded pieces that share one spot on the sheet get their own
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.pack_islands(margin=.001)
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.uv.select_overlap()
        mode('OBJECT')
        k = sum(p.select for p in L.data.polygons)
        mode('EDIT')
        if k:
            bpy.ops.uv.smart_project(angle_limit=math.radians(angle), island_margin=0)
    S.tool_settings.use_uv_select_sync = False
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.select_all(action='SELECT')
    bpy.ops.uv.average_islands_scale()
    mode('OBJECT')
    if M == 'Skin':                                      # the face gets more of the sheet than the arms
        uv = np.empty(len(L.data.loops) * 2)
        L.data.uv_layers.active.data.foreach_get('uv', uv)
        uv = uv.reshape(-1, 2)
        part, loops = np.empty(len(L.data.polygons), int), np.empty(len(L.data.polygons), int)
        L.data.attributes['part'].data.foreach_get('value', part)
        L.data.polygons.foreach_get('loop_total', loops)
        f = np.repeat(part, loops) == 0
        uv[f] *= 1.7
        uv[~f] += (3, 0)
        L.data.uv_layers.active.data.foreach_set('uv', uv.ravel())
    mode('EDIT')
    bpy.ops.uv.select_all(action='SELECT')
    bpy.ops.uv.pack_islands(margin_method='FRACTION', margin=.0018, rotate=True, scale=True)
    mode('OBJECT')
    m = bpy.data.materials.new(M)
    m.use_nodes = True
    L.data.materials.clear()
    L.data.materials.append(m)
    im = bpy.data.images.new(M + '_N', SIZE, SIZE, float_buffer=False)
    im.colorspace_settings.name = 'Non-Color'
    nd = m.node_tree.nodes.new('ShaderNodeTexImage')
    nd.image = im
    m.node_tree.nodes.active = nd
    S.render.engine, S.cycles.device, S.cycles.samples = 'CYCLES', 'CPU', 1
    S.render.threads_mode, S.render.threads = 'FIXED', 16
    only(H)
    L.select_set(True)
    C.view_layer.objects.active = L
    for o in bpy.data.objects:
        o.hide_render = o not in (L, H)
    bpy.ops.object.bake(type='NORMAL', use_selected_to_active=True, cage_extrusion=.003, max_ray_distance=.008, margin=16, normal_space='TANGENT')
    im.filepath_raw, im.file_format = W + f'/tex/{M}_N.png', 'PNG'
    im.save()
    me = L.data
    me.calc_loop_triangles()
    t = len(me.loop_triangles)
    v, lp, pi = np.empty(t * 3, int), np.empty(t * 3, int), np.empty(t, int)
    me.loop_triangles.foreach_get('vertices', v)
    me.loop_triangles.foreach_get('loops', lp)
    me.loop_triangles.foreach_get('polygon_index', pi)
    uv, V, part = np.empty(len(me.loops) * 2), np.empty(len(me.vertices) * 3), np.empty(len(me.polygons), int)
    me.uv_layers.active.data.foreach_get('uv', uv)
    me.vertices.foreach_get('co', V)
    me.attributes['part'].data.foreach_get('value', part)
    res.update({M + '_V': V.reshape(-1, 3), M + '_T': v.reshape(-1, 3).astype(np.int32),
                M + '_uv': uv.reshape(-1, 2)[lp].reshape(-1, 3, 2), M + '_part': part[pi]})
    bpy.data.objects.remove(H)
    print('REDUCED', M, t, 'overlapping faces left', k)
np.savez(W + '/body/low.npz', **res)
json.dump(names, open(W + '/body/low-parts.json', 'w'))
bpy.ops.wm.save_as_mainfile(filepath=W + '/body/build.blend', compress=True)
