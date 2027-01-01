"""Webcam-ready facial expression rigs for GNM-registered heads, and their local live page.

``rac face-rig`` bakes Google GNM v4's XR_ANDROID_face_tracking controls (63 face, 5
tongue) onto a finished character whose head was built from a placed GNM Head fit, as
glTF morph targets on the skin, its ink outline, teeth, tongue and eye gaze. ``rac
face-live`` serves a local page that drives them from a webcam with MediaPipe Face
Landmarker. Coordinates are metres. Nothing leaves the computer.
"""

from __future__ import annotations

import argparse
import copy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

import numpy as np

from .io import sha256_file, write_json
from .polish_glb import accessor, append_accessor, faces, read_glb, write_glb

EPS = 1e-5  # metres; smaller morph offsets are dropped from the sparse targets
EXACT = 2e-5  # metres; a registration vertex this close to a placed GNM vertex is that vertex
ROLES = {"skin": "g_skin", "eyes": "g_eyes", "upper_teeth": "g_upper_teeth_and_gums",
         "lower_teeth": "g_lower_teeth_and_gums", "tongue": "g_tongue"}
MOUTH_COLOURS = dict(enamel=[.52, .45, .34], gum=[.19, .045, .04], tongue=[.36, .085, .08])
TONGUE_SHADE_M = (.014, .034)
"""The tongue keeps its colour over the first 14 mm, the part that comes out, and darkens to 0.3 by 34 mm
back; the teeth darken over their first 14 mm. A tongue painted for the inside of the mouth came out liver-dark."""
PAGE = Path(__file__).resolve().parents[2] / "scripts" / "face_live"
MIME = {".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript",
        ".wasm": "application/wasm", ".glb": "model/gltf-binary", ".json": "application/json",
        ".task": "application/octet-stream", ".png": "image/png", ".data": "application/octet-stream"}


def add_cli(commands) -> None:
    rig = commands.add_parser("face-rig", help="Bake webcam-ready expression morphs onto a GNM head")
    rig.add_argument("character", type=Path, help="Finished character GLB")
    rig.add_argument("output", type=Path, help="New review directory")
    rig.add_argument("--identity", type=Path, help="GNM fit parameters.npz (its identity)")
    rig.add_argument("--rest-head", type=Path,
                     help="head.npz holding the pose the character's head was built from")
    rig.add_argument("--rest-key", default="expr", choices=("expr", "neutral"))
    rig.add_argument("--shapes", type=Path, help="Reuse a baked shapes.npz instead of running GNM")
    rig.add_argument("--registration", type=Path,
                     help="Earlier GLB with the same vertices whose head still sits on GNM")
    rig.add_argument("--placement", type=Path,
                     help="JSON {scale, source_origin, target_origin}; solved when omitted")
    rig.add_argument("--node", action="append", default=[], metavar="ROLE=NAME",
                     help="Name a part: skin, eyes, upper_teeth, lower_teeth, tongue")
    rig.add_argument("--blink-gain", type=float, default=1.2)
    rig.add_argument("--gaze", type=float, nargs=2, default=(16.0, 12.0),
                     metavar=("ACROSS", "UP_DOWN"), help="Eye rotation in degrees at weight 1")
    rig.add_argument("--teeth-back-mm", type=float, default=2.5)
    rig.add_argument("--crown-mm", type=float, default=8.5, help="Height of the enamel at the front, tip to gum")
    rig.add_argument("--teeth-scale", type=float, default=.94, help="Teeth width and depth")
    rig.add_argument("--keep-mouth-materials", action="store_true")
    rig.add_argument("--no-lid-paint", action="store_true")
    rig.add_argument("--sewn", action="store_true",
                     help="GNM's face is sewn into another skin: match only its own points and let close neighbours move alike")
    rig.add_argument("--whole-jaw", action="store_true",
                     help="With --sewn: where the other skin lies on GNM's own head, the sides of the jaw move as GNM's do; "
                          "where it ends against hair or cloth, it keeps still")
    rig.add_argument("--mouth-paint", type=int, nargs=3, default=(86, 30, 26), metavar=("R", "G", "B"))
    rig.add_argument("--no-mouth-paint", action="store_true")
    rig.add_argument("--rest-label", default="Sculpted expression at rest")
    rig.add_argument("--python", default=sys.executable, help="GNM prediction interpreter")
    rig.add_argument("--gnm-root", type=Path, help="Optional Google GNM checkout")
    rig.add_argument("--cache-dir", type=Path, help="GNM weights cache")
    live = commands.add_parser("face-live", help="Serve the local webcam page for a face rig")
    live.add_argument("glb", type=Path, help="A face-rig GLB")
    live.add_argument("--model", type=Path,
                      help="MediaPipe face_landmarker.task (default: RAC_FACE_LANDMARKER)")
    live.add_argument("--port", type=int, default=5288)
    live.add_argument("--no-browser", action="store_true")
    live.add_argument("--unreal", type=int, nargs="?", const=RELAY_PORT, metavar="PORT",
                      help="Also send the weights to a game review's play session over UDP on 127.0.0.1 "
                           "(default port %d; run_game_review.ps1 -FaceLive)" % RELAY_PORT)
    add_tongue_args(live)


def add_tongue_args(live) -> None:
    live.add_argument("--python", help="GNM prediction interpreter: the page then reads your tongue from the "
                                       "camera with GNM's landmark model (without it, hold T)")
    live.add_argument("--gnm-root", type=Path, help="Optional Google GNM checkout")
    live.add_argument("--cache-dir", type=Path, help="GNM weights cache")
    live.add_argument("--tongue-threads", type=int, default=4,
                      help="CPU threads for the tongue tracker (default 4)")


def tongue_command(args):
    """(command, environment, report) for the tongue camera, or (None, None, a line saying it is off)."""
    if not getattr(args, "python", None):
        return None, None, "held T key (no --python)"
    if not 1 <= args.tongue_threads <= 64:
        raise ValueError("--tongue-threads takes 1 to 64")
    import shutil

    python = str(Path(args.python).resolve()) if Path(args.python).is_file() else shutil.which(args.python)
    if not python:
        raise ValueError("--python: no interpreter at %s" % args.python)
    worker = Path(__file__).with_name("face_tongue_worker.py").resolve()
    return ([python, "-P", str(worker), "--threads", str(args.tongue_threads)], _gnm_env(args.gnm_root, args.cache_dir),
            dict(tracker="GNM GLR edge_xxs landmarks", python=python, threads=args.tongue_threads,
                 worker_sha256=sha256_file(worker), rules_sha256=sha256_file(worker.with_name("face_tongue.py"))))


# ---------------------------------------------------------------- glTF helpers

