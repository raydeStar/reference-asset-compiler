"""Game review step 2b: rebind the body by heat weights on a watertight stand-in, then copy them back.

blender -b <rigged.blend> --python game_review_bind.py -- <job.json> <out.blend>

The landmark rig binds with Blender's heat weights, which fail on a character built of layers: a hair shell, eyes
and mouth parts inside the head, an outfit over a body. Remora fell all the way back to envelope weights (capsules
around each bone): the shoulders, arms and torso folded wrongly in every clip. Here the body and outfit (not hair,
eyes or mouth, which ride the head in step 4) have their seams welded and their holes capped, are voxel-remeshed into
one closed surface, heat-weighted, and each vertex of the real mesh takes the weights of the nearest point on that
surface. Layers that lie together therefore
move together: an outfit cannot swing through the body under it.

Every other attribute of the mesh (shape keys, UVs, normals, materials) is untouched, but for the job's reshape, which
first moves the head, neck and shoulders (and the shape keys with them) on the fitted rig: body_reshape.py.
"""
import json
import re
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

args = sys.argv[sys.argv.index('--') + 1:]
job = json.loads(Path(args[0]).read_text(encoding='utf-8'))
out = Path(args[1])
sys.path.insert(0, str(Path(job['repo_root']) / 'src'))
from reference_asset_compiler.game_review import is_hair, material_kind  # noqa: E402
from reference_asset_compiler.weight_fill import points_of_the_hand, points_to_refill, refill  # noqa: E402
from reference_asset_compiler import body_reshape, sleeve_hold  # noqa: E402

settings = {'voxel_m': 0.006, **job.get('bind', {})}
rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
body = next(o for o in bpy.data.objects if o.type == 'MESH')
deform = {b.name for b in rig.data.bones if b.use_deform}
started = time.monotonic()


def reshape(spec):
    """The job's head, neck and shoulder reshape (body_reshape.py), on the basis and every shape key alike, in world
    space; the anchors come from the fitted rig, whose joints stay put."""
    def at(bone):
        return rig.matrix_world @ rig.data.bones[bone].head_local
    neck = 'neck_01' if 'neck_01' in rig.data.bones else 'head'       # Manny's skeleton has neck_01
    anchors = {'midline_x': at('head').x, 'neck_y': at(neck).y, 'head_y': at('head').y}
    volume = body_reshape.check(spec, anchors)         # refuses a warp that would fold a layer through another
    me = body.data
    n = len(me.vertices)
    mw = np.array(body.matrix_world)
    inv = np.linalg.inv(mw)

    def moved(local):
        world = np.c_[local, np.ones(n)] @ mw.T
        return (np.c_[body_reshape.warp(world[:, :3], spec, anchors), np.ones(n)] @ inv.T)[:, :3]
    basis = np.empty(n * 3)
    me.vertices.foreach_get('co', basis)
    basis = basis.reshape(-1, 3)
    after = moved(basis)
    for kb in (me.shape_keys.key_blocks if me.shape_keys else []):
        co = np.empty(n * 3)
        kb.data.foreach_get('co', co)
        kb.data.foreach_set('co', moved(co.reshape(-1, 3)).ravel())
    me.vertices.foreach_set('co', after.ravel())
    me.update()
    shift = np.linalg.norm((after - basis) * np.array([np.linalg.norm(mw[:3, i]) for i in range(3)]), axis=1)
    by_material = {}
    for f in me.polygons:
        name = body.material_slots[f.material_index].material.name if body.material_slots else '?'
        by_material[name] = max(by_material.get(name, 0.0), float(shift[list(f.vertices)].max()))
    return {'anchors_m': {k: round(float(v), 4) for k, v in anchors.items()}, 'least_volume': round(volume, 3),
            'neck_profile': body_reshape.neck_profile(spec, anchors),
            'moved_vertices': int((shift > 5e-4).sum()), 'max_move_cm': round(float(shift.max()) * 100, 2),
            'max_move_cm_by_material': {k: round(v * 100, 2) for k, v in sorted(by_material.items()) if v > 5e-4},
            'shape_keys': len(me.shape_keys.key_blocks) if me.shape_keys else 0}


reshaped = reshape(job['reshape']) if job.get('reshape') else None

# the stand-in: body and outfit only, welded into one closed surface
proxy = body.copy()
proxy.data = body.data.copy()
proxy.name = 'RAC_BindProxy'
bpy.context.scene.collection.objects.link(proxy)
proxy.parent = None
proxy.matrix_world = body.matrix_world.copy()
proxy.modifiers.clear()
proxy.vertex_groups.clear()
if proxy.data.shape_keys:
    proxy.shape_key_clear()
mats = [m.name if m else '(empty slot)' for m in proxy.data.materials] or ['(no material)']
rigid = {i for i, name in enumerate(mats) if material_kind(name, job) == 'rigid'}
def close_missed_holes(bm, kept_open, owner, piece_area, cap_ratio):
    """Close the openings Blender's own filler skipped, each with a fan to its middle; the same size limit as a cap. One
    left open empties the whole body: the Field Scout is a single surface, the filler closed two holes and skipped his
    open neck, a clean ring of 124 edges, without a word, and the remesh kept a tenth of him (2026-12-23)."""
    rim = {e for e in bm.edges if e.is_boundary and e not in kept_open}
    closed = 0
    while rim:
        first = rim.pop()
        loop, stack = [first], [first]
        while stack:
            for v in stack.pop().verts:
                for e in v.link_edges:
                    if e in rim:
                        rim.discard(e)
                        loop.append(e)
                        stack.append(e)
        points = {v for e in loop for v in e.verts}
        middle = sum((v.co for v in points), Vector()) / len(points)
        area = sum((e.verts[0].co - middle).cross(e.verts[1].co - middle).length / 2 for e in loop)
        if area > cap_ratio * piece_area.get(owner.get(first), 0.0):
            continue
        centre = bm.verts.new(middle)
        for e in loop:
            a, b = e.link_loops[0].vert, e.link_loops[0].link_loop_next.vert
            bm.faces.new((b, a, centre))
        closed += 1
    return closed


