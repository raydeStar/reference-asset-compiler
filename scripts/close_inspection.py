"""Read actual GLB maps through matched cameras. Flag candidates, never approve them."""
from __future__ import annotations

import html
import math
import re
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import binary_erosion, gaussian_filter

from reference_asset_compiler.io import sha256_file
from reference_asset_compiler.polish_glb import read_glb
from reference_asset_compiler.reference_guides import raster_view, sample_image
from reference_asset_compiler.surface_finish import bound_file, read_recipe
from find_section_streaks import streak_candidates
from surface_atlas import read_image, triangles

DISTANCES = (.15, .35, 1., 3.)
FOV = 50
SCHEMA = "rac.close-inspection.v1"
ADVICE = {
    "uniform_roughness": "Check the class assignment. Inspect the highlight under a moving light.",
    "flat_normal": "Inspect the normal map, its scale and the local relief. Keep smooth finishes intentional.",
    "low_detail": "Check the registered donor and its resolution at this distance before enlarging the sheet.",
    "near_white": "Compare the clay and original paint for uncovered patches or intended pale material.",
    "stretch": "Check the face-on donor and UVs. Record deliberate directional grain.",
    "new_lines": "Compare the two unlit stages. Preserve deliberate grain, hardware and joints.",
    "protected_change": "Inspect the class mask along the cut for colour, relief or response spill.",
    "repeated_detail": "Check whether two separate faces share the same or mirrored wear.",
    "insufficient_area": "Aim closer to this surface or correct the class ID.",
}


def load_model(source):
    doc, binary = read_glb(source.read_bytes())
    if len(doc['meshes']) != 1 or len(doc['meshes'][0]['primitives']) != 1:
        raise ValueError('Choose a single, opaque, UV0 prop for close inspection')
    prim = doc['meshes'][0]['primitives'][0]
    mat = doc['materials'][prim['material']]
    if (mat.get('alphaMode', 'OPAQUE') != 'OPAQUE' or 'COLOR_0' in prim['attributes']
            or 'KHR_materials_unlit' in mat.get('extensions', {})):
        raise ValueError('Close inspection needs opaque PBR without vertex tint')
    geometry = triangles(doc, binary, prim['material'])
    pbr = mat['pbrMetallicRoughness']
    spec = mat.get("extensions", {}).get("KHR_materials_specular", {})
    normal = mat.get('normalTexture', {})
    maps = {}

    def texture(slot, mode):
        if not slot:
            return None
        key = (slot['index'], mode)
        if key not in maps:
            maps[key] = np.asarray(read_image(doc, binary, slot).convert(mode))
        elif slot.get('extensions') or slot.get('texCoord', 0):
            raise ValueError('Use core UV0 textures')
        return maps[key]

    return geometry, dict(
        base=texture(pbr["baseColorTexture"], "RGB"),
        factor=np.asarray(pbr.get('baseColorFactor', [1]*4))[:3],
        packed=texture(pbr.get("metallicRoughnessTexture"), "RGBA"),
        rough=pbr.get("roughnessFactor", 1), metal=pbr.get("metallicFactor", 1),
        spec=texture(spec.get("specularTexture"), "RGBA"), strength=spec.get('specularFactor', 1),
        normals=texture(normal, "RGB"), scale=normal.get("scale", 1))


def sample_maps(maps, uv):
    def channel(key, column):
        if maps[key] is None:
            return np.ones(len(uv), 'f')
        return sample_image(maps[key][..., column:column + 1], uv)[:, 0] / 255

    colour = sample_image(maps["base"], uv) / 255
    if not np.all(maps["factor"] == 1):
        linear = np.where(colour <= .04045, colour / 12.92, ((colour + .055) / 1.055)**2.4)
        linear *= maps["factor"]
        colour = np.where(linear <= .0031308, 12.92 * linear, 1.055 * linear**(1/2.4) - .055)
    response = np.column_stack((channel('packed', 1) * maps['rough'],
                                channel('packed', 2) * maps['metal'],
                                channel('spec', 3) * maps['strength']))
    normal = np.zeros((len(uv), 3), 'f')
    if maps["normals"] is not None:
        normal[:] = sample_image(maps["normals"], uv) / 127.5 - 1
        normal[:, :2] *= maps['scale']
        normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-9)
    else:
        normal[:, 2] = 1
    return np.rint(colour.clip(0, 1) * 255).astype('B'), response, normal