def _matrix(node):
    if "matrix" in node:
        return np.asarray(node["matrix"], float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                  [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                  [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
    m = np.eye(4)
    m[:3, :3] = r * np.asarray(node.get("scale", [1, 1, 1]), float)
    m[:3, 3] = node.get("translation", [0, 0, 0])
    return m


def _world(doc):
    world, parent = {}, {}
    for i, node in enumerate(doc["nodes"]):
        for child in node.get("children", []):
            parent[child] = i

    def get(i):
        if i not in world:
            world[i] = (get(parent[i]) if i in parent else np.eye(4)) @ _matrix(doc["nodes"][i])
        return world[i]

    return {i: get(i) for i in range(len(doc["nodes"]))}


def _read(raw, notes, label):
    """read_glb, correcting only an understated buffer length that every view still fits."""
    try:
        return read_glb(raw)
    except ValueError as exc:
        if "one complete embedded buffer" not in str(exc):
            raise
    import struct

    size, _ = struct.unpack_from("<II", raw, 12)
    doc = json.loads(raw[20:20 + size])
    binary_size, kind = struct.unpack_from("<II", raw, 20 + size)
    stated = doc.get("buffers", [{}])[0].get("byteLength", 0)
    ends = max((v.get("byteOffset", 0) + v["byteLength"] for v in doc.get("bufferViews", [])), default=0)
    if kind != 0x004E4942 or len(doc["buffers"]) != 1 or not stated < ends <= binary_size:
        raise ValueError("Expected one complete embedded buffer")
    doc["buffers"][0]["byteLength"] = binary_size
    notes.append("%s: buffer byteLength %d understated; its views reach %d (corrected in the rig)"
                 % (label, stated, ends))
    return read_glb(write_glb(doc, raw[28 + size:28 + size + binary_size]))


def _mesh_nodes(doc):
    return {n["name"]: i for i, n in enumerate(doc["nodes"])
            if "mesh" in n and n.get("name") and len(doc["meshes"][n["mesh"]]["primitives"]) == 1}


def _acc(doc, buf, index):
    doc["buffers"][0]["byteLength"] = len(buf)  # appended views must stay readable
    return accessor(doc, buf, index)


def _faces(doc, buf, primitive):
    doc["buffers"][0]["byteLength"] = len(buf)
    return faces(doc, buf, primitive)


def _primitive(doc, i):
    return doc["meshes"][doc["nodes"][i]["mesh"]]["primitives"][0]


def _points(doc, buf, i, world):
    local = _acc(doc, buf, _primitive(doc, i)["attributes"]["POSITION"]).astype(float)
    m = world[i]
    return local, local @ m[:3, :3].T + m[:3, 3]


def _weld(points):
    """Position-welded vertex ids. A portrait-finish ink hull's vertex j is welded vertex j."""
    _, first, inverse = np.unique(np.round(points * 1e7).astype("i8"), axis=0,
                                  return_index=True, return_inverse=True)
    return inverse.reshape(-1), first


def _sparse(doc, buf, delta):
    delta = np.asarray(delta, "<f4")
    ids = np.nonzero(np.abs(delta).max(1) > EPS)[0].astype("<u4")

    def view(raw):
        buf.extend(b"\0" * (-len(buf) % 4))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(buf), byteLength=len(raw)))
        buf.extend(raw)
        return len(doc["bufferViews"]) - 1

    spec = dict(componentType=5126, count=len(delta), type="VEC3",
                min=delta.min(0).tolist(), max=delta.max(0).tolist())
    if len(ids):
        spec["sparse"] = dict(count=len(ids), indices=dict(bufferView=view(ids.tobytes()),
                                                           componentType=5125),
                              values=dict(bufferView=view(delta[ids].tobytes())))
    doc["accessors"].append(spec)
    return len(doc["accessors"]) - 1


def _set_targets(doc, buf, i, targets):
    mesh = doc["meshes"][doc["nodes"][i]["mesh"]]
    names = [n for n, v in targets.items() if np.abs(v).max() > EPS]
    primitive = mesh["primitives"][0]
    primitive["targets"] = [{"POSITION": _sparse(doc, buf, targets[n])} for n in names]
    mesh["weights"] = [0.0] * len(names)
    mesh.setdefault("extras", {})["targetNames"] = names
    return names


def _set_indices(doc, buf, primitive, triangles):
    big = triangles.max() >= 65535
    primitive["indices"] = append_accessor(doc, buf, triangles.ravel(), "SCALAR",
                                           5125 if big else 5123, 34963)


def _replace_views(doc, buf, replacements):
    out = bytearray()
    for k, view in enumerate(doc["bufferViews"]):
        start = view.get("byteOffset", 0)
        raw = replacements.get(k, bytes(buf[start:start + view["byteLength"]]))
        out.extend(b"\0" * (-len(out) % 4))
        view["byteOffset"], view["byteLength"] = len(out), len(raw)
        out.extend(raw)
    doc["buffers"][0]["byteLength"] = len(out)
    return out


def _smooth(a, b, x):
    t = np.clip((np.asarray(x, float) - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def turned(ball, rotation):
    """An eyeball (points about its centre) looking somewhere else. A cartoon's is so large that it is narrowed at the side to fit
    under the temple: that narrow place belongs to the head and stays there while the ball turns, or its round side comes through
    the skin. A whole ball, or one with a cornea, just turns."""
    from scipy.spatial import cKDTree

    far = np.maximum(np.linalg.norm(ball, axis=1), 1e-9)
    out = ball @ rotation.T
    whole = np.median(far)
    if (far < .95 * whole).mean() < .02:
        return out
    whole = np.percentile(far, 90)
    gap, j = cKDTree(ball / far[:, None]).query(out / far[:, None], k=4)
    w = 1 / np.maximum(gap, 1e-6)
    room = (far[j] * w).sum(1) / w.sum(1)
    room += whole * np.clip((room / whole - .97) / .02, 0, 1)
    return out * np.minimum(room / far, 1)[:, None]


def _rotation(axis, degrees):
    a = np.radians(degrees)
    c, s = np.cos(a), np.sin(a)
    x, y, z = axis
    return np.array([[c + x * x * (1 - c), x * y * (1 - c) - z * s, x * z * (1 - c) + y * s],
                     [y * x * (1 - c) + z * s, c + y * y * (1 - c), y * z * (1 - c) - x * s],
                     [z * x * (1 - c) - y * s, z * y * (1 - c) + x * s, c + z * z * (1 - c)]])


def _adjacency(triangles, count):
    from scipy.sparse import coo_matrix

    rows, cols = triangles.ravel(), np.roll(triangles, -1, 1).ravel()
    a = coo_matrix((np.ones(rows.size), (rows, cols)), shape=(count, count)).tocsr()
    return ((a + a.T) > 0).astype(float)


# ---------------------------------------------------------------- placement and matching

def place(points, placement):
    scale = np.asarray(placement["scale"], float)
    return (np.asarray(points, float) - placement["source_origin"]) * scale + placement["target_origin"]


def solve_placement(gnm, groups, registration_points, eye_points):
    """Per-axis scale and offset taking the rest GNM head onto the registration mesh."""
    from scipy.spatial import cKDTree

    tree = cKDTree(registration_points)
    eyes = gnm[groups["g_eyes"]]
    scale = np.ones(3)
    offset = eye_points.mean(0) - eyes.mean(0)
    source = gnm[np.union1d(groups["g_skin"], groups["g_eyes"])]
    enough = max(12, min(100, len(source) // 4))
    for threshold in (.03, .015, .008, .004, .002, .001, 5e-4, 2e-4, 1e-4, 5e-5, 5e-5):
        for _ in range(3):
            dist, j = tree.query(source * scale + offset)
            keep = dist < threshold
            if keep.sum() < enough:
                raise ValueError("Could not place the GNM head on the registration mesh")
            for k in range(3):
                a = np.c_[source[keep, k], np.ones(keep.sum())]
                (scale[k], offset[k]), *_ = np.linalg.lstsq(a, registration_points[j[keep], k],
                                                            rcond=None)
    dist, _ = tree.query(source * scale + offset)
    return dict(scale=scale.tolist(), source_origin=[0.0, 0.0, 0.0], target_origin=offset.tolist(),
                solved=True, exact_share=float((dist < EXACT).mean()))


def assign_roles(doc, buf, world, placed, groups, named):
    from scipy.spatial import cKDTree

    trees = {role: cKDTree(placed[groups[g]]) for role, g in ROLES.items() if g in groups}
    scores, roles = {}, dict(named)
    for name, i in _mesh_nodes(doc).items():
        if name.endswith("ink outline"):
            continue
        _, p = _points(doc, buf, i, world)
        for role, tree in trees.items():
            dist, _ = tree.query(p)
            scores[(role, name)] = (float((dist < EXACT).mean()), float(np.median(dist)))
    for role in trees:
        if role in roles:
            continue
        if role == "skin":
            best = max((s[0], n) for (r, n), s in scores.items() if r == role)
            ok = best[0] > .05
        else:
            best = min((s[1], n) for (r, n), s in scores.items() if r == role
                       and n not in roles.values())
            ok = best[0] < 1e-3
        if ok:
            roles[role] = best[1]
    if "skin" not in roles or "eyes" not in roles:
        raise ValueError("Could not find the GNM skin and eyes; name them with --node")
    return roles


def match_skin(reg_points, char_points, triangles, placed, groups, reach=.025):
    """GNM vertex for each character skin vertex, or -1: exact first, then grown above the neck.

    `reach`: how far off a grown one may lie. 0 for a face sewn in as it is: all of its points are exact, and a
    point beside it that took one of GNM's would be drawn out of its own skin."""
    from scipy.spatial import cKDTree

    # The mouth bag is its own GNM group but part of the same closed skin surface.
    skin = np.union1d(groups["g_skin"], groups.get("g_mouth_sock", np.zeros(0, int)))
    dist, j = cKDTree(placed[skin]).query(reg_points)
    exact = np.where(dist < EXACT, skin[j], -1)
    weld, first = _weld(char_points)
    count = weld.max() + 1
    gw = np.full(count, -1)
    gw[weld[exact >= 0]] = exact[exact >= 0]
    heights = char_points[first, 1]
    floor = float(char_points[exact >= 0, 1].min()) - 2e-4
    adj = _adjacency(weld[triangles], count)
    gnm_adj = _adjacency(groups["faces"], len(placed))
    allowed = np.zeros(len(placed), bool)
    allowed[skin] = True
    used = np.zeros(len(placed), bool)
    used[gw[gw >= 0]] = True
    seeds = int((gw >= 0).sum())
    indptr, indices = adj.indptr, adj.indices
    gptr, gind = gnm_adj.indptr, gnm_adj.indices
    for _ in range(400 if reach else 0):
        grew = 0
        for u in np.nonzero((gw < 0) & (heights >= floor))[0]:
            known = gw[indices[indptr[u]:indptr[u + 1]]]
            known = known[known >= 0]
            if len(known) < 2:
                continue
            candidates = set(gind[gptr[known[0]]:gptr[known[0] + 1]])
            for g in known[1:]:
                candidates &= set(gind[gptr[g]:gptr[g + 1]])
            candidates = [g for g in candidates if allowed[g] and not used[g]
                          and np.linalg.norm(placed[g] - char_points[first[u]]) < reach]
            if len(candidates) == 1:
                gw[u] = candidates[0]
                used[candidates[0]] = True
                grew += 1
        if not grew:
            break
    offset = np.linalg.norm(char_points[first][gw >= 0] - placed[gw[gw >= 0]], axis=1) * 1e3
    return gw, weld, floor, dict(exact=int((exact >= 0).sum()), seeds=seeds,
                                 grown=int((gw >= 0).sum()) - seeds, welded=int(count),
                                 offset_mm_p95=round(float(np.percentile(offset, 95)), 2),
                                 offset_mm_max=round(float(offset.max()), 2),
                                 growth_floor_m=round(floor, 4))


def fill(gw, weld, char_points, triangles, deltas, pin_height, sewn=False, head=None):
    """Matched welded vertices carry GNM deltas; the rest relax smoothly to zero below the pin.

    `sewn`: GNM's face sits in another skin, whose points lie anyhow along the seam. There close
    neighbours must move alike, or the seam folds: the shorter an edge, the tighter it holds, and
    the movement dies away within a few centimetres. `head`: GNM's own skin, points and their numbers;
    where the other skin lies on it, a jaw takes its sides along, or the chin is drawn out to a point."""
    count = weld.max() + 1
    points = np.zeros((count, 3))
    points[weld] = char_points
    adj = _adjacency(weld[triangles], count)
    degree = np.maximum(np.asarray(adj.sum(1)).ravel(), 1)
    known = gw >= 0
    pin = (points[:, 1] < pin_height) & ~known
    free = ~known & ~pin
    names = list(deltas)
    x = np.zeros((count, 3 * len(names)), np.float32)
    x[known] = np.concatenate([deltas[n][gw[known]] for n in names], 1)
    if sewn:
        near = _with_slits_closed(adj, points, free)
        if head is not None:                                         # where the skin ends against hair or cloth, they stay, and so does it
            free = free & ~_ends(weld[triangles], points, known)
        x[free] = _held_by_length(near, points, x, free)
        jaw = [n for n in names if "jaw" in n]
        if head is not None and jaw:                                 # apart from the rest: an expression stays within the face
            own = np.concatenate([np.arange(3 * names.index(n), 3 * names.index(n) + 3) for n in jaw])
            y = x[:, own]
            y[free] = _held_by_length(near, points, y, free, like=_as_gnm(points, free, jaw, deltas, head))
            x[:, own] = y
    for _ in range(0 if sewn else 400):
        x[free] = (adj @ x)[free] / degree[free, None]
    out = {n: x[:, 3 * k:3 * k + 3].astype(float) for k, n in enumerate(names)}
    return out, dict(gnm=int(known.sum()), filled=int(free.sum()), pinned=int(pin.sum()))


def _with_slits_closed(adj, points, free, gap=.0015):
    """Points a hair apart are neighbours though no edge joins them: two sides of a slit that nothing may open."""
    from scipy.sparse import coo_matrix
    from scipy.spatial import cKDTree

    a, b = cKDTree(points).query_pairs(gap, output_type="ndarray").T
    some = free[a] | free[b]
    a, b = a[some], b[some]
    near = coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])), shape=adj.shape).tocsr()
    return ((adj + near) > 0).astype(float)


def _ends(faces, points, known, gap=.0015):
    """Points on the skin's open edges, but for those a hair away from the face that moves."""
    from scipy.spatial import cKDTree

    sides = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), 1)
    pairs, used = np.unique(sides, axis=0, return_counts=True)
    edge = np.zeros(len(points), bool)
    edge[pairs[used == 1]] = True
    edge &= ~known
    if known.any():
        edge[edge] = cKDTree(points[known]).query(points[edge])[0] > gap
    return edge