def build_stand_in(fan_caps):
    """One closed surface round body and outfit, in place of the proxy's mesh."""
    bm = bmesh.new()
    bm.from_mesh(proxy.data)
    doomed = [f for f in bm.faces if f.material_index in rigid]
    dropped = len(doomed)
    bmesh.ops.delete(bm, geom=doomed, context='FACES')
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context='VERTS')
    # Close the holes first. The remesh keeps only what a surface encloses, and an open piece encloses nothing: Ennix's
    # hand-and-forearm skin is one tube, split at its UV seams and open at the elbow inside his rolled cuff, so the remesh
    # lost the forearm and left the hand a loose piece that the outer-surface step below threw away. The skin then copied
    # the weights of whatever lay nearest, the coat sleeve and skirt: half the upper arm's all down the forearm, the wrist
    # on the thumb tip and none on the hand bone, and every bent elbow squeezed the forearm into a string (2026-12-19).
    # Seams are welded, then each open loop is capped where it is a hole (its cap at most hole_cap_ratio of its piece's
    # area: the open end of a limb, a sleeve or a neck) and not a piece's outline (a patch, a cape), whose cap would
    # span the body.
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)       # an export splits the mesh at its UV seams
    cap_ratio = settings.get('hole_cap_ratio', 0.5)
    piece_of, piece_area = {}, {}
    for first in bm.faces:
        if first in piece_of:
            continue
        piece_of[first], stack, area = first, [first], 0.0
        while stack:
            f = stack.pop()
            area += f.calc_area()
            for e in f.edges:
                for g in e.link_faces:
                    if g not in piece_of:
                        piece_of[g] = first
                        stack.append(g)
        piece_area[first] = area
    open_edges = [e for e in bm.edges if e.is_boundary]
    owner = {e: piece_of[e.link_faces[0]] for e in open_edges}
    caps = bmesh.ops.holes_fill(bm, edges=open_edges, sides=0)['faces'] if cap_ratio > 0 else []
    outlines = [f for f in caps if f.calc_area() > cap_ratio * piece_area[next(owner[e] for e in f.edges if e in owner)]]
    kept_open = {e for f in outlines for e in f.edges}
    bmesh.ops.delete(bm, geom=outlines, context='FACES_ONLY')
    fans = 0
    if fan_caps:
        fans = close_missed_holes(bm, kept_open, owner, piece_area, cap_ratio)
    holes = {'open_edges': len(open_edges), 'capped': len(caps) - len(outlines), 'outlines_left_open': len(outlines)}
    if fan_caps:
        holes['missed_closed'] = fans
    bm.to_mesh(proxy.data)
    bm.free()
    bpy.ops.object.select_all(action='DESELECT')
    bpy.context.view_layer.objects.active = proxy
    proxy.select_set(True)
    remesh = proxy.modifiers.new('Remesh', 'REMESH')
    remesh.mode = 'VOXEL'
    remesh.voxel_size = settings['voxel_m']
    remesh.adaptivity = 0.0
    bpy.ops.object.modifier_apply(modifier=remesh.name)
    faces_after_remesh = len(proxy.data.polygons)      # no decimation: its slivers make the heat solve singular
    # Keep the outer surface only. The remesh of an outfit over a body also closes hollow pockets between the layers;
    # their walls see no bone, which leaves the heat equations without a solution for every bone at once.
    bm = bmesh.new()
    bm.from_mesh(proxy.data)
    bm.verts.ensure_lookup_table()
    seen, parts = set(), []
    for start in bm.verts:
        if start.index in seen:
            continue
        stack, part = [start], []
        seen.add(start.index)
        while stack:
            v = stack.pop()
            part.append(v)
            for e in v.link_edges:
                w = e.other_vert(v)
                if w.index not in seen:
                    seen.add(w.index)
                    stack.append(w)
        parts.append(part)
    parts.sort(key=len, reverse=True)
    inner = [v for part in parts[1:] for v in part]
    bmesh.ops.delete(bm, geom=inner, context='VERTS')
    bm.to_mesh(proxy.data)
    bm.free()
    components = {'kept_vertices': len(parts[0]), 'dropped_parts': len(parts) - 1, 'dropped_vertices': len(inner)}
    return dropped, holes, faces_after_remesh, components


raw_mesh = proxy.data.copy()
dropped, holes, faces_after_remesh, components = build_stand_in(False)
# the stand-in's surface, the outside of body and outfit, kept for the passes below (the stand-in shares the body's
# local space: same matrix, and the remesh works in local coordinates)
def surface_of_stand_in():
    return BVHTree.FromPolygons([v.co.copy() for v in proxy.data.vertices],
                                [tuple(f.vertices) for f in proxy.data.polygons])


envelope = surface_of_stand_in()


def stand_in_gaps():
    """Materials with over a quarter of their vertices more than two voxels from the stand-in, and that share. A piece
    the stand-in lost copies the weights of whatever lies nearest; the heat coverage below cannot see it, since it
    measures the stand-in against itself (Ennix's hand skin: 90% of it, median 8.9 cm away, at 100% coverage).
    Second, the share of all the vertices."""
    unit = body.matrix_world.to_scale().x or 1.0
    of = {}
    for f in body.data.polygons:
        for i in f.vertices:
            of.setdefault(i, f.material_index)
    far, count, limit = {}, {}, 2 * settings['voxel_m'] / unit
    for v in body.data.vertices:
        m = of.get(v.index)
        if m is None or m in rigid:
            continue
        count[m] = count.get(m, 0) + 1
        if envelope.find_nearest(v.co, limit)[0] is None:
            far[m] = far.get(m, 0) + 1
    return ({mats[m]: round(n / count[m], 3) for m, n in sorted(far.items()) if n / count[m] > 0.25},
            sum(far.values()) / max(1, sum(count.values())))


gaps, lost = stand_in_gaps()
if lost > 0.5 and holes['open_edges'] and settings.get('hole_cap_ratio', 0.5) > 0:
    # Only a build that lost most of the body is tried again, so the accepted ones repeat exactly: Remora's stand-in
    # has always missed her neck, and the finish weights that by itself.
    first_try = (proxy.data, dropped, holes, faces_after_remesh, components, envelope, gaps, lost)
    proxy.data = raw_mesh
    dropped, holes, faces_after_remesh, components = build_stand_in(True)
    envelope = surface_of_stand_in()
    gaps, lost = stand_in_gaps()
    if lost >= first_try[-1]:
        proxy.data, dropped, holes, faces_after_remesh, components, envelope, gaps, lost = first_try

# heat weights on the stand-in, solved at 10x as Remora's accepted run was (weights do not depend on scale; the
# scale alone did not cure the 0% failure, dropping the inner pockets above did)
SCALE = settings.get('heat_scale', 10.0)
rig_scale = rig.scale.copy()
for o in (rig, proxy):
    o.scale = o.scale * SCALE
    o.location = o.location * SCALE
bpy.context.view_layer.update()
bpy.ops.object.select_all(action='DESELECT')
proxy.select_set(True)
rig.select_set(True)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.parent_set(type='ARMATURE_AUTO')
rig.scale = rig_scale
rig.location = rig.location / SCALE
bpy.context.view_layer.update()
weighted = sum(1 for v in proxy.data.vertices if any(g.weight > 1e-5 for g in v.groups))
coverage = weighted / max(1, len(proxy.data.vertices))
report = {'voxel_m': settings['voxel_m'], 'rigid_faces_dropped': dropped, 'proxy_faces_after_remesh': faces_after_remesh,
          'proxy_holes': holes, 'proxy_components': components, 'stand_in_gaps': gaps,
          'proxy_vertices': len(proxy.data.vertices), 'proxy_heat_coverage': round(coverage, 5)}
assert coverage > 0.98, f'heat weights failed on the stand-in too: {report}'

# copy back: every vertex takes the nearest stand-in surface point's weights
for group in list(body.vertex_groups):
    body.vertex_groups.remove(group)
for group in proxy.vertex_groups:
    body.vertex_groups.new(name=group.name)
armature = next((m for m in body.modifiers if m.type == 'ARMATURE'), None)
bpy.ops.object.select_all(action='DESELECT')
body.select_set(True)
bpy.context.view_layer.objects.active = body
transfer = body.modifiers.new('TransferWeights', 'DATA_TRANSFER')
transfer.object = proxy
transfer.use_vert_data = True
transfer.data_types_verts = {'VGROUP_WEIGHTS'}
transfer.vert_mapping = 'POLYINTERP_NEAREST'
transfer.layers_vgroup_select_src = 'ALL'
transfer.layers_vgroup_select_dst = 'NAME'
transfer.mix_mode = 'REPLACE'
transfer.mix_factor = 1.0
if armature:      # the transfer must be applied before (under) the armature
    bpy.ops.object.modifier_move_to_index(modifier=transfer.name, index=0)
bpy.ops.object.modifier_apply(modifier=transfer.name)
bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
bpy.data.objects.remove(proxy, do_unlink=True)
unweighted = sum(1 for v in body.data.vertices if not any(g.weight > 1e-5 for g in v.groups))
assert unweighted == 0, f'{unweighted} vertices took no weight'