def metrics(colour, response, normal, region, directional=False):
    """Exclude the silhouette and inter-class cuts from the signal."""
    count = int(region.sum())
    row = dict(pixels=count, flags=[])
    if count < 256:
        row['flags'].append("insufficient_area")
        return row
    rough, metal, spec = response[region].T
    n = normal[region]
    tilt = np.degrees(np.arctan2(np.linalg.norm(n[:, :2], axis=1), n[:, 2]))
    gray = colour.astype('f') @ np.array([.2126, .7152, .0722], 'f')
    fine = gray - gaussian_filter(gray, 1)
    spread = np.percentile(rough, [5, 50, 95])
    p90 = float(np.percentile(tilt, 90))
    white = float((colour[region].min(1) >= 249).mean())
    rms = float(np.sqrt(np.mean(fine[region]**2)))
    row.update(roughness_p05_p50_p95=spread.round(4).tolist(),
               metal_median=round(float(np.median(metal)), 4),
               specular_median=round(float(np.median(spec)), 4),
               tilt_p90_degrees=round(p90, 3), near_white_fraction=round(white, 6),
               fine_rms_8bit=round(rms, 3))
    for flag, present in (("uniform_roughness", spread[2] - spread[0] < .01),
                          ("flat_normal", p90 < 1.), ("low_detail", rms < 1.2),
                          ("near_white", white >= .005)):
        if present:
            row['flags'].append(flag)
    if not directional:
        # Keep the same bandwidth measure as sharpen-reference, applied to
        # one declared surface. Other faces must not vote on its proportions.
        from sharpen_reference import proportion
        part = np.where(region, gray, 0)
        estimate = proportion(part, tile_size=64)
        ratio = estimate['down_over_across']
        row["proportion"] = estimate
        if ratio and max(ratio, 1 / ratio) > 1.5:
            row['flags'].append("stretch")
    return row


def camera_samples(geom, view, size):
    pos, uv = geom[:2]
    # Only the triangles whose projected bounds overlap the frame need a visit.
    from reference_asset_compiler.reference_guides import camera_frame
    center, _, side, up, width = camera_frame(view)
    screen = (pos - center) @ np.stack([side, up], axis=1)
    visible = ((screen.min(axis=1) <= width/2) & (screen.max(axis=1) >= -width/2)).all(1)
    pts = pos[visible].reshape(-1, 3)
    hit, _, bary = raster_view(pts, np.arange(len(pts)).reshape(-1, 3), view, size)
    occupied = hit >= 0
    if not occupied.any():
        raise ValueError(f"Camera {view['name']} sees no surface")
    coords = np.einsum('ij,ijk->ik', bary[occupied], uv[visible][hit[occupied]])
    return occupied, coords.clip(0, 1)

