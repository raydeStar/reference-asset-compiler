"""Pieces -> three game meshes (Skin, Hair, Outfit): reduced, unwrapped, the scan's relief baked into normal maps.

  blender -b --factory-startup --python reduce.py -- <character folder> [--keep <finished folder>]

--keep: only the skin is made anew, for a face that talks on a character whose hair and clothes are finished. Those come
from the finished folder with their sheets as they are, so its pictures still fit; they only give up the triangles the face needs.

Writes body/low.npz, body/low-parts.json, body/build.blend and tex/*_N.png. CPU only.
"""
import json
import math
import os
import sys

import bmesh
import bpy
import numpy as np
from mathutils.bvhtree import BVHTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sewing import ironed, loops, strip, turned  # noqa: E402
from triangles import ceiling, shared  # noqa: E402

W, *more = sys.argv[sys.argv.index('--') + 1:]
KEEP = os.path.abspath(more[1]) if more[:1] == ['--keep'] else None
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
    rest, held = z['rest_V'].astype(float), np.zeros(len(z['rest_V']), bool)
    for _ in range(3):
        o = make('rest', '_lo')
        only(o)
        if held.any():
            o.vertex_groups.new(name='held').add(np.where(held)[0].tolist(), 1, 'REPLACE')
        d = o.modifiers.new('d', 'DECIMATE')
        d.ratio, d.use_collapse_triangulate = min(1, target / len(o.data.polygons)), True
        if held.any():
            d.vertex_group, d.invert_vertex_group, d.vertex_group_factor = 'held', True, 100
        bpy.ops.object.modifier_apply(modifier='d')
        V, T = arrays(o)
        bpy.data.objects.remove(o)
        tree = BVHTree.FromPolygons(V.tolist(), T.tolist())
        lost = np.array([tree.find_nearest(p)[3] for p in rest]) > .006
        if not lost.any():
            break
        print('FACE skin that vanished in the reducing:', lost.sum(), 'points; held and reduced again')       # a strip behind a collar
        held |= lost
    B, BT, ring = z['talk_V'].astype(float), z['talk_T'].astype(int), z['talk_border']
    mid = B[ring].mean(0)

    def gap(q):
        return np.median([np.linalg.norm(B[ring] - p, axis=1).min() for p in V[q]])
    holes = [q for q in loops(T) if len(q) > 20]
    hole = min(holes, key=gap)
    print('FACE hole', len(hole), 'points,', round(gap(hole) * 1000, 1), 'mm from the new border of', len(ring), '; others', [len(q) for q in holes if q is not hole])
    if gap(hole) > .012:
        raise SystemExit('FACE: the hole cut for the talking face does not lie round it; it ran out into an open edge of the skin, by the hair or an ear. Look at scratch/face-fit.jpg.')
    ring = next(q for q in loops(BT) if set(q) == set(ring.tolist()) or len(np.intersect1d(q, ring)) > .9 * len(ring))
    P, ring = np.concatenate([V, B]), ring + len(V)
    # each open edge runs with its own face, so round one gap the two chains run opposite ways
    out = np.zeros_like(P)
    f = np.cross(B[BT[:, 1]] - B[BT[:, 0]], B[BT[:, 2]] - B[BT[:, 0]])
    for i in range(3):
        np.add.at(out, BT[:, i] + len(V), f)
    S = strip(P, hole[::-1], ring, out)
    f = np.cross(P[S[:, 1]] - P[S[:, 0]], P[S[:, 2]] - P[S[:, 0]])
    out = P[S].mean(1) - mid
    if (f * (out * [.2, 1, .2] + [0, -.02, 0])).sum() < 0:
        S = S[:, ::-1]
    T, n = np.concatenate([T, BT + len(V), S]), len(V)
    if 'balls' in z:
        lining = np.r_[np.zeros(n, bool), z['talk_lining']]
        P = clear_of_balls(P, T[~lining[T].any(1)], z['balls'], np.load(W + '/face/parts.npz')['Eyes_V'].astype(float),
                          float(z['lid_room']) - .0002 if 'lid_room' in z else .0012)
    mine = np.r_[:len(T) - len(S) - len(BT), len(T) - len(S):len(T)]         # the scan's reduced skin and the stitches, not GNM's own faces
    T, slivers = turned(P, T, mine)                                          # last: the eyeballs have pushed the seam about
    P, folds = ironed(P, T, mine)
    print('FACE slivers turned over:', slivers, '- points taken out of folds:', folds)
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


