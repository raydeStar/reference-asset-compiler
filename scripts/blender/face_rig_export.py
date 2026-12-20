"""A `rac face-rig` head's two export steps (game review step 5), on the joined mesh before the FBX is written.

add_aliases: the MakeHuman names the game's face component drives, each a weighted mix of the rig's OpenXR
controls (job['face_aliases']). A name the source GLB itself carries is kept; one made by an earlier export (a
reused game blend) is rebuilt, so tuning a mix needs no new rig.

carry_mouth_colour: the face rig colours its teeth and tongue (enamel, gums, the dark back of the mouth) as glTF
vertex colour on a white base. Unreal's FBX import reads only the first colour layer, which the skin uses as its
scatter mask (game_review_finish.py 'ScatterMask'; teeth never scatter). The mouth's colours are written into that
layer on the teeth and tongue vertices only and the glTF layer is removed, so the scatter mask arrives intact and
the mouth materials multiply their base by the vertex colour.
"""
import numpy as np


def _coords(block, n):
    out = np.empty(n * 3)
    block.data.foreach_get('co', out)
    return out


def add_aliases(obj, aliases, source_controls):
    out = {'added': {}, 'kept': [], 'rebuilt': [], 'skipped': {}}
    keys = obj.data.shape_keys
    if not aliases:
        return out
    assert keys, 'face_aliases need the face rig morphs on the mesh'
    n = len(obj.data.vertices)
    basis = _coords(keys.key_blocks[0], n)
    delta = {}
    for alias, combo in aliases.items():
        blocks = keys.key_blocks
        if alias in blocks:
            if alias in source_controls:
                out['kept'].append(alias)
                continue
            obj.shape_key_remove(blocks[alias])
            out['rebuilt'].append(alias)
            blocks = keys.key_blocks
        missing = sorted(c for c in combo if c not in blocks)
        if missing:
            out['skipped'][alias] = 'missing ' + ', '.join(missing)
            continue
        co = basis.copy()
        for control, weight in combo.items():
            if control not in delta:
                delta[control] = _coords(blocks[control], n) - basis
            co += weight * delta[control]
        block = obj.shape_key_add(name=alias, from_mix=False)
        block.data.foreach_set('co', co)
        block.value = 0.0
        moved = np.linalg.norm((co - basis).reshape(-1, 3), axis=1)
        out['added'][alias] = {'from': combo, 'peak_mm': round(float(moved.max()) * 1000, 2)}
    return out


def bake_rest(obj, rest):
    """Bake rest controls into the basis and remove them: each named key at its weight is added to the basis, and
    the same offset to every other key, so every remaining morph keeps its delta exactly. Run after add_aliases, so
    an alias made from a rest control (the smirk as minus rest_neutral) is made before the control goes."""
    out = {'baked': {}, 'missing': []}
    keys = obj.data.shape_keys
    if not rest:
        return out
    blocks = keys.key_blocks if keys else {}
    n = len(obj.data.vertices)
    basis = _coords(blocks[0], n) if keys else None
    offset = None
    for name, weight in rest.items():
        if name not in blocks:
            out['missing'].append(name)
            continue
        delta = weight * (_coords(blocks[name], n) - basis)
        offset = delta if offset is None else offset + delta
        out['baked'][name] = {'weight': weight,
                              'peak_mm': round(float(np.linalg.norm(delta.reshape(-1, 3), axis=1).max()) * 1000, 2)}
    if offset is None:
        return out
    for block in blocks:
        block.data.foreach_set('co', _coords(block, n) + offset)
    obj.data.vertices.foreach_set('co', basis + offset)
    for name in out['baked']:
        obj.shape_key_remove(keys.key_blocks[name])
    obj.data.update()
    return out


def carry_mouth_colour(obj, mouth_materials, mask_name='ScatterMask', skin_materials=()):
    me = obj.data
    attrs = me.color_attributes
    mask = attrs.get(mask_name)
    others = [a for a in attrs if a.name not in (mask_name, 'HairFlow')]
    if not others:
        return {'carried': False, 'reason': 'no glTF vertex colour on the mesh'}
    assert mask is not None and mask.domain == 'POINT', 'the scatter mask (step 04) must exist first'
    source = attrs.get('Color') if skin_materials else others[0]
    if source is None:
        raise ValueError('Missing Color attribute for vertex skin paint')
    n = len(me.vertices)
    values = np.empty(len(source.data) * 4, np.float32)
    source.data.foreach_get('color', values)
    values = values.reshape(-1, 4)
    if source.domain == 'CORNER':
        vertex = np.empty(len(me.loops), int)
        me.loops.foreach_get('vertex_index', vertex)
        colour = np.zeros((n, 4), np.float32)
        colour[vertex] = values
    else:
        colour = values
    names = [m.name if m else '' for m in me.materials]
    if set(skin_materials) - set(names):
        raise ValueError('Missing skin material on the joined mesh')
    wanted = [i for i, name in enumerate(names) if any(name.split('.')[0] == m for m in mouth_materials)]
    index = np.empty(len(me.polygons), int)
    me.polygons.foreach_get('material_index', index)
    on = np.zeros(n, bool)
    skin = np.zeros(n, bool)
    for p in me.polygons:
        if index[p.index] in wanted:
            on[list(p.vertices)] = True
        if names[index[p.index]] in skin_materials:
            skin[list(p.vertices)] = True
    current = np.empty(n * 4, np.float32)
    mask.data.foreach_get('color', current)
    current = current.reshape(-1, 4)
    current[on, :3] = colour[on, :3]
    if skin_materials:
        # The chest can share a single texel. Give the paint RGB and move its scatter mask to A.
        current[skin, 3] = current[skin, 1]
        current[skin, :3] = colour[skin, :3]
    mask.data.foreach_set('color', current.ravel())
    removed = [a.name for a in others]
    for name in removed:
        attrs.remove(attrs[name])
    attrs.active_color = attrs.get(mask_name)
    return {'carried': True, 'vertices': int(on.sum()), 'materials': [names[i] for i in wanted],
            'removed_layers': removed, 'skin_rgb_scatter_alpha_vertices': int(skin.sum())}
