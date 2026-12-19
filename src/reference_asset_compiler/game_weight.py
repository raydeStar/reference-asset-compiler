"""Bring a finished character GLB down to a game's triangle budget, part by part.

A painted, face-rigged character from the portrait route carries hundreds of thousands of triangles (Ennix K:
905,021, of which 438,000 are the ink outline's shells). ``rac game-weight`` reduces each part to the number of
triangles a plan gives it by collapsing edges **onto vertices the part already has**, so every vertex of the
result is a vertex of the source. Its position, normal, tangent, UVs, vertex colour and every morph target delta
are then copied, not resampled: the paint, the UV layout and the face rig's expressions come through exactly
where vertices survive, and nothing is re-baked or re-painted.

UV seams: the decimator works on the welded surface and keeps a UV per triangle corner. Each corner of the
result is matched to the source vertex at that point whose UV it carries; where a collapse across a seam left a
corner with another chart's UV, the corner takes the vertex at that point whose UV sits in the same chart as the
triangle's other corners. Both counts are reported.

Ink outline: an inside-out shell per part (see ``portrait_finish._hull``), which reduces as well as the part it
outlines once it is rebuilt from the reduced part with the same width, smoothing and pen-pressure wobble. A
shell over morphing skin follows the skin's morphs. The plan names every shell's width, or drops it explicitly.

The decimation itself runs in ``game_weight_worker.py`` with PyMeshLab (quadric edge collapse with optimal
placement off), in whichever interpreter has it; this module is numpy only.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np

from .io import write_json
from .polish_glb import accessor, append_accessor, faces, read_glb, write_glb

PLAN_SCHEMA = "reference-asset-compiler.game-weight-plan.v1"
REPORT_SCHEMA = "reference-asset-compiler.game-weight.v1"
OUTLINE_SUFFIX = " | ink outline"
UV_EXACT = 1e-4
"""A result corner whose UV is within this of a source vertex's UV at the same point carries that vertex."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-15)


def weld(points):
    """One index per distinct float32 position: (first source vertex of each point, point of each vertex)."""
    keys = np.ascontiguousarray(np.asarray(points, dtype="<f4")).view(np.dtype((np.void, 12))).ravel()
    _, first, inverse = np.unique(keys, return_index=True, return_inverse=True)
    return first, inverse.ravel()


def load_plan(path: Path) -> dict:
    plan = json.loads(Path(path).read_text(encoding="utf-8"))
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError(f"Expected a {PLAN_SCHEMA} plan")
    parts, outline, drop = plan.get("parts", {}), plan.get("outline_mm", {}), plan.get("drop_outlines", [])
    if not isinstance(parts, dict) or not all(isinstance(v, int) and v >= 4 for v in parts.values()):
        raise ValueError("parts maps a mesh name to a whole number of triangles (at least 4)")
    if not isinstance(outline, dict) or not all(isinstance(v, (int, float)) and 0 < v <= 10 for v in outline.values()):
        raise ValueError("outline_mm maps a mesh name to a shell width in (0, 10] mm")
    if not isinstance(drop, list) or set(drop) & set(outline):
        raise ValueError("drop_outlines lists outlined parts whose shells are removed, none of them in outline_mm")
    for key in ("free_seams", "rebake"):
        if not isinstance(plan.get(key, []), list) or not set(plan.get(key, [])) <= set(parts):
            raise ValueError(f"{key} lists parts the plan reduces")
    decimator = plan.get("decimator", {})
    if (not isinstance(decimator, dict) or not set(decimator) <= set(parts)
            or not set(decimator.values()) <= {"meshlab", "blender"}):
        raise ValueError("decimator maps parts the plan reduces to 'meshlab' or 'blender'")
    if set(plan.get("rebake", [])) & {k for k, v in decimator.items() if v == "blender"}:
        raise ValueError("A re-baked part is reduced on the MeshLab route")
    return plan


# --- reduction ------------------------------------------------------------------------------------------------


