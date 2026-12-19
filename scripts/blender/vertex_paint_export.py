"""glTF vertex colour that paints a material, kept through the FBX (game review step 5).

Blender's glTF importer wires COLOR_0 into the base colour: the texture times the colour, or the colour alone.
Unreal's FBX import reads one colour layer, and the road spends it on the scatter mask (game_review_finish.py), so
that paint never reached the game: Ennix's painted face planes (skin texture x a colour down to 0.31) and his
hair cards tinted by colour alone (they would have come out 0.8 grey). Before the FBX is written:

- texture x colour, where the colour is not plain white: the product is baked into a copy of the texture, spread a
  few texels past each UV island so bilinear sampling at the seams stays clean;
- colour alone: its mean becomes the material's base factor, and how far the colour strays from it is reported;
- materials named in `skip` (a face rig's teeth and tongue, whose colour varies per vertex) are left to
  face_rig_export.carry_mouth_colour.

The numpy part (paint_map, grow, apply_paint) needs no Blender and is unit-tested.
"""
import numpy as np

WHITE = 0.995
"""A colour at or above this in every channel is plain white: it paints nothing."""


def srgb_to_linear(c):
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, np.float32), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def paint_map(uv, colour, size):
    """Per-texel colour from per-corner colours over UV triangles.

    uv (T, 3, 2) corner UVs, colour (T, 3, 3) linear corner colours, size (width, height). Rows run up from v = 0,
    as Blender's pixel buffer does. Returns the map (h, w, 3; white where no triangle covers), the covered mask, and
    how many texels a second triangle overlapped (shared edges excluded)."""
    w, h = size
    paint = np.ones((h, w, 3), np.float32)
    covered = np.zeros((h, w), bool)
    overlap = 0
    p = np.asarray(uv, np.float64) * [w, h]
    for k in range(len(p)):
        a, b, c = p[k]
        lo = np.floor(np.minimum(np.minimum(a, b), c)).astype(int)
        hi = np.ceil(np.maximum(np.maximum(a, b), c)).astype(int)
        x0, y0, x1, y1 = max(lo[0], 0), max(lo[1], 0), min(hi[0], w - 1), min(hi[1], h - 1)
        if x1 < x0 or y1 < y0:
            continue
        v0, v1 = b - a, c - a
        den = v0[0] * v1[1] - v1[0] * v0[1]
        if abs(den) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        dx, dy = gx - a[0], gy - a[1]
        w1 = (dx * v1[1] - v1[0] * dy) / den
        w2 = (v0[0] * dy - dx * v0[1]) / den
        w0 = 1 - w1 - w2
        inside = (w0 >= -1e-3) & (w1 >= -1e-3) & (w2 >= -1e-3)
        if not inside.any():
            continue
        yy, xx = np.nonzero(inside)
        weights = np.stack([w0[inside], w1[inside], w2[inside]], 1).clip(0, 1)
        weights /= weights.sum(1, keepdims=True)
        rows, cols = yy + y0, xx + x0
        strict = (np.stack([w0[inside], w1[inside], w2[inside]], 1) > 1e-3).all(1)
        overlap += int((covered[rows, cols] & strict).sum())
        paint[rows, cols] = weights @ np.asarray(colour[k], np.float32)
        covered[rows, cols] = True
    return paint, covered, overlap


def grow(paint, covered, texels=4):
    """Spread the painted colour this many texels past each island's edge (the mean of painted neighbours)."""
    paint, covered = paint.copy(), covered.copy()
    for _ in range(texels):
        total = np.zeros_like(paint)
        count = np.zeros(covered.shape, np.float32)
        for shift, axis in ((1, 0), (-1, 0), (1, 1), (-1, 1)):
            near = np.roll(covered, shift, axis)
            total += np.roll(paint, shift, axis) * near[..., None]
            count += near
        new = ~covered & (count > 0)
        paint[new] = total[new] / count[new, None]
        covered |= new
    return paint, covered


def apply_paint(rgba, paint, encoded):
    """The texture times the paint: rgba (h, w, 4) as the image stores it (sRGB-encoded when `encoded`), paint
    (h, w, 3) linear. Alpha is kept. Returns pixels in the same encoding."""
    out = np.array(rgba, np.float32, copy=True)
    linear = srgb_to_linear(out[..., :3]) if encoded else out[..., :3]
    product = linear * paint
    out[..., :3] = linear_to_srgb(product) if encoded else product
    return out


# ---------------------------------------------------------------- Blender side