def repeated_detail(first, second):
    """Compare two aligned, explicitly paired patches. Uniform paint proves nothing."""
    a, first_mask = first
    b, second_mask = second
    best = None
    for mode, step in (("same", 1), ("mirrored", -1)):
        common = first_mask & second_mask[:, ::step]
        if common.sum() < max(256, common.size // 10):
            continue
        left, right = a[common], b[:, ::step][common]
        if min(left.std(), right.std()) < 1:
            continue
        value = float(np.corrcoef(left, right)[0, 1])
        if best is None or value > best["correlation"]:
            best = dict(mode=mode, correlation=round(value, 5), pixels=int(common.sum()))
    return best


def evaluate(geom, maps, prior, labels, anchor, distance, size, directory, comparisons):
    name = f"{anchor['name']}-{round(distance * 100)}cm"
    width = 2 * distance * math.tan(math.radians(FOV / 2))
    occupied, coords = camera_samples(geom, dict(anchor, width=width), size)
    at = np.where(occupied)

    def read(sample):
        arrays = []
        for values in sample_maps(sample, coords):
            image = np.zeros((size, size, 3), dtype=values.dtype)
            image[at] = values
            arrays.append(image)
        return arrays

    colour, response, normal = read(maps)
    selected = occupied.copy()
    if 'id' in anchor:
        if labels is None or type(anchor['id']) is not int or not 1 <= anchor['id'] <= 255:
            raise ValueError('A class needs a bound mask and an integer ID 1..255')
        x, y = np.minimum((coords * len(labels)).astype(int), len(labels) - 1).T
        selected[at] = labels[y, x] == anchor['id']
    # Do not measure bilinear filtering at a neighbouring class or silhouette.
    region = binary_erosion(selected, iterations=3)
    directional = anchor.get("grain_reason", "")
    if not isinstance(directional, str):
        raise ValueError("Use a description of the directional grain")
    row = metrics(colour, response, normal, region, bool(directional.strip()))
    row.update(name=name, distance_m=distance, width_m=round(width, 5),
               grain_reason=directional, images={})
    if comparisons is not None:
        gray = colour.mean(axis=2, dtype='f')
        detail = (gray - gaussian_filter(gray, 1), region)
        if 'pair_with' in anchor:
            pair = anchor['pair_with']
            match = repeated_detail(comparisons[pair], detail)
            row['paired_detail'] = dict(anchor=pair, match=match)
            if match and match['correlation'] >= .97:
                row['flags'].append("repeated_detail")
        comparisons[anchor["name"]] = detail

    def save(title, pixels):
        path = directory / f"{name}-{title}.png"
        Image.fromarray(pixels).save(path)
        row["images"][title] = dict(file=path.name, sha256=sha256_file(path))

    save("colour", colour)
    save("roughness", np.rint(255*response[..., 0]).clip(0, 255).astype("B"))
    save("normal", np.where(occupied[..., None], (normal+1)*127.5, 0).round().astype("B"))
    diagnostic = colour.copy()
    diagnostic[~selected] //= 4
    if prior is not None and row["pixels"] >= 256:
        old, old_response, old_normal = read(prior)
        row['before'] = metrics(old, old_response, old_normal, region, bool(directional.strip()))
        save("before", old)
        if anchor.get("compare_lines", False):
            lines = streak_candidates(old, colour, region, "both")
            row["new_line_fraction"] = round(float(lines.sum() / row["pixels"]), 6)
            diagnostic[lines] = [255, 75, 50]
            if row["new_line_fraction"] > .01:
                row['flags'].append("new_lines")
        if anchor.get('protected', False):
            # A small dead band keeps a single rounding step from making news.
            change = (np.any(abs(old.astype('i2') - colour) > 2, axis=2)
                      | np.any(abs(old_response-response) > 2/255, axis=2)
                      | np.any(abs(old_normal-normal) > 4/255, axis=2)) & region
            row['changed_protected_pixels'] = int(change.sum())
            diagnostic[change] = [255, 25, 160]
            if change.any():
                row['flags'].append("protected_change")
    save("selection", diagnostic)
    return row


def write_page(directory, records):
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8">',
             '<meta name="viewport" content="width=device-width,initial-scale=1">',
             '<title>RAC · Surface inspection</title><style>',
             'body{font:16px/1.45 system-ui;color:#e5e1d9;background:#172125;margin:3% auto;width:94%;max-width:1600px}',
             'section{display:grid;grid-template-columns:repeat(auto-fit,minmax(215px,1fr));gap:12px}',
             'img{width:100%;display:block}h2{border-top:1px solid #536466;padding-top:20px}a{color:#bce2d7}',
             'p{max-width:85ch}small{color:#bce2d7}</style><body><small>RAC / MATERIALS</small>',
             '<h1>Surface inspection</h1><p>These orthographic crops match the width of a 50° view at each distance. '
             'Colour is unlit. In the selection view, red marks possible new lines and pink marks changes on protected surfaces. '
             'Click an image for the original pixels. Check reflections in the lit review before accepting.</p>']
    for row in records:
        parts.append(f'<h2>{html.escape(row["name"])}</h2>')
        for title, sample in [('Before', row.get('before', {})), ('Current', row)]:
            if 'tilt_p90_degrees' in sample:
                parts.append(f'<div><small>{title} · Roughness (5%, median, 95%) / {sample["roughness_p05_p50_p95"]} '
                             f' · Normal tilt (90%) / {sample["tilt_p90_degrees"]}°</small></div>')
            if title == 'Before' and sample.get('flags'):
                parts.append('<small>Earlier warnings / ' +
                             ', '.join(f.replace('_', ' ') for f in sample['flags']) + '</small>')
        for flag in row["flags"]:
            parts.append(f'<p><strong>{flag.replace("_", " ").capitalize()}</strong> — {ADVICE[flag]}</p>')
        parts.append('<section>')
        for label, image in row['images'].items():
            path = image['file']
            parts.append(f'<a href="{path}"><img loading="lazy" src="{path}" alt="{label}">{label.title()}</a>')
        parts.append('</section>')
    page = directory / 'index.html'
    page.write_text('\n'.join(parts) + '</body></html>', encoding='utf8')
    return dict(file=str(page.resolve()), sha256=sha256_file(page))


