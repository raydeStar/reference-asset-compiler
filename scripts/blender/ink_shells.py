"""Ink shells follow what they outline.

A comic outline (``rac portrait-finish``: the part pushed out 1-3 mm and turned inside out) is its own surface to a
rig, so binding weights it on its own. Anything that later rewrites the weights of the surface under it (the game
review's chin-measured neck weights) leaves the two apart: when Ennix's head turned, the throat's shell and the throat
moved differently and the shell came through as black blotches under the jaw. ``follow_outlined`` gives every shell
vertex the weights and shape-key deltas of the nearest vertex that is not ink, the point it was pushed out from.

A shell also closes over what opens. Behind parted lips it hangs across the mouth, and a talking character shows
black spikes where the teeth should be. ``clear_mouth`` takes that part away, measured from the teeth.
"""

from __future__ import annotations

import bmesh
import numpy as np
from mathutils.kdtree import KDTree


def mouth_opening(teeth):
    """The ellipsoid the lips open over, from the teeth's points (metres, forward is -Y): (centre, radii)."""
    teeth = np.asarray(teeth, dtype=float)
    half = np.ptp(teeth[:, 0]) / 2
    centre = (teeth.min(0) + teeth.max(0)) / 2
    centre[1] = teeth[:, 1].min()
    return centre, half * np.array([1.12, .92, .57])


def remove_faces(mesh, remove):
    """Delete the faces marked in a boolean array, with the vertices only they used."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if remove[f.index]], context="FACES")
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def clear_mouth(obj, ink_ids, teeth_ids):
    """Remove the ink inside the mouth opening; returns a report, or None without ink or teeth.

    ink_ids, teeth_ids: material indices. The outline round the lips and jaw lies outside the opening and stays.
    """
    me = obj.data
    teeth = sorted({i for p in me.polygons if p.material_index in teeth_ids for i in p.vertices})
    ink = np.array([p.material_index in ink_ids for p in me.polygons], bool)
    if not teeth or not ink.any():
        return None
    world = np.array(obj.matrix_world)
    centre, radii = mouth_opening(np.array([me.vertices[i].co for i in teeth]) @ world[:3, :3].T + world[:3, 3])
    points = np.empty(len(me.polygons) * 3, np.float32)
    me.polygons.foreach_get("center", points)
    points = points.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    inside = ink & (np.sum(((points - centre) / radii) ** 2, axis=1) < 1)
    if inside.any():
        remove_faces(me, inside)
    return {"ink_faces_removed": int(inside.sum()), "centre_m": [round(float(c), 4) for c in centre],
            "radii_m": [round(float(r), 4) for r in radii]}


def follow_outlined(obj, ink_ids, offsets=None):
    """Copy each ink vertex's weights and shape-key deltas from the nearest non-ink vertex; returns a report or None.

    ink_ids: material indices of the ink. A vertex is ink when any face using it is; the rest are the surface.
    """
    me = obj.data
    if (not ink_ids and offsets is None) or not me.vertices:
        return None
    n = len(me.vertices)
    co = np.empty(n * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    ink = np.zeros(n, bool)
    for poly in me.polygons:
        if poly.material_index in ink_ids:
            ink[list(poly.vertices)] = True
    shells, solid = np.flatnonzero(ink), np.flatnonzero(~ink)
    if (not len(shells) and offsets is None) or not len(solid):
        return None
    tree = KDTree(len(solid))
    for i in solid:
        tree.insert(co[i], int(i))
    tree.balance()
    source, gap = np.empty(len(shells), int), np.empty(len(shells))
    for k, i in enumerate(shells):
        _, source[k], gap[k] = tree.find(co[i])
    if offsets is not None:
        # Pair the ink before moving the head. Afterwards the nearest thing might be the collar.
        offsets[shells] = offsets[source]
        me.vertices.foreach_set("co", (co + offsets).ravel())
        if me.shape_keys:
            for block in me.shape_keys.key_blocks:
                points = np.empty(n * 3)
                block.data.foreach_get("co", points)
                block.data.foreach_set("co", (points.reshape(-1, 3) + offsets).ravel())
        me.update()
        if not len(shells):
            return None
    group_of = {g.index: g for g in obj.vertex_groups}
    weights_of = [[(g.group, g.weight) for g in v.groups] for v in me.vertices]
    for i in shells:
        for b, _ in weights_of[i]:
            group_of[b].remove([int(i)])
    for i, j in zip(shells, source):
        for b, w in weights_of[j]:
            group_of[b].add([int(i)], w, "REPLACE")
    followed = 0
    if me.shape_keys:
        blocks = me.shape_keys.key_blocks
        basis = np.empty(n * 3)
        blocks[0].data.foreach_get("co", basis)
        basis = basis.reshape(-1, 3)
        for block in blocks[1:]:
            key = np.empty(n * 3)
            block.data.foreach_get("co", key)
            key = key.reshape(-1, 3)
            key[shells] = basis[shells] + key[source] - basis[source]
            block.data.foreach_set("co", key.ravel())
            followed += 1
    return {"shell_vertices": int(len(shells)),
            "materials": sorted(me.materials[i].name for i in ink_ids if me.materials[i] is not None),
            "gap_mm": {"median": round(float(np.median(gap)) * 1000, 2),
                       "p99": round(float(np.percentile(gap, 99)) * 1000, 2),
                       "max": round(float(gap.max()) * 1000, 2)},
            "shape_keys_followed": followed}