def _as_gnm(points, free, names, deltas, head, near=.004, far=.010):
    """(how much, where to) each free point follows GNM's own head below it."""
    if head is None:
        return None
    from scipy.spatial import cKDTree

    placed, skin = head
    d, j = cKDTree(placed[skin]).query(points, k=4)
    w = 1 / (d + 1e-4)
    w /= w.sum(1, keepdims=True)
    to = np.zeros((len(points), 3 * len(names)), np.float32)
    for k, n in enumerate(names):
        to[:, 3 * k:3 * k + 3] = np.einsum("pk,pkc->pc", w, deltas[n][skin[j]])
    return np.where(free, np.clip((far - d[:, 0]) / (far - near), 0, 1), 0), to


def _held_by_length(adj, points, x, free, reach=.04, like=None):
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.linalg import splu

    e = adj.tocoo()
    length = np.maximum(np.linalg.norm(points[e.row] - points[e.col], axis=1), 2e-4)
    held = coo_matrix((1 / length, (e.row, e.col)), adj.shape).tocsr()
    weight = np.asarray(held.sum(1)).ravel()
    around = np.asarray(adj.sum(1)).ravel() / np.maximum(weight, 1e-9)       # a typical edge at each point
    still = weight * (around / reach) ** 2 + 1e-9
    system = (diags(weight + still) - held)[free][:, free]
    known = x.copy()
    known[free] = 0
    right = (held @ known)[free].astype(float)
    if like is not None:
        pull = (like[0] * weight * (around / .006) ** 2)[free]        # firm past about six millimetres from the seam
        system, right = system + diags(pull), right + pull[:, None] * like[1][free]
    return splu(system.tocsc()).solve(right).astype(np.float32)