def limb_enclosure(max_m, cap=4, rays=16, wrap=13):
    """A hand that rests against a coat in the bind pose is one surface with it on the voxel stand-in, so the heat
    weights flow both ways: Ennix's coat skirt took 8-9% of its weight from each hand and his trousers 5%, and his
    hands took weight from the thigh and pelvis (2026-12-19); every stride swung the skirt out with the arm and
    tore it round the hand. The rules, by geometry rather than by the stand-in's surface:

    - a part whose weight is mostly one forearm and hand (a hand, a glove) moves only with that arm;
    - elsewhere a forearm, hand or finger bone moves a vertex only where the vertex's part wraps that bone: rays
      across the bone meet the part on at least `wrap` of `rays` sides, within max_m of a forearm, 6 cm of a hand
      or palm bone
      and 2 cm of a finger (a sleeve's, a cuff's and a glove's reach). A sleeve passes; a skirt beside the hand does
      not wrap it, and the folds of a skirt round a thumb pressed into it (Ennix, 2026-12-19: 0.6 cm away) lie
      farther out than a glove's. A garment that is one piece with its sleeve keeps the forearm's weight on that
      piece within reach of a sleeved forearm (none on Ennix; a flap sewn on a sleeve should keep it);
    - a sleeve that ends at the elbow wraps the upper arm and not the forearm. It keeps the forearm's weight as far
      out as it reaches round the arm just above the elbow: without it the Raider's rolled cuff (its own piece) bent
      with the forearm while the sleeve it is rolled from stayed, and the elbow opened (2026-12-23);
    - a finger's weight stays only on a part that also wraps the hand (a glove, a body that is one piece with its
      hands): Ennix's left thumb tip pressed into his coat skirt, and its folds wrapped the tip within 2 cm
      (attempt11, 27 vertices);
    - a vertex still mostly on one forearm and hand after that moves only with that arm, and on a part that wraps the
      hand it keeps all the hand and finger weight it came with (the root of Remora's thumb, 2026-12-21);
    - a few vertices that lost the hand's weight but sit in the middle of the hand get it back
      (weight_fill.points_of_the_hand: the root of Remora's thumb, 2026-12-21, spiked to her hip).

    Vertex normals are not used: a generated garment may face either way. What is dropped is made up from the
    vertex's other weights; a vertex left with none takes its neighbours' along the mesh (never across a gap), and
    the changed vertices that are not the forearm's or hand's own are smoothed among their neighbours, the rest held
    (weight_fill.refill). A weight taken
    away is never brought back by that: in attempt11 the refill carried the thumb's weight from those 27 vertices
    to 1,490 more across the coat's back, and the back panel swung through him with his arm. Ink shells, hair and
    rigid parts are left alone (they take their weights later). Runs after the other passes; `cap` keeps
    layer_follow's eight influences where it ran."""
    import math

    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree

    me = body.data
    n = len(me.vertices)
    names = [g.name for g in body.vertex_groups]
    world = np.array(body.matrix_world)
    co = np.empty(n * 3)
    me.vertices.foreach_get('co', co)
    P = co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    W = np.zeros((n, len(names)), np.float64)
    for v in me.vertices:
        for g in v.groups:
            W[v.index, g.group] = g.weight
    skip = np.zeros(n, bool)
    for poly in me.polygons:
        m = me.materials[poly.material_index] if poly.material_index < len(me.materials) else None
        if m and ('ink outline' in m.name.lower() or is_hair(m.name, job) or material_kind(m.name, job) == 'rigid'):
            skip[list(poly.vertices)] = True
    # one point per position (the import splits vertices along UV seams), joined by the edges
    key, point = {}, np.empty(n, np.int64)
    for i, q in enumerate(np.round(P / 2e-5).astype(np.int64)):
        point[i] = key.setdefault((int(q[0]), int(q[1]), int(q[2])), len(key))
    npts = len(key)
    edges = np.empty(len(me.edges) * 2, np.int64)
    me.edges.foreach_get('vertices', edges)
    pairs = point[edges].reshape(-1, 2)
    pairs = np.unique(np.sort(pairs[pairs[:, 0] != pairs[:, 1]], axis=1), axis=0)
    parent = np.arange(npts)

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for x, y in pairs.tolist():
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[rx] = ry
    part = np.array([find(k) for k in range(npts)])[point]

    def chain(s, upper):
        bases = ('lowerarm', 'hand', 'thumb', 'index', 'middle', 'ring', 'pinky') + (('upperarm', 'clavicle') if upper else ())
        return [i for i, nm in enumerate(names) if nm.endswith('_' + s) and nm.split('_')[0] in bases]
    segment = {bone.name: (np.array(rig.matrix_world @ bone.head_local), np.array(rig.matrix_world @ bone.tail_local))
               for bone in rig.data.bones}
    before = W.copy()
    report = {'max_cm': round(max_m * 100, 1), 'kept_whole_in_the_hand': 0}
    limb = np.zeros(n, bool)
    for s in 'lr':
        end, arm = chain(s, False), chain(s, True)
        if not end:
            continue
        others = [i for i in range(len(names)) if i not in arm]
        share = W[:, end].sum(axis=1)
        parts = 0
        for pid in np.unique(part[(share > 0) & ~skip]):
            sel = (part == pid) & ~skip
            total = float(W[sel].sum())
            if total > 0 and float(share[sel].sum()) > 0.5 * total:
                limb |= sel
                W[np.ix_(sel, others)] = 0.0
                parts += 1
        report[s] = {'hand_parts': parts}

    trees = {}

    def tree_of(pid):
        if pid not in trees:
            polys = [tuple(poly.vertices) for poly in me.polygons if part[poly.vertices[0]] == pid]
            trees[pid] = BVHTree.FromPolygons([tuple(x) for x in P.tolist()], polys, all_triangles=False)
        return trees[pid]
    wraps = {}

    def reach_of(gi):
        base = names[gi].split('_')[0]
        palm = base == 'hand' or 'metacarpal' in names[gi]      # the bones of the palm lie as deep as the hand's
        return max_m if base == 'lowerarm' else min(max_m, 0.06 if palm else 0.02)

    def wrapped(pid, gi, u, a, ab, reach=None):
        """gi: the bone's vertex group (its reach by kind), or its name with `reach` given."""
        slot = (pid, gi, int(round(u * 8)))
        if slot not in wraps:
            q = a + ab * (slot[2] / 8)
            axis = ab / max(np.linalg.norm(ab), 1e-12)
            side = np.cross(axis, [0.0, 0.0, 1.0] if abs(axis[2]) < 0.9 else [1.0, 0.0, 0.0])
            side /= np.linalg.norm(side)
            other = np.cross(axis, side)
            tree = tree_of(pid)
            hits = sum(1 for k in range(rays) if tree.ray_cast(
                Vector(q), Vector(math.cos(2 * math.pi * k / rays) * side + math.sin(2 * math.pi * k / rays) * other),
                reach if reach is not None else reach_of(gi))[0] is not None)
            wraps[slot] = hits >= wrap
        return wraps[slot]
    worn = {}

    def wears_hand(pid, s):
        """The part wraps the hand somewhere along it (a glove, a one-piece body's hand), not just a fingertip."""
        if (pid, s) not in worn:
            if 'hand_' + s not in segment:        # no hand bone to wear: the finger's own wrap decides
                worn[(pid, s)] = True
            else:
                a, b = segment['hand_' + s]
                worn[(pid, s)] = any(wrapped(pid, 'hand_' + s, k / 8, a, b - a, min(max_m, 0.06)) for k in range(9))
        return worn[(pid, s)]
    sleeves = {}

    def sleeve_reach(pid, s):
        """How far from the elbow a piece that wraps the arm just above it reaches round the arm; 0 if it does not."""
        if (pid, s) not in sleeves:
            sleeves[(pid, s)] = 0.0
            if 'upperarm_' + s in segment and 'lowerarm_' + s in segment:
                a, b = segment['upperarm_' + s][0], segment['lowerarm_' + s][0]
                axis = (b - a) / max(float(np.linalg.norm(b - a)), 1e-12)
                side = np.cross(axis, [0.0, 0.0, 1.0] if abs(axis[2]) < 0.9 else [1.0, 0.0, 0.0])
                side /= np.linalg.norm(side)
                other = np.cross(axis, side)
                for back in (0.02, 0.04):      # the hem may be cut at a slant: two rings
                    far = [hit[3] for k in range(rays) if (hit := tree_of(pid).ray_cast(
                        Vector(b - axis * back), Vector(math.cos(2 * math.pi * k / rays) * side
                                                        + math.sin(2 * math.pi * k / rays) * other), max_m))[0] is not None]
                    if len(far) >= wrap:      # the middle of the hits: a coat's side one ray meets is not the sleeve
                        sleeves[(pid, s)] = max(sleeves[(pid, s)], min(max_m, 1.5 * float(np.median(far))))
        return sleeves[(pid, s)]
    released, own = {}, limb.copy()
    kept_sleeve = 0
    for s in 'lr':
        for gi in chain(s, False):
            if names[gi] not in segment:
                continue
            a, b = segment[names[gi]]
            ab = b - a
            finger = names[gi].split('_')[0] not in ('lowerarm', 'hand')
            for i in np.nonzero((W[:, gi] > 0) & ~limb & ~skip)[0].tolist():
                u = float(np.clip((P[i] - a) @ ab / max(float(ab @ ab), 1e-12), 0.0, 1.0))
                q = a + ab * u
                d = float(np.linalg.norm(P[i] - q))
                if not (d < reach_of(gi) and wrapped(int(part[i]), gi, u, a, ab)
                        and (not finger or wears_hand(int(part[i]), s))):
                    if names[gi].split('_')[0] == 'lowerarm' and float(
                            np.linalg.norm(P[i] - segment['lowerarm_' + s][0])) < sleeve_reach(int(part[i]), s):
                        kept_sleeve += 1
                        continue
                    W[i, gi] = 0.0
                    released[s] = released.get(s, 0) + 1
    for s in 'lr':
        end, arm = chain(s, False), chain(s, True)
        if end:
            mostly = ~limb & ~skip & (W[:, end].sum(axis=1) > 0.5 * np.maximum(W.sum(axis=1), 1e-12))
            W[np.ix_(mostly, [i for i in range(len(names)) if i not in arm])] = 0.0
            own |= mostly
            # What is still the hand's after that keeps the hand weights it came with. Scaling up what was left put
            # the root of Remora's thumb on the index's palm bone and tore her wrist open on the glider (2026-12-21).
            # A cuff that does not wrap the hand stays released.
            whole = np.array([i for i in np.nonzero(mostly)[0].tolist() if wears_hand(int(part[i]), s)], np.int64)
            if len(whole):
                whole = whole[(before[np.ix_(whole, end)] - W[np.ix_(whole, end)]).sum(axis=1) > 0]
                W[np.ix_(whole, end)] = before[np.ix_(whole, end)]
                report['kept_whole_in_the_hand'] += int(len(whole))
    kept = 0
    for s in 'lr':
        end, arm = chain(s, False), chain(s, True)
        if not end:
            continue
        had, has = before[:, end].sum(axis=1), W[:, end].sum(axis=1)
        taken, hand = np.zeros(npts, bool), np.zeros(npts, bool)
        taken[point[~own & ~skip & (had > 0.5 * before.sum(axis=1)) & (has < 0.5 * had)]] = True
        hand[point[own & (has > 0)]] = True
        back = points_of_the_hand(pairs, taken & ~hand, hand)[point] & ~skip & (had > 0)
        W[np.ix_(back, end)] = before[np.ix_(back, end)]
        W[np.ix_(back, [i for i in range(len(names)) if i not in arm])] = 0.0
        own |= back
        kept += int(back.sum())
    report['given_back_to_the_hand'] = kept
    report['sleeve_ends_at_the_elbow'] = kept_sleeve
    lost = before.sum(axis=1) - W.sum(axis=1)
    changed = np.nonzero(lost > 1e-4)[0]
    report.update({'released_vertices': released, 'changed_vertices': int(len(changed)),
                   'weight_moved': round(float(lost[changed].sum()), 1)})
    if not len(changed):
        return report
    # per point: the remaining weights, refilled and smoothed; a changed point may carry only the forearm, hand and
    # finger weights it kept itself
    cols = np.nonzero(W.sum(axis=0) > 0)[0]
    pw = np.zeros((npts, len(cols)))
    cnt = np.zeros(npts)
    np.add.at(pw, point, W[:, cols])
    np.add.at(cnt, point, 1)
    pw /= np.maximum(cnt, 1)[:, None]
    free = points_to_refill(point, changed, own, npts)
    ends = [k for k, gi in enumerate(cols.tolist()) if gi in set(chain('l', False) + chain('r', False))]
    allow = np.ones(pw.shape, bool)
    allow[np.ix_(free, ends)] = pw[np.ix_(free, ends)] > 0
    pp = np.zeros((npts, 3))
    pp[point] = P

    def nearest(donors, positions, queries):
        tree = KDTree(len(donors))
        for k, j in enumerate(donors.tolist()):
            tree.insert(positions[j], k)
        tree.balance()
        return np.array([donors[tree.find(positions[j])[1]] for j in queries.tolist()], np.int64)
    pw, empty_before, stranded = refill(pw, pairs, free, allow, pp, nearest=nearest)
    W[np.ix_(changed, cols)] = pw[point[changed]]
    W[changed] /= np.maximum(W[changed].sum(axis=1), 1e-12)[:, None]
    for gi in range(len(names)):
        group = body.vertex_groups[gi]
        for i, w in zip(changed.tolist(), W[changed, gi].tolist()):
            if w > 1e-4:
                group.add([i], w, 'REPLACE')
            elif before[i, gi] > 0:
                group.remove([i])
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=cap)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    report.update({'filled_from_neighbours': empty_before, 'filled_from_nearest': stranded,
                   'wrap_checks': len(wraps)})
    return report


