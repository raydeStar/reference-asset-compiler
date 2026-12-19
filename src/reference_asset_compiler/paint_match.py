"""rac paint-match: bring a finished character's garment colours to the authority artwork's, keeping the paint.

Generated and re-painted textures drift from the concept: Ennix's coat came out a saturated navy about 1.6 times
darker (in linear light) than the slate the turnaround paints, his trousers and boots likewise. A plan names, for each
material, boxes on the authority image where that material is seen plainly (swatches). The stage measures the median
CIELAB colour of the swatches and of the texels the material's UVs cover, then grades the material's base-colour
texture so its median meets the swatches':

- lightness by a power curve on L* that moves the median to the target and keeps the order of every value, so
  brush strokes, folds and painted light keep their contrast;
- colour (a*, b*) by a shift that is full on texels near the material's own colour and fades with distance from it,
  so details painted in other colours (copper edging, a teal patch, stitching) keep their hue.

Only base-colour textures change, as a new GLB; every other byte of geometry, rig and morphs is carried over. The
report gives each material's colour before, target and after, in median L*a*b* and linear luminance.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path

import numpy as np

from .polish_glb import accessor, faces, read_glb, write_glb

PLAN_SCHEMA = "reference-asset-compiler.paint-match-plan.v1"
REPORT_SCHEMA = "reference-asset-compiler.paint-match.v1"
GAMMA_RANGE = (0.35, 2.5)
ANALYSIS_SIZE = 1024
_WHITE = np.array([0.95047, 1.0, 1.08883])
_RGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                        [0.2126729, 0.7151522, 0.0721750],
                        [0.0193339, 0.1191920, 0.9503041]])


class PaintMatchError(ValueError):
    pass


def srgb_to_linear(c):
    c = np.asarray(c, np.float64)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(c):
    c = np.clip(np.asarray(c, np.float64), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def srgb_to_lab(rgb):
    """sRGB in [0, 1] (..., 3) to CIELAB (D65)."""
    xyz = srgb_to_linear(rgb) @ _RGB_TO_XYZ.T / _WHITE
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def lab_to_srgb(lab):
    lab = np.asarray(lab, np.float64)
    fy = (lab[..., 0] + 16) / 116
    f = np.stack([fy + lab[..., 1] / 500, fy, fy - lab[..., 2] / 200], -1)
    xyz = np.where(f > 6 / 29, f ** 3, 3 * (6 / 29) ** 2 * (f - 4 / 29)) * _WHITE
    return linear_to_srgb(xyz @ np.linalg.inv(_RGB_TO_XYZ).T)


def luminance(rgb):
    return srgb_to_linear(rgb) @ np.array([0.2126, 0.7152, 0.0722])


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _trimmed_median(lab: np.ndarray, trim) -> np.ndarray:
    """Median L*a*b* of the pixels whose L* lies inside the trim percentiles (drops seams, buttons, glints)."""
    lo, hi = np.percentile(lab[:, 0], trim)
    kept = lab[(lab[:, 0] >= lo) & (lab[:, 0] <= hi)]
    return np.median(kept if len(kept) else lab, axis=0)


def load_plan(path: Path) -> dict:
    path = Path(path)
    plan = json.loads(path.read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise PaintMatchError(f"Expected a {PLAN_SCHEMA} plan")
    unknown = set(plan) - {"schema", "about", "authority", "materials", "strength", "detail_ab", "trim", "jpeg_quality"}
    if unknown:
        raise PaintMatchError(f"Unknown plan fields: {sorted(unknown)}")
    materials = plan.get("materials")
    if not isinstance(materials, dict) or not materials:
        raise PaintMatchError("materials maps a material name to its swatches, or to another material it should look like")
    for name, entry in materials.items():
        if not isinstance(entry, dict) or ("swatches" in entry) == ("like" in entry):
            raise PaintMatchError(f"{name!r}: give swatches on the authority image, or like: another material")
        if "like" in entry:
            if not isinstance(entry["like"], str) or entry["like"] == name or entry["like"] in materials:
                raise PaintMatchError(f"{name!r}: like names a material of the model that this plan does not grade")
            continue
        boxes = entry["swatches"]
        if not boxes or not all(isinstance(b, list) and len(b) == 4 and b[0] < b[2] and b[1] < b[3] for b in boxes):
            raise PaintMatchError(f"{name!r}: swatches are boxes [x0, y0, x1, y1] on the authority image")
    authority = plan.get("authority") or {}
    if any("swatches" in entry for entry in materials.values()):
        if "path" not in authority:
            raise PaintMatchError("authority.path names the artwork the swatches are read from")
        authority_path = (path.parent / authority["path"]).resolve()
        if not authority_path.is_file():
            raise PaintMatchError(f"No authority image at {authority_path}")
        digest = _sha(authority_path)
        if authority.get("sha256") and authority["sha256"] != digest:
            raise PaintMatchError(f"The authority image has changed: {digest} is not the plan's {authority['sha256']}")
        authority = dict(path=str(authority_path), sha256=digest)
    else:
        authority = None
    strength = float(plan.get("strength", 1.0))
    if not 0 <= strength <= 1:
        raise PaintMatchError("strength is between 0 (no change) and 1 (the swatches' colour)")
    trim = plan.get("trim", [10, 90])
    return dict(plan, authority=authority, strength=strength,
                detail_ab=float(plan.get("detail_ab", 14.0)), trim=[float(trim[0]), float(trim[1])],
                jpeg_quality=int(plan.get("jpeg_quality", 92)))


def swatch_colour(image: np.ndarray, boxes, trim) -> tuple[np.ndarray, int]:
    """Trimmed median L*a*b* of the authority pixels in the boxes, and how many pixels that was."""
    h, w = image.shape[:2]
    pixels = []
    for x0, y0, x1, y1 in boxes:
        if x0 < 0 or y0 < 0 or x1 > w or y1 > h:
            raise PaintMatchError(f"swatch {[x0, y0, x1, y1]} lies outside the {w} x {h} authority image")
        pixels.append(image[int(y0):int(y1), int(x0):int(x1)].reshape(-1, 3))
    lab = srgb_to_lab(np.concatenate(pixels))
    return _trimmed_median(lab, trim), len(lab)


def coverage(doc, binary, material_index: int, size: tuple[int, int]) -> np.ndarray:
    """Which texels of a (w, h) grid the material's UV triangles cover."""
    from PIL import Image, ImageDraw

    w, h = size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            if primitive.get("material") != material_index or "TEXCOORD_0" not in primitive["attributes"]:
                continue
            uv = accessor(doc, binary, primitive["attributes"]["TEXCOORD_0"])
            corners = uv[faces(doc, binary, primitive)] * [w, h]
            for triangle in corners:
                draw.polygon([tuple(p) for p in triangle], fill=255)
    return np.asarray(mask) > 0