def review(source, recipe, directory):
    cfg = read_recipe(recipe, source, SCHEMA)
    size = cfg.get("resolution", 512)
    if type(size) is not int or not 256 <= size <= 1024:
        raise ValueError("Use 256..1024 px for close inspection")
    anchors = cfg["anchors"]
    names = [a["name"] for a in anchors]
    if (not 1 <= len(names) <= 6 or len(set(names)) != len(names)
            or any(not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,40}", n) for n in names)):
        raise ValueError("Choose one to six unique local camera names")
    allowed = {"name", "center", "up", "axis", "id", "grain_reason", "protected", "compare_lines", "pair_with"}
    for i, a in enumerate(anchors):
        if 'pair_with' in a and a['pair_with'] not in names[:i]:
            raise ValueError("Pair a face with a distinct earlier camera")
        if (a.keys() - allowed or any(type(a.get(k, False)) is not bool for k in ('protected', 'compare_lines'))):
            raise ValueError("Check camera settings and use boolean comparison flags")
    geom, maps = load_model(source)
    prior = labels = None
    if "before" in cfg:
        old_geom, prior = load_model(bound_file(recipe.parent, cfg['before'], cfg["before_sha256"]))
        if any(not np.array_equal(a, b) for a, b in zip(geom, old_geom)):
            raise ValueError("Compare matching triangle positions, UVs, normals and tangents")
    elif any(a.get("compare_lines") or a.get("protected") for a in anchors):
        raise ValueError("Line or protection checks need a bound before model")
    if "mask" in cfg:
        with Image.open(bound_file(recipe.parent, cfg["mask"], cfg["mask_sha256"])) as image:
            if image.format != 'PNG' or image.mode not in ('L', 'P') or image.width != image.height:
                raise ValueError('Use a square ID PNG')
            labels = np.asarray(image)
    directory = Path(directory)
    directory.mkdir(exist_ok=False, parents=True)
    rows = []
    for d in DISTANCES:
        comparisons = {} if any('pair_with' in a for a in anchors) else None
        for a in anchors:
            rows.append(evaluate(geom, maps, prior, labels, a, d, size, directory, comparisons))
    return dict(schema=SCHEMA, recipe_sha256=sha256_file(recipe),
                before_sha256=cfg.get('before_sha256'), mask_sha256=cfg.get('mask_sha256'),
                base_colour_size=list(maps['base'].shape[:2][::-1]),
                coordinates="GLB mesh local, one metre per unit, orthographic 50 degree equivalent",
                views=rows, actions={f: ADVICE[f] for f in sorted({f for r in rows for f in r['flags']})},
                review=write_page(directory, rows), visual_acceptance="pending")