def shoulder_release(ramp_m):
    """Heat on the stand-in leaves the top of the upper arm mostly on the collarbone (Remora: 63% in the first fifth
    of the upper arm, 21% in the second), so a raised arm leaves the deltoid behind: a lump at the shoulder, a sagging
    armpit, a stretched thin upper arm. Past the shoulder joint along the arm, collarbone and upper-spine weight moves
    to the upper arm, faded in continuously (along the arm over ramp_m, by how much of the vertex is already arm, and
    by distance from the arm's axis): a hard selection edge tore the tunic's armhole."""
    groups = {g.name: g for g in body.vertex_groups}
    heads = {b.name: rig.matrix_world @ b.head_local for b in rig.data.bones}
    moved, touched = 0.0, 0
    for s in 'lr':
        if f'upperarm_{s}' not in groups or f'lowerarm_{s}' not in heads:
            continue
        sh, el = heads[f'upperarm_{s}'], heads[f'lowerarm_{s}']
        axis = (el - sh).normalized()
        length = (el - sh).length
        arm_names = {n for n in groups if n.startswith((f'upperarm_{s}', f'lowerarm_{s}'))}
        donors = [n for n in (f'clavicle_{s}', 'spine_05', 'spine_04', 'spine_03') if n in groups]
        upper = groups[f'upperarm_{s}']
        for v in body.data.vertices:
            p = body.matrix_world @ v.co
            d = (p - sh).dot(axis)
            if d <= 0 or d > length:
                continue
            radial = ((p - sh) - axis * d).length
            if radial > 0.10:
                continue
            ws = {body.vertex_groups[g.group].name: g.weight for g in v.groups}
            arm_w = sum(w for n, w in ws.items() if n in arm_names)
            f = (min(1.0, d / ramp_m) * max(0.0, min(1.0, (arm_w - 0.05) / 0.30))
                 * max(0.0, min(1.0, (0.10 - radial) / 0.03)))
            if f <= 0:
                continue
            take = 0.0
            for n in donors:
                w = ws.get(n, 0.0)
                if w > 0:
                    groups[n].add([v.index], w * (1 - f), 'REPLACE')
                    take += w * f
            if take > 0:
                upper.add([v.index], ws.get(f'upperarm_{s}', 0.0) + take, 'REPLACE')
                moved += take
                touched += 1
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    return {'ramp_cm': round(ramp_m * 100, 2), 'vertices': touched, 'weight_moved': round(moved, 2)}


if settings.get('shoulder_release_cm', 0) > 0:
    report['shoulder_release'] = shoulder_release(settings['shoulder_release_cm'] / 100)