def seen_colour(doc, binary, material_index: int, trim, samples: int = 200_000) -> tuple[np.ndarray, int]:
    """Trimmed median L*a*b* of a material as seen: base colour (texture x factor) x vertex colour, sampled over its
    surface by area (seeded, so a rerun measures the same)."""
    from PIL import Image

    material = doc["materials"][material_index]
    pbr = material.get("pbrMetallicRoughness", {})
    factor = np.asarray(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3], np.float64)
    info = pbr.get("baseColorTexture")
    picture = (np.asarray(Image.open(io.BytesIO(_image_bytes(doc, binary, doc["textures"][info["index"]]["source"])))
                          .convert("RGB"), np.float64) / 255) if info else None
    rng = np.random.default_rng(0)
    seen, areas = [], []
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            if primitive.get("material") != material_index:
                continue
            tri = faces(doc, binary, primitive)
            points = accessor(doc, binary, primitive["attributes"]["POSITION"])[tri]
            areas.append(np.linalg.norm(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1))
            seen.append((primitive, tri))
    if not seen:
        raise PaintMatchError(f"No surface uses {material.get('name')!r}")
    weights = np.concatenate(areas)
    pick = rng.choice(len(weights), samples, p=weights / weights.sum())
    bary = rng.dirichlet([1, 1, 1], samples)
    colours, start = np.empty((samples, 3)), 0
    for (primitive, tri), area in zip(seen, areas):
        mine = (pick >= start) & (pick < start + len(area))
        which, w = tri[pick[mine] - start], bary[mine]
        linear = np.tile(factor, (len(which), 1))                     # glTF factors and vertex colours are linear
        if picture is not None:
            uv = (accessor(doc, binary, primitive["attributes"]["TEXCOORD_0"])[which] * w[..., None]).sum(1) % 1
            h, wd = picture.shape[:2]
            linear = linear * srgb_to_linear(picture[(uv[:, 1] * (h - 1)).astype(int), (uv[:, 0] * (wd - 1)).astype(int)])
        if "COLOR_0" in primitive["attributes"]:
            vertex = accessor(doc, binary, primitive["attributes"]["COLOR_0"])[:, :3].astype(np.float64)
            linear = linear * (vertex[which] * w[..., None]).sum(1)
        colours[mine] = linear
        start += len(area)
    return _trimmed_median(srgb_to_lab(linear_to_srgb(colours)), trim), samples


