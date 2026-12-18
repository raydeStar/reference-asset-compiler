"""One source-bound static portrait edit per review. Mesh coordinates are in metres."""
from __future__ import annotations

import hashlib
from io import BytesIO
import json
import re

import numpy as np

from .io import write_json
from .polish_glb import accessor, append_accessor, faces, read_glb, write_glb


def _fade(x):
    a = np.clip(x, 0, 1)
    return a * a * (3 - 2 * a)


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-15)


def _cross(v, triangles):
    a, b, c = v[triangles].transpose(1, 0, 2)
    return np.cross(b - a, c - a)


def _weld(v, triangles):
    # Treat UV duplicates as one point for normals. Keep the original UV splits in the GLB.
    _, inverse = np.unique(np.round(v * 1e7), axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    points = np.empty((inverse.max() + 1, 3))
    points[inverse] = v
    return inverse, points, inverse[triangles]


def _normals(points, triangles):
    total = np.zeros_like(points)
    normals = _cross(points, triangles)
    for corner in triangles.T:
        np.add.at(total, corner, normals)
    return _unit(total)


def _hull(v, triangles, width):
    from scipy.sparse import coo_matrix

    if type(width) not in (float, int) or not 0 < width <= 10:
        raise ValueError("Outline width must be in (0, 10] mm")
    _, points, welded = _weld(v, triangles)
    n = _normals(points, welded)
    edges = coo_matrix((np.ones(welded.size), (welded.ravel(), np.roll(welded, -1, 1).ravel())),
                       shape=(len(points), len(points))).tocsr()
    graph = ((edges + edges.T) > 0).astype(float)
    degree = np.maximum(np.asarray(graph.sum(1)), 1)
    for _ in range(2):
        n = _unit(.5 * n + .5 * (graph @ n) / degree)
    # Vary the pen pressure in object space so the lines stay put as the camera turns.
    weight = 1 + .25 * np.sin(points @ [71, 23, -41]) * np.cos(points @ [-29, 57, 37] + 1.3)
    hull = points + n * (width * .001 * weight[:, None])
    keep = np.all(welded != np.roll(welded, -1, 1), axis=1)
    return hull, welded[keep][:, [0, 2, 1]]


def _outline(doc, buf, node, parts, width, material):
    vertices, triangles, offsets = [], [], {}
    for primitive, points, tri in parts:
        key = primitive["attributes"]["POSITION"]
        if key not in offsets:
            offsets[key] = sum(map(len, vertices))
            vertices.append(points)
        triangles.append(tri + offsets[key])
    v, t = _hull(np.concatenate(vertices), np.concatenate(triangles), width)
    pos = append_accessor(doc, buf, v, "VEC3")
    indices = append_accessor(doc, buf, t, "SCALAR", 5123 if len(v) < 65536 else 5125, 34963)
    name = node.get("name", "Mesh") + " | ink outline"
    hull = dict(attributes={"POSITION": pos}, indices=indices, material=material)
    doc["meshes"].append(dict(name=name, primitives=[hull]))
    node.setdefault("children", []).append(len(doc["nodes"]))
    doc["nodes"].append(dict(name=name, mesh=len(doc["meshes"]) - 1))
    return dict(vertices=len(v), triangles=len(t), width_mm=width)


def _proportions(v, origin, scale):
    # One coherent deformation for the eyelids, eyes, mouth, teeth and adjoining skin.
    x, y, z = ((v - origin) * (1000 / scale)).T
    a = np.abs(x)
    front = _fade((z + 58) / 39) * _fade((y + 125) / 27) * _fade((66 - y) / 38)
    eyes = _fade((y + 44) / 32)
    xx = x * (1 + (.108 + .022 * eyes) * front * _fade((75 - a) / 30))
    xx += np.sign(x) * front * eyes * _fade(a / 22) * _fade((48 - a) / 21) * .32
    chin = _fade((-y - 66) / 30) * _fade((y + 125) / 22) * _fade((65 - a) / 30)
    yy = y + front * (4.15 * chin - 1.95 * eyes)
    mid = _fade((25 - a) / 13) * _fade((z + 12) / 32)
    yy += mid * (2.2 * _fade((y + 48) / 10) * _fade((-y - 12) / 14)
                 - .47 * np.exp(-((y + 55) / 6) ** 2))
    zz = z - 1.35 * mid * _fade((y + 48) / 9) * _fade((-y - 14) / 13)
    return np.column_stack((xx, yy, zz)) * (.001 * scale) + origin


def _refit(v, n, config):
    origin = np.asarray(config["origin_m"], dtype=float)
    scale = float(config["scale"])
    if origin.shape != (3,) or not np.isfinite(origin).all() or not .1 <= scale <= 10:
        raise ValueError("Expected a finite head origin and scale in [0.1, 10]")
    eps = 1e-6 * scale

    def warp(p):
        return _proportions(p, origin, scale)

    jac = np.stack([(warp(v + d) - warp(v - d)) / (2 * eps) for d in np.eye(3) * eps], 1)
    if np.min(np.linalg.det(jac)) <= .1:
        raise ValueError("Unsafe local compression")
    return warp(v), _unit(np.linalg.solve(jac, n[:, :, None])[:, :, 0])


def _jaw(v, n, tri, config):
    axis = np.asarray(config["axis"], dtype=float)
    angles = np.asarray(config["theta_rad"], dtype=float)
    heights = np.asarray(config["height_m"], dtype=float)
    floor = float(config["keep_below_m"])
    if (axis.shape != (2,) or angles.ndim != 1 or angles.size < 2
            or heights.shape != angles.shape or not np.all(np.diff(angles) > 0)
            or not np.isfinite(np.r_[axis, angles, heights, floor]).all()
            or not angles[0] < 0 < angles[-1]):
        raise ValueError("Expected a finite jaw trace ordered from left to right")
    radial = v[:, [0, 2]] - axis
    theta = np.arctan2(radial[:, 0], radial[:, 1])
    below = (np.interp(theta, angles, heights) - v[:, 1]) * 1000
    side = _fade((np.degrees(np.abs(theta)) - 25) / 35)
    ramp = 6 + 6 * side
    envelope = _fade(below / ramp) * (1 - _fade((below - ramp - 2) / 16))
    limit = min(-angles[0], angles[-1], np.radians(62))
    edge = _fade((limit - np.abs(theta)) / np.radians(14)) * _fade((v[:, 1] - floor) / .02)
    distance = (9 - 5.5 * side) * .001 * envelope * edge
    if np.any((distance > 0) & (distance >= np.linalg.norm(radial, axis=1))):
        raise ValueError("Jaw tuck crosses neck axis")
    result = v.copy()
    result[:, [0, 2]] -= _unit(radial) * distance[:, None]
    inv, points, welded = _weld(v, tri)
    points[inv] = result
    region = np.bincount(inv, weights=distance > 1e-7) > 0
    for _ in range(2):
        region[welded[region[welded].any(1)]] = True
    normal = _normals(points, welded)[inv]
    return result, np.where(region[inv, None], normal, n)


def _edit(doc, buf, part, op, config):
    primitive, v, tri = part
    attr = primitive["attributes"]
    if "TANGENT" in attr or "NORMAL" not in attr:
        raise ValueError("Fitting requires normals and no baked tangents")
    n = accessor(doc, buf, attr["NORMAL"]).astype(float)
    if v.shape != n.shape:
        raise ValueError("Mismatched vertex normals")
    w, nn = _jaw(v, n, tri, config) if op == "jaw" else _refit(v, n, config)
    w = w.astype("<f4")
    delta = np.linalg.norm(w - v, axis=1)
    if not np.any(delta > 1e-7) or np.any(np.linalg.norm(nn, axis=1) < .99):
        raise ValueError("No fitted region or invalid normals")
    if np.any((_cross(v, tri) * _cross(w.astype(float), tri)).sum(1) <= 0):
        raise ValueError("Triangle flipped or degenerated during fit")
    attr["POSITION"] = append_accessor(doc, buf, w, "VEC3")
    attr["NORMAL"] = append_accessor(doc, buf, nn, "VEC3")
    return dict(moved=int((delta > 1e-7).sum()), max_mm=float(delta.max() * 1000))


def apply(doc, buf, recipe):
    op = recipe["operation"]
    if op not in ("proportions", "jaw", "outline"):
        raise ValueError("Choose one of proportions, jaw, outline")
    if (doc.get("skins") or doc.get("animations") or any("uri" in i for i in doc.get("images", []))
            or any(set(n) & {"skin", "matrix", "rotation", "scale", "weights"}
                   for n in doc["nodes"])):
        raise ValueError("Use an embedded static GLB with translation-only nodes")
    selection = recipe["nodes"]
    if not isinstance(selection, dict) or not selection:
        raise ValueError("Select mesh nodes by name")
    material = None
    if op == "outline":
        materials = doc.setdefault("materials", [])
        material = len(materials)
        materials.append(dict(name="Comic ink outline", doubleSided=False,
                              extensions={"KHR_materials_unlit": {}},
                              pbrMetallicRoughness=dict(baseColorFactor=[.017, .013, .011, 1],
                                                        metallicFactor=0, roughnessFactor=1)))
        used = doc.setdefault("extensionsUsed", [])
        if "KHR_materials_unlit" not in used:
            used.append("KHR_materials_unlit")
    report = {}
    nodes = doc["nodes"].copy()
    for name, value in selection.items():
        matches = [n for n in nodes if n.get("name") == name and "mesh" in n]
        if len(matches) != 1 or not name:
            raise ValueError(f"Expected one named mesh node for {name!r}")
        node = matches[0]
        if op != "outline" and ("translation" in node or
                any(doc["nodes"].index(node) in parent.get("children", []) for parent in nodes)):
            raise ValueError("Fit requires root nodes in model coordinates")
        mesh = node["mesh"]
        if (not 0 <= mesh < len(doc["meshes"]) or node.get("extensions")
                or any(n is not node and n.get("mesh") == mesh for n in nodes)):
            raise ValueError("Use unique, non-instanced meshes")
        parts = []
        for primitive in doc["meshes"][mesh]["primitives"]:
            if primitive.get("targets"):
                raise ValueError("Morph targets require separate deformation review")
            v = accessor(doc, buf, primitive["attributes"]["POSITION"]).astype(float)
            if v.shape[1] != 3:
                raise ValueError("Expected XYZ positions")
            parts.append((primitive, v, faces(doc, buf, primitive).astype(np.int64)))
        if op == "outline" and parts:
            report[name] = _outline(doc, buf, node, parts, value, material)
        elif len(parts) == 1 and value is True:
            report[name] = _edit(doc, buf, parts[0], op, recipe)
        else:
            raise ValueError("Fit a single-primitive mesh with true as its selection value")
    doc["buffers"][0]["byteLength"] = len(buf)
    return report


def _replace_paint(doc, buf, replacements):
    # Replace only dedicated image ranges. Keeping the old paint too can exceed viewer limits.
    views = doc["bufferViews"]
    ordered = sorted(enumerate(views), key=lambda pair: pair[1].get("byteOffset", 0))
    result = bytearray()
    end = 0
    for index, view in ordered:
        offset = view.get("byteOffset", 0)
        end0 = offset + view["byteLength"]
        if offset < end or end0 > len(buf) or offset % 4 or view.get("extensions"):
            raise ValueError("Expected independent aligned buffer views for painting")
        end = end0
        result.extend(bytes(-len(result) % 4))
        view["byteOffset"] = len(result)
        if index in replacements:
            if (sum(im.get("bufferView") == index for im in doc["images"]) != 1
                    or any(a.get("bufferView") == index or "sparse" in a for a in doc["accessors"])):
                raise ValueError("Expected a dedicated paint view without sparse accessors")
            view["byteLength"] = len(replacements[index])
            result.extend(replacements[index])
        else:
            result.extend(buf[offset:end])
    buf[:] = result


def _surface(doc, buf, layer_dir, config):
    """Apply selected private paint layers without shipping them in a public recipe."""
    from PIL import Image

    def payload(digest):
        if not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError("Expected a layer SHA-256")
        data = (layer_dir / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Portrait layer hash mismatch")
        return data

    if not config or set(config) - {"images", "colors", "materials"}:
        raise ValueError("Expected portrait surface layer settings")
    replacements = {}
    for key, digest in config.get("images", {}).items():
        matches = [i for i in doc["images"] if i.get("name") == key]
        if len(matches) != 1:
            raise ValueError(f"Expected one embedded image named {key}")
        image = matches[0]
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        data = payload(digest)
        with Image.open(BytesIO(buf[start:start + view["byteLength"]])) as old, \
                Image.open(BytesIO(data)) as new:
            if (old.size != new.size or old.mode != new.mode or old.format != new.format
                    or new.format not in ("JPEG", "PNG")):
                raise ValueError("Paint layer dimensions or encoding changed")
            new.verify()
        replacements[image["bufferView"]] = data
    if replacements:
        _replace_paint(doc, buf, replacements)
    for key, digest in config.get("colors", {}).items():
        meshes = [doc["meshes"][n["mesh"]] for n in doc["nodes"]
                  if "mesh" in n and n.get("name") == key]
        if len(meshes) != 1 or len(meshes[0]["primitives"]) != 1:
            raise ValueError("Select one single-primitive node for vertex colors")
        attr = meshes[0]["primitives"][0]["attributes"]
        if "COLOR_0" in attr and doc["accessors"][attr["COLOR_0"]]["type"] != "VEC3":
            raise ValueError("Cannot discard vertex alpha")
        rgb = np.frombuffer(payload(digest), dtype="<f4")
        if (rgb.size != 3 * doc["accessors"][attr["POSITION"]]["count"]
                or not np.isfinite(rgb).all() or np.any((rgb < 0) | (rgb > 1))):
            raise ValueError("Expected one linear RGB triple per vertex")
        attr["COLOR_0"] = append_accessor(doc, buf, rgb, "VEC3")
    for key, values in config.get("materials", {}).items():
        matches = [m for m in doc["materials"] if m.get("name") == key]
        if len(matches) != 1:
            raise ValueError(f"Expected one material named {key}")
        for name, value in values.items():
            if name not in ("roughnessFactor", "baseColorFactor", "specularFactor"):
                raise ValueError(f"Unsupported portrait material property {name}")
            arr = np.asarray(value, dtype=float)
            if (arr.shape != ((4,) if name == "baseColorFactor" else ())
                    or not np.all((0 <= arr) & (arr <= 1))):
                raise ValueError("Invalid portrait material factor")
            target = (matches[0]["extensions"]["KHR_materials_specular"]
                      if name == "specularFactor" else matches[0].setdefault("pbrMetallicRoughness", {}))
            target[name] = arr.tolist()
    doc["buffers"][0]["byteLength"] = len(buf)


def run(args):
    raw = args.source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    config = args.recipe.read_bytes()
    recipe = json.loads(config)
    if recipe["source_sha256"] != digest:
        raise ValueError("Source does not match portrait recipe")
    doc, binary = read_glb(raw)
    buf = bytearray(binary)
    try:
        details = apply(doc, buf, recipe)
        if args.layers is not None:
            _surface(doc, buf, args.layers, recipe["surface"])
    except (IndexError, AttributeError, OverflowError, np.linalg.LinAlgError) as exc:
        raise ValueError(f"Invalid portrait data: {exc}") from exc
    result = write_glb(doc, buf)
    read_glb(result)
    report = dict(operation=recipe["operation"], source_sha256=digest, nodes=details,
                  surface_applied=args.layers is not None,
                  recipe_sha256=hashlib.sha256(config).hexdigest(),
                  output_sha256=hashlib.sha256(result).hexdigest(),
                  status="pending_visual_review", approved=False)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / ".rac-keep").write_text("Pending portrait review\n", encoding="utf-8")
    (args.output / "recipe.json").write_bytes(config)
    (args.output / "candidate.glb").write_bytes(result)
    write_json(args.output / "review.json", report)
    return report