# ---------------------------------------------------------------- paint

def _raster(uv, triangles, size):
    q = uv[triangles] * size - .5
    low = np.maximum(np.ceil(q.min(1)).astype(int), 0)
    high = np.minimum(np.floor(q.max(1)).astype(int), size - 1)
    span = np.maximum(0, high - low + 1)
    total = np.r_[0, np.cumsum(span.prod(1))]
    face = np.full((size, size), -1, np.int32)
    for start in range(0, total[-1], 250_000):
        linear = np.arange(start, min(start + 250_000, total[-1]))
        ids = np.searchsorted(total[1:], linear, side="right")
        local = linear - total[ids]
        x = low[ids, 0] + local % span[ids, 0]
        y = low[ids, 1] + local // span[ids, 0]
        a, b, c = q[ids].transpose(1, 0, 2)
        v, w = b - a, c - a
        det = v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0]
        valid = abs(det) > 1e-10
        det = np.where(valid, det, 1.0)
        u = ((x - a[:, 0]) * w[:, 1] - (y - a[:, 1]) * w[:, 0]) / det
        t = (v[:, 0] * (y - a[:, 1]) - v[:, 1] * (x - a[:, 0])) / det
        yes = valid & (u >= -1e-7) & (t >= -1e-7) & (u + t <= 1 + 1e-7)
        face[y[yes], x[yes]] = ids[yes]
    return face


def repaint(atlas, uv, triangles, points, deltas, weld, bag, lid, mouth_rgb):
    """Lighten lid texels a blink stretches; paint the mouth bag a dark red. Returns new atlas."""
    from scipy.ndimage import gaussian_filter

    size = atlas.shape[0]
    face = _raster(uv, triangles, size)
    yy, xx = np.nonzero(face >= 0)
    f = face[yy, xx]
    lo = gaussian_filter(atlas, (6, 6, 0))
    detail = np.clip(atlas - lo, -18, 18)
    new, report = atlas.copy(), {}

    def area(x):
        return np.linalg.norm(np.cross(x[triangles[:, 1]] - x[triangles[:, 0]],
                                       x[triangles[:, 2]] - x[triangles[:, 0]]), axis=1)

    for side in ("l", "r") if lid else ():
        dv = deltas["eyes_closed_" + side][weld]
        ratio = area(points + dv) / np.maximum(area(points), 1e-12)
        moved = np.linalg.norm(dv[triangles].mean(1), axis=1)[f]
        skin = (moved > 4e-4) & (ratio[f] > 1.05) & (ratio[f] < 1.4)
        if skin.sum() < 20:
            continue
        cols = atlas[yy[skin], xx[skin]]
        lum = cols.mean(1)
        ref = np.median(cols[lum >= np.percentile(lum, 50)], 0)
        a = np.zeros(face.shape, np.float32)
        a[yy, xx] = _smooth(1.35, 3.2, ratio[f]) * .8
        a = gaussian_filter(a, 2.0) * (face >= 0)
        lift = np.maximum(np.clip(ref + .5 * detail, 0, 255), new)
        new = new * (1 - a[..., None]) + lift * a[..., None]
        report[side] = dict(lid_colour=ref.round(1).tolist(), texels=int((a > .05).sum()),
                            max_stretch=round(float(ratio.max()), 2))
    if mouth_rgb is not None and bag.any():
        share = bag[triangles].mean(1)
        depth = points[:, 2].max() - points[triangles, 2].mean(1)
        a = np.zeros(face.shape, np.float32)
        q = uv[triangles[f]] * size - .5                     # along the lips' edge, not triangle by triangle: that leaves teeth
        v, w, p = q[:, 1] - q[:, 0], q[:, 2] - q[:, 0], np.c_[xx, yy] - q[:, 0]
        det = v[:, 0] * w[:, 1] - v[:, 1] * w[:, 0]
        det = np.where(abs(det) > 1e-10, det, 1.0)
        s = (p[:, 0] * w[:, 1] - p[:, 1] * w[:, 0]) / det
        t = (v[:, 0] * p[:, 1] - v[:, 1] * p[:, 0]) / det
        inside = bag[triangles[f]].astype(float)
        a[yy, xx] = np.clip(((1 - s - t) * inside[:, 0] + s * inside[:, 1] + t * inside[:, 2]) * 3 - 1, 0, 1)
        a = gaussian_filter(a, 1.5) * (face >= 0)
        dz = np.zeros(face.shape, np.float32)
        dz[yy, xx] = depth[f]
        deep = np.clip((dz - np.percentile(depth[share > .9], 10)) / .015, 0, 1)[..., None]
        dark = np.clip(np.asarray(mouth_rgb, np.float32) * (1 - .45 * deep) + .35 * detail, 0, 255)
        new = new * (1 - a[..., None]) + dark * a[..., None]
        report["mouth"] = dict(colour=list(mouth_rgb), texels=int((a > .5).sum()))
    return new, report


# ---------------------------------------------------------------- the teeth check

def _first_hits(origins, direction, tri, max_t=.03):
    """The first triangle each ray meets within max_t, or -1. All rays run one way, so neighbours are
    asked together and only of the triangles that lie across their path."""
    v0 = tri[:, 0]
    e1, e2 = tri[:, 1] - v0, tri[:, 2] - v0
    p = np.cross(direction, e2)
    det = (e1 * p).sum(1)
    ok = np.abs(det) > 1e-14
    inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
    best = np.full(len(origins), -1)
    side = np.cross(direction, [0, 1., 0] if abs(direction[1]) < .9 else [1., 0, 0])
    side /= np.linalg.norm(side)
    frame = np.stack([side, np.cross(direction, side), direction], 1)
    at, corners = origins @ frame, tri @ frame
    low, high, slack = corners.min(1), corners.max(1), 1e-6
    cell = np.floor((at[:, :2] - at[:, :2].min(0)) / .004).astype(int)
    order = np.lexsort((cell[:, 0], cell[:, 1]))
    for s in range(0, len(order), 32):
        o = order[s:s + 32]
        a, b = at[o].min(0) - slack, at[o].max(0) + slack
        b[2] += max_t * np.linalg.norm(direction)
        near = np.flatnonzero(ok & (low <= b).all(1) & (high >= a).all(1))
        if not len(near):
            continue
        tv = origins[o, None, :] - v0[None, near]
        u = (tv * p[None, near]).sum(2) * inv[near]
        qv = np.cross(tv, e1[None, near])
        v = (qv * direction).sum(2) * inv[near]
        t = (qv * e2[None, near]).sum(2) * inv[near]
        t = np.where((u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-7) & (t < max_t), t, np.inf)
        i = t.argmin(1)
        best[o] = np.where(np.isfinite(t[np.arange(len(i)), i]), near[i], -1)
    return best


def check_poses(names):
    mouth = [n for n in names if any(k in n for k in ("lip", "mouth", "jaw", "chin", "cheek",
                                                       "dimpler"))]
    poses = {n: {n: 1.0} for n in mouth}
    smile = {"lip_corner_puller_l": 1, "lip_corner_puller_r": 1}
    for jaw in (.2, .4, .7):
        poses["smile+jaw%.1f" % jaw] = dict(smile, jaw_drop=jaw)
    poses["grin"] = dict(smile, upper_lip_raiser_l=.6, upper_lip_raiser_r=.6,
                         lower_lip_depressor_l=.5, lower_lip_depressor_r=.5, jaw_drop=.2)
    poses["press+smile"] = dict(smile, lip_pressor_l=1, lip_pressor_r=1)
    return {k: {n: w for n, w in v.items() if n in names} for k, v in poses.items()}


