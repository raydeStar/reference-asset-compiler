"""Pieces -> three game meshes (Skin, Hair, Outfit): reduced, unwrapped, the scan's relief baked into normal maps.

  blender -b --factory-startup --python reduce.py -- <character folder>

Writes body/low.npz, body/low-parts.json, body/build.blend and tex/*_N.png. CPU only.
"""
import json
import math
import os
import sys

import bpy
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sewing import loops, strip  # noqa: E402
from triangles import ceiling, shared  # noqa: E402

W = sys.argv[sys.argv.index('--') + 1]
GROUPS = {'Skin': {'face': 14000, 'arm_l': 900, 'arm_r': 900, 'hand_l': 0, 'hand_r': 0},     # 0 keeps the template's
          'Hair': {'hair': 17000}, 'Outfit': {'outfit': 26000}}
SIZE = 4096
z = np.load(W + '/body/pieces.npz')
if 'hand_l_T' not in z:                              # the scan's own hands are part of the arms
    GROUPS['Skin'].update(arm_l=6000, arm_r=6000)
TALKS = 'talk_V' in z                                # face.py put a face in that can move
if TALKS:
    GROUPS['Skin'].update({k[:-2]: 0 for k in z.files if k.startswith(('tusk', 'lid')) and k.endswith('_T')})


def within_budget(face):
    spec = json.load(open(W + '/character.json', encoding='utf-8'))
    GROUPS['Hair']['hair'] = (spec.get('settings') or {}).get('hair_triangles', GROUPS['Hair']['hair'])      # many thin strands need more
    ask = {(M, k): t for M, g in GROUPS.items() for k, t in g.items() if t and k + '_T' in z}
    ask['Skin', 'face'] = face
    fixed = sum(len(z[k + '_T']) for g in GROUPS.values() for k, t in g.items() if not t and k + '_T' in z)
    if TALKS:
        parts = np.load(W + '/face/parts.npz')
        fixed += len(z['talk_T']) + sum(len(parts[k]) for k in parts.files if k.endswith('_T'))
    most = ceiling(spec.get('tier', 'hero'))
    given = shared(ask, fixed, most)
    print('BUDGET', most, 'fixed', fixed, 'asked for', sum(ask.values()), 'given', sum(given.values()))
    for (M, k), t in given.items():
        GROUPS[M][k] = t
    return GROUPS['Skin']['face']


FACE = within_budget(9000 if TALKS else GROUPS['Skin']['face'])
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


def arrays(o):
    m = o.data
    m.calc_loop_triangles()
    t = np.empty(len(m.loop_triangles) * 3, int)
    m.loop_triangles.foreach_get('vertices', t)
    return np.array([q.co for q in m.vertices]), t.reshape(-1, 3)


def talking(target):
    """The scan's face without its middle, reduced, and the face that can move sewn into the hole as it is."""
    o = make('rest', '_lo')
    only(o)
    d = o.modifiers.new('d', 'DECIMATE')
    d.ratio, d.use_collapse_triangulate = min(1, target / len(o.data.polygons)), True
    bpy.ops.object.modifier_apply(modifier='d')
    V, T = arrays(o)
    bpy.data.objects.remove(o)
    B, BT, ring = z['talk_V'].astype(float), z['talk_T'].astype(int), z['talk_border']
    mid = B[ring].mean(0)

    def gap(q):
        return np.median([np.linalg.norm(B[ring] - p, axis=1).min() for p in V[q]])
    holes = [q for q in loops(T) if len(q) > 20]
    hole = min(holes, key=gap)
    print('FACE hole', len(hole), 'points,', round(gap(hole) * 1000, 1), 'mm from the new border of', len(ring), '; others', [len(q) for q in holes if q is not hole])
    ring = next(q for q in loops(BT) if set(q) == set(ring.tolist()) or len(np.intersect1d(q, ring)) > .9 * len(ring))
    P, ring = np.concatenate([V, B]), ring + len(V)
    # each open edge runs with its own face, so round one gap the two chains run opposite ways
    S = strip(P, hole[::-1], ring)
    f = np.cross(P[S[:, 1]] - P[S[:, 0]], P[S[:, 2]] - P[S[:, 0]])
    out = P[S].mean(1) - mid
    if (f * (out * [.2, 1, .2] + [0, -.02, 0])).sum() < 0:
        S = S[:, ::-1]
    T, n = np.concatenate([T, BT + len(V), S]), len(V)
    if 'balls' in z:
        lining = np.r_[np.zeros(n, bool), z['talk_lining']]
        P = clear_of_balls(P, T[~lining[T].any(1)], z['balls'], np.load(W + '/face/parts.npz')['Eyes_V'].astype(float),
                          float(z['lid_room']) - .0002 if 'lid_room' in z else .0012)
    m = bpy.data.meshes.new('face_lo')
    m.from_pydata(P.tolist(), [], T.tolist())
    m.validate()
    m.shade_smooth()
    o = bpy.data.objects.new('face_lo', m)
    C.scene.collection.objects.link(o)
    print('FACE sewn with', len(S), 'faces, widest', round(np.linalg.norm(P[S] - np.roll(P[S], 1, 1), axis=2).max() * 1000, 1), 'mm;', len([q for q in loops(T) if len(q) > 8]), 'open edges left')
    return o