def run_worker(jobs: list[dict], python: str) -> list[dict]:
    """Decimate every job in one worker process. A job: points (n, 3), faces (m, 3), optional wedge_uv (m, 3, 2),
    goal (triangles). Each answer: points, faces, wedge_uv (or None), and the source-to-result distances."""
    with tempfile.TemporaryDirectory(prefix="rac-game-weight-") as work:
        source, answer = Path(work, "jobs.npz"), Path(work, "answers.npz")
        arrays = {"count": np.array(len(jobs))}
        for i, job in enumerate(jobs):
            arrays[f"points{i}"] = np.asarray(job["points"], "<f8")
            arrays[f"faces{i}"] = np.asarray(job["faces"], "<i4")
            arrays[f"goal{i}"] = np.array(int(job["goal"]))
            if job.get("wedge_uv") is not None:
                arrays[f"uv{i}"] = np.asarray(job["wedge_uv"], "<f8")
            if job.get("locked") is not None:
                arrays[f"locked{i}"] = np.asarray(job["locked"], bool)
        np.savez(source, **arrays)
        worker = Path(__file__).with_name("game_weight_worker.py")
        completed = subprocess.run([python, str(worker), str(source), str(answer)], capture_output=True,
                                   text=True, timeout=3600, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        if completed.returncode:
            raise RuntimeError("game-weight worker failed: " + (completed.stderr or completed.stdout)[-2000:])
        with np.load(answer) as data:
            out = []
            for i in range(len(jobs)):
                out.append(dict(points=data[f"points{i}"], faces=data[f"faces{i}"].astype(np.int64),
                                wedge_uv=data[f"uv{i}"] if f"uv{i}" in data else None,
                                distance_mm={k: float(v) for k, v in zip(("max", "mean", "rms"), data[f"dist{i}"])}))
        return out


def seam_points(attributes: dict, first: np.ndarray, point_of: np.ndarray) -> np.ndarray:
    """Points where the UV layout is cut: the vertices there carry more than one UV."""
    uv = attributes.get("TEXCOORD_0")
    if uv is None:
        return np.zeros(len(first), bool)
    spread = np.zeros((len(first), 2))
    np.maximum.at(spread, point_of, np.abs(uv - uv[first][point_of]))
    return spread.max(axis=1) > 1e-6


def prepare(attributes: dict, triangles: np.ndarray, lock_seams: bool = True) -> dict:
    """The welded surface a decimator sees, and how to map its answer back to source vertices. Only the vertices
    the triangles use are given, so a primitive that shares its vertex stream is measured on its own surface."""
    used = np.unique(triangles)
    first_used, point_of_used = weld(attributes["POSITION"][used])
    first = used[first_used]
    point_of = np.full(len(attributes["POSITION"]), -1, np.int64)
    point_of[used] = point_of_used
    welded = point_of[triangles]
    keep = ((welded[:, 0] != welded[:, 1]) & (welded[:, 1] != welded[:, 2]) & (welded[:, 0] != welded[:, 2]))
    job = dict(points=attributes["POSITION"][first].astype(np.float64), faces=welded[keep], corners=triangles[keep])
    if "TEXCOORD_0" in attributes:
        job["wedge_uv"] = attributes["TEXCOORD_0"][triangles[keep]].astype(np.float64)
        if lock_seams:
            sub = {k: v[used] for k, v in attributes.items()}
            job["locked"] = seam_points(sub, first_used, point_of_used)
    job["point_of"] = point_of
    if "TEXCOORD_0" in attributes:
        job["chart"] = charts(attributes["POSITION"], attributes["TEXCOORD_0"], triangles)
    return job


def charts(points: np.ndarray, uv: np.ndarray, triangles: np.ndarray) -> np.ndarray:
    """The UV island of every vertex; -1 if unused. Vertices split only for shading (same point, same UV) are one,
    so an island is cut where the UV layout is cut and nowhere else."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    key = np.column_stack((np.asarray(points, "<f4"), np.asarray(uv, "<f4")))
    _, same = np.unique(np.ascontiguousarray(key).view(np.dtype((np.void, 20))).ravel(), return_inverse=True)
    same = same.ravel()
    t = same[triangles]
    count = same.max() + 1
    edges = coo_matrix((np.ones(t.size), (t.ravel(), np.roll(t, -1, 1).ravel())), shape=(count, count))
    _, label = connected_components(edges, directed=False)
    label = label.astype(np.int64)[same]
    label[np.setdiff1d(np.arange(len(points)), triangles.ravel())] = -1
    return label


def map_back(attributes: dict, job: dict, answer: dict) -> tuple[np.ndarray, np.ndarray, dict]:
    """Source vertex ids for the result's vertices, the result's triangles over them, and the seam counts."""
    source_points = job["points"].astype("<f4")
    lookup = {p.tobytes(): i for i, p in enumerate(source_points)}
    result_points = np.asarray(answer["points"], dtype="<f4")
    identity = np.array([lookup.get(p.tobytes(), -1) for p in result_points], dtype=np.int64)
    if (identity < 0).any():
        raise ValueError(f"{int((identity < 0).sum())} result vertices are not source vertices")
    point_of = job["point_of"]
    members = np.flatnonzero(point_of >= 0)
    order = members[np.argsort(point_of[members], kind="stable")]
    starts = np.searchsorted(point_of[order], np.arange(len(source_points) + 1))
    corners = identity[answer["faces"]]                                    # (m, 3) welded source points
    choice = np.full(corners.shape, -1, dtype=np.int64)
    exact = repicked = 0
    uv = attributes.get("TEXCOORD_0")
    wedge = answer.get("wedge_uv")
    normal = attributes.get("NORMAL")
    if uv is not None and wedge is not None:
        wedge = np.asarray(wedge).reshape(-1, 3, 2)
        error = np.full(corners.shape, np.inf)
        for f, c in np.ndindex(corners.shape):
            candidates = order[starts[corners[f, c]]:starts[corners[f, c] + 1]]
            d = np.linalg.norm(uv[candidates] - wedge[f, c], axis=1)
            k = int(np.argmin(d))
            choice[f, c], error[f, c] = candidates[k], d[k]
        good = error <= UV_EXACT
        for f in np.flatnonzero(~good.all(axis=1)):
            anchors = choice[f][good[f]]
            reference = uv[anchors].mean(axis=0) if len(anchors) else None
            for c in np.flatnonzero(~good[f]):
                candidates = order[starts[corners[f, c]]:starts[corners[f, c] + 1]]
                target = reference if reference is not None else wedge[f, c]
                choice[f, c] = candidates[int(np.argmin(np.linalg.norm(uv[candidates] - target, axis=1)))]
                repicked += 1
        # A corner on a seam can carry the other side's UV; it belongs on the island the rest of its triangle is on.
        island = job["chart"][choice]
        for f in np.flatnonzero((island != island[:, :1]).any(axis=1)):
            labels, votes = np.unique(island[f], return_counts=True)
            if votes.max() < 2:
                continue
            home = labels[np.argmax(votes)]
            for c in np.flatnonzero(island[f] != home):
                candidates = order[starts[corners[f, c]]:starts[corners[f, c] + 1]]
                own = candidates[job["chart"][candidates] == home]
                if len(own):
                    choice[f, c] = own[0]
                    repicked += 1
        exact = int((np.linalg.norm(uv[choice] - wedge, axis=2) <= UV_EXACT).sum())
    else:
        for f, c in np.ndindex(corners.shape):
            candidates = order[starts[corners[f, c]]:starts[corners[f, c] + 1]]
            if len(candidates) == 1 or normal is None:
                choice[f, c] = candidates[0]
                continue
            tri = source_points[corners[f]].astype(np.float64)
            facing = _unit(np.cross(tri[1] - tri[0], tri[2] - tri[0])[None])[0]
            choice[f, c] = candidates[int(np.argmax(normal[candidates] @ facing))]
    # Keep the source's winding: a triangle whose corners' normals face away from it is turned round.
    flipped = 0
    if normal is not None:
        p = attributes["POSITION"].astype(np.float64)[choice]
        facing = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
        flip = np.einsum("ij,ij->i", facing, normal[choice].sum(axis=1)) < 0
        flipped = int(flip.sum())
        choice[flip] = choice[flip][:, [0, 2, 1]]
    kept, triangles = np.unique(choice.ravel(), return_inverse=True)
    stats = dict(corners=int(choice.size), uv_exact_corners=exact, seam_repicked_corners=repicked,
                 turned_round=flipped)
    if job.get("locked") is not None:
        locked = np.flatnonzero(job["locked"])
        stats["seam_points"] = int(len(locked))
        stats["seam_points_kept"] = int(np.isin(locked, identity).sum())
    if uv is not None:
        island = job["chart"][choice]
        stats["island_crossing_triangles"] = int(((island != island[:, :1]).any(axis=1)).sum())
    return kept, triangles.reshape(-1, 3), stats


# --- paint fidelity --------------------------------------------------------------------------------------------

_BARY = np.array([[1, 1, 1], [4, 1, 1], [1, 4, 1], [1, 1, 4], [2, 2, 1], [2, 1, 2], [1, 2, 2]], float)
_BARY /= _BARY.sum(axis=1, keepdims=True)


def _samples(points, triangles, uv):
    corners = points[triangles]
    at = np.einsum("sk,tkd->tsd", _BARY, corners).reshape(-1, 3)
    facing = _unit(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]))
    facing = np.repeat(facing, len(_BARY), axis=0)
    paint = np.einsum("sk,tkd->tsd", _BARY, uv[triangles]).reshape(-1, 2)
    return at, facing, paint


def _lookup(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Nearest-texel colour of an (h, w, c) image at glTF UVs (origin top left), wrapping as a repeat sampler."""
    h, w = image.shape[:2]
    x = np.floor(np.mod(uv[:, 0], 1.0) * w).astype(np.int64).clip(0, w - 1)
    y = np.floor(np.mod(uv[:, 1], 1.0) * h).astype(np.int64).clip(0, h - 1)
    return image[y, x, :3].astype(float)


def _blurred(image: np.ndarray, block: int) -> np.ndarray:
    """Block means: paint at the scale a slide would show, not the strand-to-strand detail inside it."""
    h, w = (image.shape[0] // block) * block, (image.shape[1] // block) * block
    image = np.asarray(image[:h, :w, :3], float)
    return image.reshape(h // block, block, w // block, block, 3).mean(axis=(1, 3))


def _gather(surfaces, block):
    at, facing, uv, colour = [], [], [], []
    for points, triangles, coords, image in surfaces:
        a, f, u = _samples(np.asarray(points, float), np.asarray(triangles, np.int64), np.asarray(coords, float))
        at.append(a), facing.append(f), uv.append(u)
        colour.append(_lookup(_blurred(image, block), u) if image is not None else np.full((len(u), 3), np.nan))
    return np.concatenate(at), np.concatenate(facing), np.concatenate(uv), np.concatenate(colour)


def paint_fidelity(source, result, *, same_layout: bool = True, texels: int = 2048, block: int = 8) -> dict:
    """How far a reduced part's paint has slid from its dense original's.

    ``source`` and ``result`` are lists of (points, triangles, uv, base colour image or None), one per primitive.
    Points spread over every reduced triangle each find the nearest dense sample facing the same way. On the same
    UV layout the gap between the two UVs is counted in texels of a ``texels``-wide map; on any layout the paint
    is compared, both images read at 1/``block`` scale so that one strand or thread beside another is not counted.
    Works on any decimator's answer, whether its vertices are the source's or not."""
    from scipy.spatial import cKDTree

    s_at, s_facing, s_uv, s_colour = _gather(source, block)
    r_at, r_facing, r_uv, r_colour = _gather(result, block)
    _, near = cKDTree(s_at).query(r_at, k=min(8, len(s_at)))
    near = near.reshape(len(r_at), -1)
    agree = np.einsum("nkd,nd->nk", s_facing[near], r_facing) > 0.5
    chosen = near[np.arange(len(near)), np.where(agree.any(axis=1), np.argmax(agree, axis=1), 0)]
    report = dict(samples=int(len(r_at)))
    if same_layout:
        gap = np.linalg.norm(s_uv[chosen] - r_uv, axis=1) * texels
        report.update(uv_p95_texels=round(float(np.percentile(gap, 95)), 2),
                      uv_share_over_64_texels=round(float((gap > 64).mean()), 5))
    known = ~(np.isnan(s_colour[chosen]).any(axis=1) | np.isnan(r_colour).any(axis=1))
    if known.any():
        colour = np.linalg.norm(s_colour[chosen][known] - r_colour[known], axis=1)
        report.update(colour_p95=round(float(np.percentile(colour, 95)), 1),
                      colour_share_over_32=round(float((colour > 32).mean()), 5))
    return report


def _surfaces(doc, binary, mesh_name):
    """A mesh's primitives as paint_fidelity reads them; None when it has no UVs to compare."""
    from PIL import Image

    mesh = next(m for m in doc["meshes"] if m.get("name") == mesh_name)
    out = []
    for primitive in mesh["primitives"]:
        if "TEXCOORD_0" not in primitive["attributes"]:
            return None
        image = None
        info = doc["materials"][primitive["material"]].get("pbrMetallicRoughness", {}).get("baseColorTexture") \
            if "material" in primitive else None
        if info is not None:
            view = doc["bufferViews"][doc["images"][doc["textures"][info["index"]]["source"]]["bufferView"]]
            start = view.get("byteOffset", 0)
            image = np.asarray(Image.open(io.BytesIO(bytes(binary[start:start + view["byteLength"]]))).convert("RGB"))
        out.append((accessor(doc, binary, primitive["attributes"]["POSITION"]), faces(doc, binary, primitive),
                    accessor(doc, binary, primitive["attributes"]["TEXCOORD_0"]), image))
    return out


def part_paint(source_doc, source_binary, doc, binary, mesh_name, *, same_layout=True) -> dict | None:
    source = _surfaces(source_doc, source_binary, mesh_name)
    result = _surfaces(doc, binary, mesh_name)
    if source is None or result is None:
        return None
    return paint_fidelity(source, result, same_layout=same_layout)


# --- outline shells --------------------------------------------------------------------------------------------


def wobble(points):
    """Pen-pressure variation of about +-25% over a few centimetres, fixed in object space."""
    return 1 + .25 * np.sin(points @ [71., 23, -41]) * np.cos(points @ [-29., 57, 37] + 1.3)


def hull(points, triangles, width_mm, smooth=2):
    """The ink shell: welded points pushed out along smoothed normals by width x wobble, turned inside out.
    Matches the shells of the portrait route's comic ink (Ennix I, J, K) to 0.1 micrometre."""
    from scipy.sparse import coo_matrix

    _, inverse = np.unique(np.round(points * 1e7), axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    welded_points = np.zeros((inverse.max() + 1, 3))
    welded_points[inverse] = points
    e = inverse[triangles]
    adjacency = coo_matrix((np.ones(e.size), (e.ravel(), np.roll(e, -1, 1).ravel())),
                           shape=(len(welded_points),) * 2).tocsr()
    adjacency = ((adjacency + adjacency.T) > 0).astype(float)
    fn = np.cross(welded_points[e[:, 1]] - welded_points[e[:, 0]], welded_points[e[:, 2]] - welded_points[e[:, 0]])
    n = np.zeros_like(welded_points)
    for k in range(3):
        np.add.at(n, e[:, k], fn)
    n = _unit(n)
    degree = np.maximum(np.asarray(adjacency.sum(1)).ravel(), 1)
    for _ in range(smooth):
        n = _unit(.5 * n + .5 * (adjacency @ n) / degree[:, None])
    shell = welded_points + n * (width_mm / 1000 * wobble(welded_points))[:, None]
    f = e[:, [0, 2, 1]]
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    return shell, f, inverse


# --- the GLB ---------------------------------------------------------------------------------------------------


def _append(doc, buffer, values, spec, target=34962):
    """Append values with the source accessor's own encoding."""
    return append_accessor(doc, buffer, values, spec["type"], spec["componentType"], target,
                           normalized=bool(spec.get("normalized")))


def _float_attributes(doc, binary, primitive):
    return {name: accessor(doc, binary, index).astype(np.float64)
            for name, index in primitive["attributes"].items() if name in ("POSITION", "NORMAL", "TEXCOORD_0")}


def compact(doc: dict, binary: bytes) -> tuple[dict, bytearray]:
    """Keep only the accessors, buffer views and bytes something still uses."""
    used_accessors = set()
    for mesh in doc.get("meshes", []):
        for primitive in mesh["primitives"]:
            used_accessors.update(primitive["attributes"].values())
            if "indices" in primitive:
                used_accessors.add(primitive["indices"])
            for target in primitive.get("targets", []):
                used_accessors.update(target.values())
    for skin in doc.get("skins", []):
        if "inverseBindMatrices" in skin:
            used_accessors.add(skin["inverseBindMatrices"])
    for animation in doc.get("animations", []):
        for sampler in animation["samplers"]:
            used_accessors.update((sampler["input"], sampler["output"]))
    accessor_map = {old: new for new, old in enumerate(sorted(used_accessors))}
    used_views = {doc["accessors"][a]["bufferView"] for a in used_accessors if "bufferView" in doc["accessors"][a]}
    for a in used_accessors:
        sparse = doc["accessors"][a].get("sparse")
        if sparse:
            used_views.update((sparse["indices"]["bufferView"], sparse["values"]["bufferView"]))
    used_views.update(image["bufferView"] for image in doc.get("images", []) if "bufferView" in image)
    view_map, out = {}, bytearray()
    views = []
    for new, old in enumerate(sorted(used_views)):
        view = dict(doc["bufferViews"][old])
        start = view.get("byteOffset", 0)
        out.extend(b"\0" * (-len(out) % 8))
        chunk = binary[start:start + view["byteLength"]]
        view["byteOffset"] = len(out)
        out.extend(chunk)
        views.append(view)
        view_map[old] = new
    accessors = []
    for old in sorted(used_accessors):
        spec = json.loads(json.dumps(doc["accessors"][old]))
        if "bufferView" in spec:
            spec["bufferView"] = view_map[spec["bufferView"]]
        if "sparse" in spec:
            spec["sparse"]["indices"]["bufferView"] = view_map[spec["sparse"]["indices"]["bufferView"]]
            spec["sparse"]["values"]["bufferView"] = view_map[spec["sparse"]["values"]["bufferView"]]
        accessors.append(spec)
    doc = dict(doc, accessors=accessors, bufferViews=views)
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            primitive["attributes"] = {k: accessor_map[v] for k, v in primitive["attributes"].items()}
            if "indices" in primitive:
                primitive["indices"] = accessor_map[primitive["indices"]]
            primitive["targets"] = [{k: accessor_map[v] for k, v in t.items()} for t in primitive.get("targets", [])]
            if not primitive["targets"]:
                del primitive["targets"]
    for skin in doc.get("skins", []):
        if "inverseBindMatrices" in skin:
            skin["inverseBindMatrices"] = accessor_map[skin["inverseBindMatrices"]]
    for animation in doc.get("animations", []):
        for sampler in animation["samplers"]:
            sampler["input"], sampler["output"] = accessor_map[sampler["input"]], accessor_map[sampler["output"]]
    for image in doc.get("images", []):
        if "bufferView" in image:
            image["bufferView"] = view_map[image["bufferView"]]
    doc["buffers"] = [dict(byteLength=len(out))]
    return doc, out


def _texture_refs(node, visit):
    """Call visit(textureInfo) for every texture reference inside a material."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key.endswith("Texture") and isinstance(value, dict) and "index" in value:
                visit(value)
            else:
                _texture_refs(value, visit)
    elif isinstance(node, list):
        for value in node:
            _texture_refs(value, visit)


def prune_materials(doc: dict) -> dict:
    """Drop materials no primitive uses, then textures, images and samplers nothing uses."""
    used = sorted({p["material"] for m in doc["meshes"] for p in m["primitives"] if "material" in p})
    material_map = {old: new for new, old in enumerate(used)}
    materials = [json.loads(json.dumps(doc["materials"][i])) for i in used]
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            if "material" in primitive:
                primitive["material"] = material_map[primitive["material"]]
    textures = set()
    _texture_refs(materials, lambda info: textures.add(info["index"]))
    texture_map = {old: new for new, old in enumerate(sorted(textures))}
    _texture_refs(materials, lambda info: info.__setitem__("index", texture_map[info["index"]]))
    kept_textures = [dict(doc["textures"][i]) for i in sorted(textures)]
    images = sorted({t["source"] for t in kept_textures if "source" in t}
                    | {e["source"] for t in kept_textures for e in t.get("extensions", {}).values()
                       if isinstance(e, dict) and "source" in e})
    samplers = sorted({t["sampler"] for t in kept_textures if "sampler" in t})
    image_map = {old: new for new, old in enumerate(images)}
    sampler_map = {old: new for new, old in enumerate(samplers)}
    for texture in kept_textures:
        if "source" in texture:
            texture["source"] = image_map[texture["source"]]
        for extension in texture.get("extensions", {}).values():
            if isinstance(extension, dict) and "source" in extension:
                extension["source"] = image_map[extension["source"]]
        if "sampler" in texture:
            texture["sampler"] = sampler_map[texture["sampler"]]
    doc = dict(doc, materials=materials, textures=kept_textures,
               images=[doc["images"][i] for i in images], samplers=[doc["samplers"][i] for i in samplers])
    for key in ("textures", "images", "samplers", "materials"):
        if not doc[key]:
            del doc[key]
    return doc


def extract_part(doc: dict, binary: bytes, mesh_name: str) -> bytes:
    """One mesh of a model as its own GLB, in its own (local) space, with its materials and their images."""
    index = next(i for i, m in enumerate(doc["meshes"]) if m.get("name") == mesh_name)
    part = json.loads(json.dumps({k: v for k, v in doc.items() if k not in ("scenes", "nodes", "meshes",
                                                                             "skins", "animations", "scene")}))
    part["meshes"] = [json.loads(json.dumps(doc["meshes"][index]))]
    part["nodes"] = [dict(name=mesh_name, mesh=0)]
    part["scenes"] = [dict(nodes=[0])]
    part["scene"] = 0
    part = prune_materials(part)
    part, out = compact(part, bytes(binary))
    return write_glb(part, out)


def _textureless_extensions(material: dict) -> dict:
    """A material's extensions that read no texture: plain settings that mean the same on any UV layout."""
    kept = {}
    for name, extension in material.get("extensions", {}).items():
        found = []
        _texture_refs(extension, found.append)
        if not found:
            kept[name] = json.loads(json.dumps(extension))
    return kept


def splice_part(doc: dict, buffer: bytearray, mesh_name: str, part_glb: bytes, *, keep_materials: bool = False) -> dict:
    """Put a part GLB's one mesh in place of a model's mesh of that name. The part must sit at its own origin, as
    ``extract_part`` wrote it. With ``keep_materials`` only geometry moves and each primitive keeps the model's
    material of the same name; otherwise the part's materials and images come too, and each takes the textureless
    extensions (sheen, specular...) of the model material it replaces. Returns what was carried over."""
    mesh = next(m for m in doc["meshes"] if m.get("name") == mesh_name)
    old_materials = [doc["materials"][p["material"]] for p in mesh["primitives"] if "material" in p]
    by_material_name = {doc["materials"][p["material"]].get("name"): p["material"]
                        for p in mesh["primitives"] if "material" in p}
    largest = max(mesh["primitives"], key=lambda p: len(faces(doc, bytes(buffer), p)))
    carried = _textureless_extensions(doc["materials"][largest["material"]]) if "material" in largest else {}
    pdoc, pbin = read_glb(part_glb)
    if len(pdoc.get("meshes", [])) != 1:
        raise ValueError(f"{mesh_name!r}: a spliced part holds exactly one mesh")
    for node in pdoc.get("nodes", []):
        moved = any(not np.allclose(node.get(k, d), d) for k, d in (("translation", [0, 0, 0]),
                                                                    ("rotation", [0, 0, 0, 1]),
                                                                    ("scale", [1, 1, 1])))
        if "matrix" in node and not np.allclose(node["matrix"], np.eye(4).ravel()):
            moved = True
        if moved and "mesh" in node:
            raise ValueError(f"{mesh_name!r}: the re-baked part came back moved; it must sit at its origin")
    image_map = {}
    for i, image in enumerate([] if keep_materials else pdoc.get("images", [])):
        view = pdoc["bufferViews"][image["bufferView"]]
        data = pbin[view.get("byteOffset", 0):view.get("byteOffset", 0) + view["byteLength"]]
        buffer.extend(b"\0" * (-len(buffer) % 8))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(buffer), byteLength=len(data)))
        buffer.extend(data)
        doc.setdefault("images", []).append(dict(name=image.get("name", f"{mesh_name} {i}"),
                                                  mimeType=image["mimeType"], bufferView=len(doc["bufferViews"]) - 1))
        image_map[i] = len(doc["images"]) - 1
    sampler_map = {}
    for i, sampler in enumerate([] if keep_materials else pdoc.get("samplers", [])):
        doc.setdefault("samplers", []).append(dict(sampler))
        sampler_map[i] = len(doc["samplers"]) - 1
    texture_map = {}
    for i, texture in enumerate([] if keep_materials else pdoc.get("textures", [])):
        texture = json.loads(json.dumps(texture))
        if "source" in texture:
            texture["source"] = image_map[texture["source"]]
        if "sampler" in texture:
            texture["sampler"] = sampler_map[texture["sampler"]]
        doc.setdefault("textures", []).append(texture)
        texture_map[i] = len(doc["textures"]) - 1
    material_map = {}
    for i, material in enumerate(pdoc.get("materials", [])):
        if keep_materials:
            if material.get("name") not in by_material_name:
                raise ValueError(f"{mesh_name!r}: the part came back with a material ({material.get('name')!r}) "
                                 "the model's mesh does not use")
            material_map[i] = by_material_name[material.get("name")]
            continue
        material = json.loads(json.dumps(material))
        _texture_refs(material, lambda info: info.__setitem__("index", texture_map[info["index"]]))
        for name, extension in carried.items():
            material.setdefault("extensions", {}).setdefault(name, json.loads(json.dumps(extension)))
        for extension in material.get("extensions", {}):
            if extension not in doc.setdefault("extensionsUsed", []):
                doc["extensionsUsed"].append(extension)
        doc["materials"].append(material)
        material_map[i] = len(doc["materials"]) - 1
    primitives = []
    for primitive in pdoc["meshes"][0]["primitives"]:
        if primitive.get("mode", 4) != 4 or primitive.get("targets"):
            raise ValueError(f"{mesh_name!r}: a spliced part has plain triangles and no morphs")
        attributes = {name: _append(doc, buffer, accessor(pdoc, pbin, index, raw=True), pdoc["accessors"][index])
                      for name, index in primitive["attributes"].items()}
        tris = faces(pdoc, pbin, primitive)
        new = dict(attributes=attributes,
                   indices=append_accessor(doc, buffer, tris.astype("<u4").ravel(), "SCALAR",
                                           5123 if len(accessor(pdoc, pbin, primitive["attributes"]["POSITION"]))
                                           < 65536 else 5125, 34963))
        if "material" in primitive:
            new["material"] = material_map[primitive["material"]]
        primitives.append(new)
    mesh["primitives"] = primitives
    doc["buffers"][0]["byteLength"] = len(buffer)
    return dict(extensions_carried=sorted(carried) if not keep_materials else [],
                materials_replaced=[m.get("name") for m in old_materials] if not keep_materials else [])


def rebake_part(dense_glb: bytes, reduced_glb: bytes, blender: str, folder: Path, *, threads: int = 8,
                maps: dict | None = None) -> dict:
    """Re-bake a reduced part's maps from its dense original on fresh UVs (scripts/blender/rebake_dense_maps.py),
    on the CPU, then re-encode them (scripts/compress_textures.py). Returns the GLB's bytes and both reports."""
    folder.mkdir(parents=True, exist_ok=True)
    dense, reduced = folder / "dense.glb", folder / "reduced.glb"
    dense.write_bytes(dense_glb)
    reduced.write_bytes(reduced_glb)
    script = Path(__file__).resolve().parents[2] / "scripts" / "blender" / "rebake_dense_maps.py"
    log = folder / "blender.log"
    with open(log, "w", encoding="utf-8") as handle:
        completed = subprocess.run([blender, "-b", "--factory-startup", "-t", str(threads), "--python", str(script),
                                    "--", str(dense), str(reduced), str(folder / "out"), str(folder / "report.json"),
                                    "--uv-layout", "fresh", "--threads", str(threads)],
                                   stdout=handle, stderr=subprocess.STDOUT, timeout=4 * 3600)
    if completed.returncode or not (folder / "out" / "rebaked.glb").exists():
        failed = [line for line in log.read_text(encoding="utf-8", errors="replace").splitlines() if "FAILED" in line]
        raise RuntimeError(f"Re-bake failed ({completed.returncode}): {failed[-1] if failed else log}")
    maps = dict(dict(colour_size=4096, data_size=2048, quality=90), **(maps or {}))
    compressed = folder / "rebaked-compressed.glb"
    completed = subprocess.run([sys.executable, str(script.parents[1] / "compress_textures.py"),
                                str(folder / "out" / "rebaked.glb"), str(compressed), str(folder / "compressed.json"),
                                "--colour-size", str(maps["colour_size"]), "--data-size", str(maps["data_size"]),
                                "--quality", str(maps["quality"]), "--format", "jpeg"],
                               capture_output=True, text=True, timeout=1800)
    if completed.returncode:
        raise RuntimeError("Re-encoding the re-baked maps failed: " + (completed.stderr or completed.stdout)[-1500:])
    return dict(glb=compressed.read_bytes(),
                report=json.loads((folder / "report.json").read_text(encoding="utf-8")),
                compressed=json.loads((folder / "compressed.json").read_text(encoding="utf-8")))


def decimate_part_in_blender(part_glb: bytes, goal: int, blender: str, folder: Path) -> dict:
    """Reduce a part with Blender's seam-delimited collapse (scripts/blender/decimate_part.py)."""
    folder.mkdir(parents=True, exist_ok=True)
    source, output, report = folder / "part.glb", folder / "decimated.glb", folder / "decimated.json"
    source.write_bytes(part_glb)
    script = Path(__file__).resolve().parents[2] / "scripts" / "blender" / "decimate_part.py"
    completed = subprocess.run([blender, "-b", "--factory-startup", "--python", str(script), "--", str(source),
                                str(output), str(report), str(int(goal))], capture_output=True, text=True,
                               timeout=3600)
    if completed.returncode or not output.exists():
        failed = [line for line in completed.stdout.splitlines() if "FAILED" in line or "Error" in line]
        raise RuntimeError(f"Blender decimate failed ({completed.returncode}): {failed[-1:] or completed.stderr[-800:]}")
    return dict(glb=output.read_bytes(), report=json.loads(report.read_text(encoding="utf-8")))


def triangle_count(doc, binary, include_outline=True) -> int:
    total = 0
    for mesh in doc["meshes"]:
        if not include_outline and mesh.get("name", "").endswith(OUTLINE_SUFFIX):
            continue
        total += sum(len(faces(doc, binary, p)) for p in mesh["primitives"])
    return total


def reduce_glb(source: Path, plan: dict, *, python: str = sys.executable, blender: str | None = None,
               scratch: Path | None = None) -> tuple[dict, bytearray, dict]:
    started = time.time()
    raw = Path(source).read_bytes()
    doc, binary = read_glb(raw)
    doc = json.loads(json.dumps(doc))
    names = [m.get("name", "") for m in doc["meshes"]]
    if len(set(names)) != len(names):
        raise ValueError("Mesh names must be unique to plan by name")
    by_name = {n: i for i, n in enumerate(names)}
    parts, widths = plan.get("parts", {}), plan.get("outline_mm", {})
    drop = set(plan.get("drop_outlines", []))
    unknown = (set(parts) | set(widths) | drop) - set(names)
    if unknown:
        raise ValueError(f"The plan names parts this model does not have: {sorted(unknown)}")
    for name in names:
        if name.endswith(OUTLINE_SUFFIX):
            base = name[:-len(OUTLINE_SUFFIX)]
            if base not in widths and base not in drop:
                raise ValueError(f"{name!r}: give its width in outline_mm or list {base!r} in drop_outlines")

    decimators = plan.get("decimator", {})
    jobs, slots = [], []
    for name, goal in parts.items():
        if decimators.get(name, "meshlab") == "blender":
            continue
        mesh = doc["meshes"][by_name[name]]
        for p, primitive in enumerate(mesh["primitives"]):
            if primitive.get("mode", 4) != 4:
                raise ValueError(f"{name!r}: only triangle primitives can be reduced")
            tris = faces(doc, binary, primitive).astype(np.int64)
            share = len(tris) / sum(len(faces(doc, binary, q)) for q in mesh["primitives"])
            attributes = _float_attributes(doc, binary, primitive)
            job = prepare(attributes, tris, lock_seams=name not in plan.get("free_seams", []))
            job["goal"] = max(4, int(round(goal * share)))
            jobs.append(job)
            slots.append((name, p, attributes, len(tris)))
    answers = run_worker([{k: j[k] for k in ("points", "faces", "goal", "wedge_uv", "locked") if k in j}
                          for j in jobs], python) if jobs else []

    buffer = bytearray(binary)
    report_parts = {}
    for (name, p, attributes, before), job, answer in zip(slots, jobs, answers):
        primitive = doc["meshes"][by_name[name]]["primitives"][p]
        kept, triangles, stats = map_back(attributes, job, answer)
        new_attributes = {}
        for attribute, index in primitive["attributes"].items():
            spec = doc["accessors"][index]
            values = accessor(doc, binary, index, raw=True)[kept]
            new_attributes[attribute] = _append(doc, buffer, values, spec)
        targets = []
        for target in primitive.get("targets", []):
            new_target = {}
            for attribute, index in target.items():
                spec = doc["accessors"][index]
                values = accessor(doc, binary, index, raw=True)[kept]
                new_target[attribute] = _append(doc, buffer, values, spec)
            targets.append(new_target)
        primitive["attributes"] = new_attributes
        if targets:
            primitive["targets"] = targets
        primitive["indices"] = append_accessor(doc, buffer, triangles.astype("<u4").ravel(), "SCALAR",
                                               5123 if len(kept) < 65536 else 5125, 34963)
        material = doc["materials"][primitive["material"]].get("name", "") if "material" in primitive else ""
        entry = report_parts.setdefault(name, dict(decimator="meshlab", primitives=[]))
        entry["primitives"].append(dict(material=material, triangles_before=before, triangles_after=len(triangles),
                                        vertices_before=len(attributes["POSITION"]), vertices_after=len(kept),
                                        distance_mm={k: round(v * 1000, 4) for k, v in answer["distance_mm"].items()},
                                        **stats))

    doc["buffers"][0]["byteLength"] = len(buffer)      # the reduced parts are read back for their shells
    def folder(kind, name):
        return Path(scratch) / (kind + "-" + "".join(c if c.isalnum() else "-" for c in name))

    if (plan.get("rebake") or "blender" in decimators.values()) and (not blender or scratch is None):
        raise ValueError("Re-baking or Blender-decimating parts needs --blender and a scratch folder")
    source_doc, source_bin = read_glb(raw)
    for name, goal in parts.items():
        if decimators.get(name, "meshlab") != "blender":
            continue
        before = sum(len(faces(doc, buffer, p)) for p in doc["meshes"][by_name[name]]["primitives"])
        result = decimate_part_in_blender(extract_part(source_doc, source_bin, name), goal, blender,
                                          folder("decimate", name))
        splice_part(doc, buffer, name, result["glb"], keep_materials=True)
        report_parts[name] = dict(decimator="blender", triangles_before=before,
                                  triangles_after=sum(len(faces(doc, buffer, p))
                                                      for p in doc["meshes"][by_name[name]]["primitives"]),
                                  blender=result["report"].get("blender"))
    rebaked = {}
    for name in plan.get("rebake", []):
        result = rebake_part(extract_part(source_doc, source_bin, name), extract_part(doc, buffer, name), blender,
                             folder("rebake", name), maps=plan.get("rebake_maps"))
        carried = splice_part(doc, buffer, name, result["glb"])
        bake = result["report"]
        rebaked[name] = dict(triangles=sum(len(faces(doc, buffer, p))
                                           for p in doc["meshes"][by_name[name]]["primitives"]),
                             uv_layout=bake.get("uv_layout", {}).get("used"),
                             coverage_pct=bake.get("bakes", {}).get("coverage", {}).get("reached_pct"),
                             maps_bytes=result["compressed"].get("textures", {}).get("after_bytes"),
                             worst_psnr_db=result["compressed"].get("worst_psnr_db"), **carried)
    for name in parts:
        report_parts[name]["paint"] = part_paint(source_doc, source_bin, doc, buffer, name,
                                                 same_layout=name not in rebaked)
    outlines = {}
    outline_material = None
    for name in names:
        if not name.endswith(OUTLINE_SUFFIX):
            continue
        base = name[:-len(OUTLINE_SUFFIX)]
        mesh = doc["meshes"][by_name[name]]
        if base in drop:
            mesh["primitives"] = []
            outlines[base] = dict(dropped=True)
            continue
        outline_material = mesh["primitives"][0].get("material", outline_material)
        base_mesh = doc["meshes"][by_name[base]]
        points, tris, offsets, targets_by_vertex = [], [], {}, []
        for primitive in base_mesh["primitives"]:
            key = primitive["attributes"]["POSITION"]
            if key not in offsets:
                offsets[key] = sum(map(len, points))
                points.append(accessor(doc, buffer, key).astype(np.float64))
                targets_by_vertex.append([accessor(doc, buffer, t["POSITION"]).astype(np.float64)
                                          for t in primitive.get("targets", []) if "POSITION" in t])
            tris.append(faces(doc, buffer, primitive).astype(np.int64) + offsets[key])
        points, tris = np.concatenate(points), np.concatenate(tris)
        shell, shell_faces, inverse = hull(points, tris, float(widths[base]))
        old = mesh["primitives"][0]
        new = dict(attributes={"POSITION": append_accessor(doc, buffer, shell.astype("<f4"), "VEC3")},
                   indices=append_accessor(doc, buffer, shell_faces.astype("<u4").ravel(), "SCALAR",
                                           5123 if len(shell) < 65536 else 5125, 34963),
                   material=old.get("material"))
        counts = {len(t) for t in targets_by_vertex}
        if old.get("targets"):
            if counts != {len(old["targets"])}:
                raise ValueError(f"{name!r} follows {len(old['targets'])} morphs its part does not carry alike")
            new["targets"] = []
            for k in range(len(old["targets"])):
                delta = np.concatenate([t[k] for t in targets_by_vertex])
                summed = np.zeros((inverse.max() + 1, 3))
                np.add.at(summed, inverse, delta)
                summed /= np.bincount(inverse, minlength=len(summed))[:, None]
                new["targets"].append({"POSITION": append_accessor(doc, buffer, summed.astype("<f4"), "VEC3")})
        mesh["primitives"] = [new]
        doc["buffers"][0]["byteLength"] = len(buffer)
        outlines[base] = dict(width_mm=float(widths[base]), triangles=int(len(shell_faces)),
                              vertices=int(len(shell)), morphs=len(new.get("targets", [])))

    emptied = [i for i, m in enumerate(doc["meshes"]) if not m["primitives"]]
    if emptied:
        for node in doc["nodes"]:
            if node.get("mesh") in emptied:
                del node["mesh"]
        remap = {old: new for new, old in enumerate(i for i in range(len(doc["meshes"])) if i not in emptied)}
        doc["meshes"] = [m for i, m in enumerate(doc["meshes"]) if i not in emptied]
        for node in doc["nodes"]:
            if "mesh" in node:
                node["mesh"] = remap[node["mesh"]]
    doc = prune_materials(doc)
    doc, out = compact(doc, bytes(buffer))
    src_doc, src_bin = read_glb(raw)
    report = dict(
        schema=REPORT_SCHEMA, source=str(source), source_sha256=hashlib.sha256(raw).hexdigest(),
        triangles=dict(before=triangle_count(src_doc, src_bin), after=triangle_count(doc, out),
                       solid_before=triangle_count(src_doc, src_bin, False), solid_after=triangle_count(doc, out, False)),
        parts=report_parts, rebaked=rebaked, outlines=outlines, seconds=round(time.time() - started, 1))
    return doc, out, report


def run(args) -> dict:
    plan = load_plan(args.plan)
    output = Path(args.output)
    if output.exists():
        raise FileExistsError(f"{output} exists; give a new file")
    scratch = output.with_name(output.stem + "-parts")
    doc, binary, report = reduce_glb(Path(args.source), plan, python=args.python, blender=args.blender,
                                     scratch=scratch)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(write_glb(doc, binary))
    report.update(output=str(output), output_sha256=_sha256(output), output_bytes=output.stat().st_size,
                  plan=str(args.plan), plan_sha256=_sha256(Path(args.plan)))
    write_json(output.with_suffix(".game-weight.json"), report)
    return report


def add_cli(commands) -> None:
    command = commands.add_parser(
        "game-weight", help="Reduce a finished character GLB part by part to a game's budget, morphs and paint kept")
    command.add_argument("source", type=Path, help="Finished character GLB")
    command.add_argument("plan", type=Path, help=f"{PLAN_SCHEMA} JSON: triangles per part, outline widths")
    command.add_argument("output", type=Path, help="New GLB; the report is written beside it")
    command.add_argument("--python", default=sys.executable, help="Interpreter with PyMeshLab for the worker")
    command.add_argument("--blender", help="Blender for the parts the plan re-bakes (CPU only)")