def hip_release(ramp_m, take):
    """Heat on the stand-in gives the buttock to the thigh (Remora: 69-98% thigh from 8 cm above the hip joint down,
    6-23% pelvis), so it rides the leg: in a run it balloons into a faceted lump when the knee lifts and creases when
    the leg goes back. On the back of the hip, `take` of the thigh's weight moves to the pelvis at and above the hip
    joint, fading to none ramp_m below it along the thigh and fading out toward the front of the hip. A short ramp
    (9 cm) only moved the crease down; 16-22 cm bends smoothly. The fade toward the front starts 7 cm ahead of the
    hip joint (V20 began 3 cm ahead and left the outer hip bulging when the leg lifted)."""
    def smooth(x):
        x = max(0.0, min(1.0, x))
        return x * x * (3 - 2 * x)

    groups = {g.name: g for g in body.vertex_groups}
    heads = {b.name: rig.matrix_world @ b.head_local for b in rig.data.bones}
    if 'pelvis' not in groups or 'ball_l' not in heads:
        return {'skipped': 'no pelvis group or foot bones'}
    back = heads['foot_l'] - heads['ball_l']      # from the toes toward the heel: her back
    back.z = 0
    back.normalize()
    moved, touched = 0.0, 0
    for s in 'lr':
        if f'thigh_{s}' not in heads or f'calf_{s}' not in heads:
            continue
        hip, knee = heads[f'thigh_{s}'], heads[f'calf_{s}']
        axis = (knee - hip).normalized()
        donors = [n for n in groups if n == f'thigh_{s}' or (n.startswith('thigh_twist') and n.endswith(f'_{s}'))]
        for v in body.data.vertices:
            p = body.matrix_world @ v.co
            d = (p - hip).dot(axis)
            if d > ramp_m:
                continue
            f = take * (1.0 if d <= 0 else 1.0 - smooth(d / ramp_m)) * smooth(((p - hip).dot(back) + 0.07) / 0.12)
            if f <= 0:
                continue
            ws = {body.vertex_groups[g.group].name: g.weight for g in v.groups}
            got = 0.0
            for n in donors:
                w = ws.get(n, 0.0)
                if w > 0:
                    groups[n].add([v.index], w * (1 - f), 'REPLACE')
                    got += w * f
            if got > 0:
                groups['pelvis'].add([v.index], ws.get('pelvis', 0.0) + got, 'REPLACE')
                moved += got
                touched += 1
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    return {'ramp_cm': round(ramp_m * 100, 2), 'take': take, 'vertices': touched, 'weight_moved': round(moved, 2)}


if settings.get('hip_release_cm', 0) > 0:
    report['hip_release'] = hip_release(settings['hip_release_cm'] / 100, settings.get('hip_release_take', 0.65))


def waist_hold(top_m):
    """With hip joints where the legs join, the heat hands the thighs everything up to the belt: Remora's belt pouch
    (2026-12-21, 55% thigh) crumpled into the belt when her knee came up. All round the body the thigh's weight moves
    to the pelvis, all of it top_m above the hip joint and none from two thirds of that below it."""
    groups = {g.name: g for g in body.vertex_groups}
    if 'pelvis' not in groups:
        return {'skipped': 'no pelvis group'}
    low, moved, touched = -top_m * 2 / 3, 0.0, set()
    for s in 'lr':
        if f'thigh_{s}' not in rig.data.bones:
            continue
        hip = (rig.matrix_world @ rig.data.bones[f'thigh_{s}'].head_local).z
        donors = [n for n in groups if n == f'thigh_{s}' or (n.startswith('thigh_twist') and n.endswith(f'_{s}'))]
        for v in body.data.vertices:
            t = ((body.matrix_world @ v.co).z - hip - low) / (top_m - low)
            if t <= 0:
                continue
            f = 1.0 if t >= 1 else t * t * (3 - 2 * t)
            ws = {body.vertex_groups[g.group].name: g.weight for g in v.groups}
            got = 0.0
            for n in donors:
                if ws.get(n, 0.0) > 0:
                    groups[n].add([v.index], ws[n] * (1 - f), 'REPLACE')
                    got += ws[n] * f
            if got > 0:
                groups['pelvis'].add([v.index], ws.get('pelvis', 0.0) + got, 'REPLACE')
                moved += got
                touched.add(v.index)
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    return {'top_cm': round(top_m * 100, 2), 'vertices': len(touched), 'weight_moved': round(moved, 2)}


if settings.get('waist_hold_cm', 0) > 0:
    report['waist_hold'] = waist_hold(settings['waist_hold_cm'] / 100)