def _image_bytes(doc, binary, image_index: int) -> bytes:
    view = doc["bufferViews"][doc["images"][image_index]["bufferView"]]
    start = view.get("byteOffset", 0)
    return bytes(binary[start:start + view["byteLength"]])


def grade(rgb: np.ndarray, source: np.ndarray, target: np.ndarray, strength: float, detail_ab: float):
    """Grade sRGB pixels (..., 3 in [0, 1]) whose material median is ``source`` toward ``target`` (L*a*b*)."""
    lab = srgb_to_lab(rgb)
    ls, lt = np.clip(source[0], 1, 99), np.clip(target[0], 1, 99)
    gamma = float(np.clip(np.log(lt / 100) / np.log(ls / 100), *GAMMA_RANGE)) ** strength
    lab[..., 0] = 100 * np.clip(lab[..., 0] / 100, 0, 1) ** gamma
    near = np.exp(-(((lab[..., 1] - source[1]) ** 2 + (lab[..., 2] - source[2]) ** 2) / detail_ab ** 2))
    lab[..., 1] += strength * near * (target[1] - source[1])
    lab[..., 2] += strength * near * (target[2] - source[2])
    return lab_to_srgb(lab), gamma


def _encode(rgb: np.ndarray, mime: str, quality: int) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    image = Image.fromarray(np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8))
    if mime == "image/jpeg":
        image.save(out, "JPEG", quality=quality, subsampling=0)
    else:
        image.save(out, "PNG")
    return out.getvalue()