def teeth_check(points, triangles, outer, skin_deltas, teeth, rest_weight):
    """Tooth vertices in front of the outer skin (through a lip), over mouth poses and 3 views."""
    # Only the skin around the teeth can cover them: their box grown by 15 mm.
    every = np.concatenate([p for p, _ in teeth.values()])
    low, high = every.min(0) - .015, every.max(0) + .015
    near = ((points[triangles] > low) & (points[triangles] < high)).all(2).any(1)
    tri, out = triangles[near], outer[near]
    # Every second tooth vertex is plenty to find a lip pressed through.
    teeth = {k: (p[::2], {n: d[::2] for n, d in ds.items()}) for k, (p, ds) in teeth.items()}
    views = {"front": 0, "left": 35, "right": -35}
    result, total = {}, 0
    for pose, weights in check_poses(list(skin_deltas)).items():
        weights = dict(weights)
        if "rest_neutral" in skin_deltas:
            weights["rest_neutral"] = rest_weight
        skin = points + sum(skin_deltas[n] * w for n, w in weights.items())
        corners = skin[tri]
        normals = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        flagged = 0
        for p, tooth_deltas in teeth.values():
            q = p + sum(tooth_deltas[n] * w for n, w in weights.items() if n in tooth_deltas)
            hit_any = np.zeros(len(q), bool)
            for degrees in views.values():
                a = np.radians(degrees)
                view = np.array([np.sin(a), 0, np.cos(a)])
                i = _first_hits(q, -view, corners)
                ok = i >= 0
                bad = np.zeros(len(q), bool)
                bad[ok] = out[i[ok]] & (normals[i[ok]] @ view > 0)
                hit_any |= bad
            flagged += int(hit_any.sum())
        if flagged:
            result[pose] = flagged
        total += flagged
    worst = dict(sorted(result.items(), key=lambda kv: -kv[1])[:8])
    return dict(poses=len(check_poses(list(skin_deltas))), poses_with_pokes=len(result),
                poking_vertices=total, worst=worst)


# ---------------------------------------------------------------- the rig

def _load_shapes(path):
    with np.load(path, allow_pickle=False) as shapes:
        data = {k: shapes[k] for k in shapes.files}
    names = [str(n) for n in data["names"]]
    if data["delta"].shape != (len(names),) + data["base"].shape:
        raise ValueError("shapes.npz deltas do not match its names and base")
    data["names"] = names
    return data


def _gnm_env(gnm_root=None, cache_dir=None):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1", JAX_PLATFORMS="cpu")
    env.pop("PYTHONPATH", None)
    if gnm_root:
        root = Path(gnm_root).resolve(strict=True)
        if not (root / "gnm" / "shape" / "conversion" / "openxr").is_dir():
            raise ValueError("Expected a Google GNM checkout with gnm/shape/conversion/openxr")
        env["PYTHONPATH"] = str(root)
    if cache_dir:
        env["GNM_CACHE_DIR"] = str(Path(cache_dir).resolve())
    return env


def _bake(args, out):
    env = _gnm_env(args.gnm_root, args.cache_dir)
    worker = Path(__file__).with_name("face_rig_worker.py").resolve()
    rest = str(args.rest_head.resolve(strict=True)) if args.rest_head else "-"
    command = [args.python, "-P", str(worker), str(args.identity.resolve(strict=True)), rest,
               args.rest_key, str(out)]
    with (out / "bake.log").open("xb") as log:
        subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    return out / "shapes.npz", sha256_file(worker)


