"""Ink shells follow what they outline.

A comic outline (``rac portrait-finish``: the part pushed out 1-3 mm and turned inside out) is its own surface to a
rig, so binding weights it on its own. Anything that later rewrites the weights of the surface under it (the game
review's chin-measured neck weights) leaves the two apart: when Ennix's head turned, the throat's shell and the throat
moved differently and the shell came through as black blotches under the jaw. ``follow_outlined`` gives every shell
vertex the weights and shape-key deltas of the nearest vertex that is not ink, the point it was pushed out from.
"""

from __future__ import annotations

import numpy as np
from mathutils.kdtree import KDTree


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