def match(source: Path, plan: dict) -> tuple[dict, bytearray, dict]:
    from PIL import Image

    from .game_weight import compact

    doc, binary = read_glb(Path(source).read_bytes())
    authority = (np.asarray(Image.open(plan["authority"]["path"]).convert("RGB"), np.float64) / 255
                 if plan["authority"] else None)
    names = {m.get("name"): i for i, m in enumerate(doc.get("materials", []))}
    wanted = set(plan["materials"]) | {e["like"] for e in plan["materials"].values() if "like" in e}
    missing = sorted(wanted - set(names))
    if missing:
        raise PaintMatchError(f"The model has no materials named {missing}")
    images = {}
    for name in plan["materials"]:
        info = doc["materials"][names[name]].get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if not info:
            raise PaintMatchError(f"{name!r} has no base-colour texture to grade")
        if "extensions" in info and "KHR_texture_transform" in info["extensions"]:
            raise PaintMatchError(f"{name!r} transforms its texture coordinates; that is not supported")
        factor = doc["materials"][names[name]]["pbrMetallicRoughness"].get("baseColorFactor", [1, 1, 1, 1])
        coloured = any("COLOR_0" in p["attributes"] for m in doc["meshes"] for p in m["primitives"]
                       if p.get("material") == names[name])
        if coloured or any(abs(f - 1) > 1e-6 for f in factor[:3]):
            raise PaintMatchError(f"{name!r} tints its texture (vertex colour or a base-colour factor); "
                                  "grading the texture alone would miss the colour it shows")
        images[name] = doc["textures"][info["index"]]["source"]
    for name, image in images.items():
        users = sorted(m.get("name") for m in doc["materials"]
                       if m.get("pbrMetallicRoughness", {}).get("baseColorTexture")
                       and doc["textures"][m["pbrMetallicRoughness"]["baseColorTexture"]["index"]]["source"] == image)
        if users != [name]:
            raise PaintMatchError(f"{name!r} shares its base-colour image with {[u for u in users if u != name]}")
    buffer = bytearray(binary)
    report = {}
    for name, entry in plan["materials"].items():
        image_index = images[name]
        raw = _image_bytes(doc, binary, image_index)
        mime = doc["images"][image_index].get("mimeType") or ("image/png" if raw[:4] == b"\x89PNG" else "image/jpeg")
        picture = Image.open(io.BytesIO(raw)).convert("RGB")
        small = picture.resize((min(ANALYSIS_SIZE, picture.width), min(ANALYSIS_SIZE, picture.height)), Image.BOX)
        covered = coverage(doc, binary, names[name], small.size)
        if covered.sum() < 16:
            raise PaintMatchError(f"{name!r}: its UVs cover almost none of its texture")
        texels = np.asarray(small, np.float64)[covered] / 255
        before = _trimmed_median(srgb_to_lab(texels), plan["trim"])
        if "like" in entry:
            target, swatch_pixels = seen_colour(doc, binary, names[entry["like"]], plan["trim"])
        else:
            target, swatch_pixels = swatch_colour(authority, entry["swatches"], plan["trim"])
        full = np.asarray(picture, np.float64) / 255
        graded, gamma = grade(full, before, target, plan["strength"], plan["detail_ab"])
        encoded = _encode(graded, mime, plan["jpeg_quality"])
        check = np.asarray(Image.open(io.BytesIO(encoded)).convert("RGB").resize(small.size, Image.BOX),
                           np.float64)[covered] / 255
        after = _trimmed_median(srgb_to_lab(check), plan["trim"])
        buffer.extend(b"\0" * (-len(buffer) % 8))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(buffer), byteLength=len(encoded)))
        buffer.extend(encoded)
        doc["images"][image_index] = dict(doc["images"][image_index], bufferView=len(doc["bufferViews"]) - 1,
                                          mimeType=mime)
        report[name] = dict(
            image=image_index, size=list(picture.size), mime=mime, covered_texels=int(covered.sum()),
            target_from=(f"like {entry['like']}" if "like" in entry else "swatches"),
            swatches=entry.get("swatches"), samples=swatch_pixels, gamma=round(gamma, 4),
            lab=dict(before=np.round(before, 2).tolist(), target=np.round(target, 2).tolist(),
                     after=np.round(after, 2).tolist()),
            luminance=dict(before=round(float(np.median(luminance(texels))), 4),
                           target=round(float(luminance(lab_to_srgb(target))), 4),
                           after=round(float(np.median(luminance(check))), 4)),
            delta_e_after=round(float(np.linalg.norm(after - target)), 2),
            bytes=dict(before=len(raw), after=len(encoded)))
    doc["buffers"] = [dict(byteLength=len(buffer))]
    doc, out = compact(doc, bytes(buffer))
    return doc, out, report


def run(source: Path, plan_path: Path, output: Path) -> dict:
    plan = load_plan(plan_path)
    doc, out, materials = match(source, plan)
    output = Path(output)
    output.write_bytes(write_glb(doc, out))
    report = dict(schema=REPORT_SCHEMA, source=str(Path(source).resolve()), source_sha256=_sha(source),
                  plan=str(Path(plan_path).resolve()), plan_sha256=_sha(plan_path), authority=plan["authority"],
                  strength=plan["strength"], detail_ab=plan["detail_ab"], trim=plan["trim"],
                  materials=materials, output=str(output.resolve()), output_sha256=_sha(output),
                  status="pending_visual_review")
    output.with_suffix(".paint-match.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def add_cli(subcommands) -> None:
    command = subcommands.add_parser(
        "paint-match", help="Grade garment textures to the authority artwork's colours, keeping the paint")
    command.add_argument("source", type=Path, help="Finished character GLB")
    command.add_argument("plan", type=Path, help=f"{PLAN_SCHEMA} JSON: the authority and each material's swatches")
    command.add_argument("output", type=Path, help="New GLB; the report is written beside it")


def run_cli(args) -> dict:
    return run(args.source, args.plan, args.output)