def clear_of_balls(P, T, balls, ball, clear=.0012, rounds=25):
    """Points clear of a round eyeball are not enough: a wide face between them cuts through it. So look at points all over each face."""
    k = np.array([(a, b, 6 - a - b) for a in range(7) for b in range(7 - a)]) / 6
    P = P.copy()
    for *C, r in balls:
        C = np.array(C)
        mine = ball[np.linalg.norm(ball - C, axis=1) < 1.05 * r] - C
        size = np.linalg.norm(mine, axis=1)
        way = mine / size[:, None]
        t = T[(np.linalg.norm(P[T].mean(1) - C, axis=1) < 1.6 * r) & (P[T].mean(1)[:, 1] < C[1] + .4 * r)]
        for i in range(rounds):
            X = np.einsum('kj,tjd->tkd', k, P[t]) - C
            far = np.linalg.norm(X, axis=2)
            u = (X / far[..., None]).reshape(-1, 3)
            near = np.concatenate([size[(q @ way.T).argmax(1)] for q in np.array_split(u, len(u) // 4000 + 1)]).reshape(far.shape)
            short = near + clear - far
            short[(short < 0) | (far < .6 * r)] = 0
            if short.max() < 1e-4:
                break
            push = np.zeros(len(P))
            np.maximum.at(push, t, (short[..., None] * np.minimum(k * 1.5, 1)).max(1))
            q = np.flatnonzero(push)
            u = P[q] - C
            P[q] += u / np.linalg.norm(u, axis=1, keepdims=True) * push[q, None]
        print('FACE skin cleared of an eyeball in', i + 1, 'rounds, still under it by mm', round(short.max() * 1000, 2))
    return P


def lowered(k, target):
    if k == 'face' and TALKS:
        return talking(FACE)
    o = make(k, '_lo')
    if target:
        only(o)
        d = o.modifiers.new('d', 'DECIMATE')
        d.ratio, d.use_collapse_triangulate = min(1, target / len(o.data.polygons)), True
        bpy.ops.object.modifier_apply(modifier='d')
    return o


def rim(o):
    """The open edges of a piece, as short segments, and the vertices on them."""
    e = np.empty(len(o.data.edges) * 2, int)
    o.data.edges.foreach_get('vertices', e)
    t = np.concatenate([[(p.vertices[i], p.vertices[(i + 1) % len(p.vertices)]) for i in range(len(p.vertices))] for p in o.data.polygons])
    k, n = np.unique(np.sort(t, 1), axis=0, return_counts=True)
    v = np.empty(len(o.data.vertices) * 3)
    o.data.vertices.foreach_get('co', v)
    return v.reshape(-1, 3), k[n == 1]


def close_gaps(mine, others):
    """Reduced apart, two pieces no longer share their border exactly: put this one's border back onto the others'."""
    V, e = rim(mine)
    seg = np.concatenate([w[k] for w, k in map(rim, others) if len(k)])
    a, d = seg[:, 0], seg[:, 1] - seg[:, 0]
    moved = []
    for i in np.unique(e):
        t = np.clip(((V[i] - a) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12), 0, 1)
        p = a + t[:, None] * d
        n = np.linalg.norm(p - V[i], axis=1)
        j = n.argmin()
        if n[j] < .006:
            mine.data.vertices[int(i)].co = p[j]
            moved.append(n[j])
    print('GAPS', mine.name, len(moved), 'border points, at most mm', round(max(moved, default=0) * 1000, 2))


LOW = {k: lowered(k, t) for g in GROUPS.values() for k, t in g.items() if k + '_T' in z and len(z[k + '_T'])}
close_gaps(LOW['hair'], [LOW['outfit']])
close_gaps(LOW['face'], [LOW['outfit'], LOW['hair']])
for s in ('arm_l', 'arm_r'):
    close_gaps(LOW[s], [LOW['outfit']])

for M, parts in GROUPS.items():
    parts = {k: t for k, t in parts.items() if k + '_T' in z and len(z[k + '_T'])}
    names[M] = list(parts)
    low, high = [], []
    for i, (k, t) in enumerate(parts.items()):
        high.append(make(k, '_hi'))
        o = LOW[k]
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