def build(character, shapes, settings, registration=None, placement=None, named=None):
    """Return (glb bytes, report). ``settings`` holds the command-line choices."""
    from PIL import Image

    raw = Path(character).read_bytes()
    notes = []
    doc, data = _read(raw, notes, "character")
    buf = bytearray(data)
    reg_doc, reg_buf = (_read(Path(registration).read_bytes(), notes, "registration")
                        if registration else (doc, data))
    world, reg_world = _world(doc), _world(reg_doc)
    names = shapes["names"]
    report = {"controls": len(names), "input_notes": notes}

    rest = shapes["rest"].astype(float)
    if placement is None:
        guesses = [i for n, i in _mesh_nodes(reg_doc).items() if "eye" in n.lower()]
        if not guesses:
            raise ValueError("No node named like 'eye' to start placement; pass --placement")
        _, eye_points = _points(reg_doc, reg_buf, guesses[0], reg_world)
        everything = np.vstack([_points(reg_doc, reg_buf, i, reg_world)[1]
                                for n, i in _mesh_nodes(reg_doc).items()
                                if not n.endswith("ink outline")])
        placement = solve_placement(rest, shapes, everything, eye_points)
    scale = np.asarray(placement["scale"], float)
    placed = place(rest, placement)
    report["placement"] = placement
    groups = {k: v for k, v in shapes.items() if k.startswith("g_")}
    groups["faces"] = shapes["faces"]
    roles = assign_roles(reg_doc, reg_buf, reg_world, placed, groups, named or {})
    report["parts"] = roles
    node = {n: i for n, i in _mesh_nodes(doc).items()}
    if any(r not in node for r in roles.values()):
        raise ValueError("The character and registration GLBs name different parts")

    gains = {"eyes_closed_l": settings["blink_gain"], "eyes_closed_r": settings["blink_gain"]}
    deltas = {n: shapes["delta"][k].astype(float) * scale * gains.get(n, 1)
              for k, n in enumerate(names)}
    relax = (shapes["neutral"].astype(float) - rest) * scale
    if np.abs(relax).max() > EPS:
        deltas["rest_neutral"] = relax
    controls = list(deltas)

    # Skin: GNM vertex per character vertex, deltas filled toward the neck.
    i_skin = node[roles["skin"]]
    skin_prim = _primitive(doc, i_skin)
    local, char_points = _points(doc, buf, i_skin, world)
    _, reg_points = _points(reg_doc, reg_buf, _mesh_nodes(reg_doc)[roles["skin"]], reg_world)
    if len(reg_points) != len(char_points):
        raise ValueError("The registration skin does not have the character's vertices")
    triangles = _faces(doc, buf, skin_prim).astype(int)
    gw, weld, floor, report["skin_match"] = match_skin(reg_points, char_points, triangles,
                                                       placed, groups, 0 if settings.get("sewn") else .025)
    pin = floor - .035
    skin_deltas, report["skin_fill"] = fill(gw, weld, char_points, triangles, deltas, pin,
                                                 bool(settings.get("sewn")),
                                                 (placed, np.asarray(groups["g_skin"])) if settings.get("whole_jaw") else None)
    rot = world[i_skin][:3, :3]
    inverse = np.linalg.inv(rot)

    # Paint first: replacing an image view rewrites the buffer layout.
    bag = np.isin(gw[weld], shapes["g_mouth_sock"]) & (gw[weld] >= 0)
    paint = not settings["no_lid_paint"] or not settings["no_mouth_paint"]
    material = doc["materials"][skin_prim["material"]] if "material" in skin_prim else {}
    texture = material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
    if paint and texture and "TEXCOORD_0" in skin_prim["attributes"]:
        image = doc["images"][doc["textures"][texture["index"]]["source"]]
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        with Image.open(BytesIO(bytes(buf[start:start + view["byteLength"]]))) as atlas:
            fmt = atlas.format
            pixels = np.asarray(atlas.convert("RGB"), np.float32)
        if pixels.shape[0] == pixels.shape[1]:
            uv = _acc(doc, buf, skin_prim["attributes"]["TEXCOORD_0"]).astype(float)
            new, report["paint"] = repaint(
                pixels, uv, triangles, char_points, skin_deltas, weld, bag,
                not settings["no_lid_paint"],
                None if settings["no_mouth_paint"] else settings["mouth_paint"])
            out = BytesIO()
            image_out = Image.fromarray(np.clip(new + .5, 0, 255).astype("u1"))
            if fmt == "PNG":
                image_out.save(out, "PNG")
            else:
                image_out.save(out, "JPEG", quality=92)
            buf = _replace_views(doc, buf, {image["bufferView"]: out.getvalue()})

    def local_deltas(d):
        return d @ inverse.T

    _set_targets(doc, buf, i_skin, {n: local_deltas(skin_deltas[n][weld]) for n in controls})
    hull = [c for c in doc["nodes"][i_skin].get("children", [])
            if doc["nodes"][c].get("name", "").endswith("| ink outline") and "mesh" in doc["nodes"][c]]
    report["outline"] = None
    welded_count = weld.max() + 1
    if hull and _acc(doc, buf, _primitive(doc, hull[0])["attributes"]["POSITION"]).shape[0] == welded_count:
        _set_targets(doc, buf, hull[0], {n: local_deltas(skin_deltas[n]) for n in controls})
        # Around the lips and eyes the pushed-out hull shows as dark bands once they move.
        near = np.zeros(len(rest), bool)
        for g in ("g_upper_lip", "g_lower_lip", "g_mouth_sock", "g_eye_sockets", "g_eyelid_shrinkwrap"):
            if g in shapes:
                near[shapes[g]] = True
        bad = (gw >= 0) & near[np.maximum(gw, 0)]
        adj = _adjacency(weld[triangles], welded_count)
        for _ in range(2):
            bad |= adj @ bad.astype(float) > 0
        hull_prim = _primitive(doc, hull[0])
        hull_tri = _faces(doc, buf, hull_prim).astype(int)
        keep = ~bad[hull_tri].any(1)
        _set_indices(doc, buf, hull_prim, hull_tri[keep])
        report["outline"] = dict(node=doc["nodes"][hull[0]]["name"], trimmed_triangles=int((~keep).sum()))

    # Mouth bag, then eye sockets, last in the skin's index list: a stenciling viewer shows teeth
    # only over the bag and eyes only over the sockets, so lips and lids always cover them.
    tri_g = gw[weld[triangles]]
    bag_tri = (tri_g >= 0).all(1) & np.isin(tri_g, shapes["g_mouth_sock"]).all(1)
    eye_tri = ((tri_g >= 0).all(1) & np.isin(tri_g, shapes.get("g_eye_sockets", [])).all(1)
               & ~bag_tri)
    _set_indices(doc, buf, skin_prim, np.vstack([triangles[~bag_tri & ~eye_tri],
                                                 triangles[bag_tri], triangles[eye_tri]]))
    first = int((~bag_tri & ~eye_tri).sum() * 3)
    masks = dict(mouth=dict(first=first, count=int(bag_tri.sum() * 3)),
                 eyes=dict(first=first + int(bag_tri.sum() * 3), count=int(eye_tri.sum() * 3)))

    # Teeth and tongue: nearest GNM vertex of the same part, set back and narrowed together.
    from scipy.spatial import cKDTree

    mouth_parts = [(r, g) for r, g in (("upper_teeth", "g_upper_teeth_and_gums"),
                                       ("lower_teeth", "g_lower_teeth_and_gums"),
                                       ("tongue", "g_tongue")) if r in roles and g in shapes]
    centre = placed[np.concatenate([shapes[g] for r, g in mouth_parts[:2]])].mean(0) if mouth_parts else None
    fit = np.array([settings["teeth_scale"], 1, settings["teeth_scale"]])
    teeth_for_check = {}
    for role, group in mouth_parts:
        i = node[roles[role]]
        loc, p = _points(doc, buf, i, world)
        _, j = cKDTree(placed[shapes[group]]).query(p)
        gv = shapes[group][j]
        moved = (p - centre) * fit + centre - [0, 0, settings["teeth_back_mm"] / 1e3]
        m = world[i]
        new_local = (moved - m[:3, 3]) @ np.linalg.inv(m[:3, :3]).T
        prim = _primitive(doc, i)
        prim["attributes"]["POSITION"] = append_accessor(doc, buf, new_local, "VEC3")
        part = {n: deltas[n][gv] * fit for n in controls}
        _set_targets(doc, buf, i, {n: v @ np.linalg.inv(m[:3, :3]).T for n, v in part.items()})
        if role != "tongue":
            teeth_for_check[role] = (moved, part)
        if not settings["keep_mouth_materials"]:
            front = moved[:, 2].max()
            shade = 1 - .7 * _smooth(*(TONGUE_SHADE_M if role == "tongue" else (0, .014)), front - moved[:, 2])
            if role == "tongue":
                colour = np.tile(MOUTH_COLOURS["tongue"], (len(moved), 1))
            else:
                edge = moved[moved[:, 2] > front - .003, 1]
                h = moved[:, 1] - edge.min() if role == "upper_teeth" else edge.max() - moved[:, 1]
                crown = settings.get("crown_mm", 8.5) / 1e3
                g = _smooth(crown, crown + .002, h)[:, None]
                colour = np.asarray(MOUTH_COLOURS["enamel"]) * (1 - g) + np.asarray(MOUTH_COLOURS["gum"]) * g
            prim["attributes"]["COLOR_0"] = append_accessor(doc, buf, colour * shade[:, None], "VEC3")
            mat = copy.deepcopy(doc["materials"][prim["material"]]) if "material" in prim else {}
            mat["name"] = "%s (face rig)" % roles[role]
            pbr = mat.setdefault("pbrMetallicRoughness", {})
            pbr.pop("baseColorTexture", None)
            pbr.update(baseColorFactor=[1, 1, 1, 1], metallicFactor=0,
                       roughnessFactor=.45 if role == "tongue" else .55)
            if "KHR_materials_specular" in mat.get("extensions", {}):
                mat["extensions"]["KHR_materials_specular"]["specularFactor"] = .25
            doc["materials"].append(mat)
            prim["material"] = len(doc["materials"]) - 1

    # Eyes: rotation morphs about each eye joint, in the placement's stretched space.
    i_eyes = node[roles["eyes"]]
    _, pe = _points(doc, buf, i_eyes, world)
    eyes = shapes["g_eyes"]
    _, j = cKDTree(placed[eyes]).query(pe)
    joints = {str(n): p for n, p in zip(shapes["joint_names"], shapes["joints"])}
    left_positive = float(place(joints["left_eye"][None], placement)[0, 0]) > float(
        place(joints["right_eye"][None], placement)[0, 0])
    middle = (place(joints["left_eye"][None], placement)[0, 0]
              + place(joints["right_eye"][None], placement)[0, 0]) / 2
    gaze = {}
    centres = {}
    across, updown = settings["gaze"]
    for side in ("l", "r"):
        sel = (pe[:, 0] > middle) == (left_positive == (side == "l"))
        joint = joints["left_eye" if side == "l" else "right_eye"]
        c = place(joint[None], placement)[0] + (pe[sel] - placed[eyes[j[sel]]]).mean(0)
        centres[side] = c.round(5).tolist()
        for look, axis, deg in (("left", (0, 1, 0), across), ("right", (0, 1, 0), -across),
                                ("up", (1, 0, 0), -updown), ("down", (1, 0, 0), updown)):
            t = np.zeros_like(pe)
            t[sel] = turned(((pe[sel] - c) / scale), _rotation(axis, deg)) * scale + c - pe[sel]
            gaze["eyes_look_%s_%s" % (look, side)] = t
    m = world[i_eyes][:3, :3]
    _set_targets(doc, buf, i_eyes, {n: v @ np.linalg.inv(m).T for n, v in gaze.items()})

    neck, head = (place(joints[k][None], placement)[0] for k in ("neck", "head"))
    # The page turns these with the head: parts centred above the head pivot (hair, not a
    # collar), plus the GNM parts. Ink outlines follow their parent node.
    head_parts = set(roles.values())
    for i, n in enumerate(doc["nodes"]):
        if "mesh" not in n or not n.get("name") or n["name"].endswith("ink outline"):
            continue
        ys = [(_acc(doc, buf, pr["attributes"]["POSITION"]) @ world[i][:3, :3].T + world[i][:3, 3])[:, 1]
              for pr in doc["meshes"][n["mesh"]]["primitives"]]
        if np.concatenate(ys).mean() > head[1] - .01:
            head_parts.add(n["name"])
    head_parts = sorted(head_parts)
    eye_mid = (np.asarray(centres["l"]) + np.asarray(centres["r"])) / 2
    doc.setdefault("extras", {})["rac_face_rig"] = dict(
        version=1, character=Path(character).stem, source_sha256=sha256(raw),
        controls="XR_ANDROID_face_tracking (GNM v4 OPENXR_HEAD names)"
        + (" + rest_neutral" if "rest_neutral" in deltas else ""),
        rest_label=settings["rest_label"], gains=gains,
        gaze_degrees=dict(horizontal=across, vertical=updown), eye_centres=centres,
        head_pivot=head.round(4).tolist(), neck_pivot=neck.round(4).tolist(),
        head_weights=dict(neck=[round(neck[1] - .085, 4), round(neck[1] + .015, 4)],
                          head=[round(neck[1] + .025, 4), round(head[1] + .024, 4)]),
        head_parts=head_parts,
        view_target=[round(float(eye_mid[0]), 4), round(float(eye_mid[1] - .026), 4),
                     round(float(eye_mid[2] + .003), 4)],
        mouth_mask=dict(node=roles["skin"], teeth=[roles[r] for r in ("upper_teeth", "lower_teeth")
                                                   if r in roles], **masks["mouth"]),
        eye_mask=dict(node=roles["skin"], eyes=[roles["eyes"]], **masks["eyes"]),
        teeth_fit=dict(back_mm=settings["teeth_back_mm"], scale_xz=settings["teeth_scale"]),
        note="Morph weight 1 = full control. Gaze rotates the eyeballs; GNM eyes_look shapes move the lids.")
    report.update(masks=masks, eye_centres=centres, head_parts=head_parts, targets=len(controls))

    if len(teeth_for_check) == 2:
        outer = ~bag[triangles].all(1)
        sk = {n: skin_deltas[n][weld] for n in controls}
        report["teeth_check"] = teeth_check(char_points, triangles, outer, sk, teeth_for_check, .75)
    doc["buffers"][0]["byteLength"] = len(buf)
    return write_glb(doc, buf), report