def share_edge(mine, others, reach=.003):
    """Between two border points this piece's edge is straight where the others' bends, and light falls through. So it gets every point
    of the others' border that lies along it."""
    Q = np.concatenate([w[np.unique(k)] for w, k in map(rim, others) if len(k)])
    bm = bmesh.new()
    bm.from_mesh(mine.data)
    added = 0
    for _ in range(6):
        edges = [e for e in bm.edges if e.is_boundary]
        a = np.array([e.verts[0].co for e in edges])
        d = np.array([e.verts[1].co for e in edges]) - a
        size = np.maximum((d * d).sum(1), 1e-12)
        todo = {}
        for q in Q:
            t = ((q - a) * d).sum(1) / size
            off = np.linalg.norm(a + np.clip(t, 0, 1)[:, None] * d - q, axis=1)
            i = off.argmin()
            long = size[i] ** .5
            if off[i] < reach and min(t[i], 1 - t[i]) * long > 2e-4 and off[i] < .5 * long:
                if i not in todo or off[i] > todo[i][0]:         # the one farthest off first; the rest in the next rounds
                    todo[i] = off[i], t[i], q
        if not todo:
            break
        for i, (_, t, q) in todo.items():
            e = edges[i]
            first = e.verts[0]
            bmesh.utils.edge_split(e, first, float(t))[1].co = q
            added += 1
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
    bm.to_mesh(mine.data)
    bm.free()
    print('GAPS', mine.name, added, 'points of its neighbours\' edges taken over')


def kept(M, target):
    """A finished mesh with fewer triangles and its sheet as it was: nothing on a seam or an open edge moves."""
    with bpy.data.libraries.load(KEEP + '/body/build.blend') as (_, to):
        to.objects = [M]
    o = to.objects[0]
    S.collection.objects.link(o)
    only(o)
    me = o.data
    n = len(me.polygons)
    if target < n:
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.select_all(action='SELECT')
        bpy.ops.uv.seams_from_islands(mark_seams=True)
        bpy.ops.object.mode_set(mode='OBJECT')
        fixed = {v for e in me.edges if e.use_seam for v in e.vertices} | set(rim(o)[1].ravel().tolist())
        g = o.vertex_groups.new(name='free')
        g.add([i for i in range(len(me.vertices)) if i not in fixed], 1, 'REPLACE')
        d = o.modifiers.new('d', 'DECIMATE')
        d.use_collapse_triangulate, d.vertex_group, d.vertex_group_factor = True, 'free', 1000
        lo, hi = 0., 1.
        for _ in range(12):                                      # what may not move does not count, so look for the ratio
            d.ratio = (lo + hi) / 2
            got = len(o.evaluated_get(C.evaluated_depsgraph_get()).data.polygons)
            lo, hi = (d.ratio, hi) if got <= target else (lo, d.ratio)
        d.ratio = lo
        bpy.ops.object.modifier_apply(modifier='d')
        o.vertex_groups.clear()
    print('KEPT', M, n, '->', len(o.data.polygons), 'triangles')
    return o


def record(M, L):
    """The finished mesh as arrays, for the steps outside Blender."""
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
    return t


LOW = {k: kept(M, t) if KEEP and M != 'Skin' else lowered(k, t)
       for M, g in GROUPS.items() for k, t in g.items() if k + '_T' in z and len(z[k + '_T'])}
if not KEEP:
    close_gaps(LOW['hair'], [LOW['outfit']])
close_gaps(LOW['face'], [LOW['outfit'], LOW['hair']])
share_edge(LOW['face'], [LOW['outfit'], LOW['hair']])
for s in ('arm_l', 'arm_r'):
    close_gaps(LOW[s], [LOW['outfit']])

for M, parts in GROUPS.items():
    parts = {k: t for k, t in parts.items() if k + '_T' in z and len(z[k + '_T'])}
    names[M] = list(parts)
    if KEEP and M != 'Skin':
        record(M, LOW[M.lower()])
        continue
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
    t = record(M, L)
    bpy.data.objects.remove(H)
    print('REDUCED', M, t, 'overlapping faces left', k)
np.savez(W + '/body/low.npz', **res)
json.dump(names, open(W + '/body/low-parts.json', 'w'))
bpy.ops.wm.save_as_mainfile(filepath=W + '/body/build.blend', compress=True)