def armhole_hold(band_m):
    """A sleeveless outfit modelled in one surface with the body gets the arm's weights around its armhole, so the
    armhole lifts and wings out with a raised arm and the outfit's flank tents up after it (Remora hanging from a
    ledge: the tunic's shoulders stood out like caps, 2026-11-10). The outfit there belongs to the torso.

    The arm's own surface is told from the outfit by colour: what has the tint and brightness of the free upper arm
    (the base colour between 45% and 85% of the way to the elbow) and is joined to it through more of the same. On a
    bare arm that is the skin, up to the armhole's edge; on a sleeved arm it is the sleeve and all it joins, and
    nothing is held. Everything else gives its arm weights back to its other bones: all of them around the shoulder,
    and anywhere else it stands more than 6-9 cm off the arm's bones (a bracer or a glove wraps them and keeps its
    weights; a hand past a bracer is all arm and keeps them too). The arm's own surface is held where it lies against
    the held outfit and let go over band_m, measured straight through space: the armpit's skin stretches as skin does
    and nothing tears at the armhole's edge. (Measured along the surface instead, the groove under the armhole's rim
    used the band up and the edge tore; a hard edge with no band tore everywhere.)"""
    import numpy as np
    from mathutils import Vector
    from mathutils.kdtree import KDTree

    def smooth(x):
        x = np.clip(x, 0.0, 1.0)
        return x * x * (3 - 2 * x)

    def base_image(material):
        tree = material.node_tree if material else None
        if not tree:
            return None
        shader = next((n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
        stack = [link.from_node for link in shader.inputs['Base Color'].links] if shader else []
        seen = set()
        while stack:
            node = stack.pop()
            if node.name in seen:
                continue
            seen.add(node.name)
            if node.type == 'TEX_IMAGE' and node.image:
                return node.image
            stack += [link.from_node for socket in node.inputs for link in socket.links]
        return next((n.image for n in tree.nodes if n.type == 'TEX_IMAGE' and n.image), None)

    def pixels(image, size=512):      # box-blurred, so a weave or a stitch line does not decide a vertex
        w, h = image.size
        flat = np.empty(w * h * 4, np.float32)
        image.pixels.foreach_get(flat)
        rgb = flat.reshape(h, w, 4)[:, :, :3]
        fy, fx = max(1, h // size), max(1, w // size)
        return rgb[:h // fy * fy, :w // fx * fx].reshape(h // fy, fy, w // fx, fx, 3).mean(axis=(1, 3))

    def to_segment(points, a, b):
        ab = b - a
        u = np.clip(((points - a) @ ab) / float(ab @ ab), 0.0, 1.0)
        return np.linalg.norm(points - (a + np.outer(u, ab)), axis=1)

    me = body.data
    if not me.uv_layers.active:
        return {'skipped': 'the mesh has no UVs to read its colour by'}
    n_loops, n_verts = len(me.loops), len(me.vertices)
    loop_vert = np.empty(n_loops, np.int32)
    me.loops.foreach_get('vertex_index', loop_vert)
    uv = np.empty(n_loops * 2, np.float32)
    me.uv_layers.active.data.foreach_get('uv', uv)
    uv = uv.reshape(-1, 2)
    loop_mat = np.empty(n_loops, np.int32)
    for p in me.polygons:
        loop_mat[p.loop_start:p.loop_start + p.loop_total] = p.material_index
    colour, count = np.zeros((n_verts, 3)), np.zeros(n_verts)
    for mi, material in enumerate(me.materials):
        image = base_image(material)
        pick = np.nonzero(loop_mat == mi)[0]
        if image is None or not len(pick) or not image.size[0]:
            continue
        tex = pixels(image)
        h, w = tex.shape[:2]
        x = np.clip((uv[pick, 0] % 1.0 * w).astype(int), 0, w - 1)
        y = np.clip((uv[pick, 1] % 1.0 * h).astype(int), 0, h - 1)
        np.add.at(colour, loop_vert[pick], tex[y, x])
        np.add.at(count, loop_vert[pick], 1)
    if not count.any():
        return {'skipped': 'no material has a base colour image'}
    colour /= np.maximum(count, 1)[:, None]
    world = np.asarray(body.matrix_world)
    co = np.empty(n_verts * 3)
    me.vertices.foreach_get('co', co)
    P = co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    # the mesh is split along its UV seams: vertices at one position are one point
    key, point = {}, np.empty(n_verts, np.int64)
    for i, p in enumerate(np.round(P / 2e-5).astype(np.int64)):
        point[i] = key.setdefault((p[0], p[1], p[2]), len(key))
    edges = np.empty(len(me.edges) * 2, np.int32)
    me.edges.foreach_get('vertices', edges)
    links = [[] for _ in range(len(key))]
    for a, b in point[edges].reshape(-1, 2):
        if a != b:
            links[a].append(b)
            links[b].append(a)
    c = np.maximum(colour, 1e-3)
    luma = c @ np.array([0.2126, 0.7152, 0.0722])
    feature = np.stack([np.log(c[:, 0] / c[:, 1]), np.log(c[:, 1] / c[:, 2]), np.log(luma)], axis=1)      # tint, tint, brightness
    floor = np.array([0.05, 0.05, 0.30])
    names = [g.name for g in body.vertex_groups]
    heads = {b.name: np.array(rig.matrix_world @ b.head_local) for b in rig.data.bones}
    result = {'band_cm': round(band_m * 100, 2)}
    for s in 'lr':
        if any(f'{b}_{s}' not in heads for b in ('upperarm', 'lowerarm', 'hand')) or f'clavicle_{s}' not in names:
            continue
        S, E, H = heads[f'upperarm_{s}'], heads[f'lowerarm_{s}'], heads[f'hand_{s}']
        tip = heads.get(f'middle_03_{s}', H)
        L = float(np.linalg.norm(E - S))
        axis = (E - S) / L
        rel = P - S
        t = rel @ axis
        dist = np.linalg.norm(rel, axis=1)
        rho = np.linalg.norm(rel - np.outer(t, axis), axis=1)
        arm_chain = {i for i, n in enumerate(names) if n.endswith('_' + s)
                     and n.split('_')[0] in ('upperarm', 'lowerarm', 'hand', 'thumb', 'index', 'middle', 'ring', 'pinky')}
        arm_weight = np.array([sum(g.weight for g in v.groups if g.group in arm_chain) for v in me.vertices])
        free = (t > 0.45 * L) & (t < 0.85 * L) & (rho < 0.08) & (count > 0)
        if free.sum() < 20:
            result[s] = {'skipped': 'too little of the upper arm to read its colour'}
            continue
        mu = np.median(feature[free], axis=0)
        spread = np.maximum(np.percentile(np.abs(feature[free] - mu), 90, axis=0), floor)
        alike = (np.sqrt((((feature - mu) / spread) ** 2).sum(axis=1) / 3) < 1.6) & (count > 0)
        alike_point = np.zeros(len(key), bool)
        np.logical_or.at(alike_point, point, alike)
        reached = np.zeros(len(key), bool)
        stack = list(set(point[free & alike].tolist()))
        reached[stack] = True
        while stack:
            k = stack.pop()
            for j in links[k]:
                if alike_point[j] and not reached[j]:
                    reached[j] = True
                    stack.append(j)
        # a speck on the arm that failed the colour test (a shadow, a painted crease) is still the arm
        near_point = np.zeros(len(key), bool)
        np.logical_or.at(near_point, point, dist < 0.30)
        seen, absorbed = reached.copy(), 0
        for seed in np.nonzero(near_point & ~reached)[0]:
            if seen[seed]:
                continue
            seen[seed] = True
            stack, members, touches, enclosed = [seed], [seed], False, True
            while stack:
                k = stack.pop()
                for j in links[k]:
                    if reached[j]:
                        touches = True
                    elif not near_point[j]:
                        enclosed = False
                    elif not seen[j]:
                        seen[j] = True
                        stack.append(j)
                        members.append(j)
            if touches and enclosed and len(members) <= 80:
                reached[members] = True
                absorbed += len(members)
        own = reached[point]
        off_arm = np.minimum(np.minimum(to_segment(P, S, E), to_segment(P, E, H)), to_segment(P, H, tip))
        if (own & (off_arm > 0.12)).sum() > 0.2 * max(1, own.sum()):
            result[s] = {'skipped': 'the upper arm looks like the outfit around it (a sleeve): nothing to hold'}
            continue
        around = (1.0 - smooth((t / L - 0.35) / 0.25)) * (1.0 - smooth((dist - 0.18) / 0.06))
        hold = np.maximum(around, smooth((off_arm - 0.06) / 0.03) * (arm_weight < 0.98))
        hold[own | (arm_weight < 1e-4) | ((t > L) & (arm_weight >= 0.98))] = 0.0
        edge = np.nonzero((hold > 0.5) & (around > 0.5))[0]
        if len(edge):
            tree = KDTree(len(edge))
            for n, i in enumerate(edge):
                tree.insert(Vector(P[i]), n)
            tree.balance()
            for i in np.nonzero(own & (dist < 0.30) & (arm_weight > 1e-4))[0]:
                hold[i] = (1.0 - smooth(tree.find(Vector(P[i]))[2] / band_m)) * around[i]
        clavicle = body.vertex_groups[f'clavicle_{s}']
        moved, touched, skin = 0.0, 0, 0
        for i in np.nonzero(hold > 1e-3)[0]:
            ws = {g.group: g.weight for g in me.vertices[i].groups}
            taken = sum(w for gi, w in ws.items() if gi in arm_chain) * hold[i]
            if taken <= 1e-4:
                continue
            rest = sum(w for gi, w in ws.items() if gi not in arm_chain)
            for gi, w in ws.items():
                if gi in arm_chain:
                    body.vertex_groups[gi].add([int(i)], w * (1.0 - hold[i]), 'REPLACE')
                elif rest > 1e-4:
                    body.vertex_groups[gi].add([int(i)], w + taken * w / rest, 'REPLACE')
            if rest <= 1e-4:
                clavicle.add([int(i)], taken, 'ADD')
            moved += taken
            touched += 1
            skin += bool(own[i])
        result[s] = {'arm_surface_vertices': int((own & (dist < 0.30)).sum()), 'specks_absorbed': absorbed,
                     'held_vertices': touched, 'of_them_arm_surface': skin, 'weight_moved': round(float(moved), 1)}
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=4)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    return result


if settings.get('armhole_hold_cm', 0) > 0:
    report['armhole_hold'] = armhole_hold(settings['armhole_hold_cm'] / 100)


def upperarm_reach(keep_m, fade_m=0.06):
    """A loose coat stands off the back, and the stand-in's heat gave its back the upper arms: Ennix's coat was 44-62%
    upper arm and 15-56% collarbone down its centre line at 1.20-1.35 m, where the shirt under it was 85-92% spine. With
    his arms overhead on a climb the coat's back folded in and the shirt came through it (2026-12-19). Upper-arm weight
    stays where the upper arm is: a vertex within keep_m of its bone (shoulder to elbow), as a sleeve or the shoulder's
    cap is, keeps all it has, and beyond, its upper-arm share is capped, the cap falling smoothly to none over the next
    fade_m. What is over the cap goes to the vertex's other bones in proportion, or, with none, to the collarbone near
    the shoulder and the nearest spine bone below. A cap, not a factor: run twice it changes nothing more, so it runs
    again after limb_enclosure, whose refill smooths neighbours' weights back in, as layer_follow copies a cover's.
    The forearm and hand are limb_enclosure's."""
    import numpy as np
    heads = {b.name: np.array(rig.matrix_world @ b.head_local) for b in rig.data.bones}
    spine = sorted((n for n in heads if re.match(r'^spine_\d+$', n)), key=lambda n: heads[n][2])
    me = body.data
    P = np.array([body.matrix_world @ v.co for v in me.vertices])
    kinds = {}
    for poly in me.polygons:
        m = body.data.materials[poly.material_index]
        kind = 'rigid' if m and (material_kind(m.name, job) == 'rigid' or is_hair(m.name, job)) else 'body'
        for i in poly.vertices:
            kinds.setdefault(i, kind)
    result = {'keep_cm': round(keep_m * 100, 1), 'fade_cm': round(fade_m * 100, 1)}
    for s in 'lr':
        if f'upperarm_{s}' not in heads or f'lowerarm_{s}' not in heads:
            continue
        S, E = heads[f'upperarm_{s}'], heads[f'lowerarm_{s}']
        # the upper arm and its twist bones (upperarm_twist_01_l): matching only names that start upperarm_l left
        # Ennix's coat 50% upperarm_twist_01 down its centre line, 24-30 cm from the arm, and his back ballooned
        # when he swung his arms to jump (2026-12-19)
        upper = {g.index for g in body.vertex_groups if re.fullmatch(rf'upperarm(_twist_\d+)?_{s}', g.name)}
        clavicle = body.vertex_groups.get(f'clavicle_{s}')
        t = np.clip(((P - S) @ (E - S)) / float((E - S) @ (E - S)), 0.0, 1.0)
        reach = np.linalg.norm(P - (S + t[:, None] * (E - S)), axis=1)      # from the bone, shoulder to elbow
        cap = 1.0 - np.clip((reach - keep_m) / fade_m, 0.0, 1.0)
        cap = cap * cap * (3 - 2 * cap)
        moved, touched = 0.0, 0
        for i in np.nonzero(cap < 1.0)[0]:
            if kinds.get(int(i)) == 'rigid':
                continue
            ws = {g.group: g.weight for g in me.vertices[i].groups}
            held = sum(w for gi, w in ws.items() if gi in upper)
            allowed = cap[i] * sum(ws.values())
            taken = held - allowed
            if taken <= 1e-5:
                continue
            rest = sum(w for gi, w in ws.items() if gi not in upper)
            for gi, w in ws.items():
                if gi in upper:
                    body.vertex_groups[gi].add([int(i)], w * allowed / held, 'REPLACE')
                elif rest > 1e-4:
                    body.vertex_groups[gi].add([int(i)], w + taken * w / rest, 'REPLACE')
            if rest <= 1e-4:
                if clavicle is not None and P[i][2] > S[2] - 0.10:
                    clavicle.add([int(i)], taken, 'ADD')
                else:
                    near = min((n for n in spine if n in body.vertex_groups), default=None,
                               key=lambda n: abs(heads[n][2] - P[i][2]))
                    if near is not None:
                        body.vertex_groups[near].add([int(i)], taken, 'ADD')
            moved += taken
            touched += 1
        result[s] = {'vertices': touched, 'weight_moved': round(float(moved), 1)}
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    return result


if settings.get('upperarm_reach_cm', 0) > 0:
    report['upperarm_reach'] = upperarm_reach(settings['upperarm_reach_cm'] / 100)


def layer_follow(gap_m, passes=3):
    """Garment layers a few millimetres apart get slightly different weights from the stand-in (each samples its own
    nearest point), and any leg lift pushes the under layer through the upper one (Remora: trouser triangles through
    the tunic's front panel in every run frame; 11,700 outfit vertices sit under another outfit layer at a median 4 mm).
    An outfit vertex whose outward normal meets a covering outfit surface within gap_m takes that surface's weights at
    the point it meets, so the two move as one. The cover is another connected piece, or the same piece wrapped over
    itself and facing the same way (a crossover front); the search passes through the vertex's own back faces (a
    flap's lining) and stops at skin. Covered vertices keep up to eight influences: a blend of three cover vertices
    is often five or six bones, and trimming it to four put the marks straight back (V21). The reverse direction (the
    cover rides the layer beneath) left them too: a flap has far fewer vertices than what it covers. Skin, hair and
    rigid head parts are left alone, and ink outlines are neither cover nor covered: the search passes through them.
    Every piece of an inked character wears its own outline a few millimetres out, and a search that stopped there
    found a cover for 275 of Ennix's vertices (95% of every garment's searches met ink first), so his shirt rode its own
    weights under the coat's front panels and broke through them whenever he raised his arms (2026-12-19). A cover
    lies outward: two voxels past it is shallower inside the stand-in (the closed body-and-outfit volume) than two
    voxels behind the vertex. A garment's inside faces into the body, and its search found what lies within: 435 of the
    1,943 covers Ennix's search met, the insides of his belt and collar taking his shirt's weights and his buckle's back
    the belt's, so one garment's two walls rode different bones; the rule keeps 1,211 of the 1,213 pairs whose surfaces
    both face out. Distance from the bones failed where a torso layer rides an arm that hangs outside it, from the skin
    where there is none under the clothes, the two surfaces' own depth where the open coat leaves the shirt the
    outermost layer a centimetre away, and counting the surfaces a ray crosses to open air beside a hanging arm (it
    refused 92 of the shirt's vertices under the coat).
    Mesh data other than weights is not touched (the bmesh is read only)."""
    from mathutils.bvhtree import BVHTree
    from mathutils.interpolate import poly_3d_calc
    # an ink outline is no layer: it takes the weights of what it outlines later (game_review_finish), and as a cover
    # it handed the weights of Ennix's thumbs to the coat skirt under them (2026-12-19)
    garment = {i for i, m in enumerate(body.data.materials)
               if m and material_kind(m.name, job) is None and not is_hair(m.name, job)
               and 'ink outline' not in m.name.lower()}
    ink = {i for i, m in enumerate(body.data.materials) if m and 'ink outline' in m.name.lower()}

    unit = body.matrix_world.to_scale().x or 1.0
    step, reach = 0.0008 / unit, gap_m / unit
    bm = bmesh.new()
    bm.from_mesh(body.data)
    bm.verts.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.normal_update()
    part, parts = {}, 0
    for v in bm.verts:
        if v.index in part:
            continue
        stack = [v]
        part[v.index] = parts
        while stack:
            a = stack.pop()
            for e in a.link_edges:
                b = e.other_vert(a)
                if b.index not in part:
                    part[b.index] = parts
                    stack.append(b)
        parts += 1
    tree = BVHTree.FromBMesh(bm)
    worn = {v.index for f in bm.faces if f.material_index in garment for v in f.verts}

    probe, out = 2 * settings['voxel_m'] / unit, {}

    def depth(point):
        """How far point lies inside the stand-in (negative outside it)."""
        nearest, normal = envelope.find_nearest(point)[:2]
        return (nearest - point).dot(normal)

    def outward(v, hit):
        """Past the cover is shallower inside the stand-in than behind the vertex."""
        if v.index not in out:
            out[v.index] = depth(hit + v.normal * probe) < depth(v.co - v.normal * probe)
        return out[v.index]

    def cover(v):
        origin, left = v.co + v.normal * step, reach
        for _ in range(12):
            hit, normal, index, dist = tree.ray_cast(origin, v.normal, left)
            if hit is None:
                return None
            f = bm.faces[index]
            if f.material_index not in garment and f.material_index not in ink:
                return None
            facing = normal.dot(v.normal)
            if f.material_index in garment and (
                    (part[f.verts[0].index] != part[v.index] and facing > 0.2) or facing > 0.5):
                return f, hit
            origin, left = hit + v.normal * step, left - dist - step
            if left <= 0:
                return None
        return None

    material_of = {v.index: f.material_index for f in bm.faces for v in f.verts}
    changed = 0
    for _ in range(passes):
        snap = [{g.group: g.weight for g in v.groups} for v in body.data.vertices]
        changed, by_material = 0, {}
        for v in bm.verts:
            if v.index not in worn:
                continue
            found = cover(v)
            if not found or not outward(v, found[1]):
                continue
            f, hit = found
            mixed = {}
            for c, w in zip(f.verts, poly_3d_calc([c.co for c in f.verts], hit)):
                for gi, gw in snap[c.index].items():
                    mixed[gi] = mixed.get(gi, 0.0) + gw * w
            for g in body.vertex_groups:
                if mixed.get(g.index, 0.0) > 1e-4:
                    g.add([v.index], mixed[g.index], 'REPLACE')
                elif g.index in snap[v.index]:
                    g.remove([v.index])
            changed += 1
            name = body.data.materials[material_of[v.index]].name
            by_material[name] = by_material.get(name, 0) + 1
    bm.free()
    bpy.ops.object.vertex_group_limit_total(group_select_mode='ALL', limit=8)
    bpy.ops.object.vertex_group_normalize_all(group_select_mode='ALL', lock_active=False)
    most = max(sum(1 for g in v.groups if g.weight > 0) for v in body.data.vertices)
    return {'gap_mm': round(gap_m * 1000, 1), 'passes': passes, 'vertices': changed, 'by_material': by_material,
            'connected_parts': parts, 'influence_cap': 8, 'most_influences': most}


if settings.get('layer_follow_mm', 0) > 0:
    report['layer_follow'] = layer_follow(settings['layer_follow_mm'] / 1000)


def own_leg(half_m):
    """Each half of an apron or skirt front rides its own leg, blended only within half_m of the middle.

    The stand-in's heat reaches a panel hung across both legs from both of them, 12 cm past the middle on the Frastown
    porter's apron. Where the far leg, going the other way, holds a fifth of the weight, the panel moves less than the leg
    behind it and the trousers come through its middle in every stride (2026-12-24). Only the split between the two thighs
    changes, never their sum, so the panel keeps its hold on the pelvis."""
    chains = [[f'thigh{e}_{s}' for e in ('', '_twist_01', '_twist_02')] for s in 'lr']
    groups = [[body.vertex_groups.get(n) for n in chain] for chain in chains]
    left, right = (rig.matrix_world @ rig.data.bones[f'thigh_{s}'].head_local for s in 'lr')
    middle, across = (left + right) / 2, (left - right).normalized()
    garment = {i for i, m in enumerate(body.data.materials)
               if m and material_kind(m.name, job) is None and not is_hair(m.name, job)}
    changed, moved = 0, 0.0
    for i in {i for p in body.data.polygons if p.material_index in garment for i in p.vertices}:
        v = body.data.vertices[i]
        has = {g.group: g.weight for g in v.groups}
        sums = [sum(has.get(g.index, 0.0) for g in chain if g) for chain in groups]
        t = min(max(((body.matrix_world @ v.co - middle).dot(across) / half_m + 1) / 2, 0.0), 1.0)
        far = sums[1] * t + sums[0] * (1 - t)            # a trouser's inner side near the middle is one leg's, and stays so
        if far < 0.02 or (min(sums) < 0.02 and 0 < t < 1):
            continue
        t = t * t * (3 - 2 * t)
        for a, b in zip(*groups):
            both = sum(has.get(g.index, 0.0) for g in (a, b) if g)
            if a is None or b is None or not both:
                continue
            a.add([i], both * t, 'REPLACE')
            b.add([i], both * (1 - t), 'REPLACE')
            moved += abs(both * t - has.get(a.index, 0.0))
        changed += 1
    return {'half_cm': round(half_m * 100, 1), 'vertices': changed, 'weight_moved': round(moved, 1)}


if settings.get('leg_split_cm', 0) > 0:
    report['leg_split'] = own_leg(settings['leg_split_cm'] / 100)
# last, so no earlier pass hands a forearm's or hand's weights back to what it only touches (layer_follow copied the
# weights of Ennix's nails onto the coat skirt under his thumbs)
if settings.get('limb_enclosure_cm', 0) > 0:
    report['limb_enclosure'] = limb_enclosure(settings['limb_enclosure_cm'] / 100,
                                              cap=8 if settings.get('layer_follow_mm', 0) > 0 else 4)
if settings.get('upperarm_reach_cm', 0) > 0:      # again: what layer_follow copied and limb_enclosure smoothed back
    report['upperarm_reach']['after_other_passes'] = upperarm_reach(settings['upperarm_reach_cm'] / 100)


def hold_sleeved_side(band_m, sides):
    """sleeve_hold.py on the clothes and body, seams welded; ink outlines are left out (the finish step gives them the
    weights of what they outline), as are the hair and rigid head parts."""
    me = body.data
    left_out = [bool(m) and ('ink outline' in m.name.lower() or is_hair(m.name, job)
                             or material_kind(m.name, job) == 'rigid') for m in me.materials]
    n = len(me.vertices)
    skip, used = np.zeros(n, bool), np.zeros(n, bool)
    for p in me.polygons:
        (skip if left_out and left_out[p.material_index] else used)[list(p.vertices)] = True
    worn = np.nonzero(used & ~skip)[0]
    P = np.array([body.matrix_world @ v.co for v in me.vertices])
    key, point = {}, np.full(n, -1, np.int64)
    for i in worn.tolist():
        point[i] = key.setdefault(tuple(np.round(P[i] / 2e-5).astype(np.int64).tolist()), len(key))
    count, own = len(key), point[worn]
    shared = np.bincount(own, minlength=count)
    points = np.stack([np.bincount(own, P[worn, k], count) for k in range(3)], axis=1) / shared[:, None]
    bones = [g.name for g in body.vertex_groups]
    weights = np.zeros((count, len(bones)))
    for i in worn.tolist():
        for g in me.vertices[i].groups:
            weights[point[i], g.group] += g.weight / shared[point[i]]
    edges = np.empty(len(me.edges) * 2, np.int32)
    me.edges.foreach_get('vertices', edges)
    edges = point[edges.reshape(-1, 2)]
    edges = edges[(edges >= 0).all(axis=1) & (edges[:, 0] != edges[:, 1])]
    edges = np.unique(np.sort(edges, axis=1), axis=0)
    joints = {f'{b}_{s}': np.array(rig.matrix_world @ rig.data.bones[f'{b}_{s}'].head_local)
              for b in ('upperarm', 'lowerarm') for s in 'lr'}
    after, result = sleeve_hold.hold(points, edges, weights, bones, joints, band_m, sides)
    moved = np.abs(after - weights).max(axis=1) > sleeve_hold.MOVED
    for i in worn.tolist():
        if not moved[point[i]]:
            continue
        have = {g.group for g in me.vertices[i].groups}
        for gi in have | set(np.nonzero(after[point[i]])[0].tolist()):
            w = float(after[point[i], gi])
            if w > 0:
                body.vertex_groups[gi].add([i], w, 'REPLACE')
            elif gi in have:
                body.vertex_groups[gi].remove([i])
    return result


if settings.get('sleeve_hold_cm', 0) > 0:      # after every pass that could hand the arm's weight back to the side
    bare = [s for s in 'lr' if 'held_vertices' in (report.get('armhole_hold') or {}).get(s, {})]
    report['sleeve_hold'] = hold_sleeved_side(settings['sleeve_hold_cm'] / 100, [s for s in 'lr' if s not in bare])
    for s in bare:
        report['sleeve_hold'][s] = {'skipped': 'a bare arm by its colour: armhole_hold has it. If it wears a sleeve, set bind.armhole_hold_cm to 0'}
per_bone = {g.name: 0 for g in body.vertex_groups}
names = {g.index: g.name for g in body.vertex_groups}
for v in body.data.vertices:
    for g in v.groups:
        if g.weight > 0.05:
            per_bone[names[g.group]] += 1
if reshaped:
    report['reshape'] = reshaped
report.update({'method': 'heat on voxel stand-in, nearest-surface transfer', 'influence_cap': 4,
               'deform_bones_without_vertices': sorted(b for b in deform if per_bone.get(b, 0) == 0),
               'seconds': round(time.monotonic() - started, 1)})
out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out.resolve()))
Path(str(out) + '.json').write_text(json.dumps(report, indent=1), encoding='utf-8')
print('GAME_REVIEW_BIND', json.dumps(report))
dead = sorted(b for b in deform if re.fullmatch(r'(upperarm|lowerarm|thigh|calf|foot)_[lr]', b)
              and not any(n for name, n in per_bone.items()
                          if name == b or re.fullmatch(b[:-2] + r'_twist_\d+' + b[-2:], name)))
if dead:
    raise SystemExit(f"These limbs moved no part of the mesh: {', '.join(dead)}. The stand-in lost {lost:.0%} of the body "
                     f"(holes: {holes}). Close the holes in the source mesh, or set bind.method to rig in the recipe.")