def sha256(raw):
    import hashlib

    return hashlib.sha256(raw).hexdigest()


def run(args: argparse.Namespace) -> dict:
    character = args.character.resolve(strict=True)
    out = args.output.resolve()
    if not args.shapes and not args.identity:
        raise ValueError("Give --identity (a GNM fit) or reuse a baked --shapes file")
    named = {}
    for item in args.node:
        role, _, name = item.partition("=")
        if role not in ROLES or not name:
            raise ValueError("--node takes ROLE=NAME with ROLE one of " + ", ".join(ROLES))
        named[role] = name
    placement = None
    if args.placement:
        placement = json.loads(args.placement.read_text(encoding="utf-8"))
        for key in ("scale", "source_origin", "target_origin"):
            if np.asarray(placement.get(key, []), float).shape != (3,):
                raise ValueError("Placement needs three-value scale, source_origin and target_origin")
    out.mkdir(parents=True, exist_ok=False)
    (out / ".rac-keep").write_text("Pending face review\n", encoding="utf-8")
    receipt = out / "face-rig.json"
    report = dict(character=str(character), character_sha256=sha256_file(character),
                  status="running", approved=False, output=str(out))
    write_json(receipt, report)
    try:
        if args.shapes:
            shapes_path = args.shapes.resolve(strict=True)
        else:
            shapes_path, report["worker_sha256"] = _bake(args, out)
            report["identity"] = str(args.identity.resolve())
            report["identity_sha256"] = sha256_file(args.identity)
            if args.rest_head:
                report["rest_head"] = [str(args.rest_head.resolve()), args.rest_key,
                                       sha256_file(args.rest_head)]
        report["shapes_sha256"] = sha256_file(shapes_path)
        settings = dict(blink_gain=args.blink_gain, gaze=tuple(args.gaze),
                        teeth_back_mm=args.teeth_back_mm, teeth_scale=args.teeth_scale, crown_mm=args.crown_mm,
                        keep_mouth_materials=args.keep_mouth_materials,
                        no_lid_paint=args.no_lid_paint, no_mouth_paint=args.no_mouth_paint,
                        mouth_paint=tuple(args.mouth_paint), rest_label=args.rest_label)
        if getattr(args, "sewn", False):
            settings["sewn"] = True
            if getattr(args, "whole_jaw", False):
                settings["whole_jaw"] = True
        report["settings"] = settings
        glb, built = build(character, _load_shapes(shapes_path), settings,
                           args.registration.resolve(strict=True) if args.registration else None,
                           placement, named)
        target = out / (character.stem + "-face.glb")
        target.write_bytes(glb)
        report.update(built, glb=str(target), sha256=sha256(glb), bytes=len(glb))
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        write_json(receipt, report)
        raise ValueError("Face rig failed (%s). See %s" % (exc, receipt)) from exc
    report["status"] = "pending_visual_review"
    report["next"] = "rac face-live %s" % report["glb"]
    write_json(receipt, report)
    return report


# ---------------------------------------------------------------- the live page

RELAY_PORT = 54777
"""UDP port on 127.0.0.1 where a game review's play session (-FaceLive) listens for the page's weights."""
RELAY_MAX_BYTES = 16384
# A refused request's body is read and dropped before the refusal, up to this much. Closing a socket with
# unread bytes makes Windows reset the connection, and the browser then loses the refusal itself.
REFUSED_DRAIN_BYTES = 1 << 20
TONGUE_CROP = 448
"""Largest face crop side the page sends for tongue tracking: raw RGB, GLR's own input size."""
TONGUE_OFF = ("Start rac face-live with --python <GNM interpreter> to read the tongue from the camera "
              "(docs/FACE_RIG.md). Until then, hold T.")


class TongueWorker:
    """GNM's landmark model in its own environment (face_tongue_worker.py), one face crop at a time."""

    def __init__(self, command, env):
        from collections import deque
        import threading

        self.state, self.reason, self.info = "starting", "", {}
        self.lock = threading.Lock()
        self.errors = deque(maxlen=40)
        self.proc = subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE)
        threading.Thread(target=self._drain, daemon=True).start()
        threading.Thread(target=self._wait_ready, daemon=True).start()

    def _drain(self):
        for line in self.proc.stderr:
            self.errors.append(line.decode("utf-8", "replace").rstrip())

    def _wait_ready(self):
        line = self.proc.stdout.readline()
        try:
            reply = json.loads(line)
        except ValueError:
            reply = {}
        if reply.get("ready"):
            self.info, self.state = reply, "ready"
        else:
            self._fail(reply.get("error") or "the GNM worker stopped")

    def _fail(self, reason):
        self.proc.poll()
        tail = [e for e in self.errors if e.strip() and "WARNING" not in e and not e.startswith("INFO")]
        self.reason = reason + (" (%s)" % tail[-1] if tail and tail[-1] not in reason else "")
        self.state = "failed"

    def status(self) -> dict:
        return {"state": self.state, "reason": self.reason, **self.info}

    def ask(self, header: dict, data: bytes):
        """The worker's JSON reply for one raw RGB crop, or None once it has stopped."""
        with self.lock:
            if self.state != "ready":
                return None
            try:
                self.proc.stdin.write(json.dumps({**header, "n": len(data)}).encode() + b"\n" + data)
                self.proc.stdin.flush()
                line = self.proc.stdout.readline()
            except OSError:
                line = b""
            if not line:
                self._fail("the GNM worker stopped")
                return None
            return json.loads(line)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)