def _base_wiring(material):
    """(uses the colour attribute, the Principled BSDF) for a material, or (False, None)."""
    if not material or not material.node_tree:
        return False, None
    bsdf = next((n for n in material.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None or not bsdf.inputs['Base Color'].links:
        return False, bsdf
    source = bsdf.inputs['Base Color'].links[0].from_node
    if source.type in ('ATTRIBUTE', 'VERTEX_COLOR'):
        return True, bsdf
    if source.type == 'MIX':
        return any(link.from_node.type in ('ATTRIBUTE', 'VERTEX_COLOR')
                   for socket in source.inputs for link in socket.links), bsdf
    return False, bsdf


def _corner_data(obj, attribute):
    """Loop triangles of a mesh: their material index, corner UVs (T, 3, 2) and linear corner colours (T, 3, 3)."""
    me = obj.data
    me.calc_loop_triangles()
    n = len(me.loop_triangles)
    loops = np.empty(n * 3, int)
    me.loop_triangles.foreach_get('loops', loops)
    material = np.empty(n, int)
    me.loop_triangles.foreach_get('material_index', material)
    uv = np.empty(len(me.loops) * 2, np.float32)
    me.uv_layers.active.data.foreach_get('uv', uv)
    uv = uv.reshape(-1, 2)[loops].reshape(n, 3, 2)
    attr = me.color_attributes[attribute]
    values = np.empty(len(attr.data) * 4, np.float32)
    attr.data.foreach_get('color', values)      # linear, whatever the storage
    values = values.reshape(-1, 4)[:, :3]
    if attr.domain == 'POINT':
        vertex = np.empty(len(me.loops), int)
        me.loops.foreach_get('vertex_index', vertex)
        values = values[vertex]
    return material, uv, values[loops].reshape(n, 3, 3)


def bake_vertex_paint(objects, skip, linked_image, save, attribute='Color', texels=4):
    """What each painting material needs in textures.json, by material name, and a report.

    `linked_image(socket)` finds the texture behind a socket; `save(image, stem, direct=True)` writes a PNG and
    returns its file name. Each override's keys replace those of the material's textures.json entry."""
    import bpy

    overrides, report = {}, {}
    found = {}      # material name -> (material, [(uv, colour)])
    for obj in objects:
        if obj.type != 'MESH' or attribute not in obj.data.color_attributes:
            continue
        index = None
        for slot_index, slot in enumerate(obj.material_slots):
            material = slot.material
            uses, bsdf = _base_wiring(material)
            if not uses or material.name in skip or material.name.split('.')[0] in skip:
                continue
            if index is None:
                index = _corner_data(obj, attribute)
            mats, uv, colour = index
            pick = mats == slot_index
            if pick.any():
                found.setdefault(material.name, (material, bsdf, []))[2].append((uv[pick], colour[pick]))
    for name, (material, bsdf, parts) in found.items():
        uv = np.concatenate([p[0] for p in parts])
        colour = np.concatenate([p[1] for p in parts])
        if (colour >= WHITE).all():
            report[name] = {'paint': 'plain white'}
            continue
        image = linked_image(bsdf.inputs['Base Color'])
        if image is None:      # the colour alone: its mean as the base factor
            mean = colour.reshape(-1, 3).mean(0)
            overrides[name] = {'base_factor': [float(v) for v in mean] + [1.0]}
            report[name] = {'paint': 'mean colour', 'mean': [round(float(v), 4) for v in mean],
                            'largest_departure': round(float(np.abs(colour.reshape(-1, 3) - mean).max()), 4)}
            continue
        w, h = image.size
        rgba = np.empty(w * h * image.channels, np.float32)
        image.pixels.foreach_get(rgba)
        rgba = rgba.reshape(h, w, image.channels)
        if image.channels == 3:
            rgba = np.concatenate([rgba, np.ones((h, w, 1), np.float32)], 2)
        encoded = not image.is_float and image.colorspace_settings.name == 'sRGB'
        paint, covered, overlap = paint_map(uv, colour, (w, h))
        painted = int(covered.sum())
        paint, _ = grow(paint, covered, texels)
        out = apply_paint(rgba, paint, encoded)
        baked = bpy.data.images.new(f'{name}__painted', w, h, alpha=True, float_buffer=not encoded)
        baked.colorspace_settings.name = 'sRGB' if encoded else image.colorspace_settings.name
        baked.pixels.foreach_set(out.ravel())
        stem = f"{name.replace('.', '_')}__base"
        overrides[name] = {'base': save(baked, stem, direct=True)}
        report[name] = {'paint': 'baked into the base texture', 'size': [w, h], 'texels_painted': painted,
                        'texels_overlapped': overlap, 'spread_texels': texels,
                        'darkest_paint': [round(float(v), 4) for v in colour.reshape(-1, 3).min(0)],
                        'mean_paint': [round(float(v), 4) for v in colour.reshape(-1, 3).mean(0)]}
        overrides[name]['_image'] = baked
    return overrides, report