def _crop_header(raw):
    """The page's X-Face-Crop header, checked: square side, crop [ox, oy, scale], MediaPipe box, time, mirror,
    sensitivity. The body is then exactly side x side x 3 bytes of RGB."""
    if not raw or len(raw) > 512:
        return None
    try:
        h = json.loads(raw)
        size = int(h["size"])
        crop = [float(v) for v in h["crop"]]
        box = [float(v) for v in h["box"]]
        out = {"size": size, "crop": crop, "box": box, "t": float(h.get("t", 0)),
               "mirror": bool(h.get("mirror", True)),
               "sensitivity": min(max(float(h.get("sensitivity", 1.0)), 0.25), 4.0)}
    except (ValueError, TypeError, KeyError):
        return None
    if (not 32 <= size <= TONGUE_CROP or len(crop) != 3 or len(box) != 4 or not all(np.isfinite(crop + box))
            or crop[2] <= 0 or box[2] <= box[0] or box[3] <= box[1]):
        return None
    return out


def page_files(page=None):
    vendor = (page or PAGE) / "node_modules"
    return {"/three/": vendor / "three", "/mediapipe/": vendor / "@mediapipe" / "tasks-vision"}


def resolve(path, glb, model, page=None):
    """The file a page URL serves, or None. Only the page, its two libraries, rig and model."""
    page = page or PAGE
    path = unquote(urlsplit(path).path)
    if path in ("/", "/index.html"):
        return page / "index.html"
    if path == "/live.js":
        return page / "live.js"
    if path == "/face.glb":
        return Path(glb)
    if path == "/model/face_landmarker.task":
        return Path(model)
    for prefix, root in page_files(page).items():
        prefix = "/vendor" + prefix
        if path.startswith(prefix):
            root = root.resolve()
            candidate = (root / path[len(prefix):]).resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                return candidate
    return None


TAKE = re.compile(r"(\d{8}-\d{6})/((?:side-by-side|webcam)\.(?:mp4|webm)|motion\.json)")
TAKE_MAX_BYTES = 1 << 30


def _handler(glb, model, page, relay=None, tongue=None, files=None, takes=None):
    """`files` (URL path -> file or bytes) is another live page's own list; the two libraries are always served."""
    import socket

    sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if relay else None

    class Handler(SimpleHTTPRequestHandler):
        def _json(self, payload, code=200):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return body

        def send_head(self):
            path = urlsplit(self.path).path
            if path == "/relay":
                if not relay:
                    self.send_error(404, "Not sending to Unreal")
                    return None
                return BytesIO(self._json({"port": relay}))
            if path == "/tongue":
                return BytesIO(self._json(tongue.status() if tongue else {"state": "off", "reason": TONGUE_OFF}))
            if files is None:
                target = resolve(self.path, glb, model, page)
            else:
                target = files.get(unquote(path))
                if isinstance(target, bytes):
                    return BytesIO(self._json(json.loads(target)))
                if target is None and path.startswith("/vendor/"):
                    target = resolve(self.path, glb, model, page)
            if target is None or not target.is_file():
                self.send_error(404, "Not part of the face page")
                return None
            data = target.open("rb")
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(target.suffix.lower(), "application/octet-stream"))
            self.send_header("Content-Length", str(target.stat().st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return data

        def do_POST(self):
            """/live: the page's weights, passed on unchanged to the play session's UDP port on this machine.
            /tongue: a raw RGB face crop for the GNM tongue tracker, answered with tongue weights.
            /take: one file of a recorded take, written to the `takes` folder.

            Only this page: a cross-site form cannot send application/json, application/octet-stream or a custom header
            without a CORS preflight, which this server never answers, and a browser's Origin must be this
            server's own."""
            length = int(self.headers.get("Content-Length") or 0)
            own = "http://%s" % self.headers.get("Host", "")
            kind = self.headers.get("Content-Type", "").split(";")[0]

            def refuse(code, message):
                if 0 < length <= REFUSED_DRAIN_BYTES:
                    self.rfile.read(length)
                else:
                    self.close_connection = True
                self.send_error(code, message)

            if urlsplit(self.path).path == "/tongue":
                header = _crop_header(self.headers.get("X-Face-Crop"))
                if (not tongue or kind != "application/octet-stream" or header is None
                        or self.headers.get("Origin", own) != own or length != header["size"] ** 2 * 3):
                    refuse(403, "Not a face page tongue crop")
                    return
                reply = tongue.ask(header, self.rfile.read(length))
                if reply is None:
                    self.wfile.write(self._json(tongue.status(), 503))
                    return
                self.wfile.write(self._json(reply))
                return
            if urlsplit(self.path).path == "/take":
                part = TAKE.fullmatch(self.headers.get("X-Take", ""))
                if (not takes or not part or kind != "application/octet-stream"
                        or self.headers.get("Origin", own) != own or not 0 < length <= TAKE_MAX_BYTES):
                    refuse(403, "Not a take from this page")
                    return
                folder = Path(takes) / part[1]
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "character.json").write_text(json.dumps({"glb": str(glb)}), encoding="utf-8")
                partial_file, left = folder / (part[2] + ".part"), length
                with partial_file.open("wb") as out:
                    while left:
                        block = self.rfile.read(min(left, 1 << 20))
                        if not block:
                            break
                        out.write(block)
                        left -= len(block)
                if left:
                    partial_file.unlink()
                    self.close_connection = True
                    return
                partial_file.replace(folder / part[2])
                self.wfile.write(self._json({"folder": str(folder), "file": part[2]}))
                return
            if (urlsplit(self.path).path != "/live" or not relay or kind != "application/json"
                    or self.headers.get("Origin", own) != own or not 0 < length <= RELAY_MAX_BYTES):
                refuse(403, "Not a face page relay")
                return
            body = self.rfile.read(length)
            try:
                json.loads(body)
            except ValueError:
                self.send_error(400, "Not JSON")
                return
            sender.sendto(body, ("127.0.0.1", relay))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    return Handler


def live(args: argparse.Namespace, serve=True) -> dict:
    glb = args.glb.resolve(strict=True)
    doc, _ = read_glb(glb.read_bytes())
    if "rac_face_rig" not in doc.get("extras", {}):
        raise ValueError("Not a face-rig GLB; build one with rac face-rig")
    model = args.model or (Path(os.environ["RAC_FACE_LANDMARKER"]) if os.environ.get(
        "RAC_FACE_LANDMARKER") else None)
    if model is None or not Path(model).is_file():
        raise ValueError("Give --model face_landmarker.task or set RAC_FACE_LANDMARKER "
                         "(MediaPipe Face Landmarker; see docs/FACE_RIG.md)")
    missing = [str(p) for p in page_files(PAGE).values() if not p.is_dir()]
    if missing:
        raise ValueError("Page libraries missing; run: npm ci --prefix scripts/face_live")
    url = "http://127.0.0.1:%d/index.html" % args.port
    report = dict(url=url, glb=str(glb), model=str(Path(model).resolve()),
                  model_sha256=sha256_file(model))
    relay = getattr(args, "unreal", None)
    if relay is not None:
        if not 1024 <= relay <= 65535:
            raise ValueError("--unreal takes a UDP port from 1024 to 65535")
        report["unreal_udp"] = "127.0.0.1:%d" % relay
    command, env, report["tongue"] = tongue_command(args)
    if not serve:
        return report
    tongue = TongueWorker(command, env) if command else None
    server = ThreadingHTTPServer(("127.0.0.1", args.port),
                                 partial(_handler(glb, Path(model).resolve(), PAGE, relay, tongue)))
    print(json.dumps(report, indent=2), flush=True)
    if not args.no_browser:
        import webbrowser

        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if tongue:
            tongue.close()
    return report
