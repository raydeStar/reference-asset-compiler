"""``rac live-finish``: make a rigged character's neck and expressions hold up when someone else moves them.

A head usually comes as its own mesh. Its neck then follows the head bone alone, so it stretches when the character
looks down and shows a step where it meets the chest. Expressions have faults of their own: lips that part when they
should touch, an open mouth in a V, an eyeball that comes through the lid. This works on any skinned GLB in metres
that faces +z. The face is the part the jaw moves, the neck is whatever skin touches it below the chin, and an
outline is a part whose name says so; nothing else has to be named. The input file is never changed.
"""

from __future__ import annotations

import argparse
import io
from pathlib import Path
import re

import numpy as np

from .body_live import bone_map
from .face_rig import _sparse
from .game_weight import compact
from .io import sha256_file
from .polish_glb import accessor, append_accessor, faces, read_glb, write_glb

JAW = ("jaw_drop", "jawOpen", "JawOpen", "jaw_open", "mouth-open", "mouthOpen", "aa", "A")
OUTLINE = re.compile(r"(^|[^a-z])(ink|outline)([^a-z]|$)", re.I)
EYE = re.compile(r"eye|limbal|iris|cornea|sclera", re.I)
NOT_EYE = re.compile(r"lash|lid|brow|occlusion|shadow|skin|socket", re.I)
# How much of the gap between the lips each shape should leave closed: 1 keeps them touching.
SEAL = {"lip_corner_puller": .7, "cheek_raiser": 1, "dimpler": 1, "lip_corner_depressor": 1, "lip_pressor": 1,
        "lip_tightener": 1, "lip_stretcher": .6, "cheek_puff": 1, "cheek_suck": 1, "nose_wrinkler": 1,
        "lid_tightener": 1, "lip_pucker": 1.25, "chin_raiser": 1, "jaw_sideways": 1.2, "mouth": 1, "jaw_thrust": 1,
        "mouthSmile": .7, "cheekSquint": 1, "mouthDimple": 1, "mouthFrown": 1, "mouthPress": 1, "mouthStretch": .6,
        "cheekPuff": 1, "noseSneer": 1, "eyeSquint": 1, "mouthPucker": 1.25, "jawLeft": 1.2, "jawRight": 1.2,
        "mouthLeft": 1, "mouthRight": 1, "jawForward": 1}
# `rac face-rig` shapes come from one GNM head; these are too strong or too weak on every face they are baked to.
GNM_STRENGTH = {"mouth_left": .5, "mouth_right": .5, "nose_wrinkler": .55, "inner_brow_raiser": 1.5,
                "outer_brow_raiser": 1.6, "lip_corner_depressor": 1.6, "cheek_puff": 1.15, "chin_raiser": .8}
REST = .75           # how much of `rest_neutral` the live pages hold
STEEP = .15          # a sound neck's bend and skin tone change by less than this per centimetre
PROUD = .002         # an eye this far in front of its lids is meant to be there; a lid poke is about 1 mm
LIGHT = .35          # the paint already shades a face; full light on top turns smiles muddy


def _step(x, a, b):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)


def _edges(tri):
    e = np.unique(np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1), axis=0)
    return e[e[:, 0] != e[:, 1]]


def _normals(points, tri):
    f = points[tri]
    n = np.cross(f[:, 1] - f[:, 0], f[:, 2] - f[:, 0])
    return _unit(np.stack([sum(np.bincount(tri[:, k], n[:, c], minlength=len(points)) for k in range(3))
                           for c in range(3)], 1))


def _smooth(v, edges, times):
    n = np.maximum(np.bincount(edges.ravel(), minlength=len(v)), 1)[:, None]
    for _ in range(times):
        total = np.zeros_like(v)
        np.add.at(total, edges[:, 0], v[edges[:, 1]])
        np.add.at(total, edges[:, 1], v[edges[:, 0]])
        v = .5 * v + .5 * total / n
    return v


def _texels(corners, shape, slack=1e-3):
    """Texels of one triangle (corners are x, y in texels): rows, columns, each corner's share. None if it has none."""
    h, w = shape
    x0, y0 = np.maximum(np.floor(corners.min(0)).astype(int) - 1, 0)
    x1, y1 = np.minimum(np.ceil(corners.max(0)).astype(int) + 2, [w, h])
    m = np.c_[corners[1] - corners[0], corners[2] - corners[0]]
    if x1 <= x0 or y1 <= y0 or abs(np.linalg.det(m)) < 1e-9:
        return None
    gx, gy = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1))
    a, b = np.linalg.inv(m) @ np.stack([gx.ravel() + .5 - corners[0, 0], gy.ravel() + .5 - corners[0, 1]])
    ok = (a >= -slack) & (b >= -slack) & (a + b <= 1 + slack)
    if not ok.any():
        return None
    return gy.ravel()[ok], gx.ravel()[ok], np.c_[1 - a - b, a, b][ok]


class _Part:
    """One primitive: its points, triangles and names."""

    def __init__(self, file, node, primitive):
        doc = file.doc
        self.file, self.node, self.q = file, node, primitive
        self.material = doc["materials"][primitive["material"]] if "material" in primitive else {}
        self.name = "%s | %s" % (node.get("name", ""), self.material.get("name", ""))
        named = doc["meshes"][node["mesh"]].get("extras", {}).get("targetNames", [])
        self.shapes = named if primitive.get("targets") else []
        self.p = file.read(primitive["attributes"]["POSITION"])
        self.F = faces(doc, file.data, primitive).astype(int)
        self.outline = bool(OUTLINE.search(node.get("name", "")) or OUTLINE.search(self.material.get("name", "")))

    def shape(self, name):
        return self.file.read(self.q["targets"][self.shapes.index(name)]["POSITION"])

    def texture(self):
        """Index of the colour picture, or None."""
        info = self.material.get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if (info is None or info.get("texCoord", 0) or info.get("extensions")
                or "TEXCOORD_0" not in self.q["attributes"]):
            return None
        t = self.file.doc["textures"][info["index"]]
        i = t.get("extensions", {}).get("EXT_texture_webp", t).get("source")
        return i if i is not None and "bufferView" in self.file.doc["images"][i] else None


class _File:
    def __init__(self, path):
        self.doc, data = read_glb(Path(path).read_bytes())
        self.data, self.pictures = bytearray(data), {}
        self.parts = [_Part(self, n, q) for n in self.doc["nodes"] if "mesh" in n and "skin" in n
                      for q in self.doc["meshes"][n["mesh"]]["primitives"] if q.get("mode", 4) == 4]
        if not self.parts:
            raise ValueError("This file has no mesh that follows a skeleton")

    def read(self, i):
        self.doc["buffers"][0]["byteLength"] = len(self.data)
        return accessor(self.doc, self.data, i).astype(float)

    def add(self, values, kind, component=5126, target=34962):
        return append_accessor(self.doc, self.data, values, kind, component, target)

    def picture(self, i):
        """Colour picture i as floats. Every part that shares it gets the same array, so edits add up."""
        from PIL import Image

        if i not in self.pictures:
            v = self.doc["bufferViews"][self.doc["images"][i]["bufferView"]]
            start = v.get("byteOffset", 0)
            image = Image.open(io.BytesIO(bytes(self.data[start:start + v["byteLength"]])))
            alpha = image.getchannel("A") if "A" in image.getbands() else None
            self.pictures[i] = [np.asarray(image.convert("RGB")).astype(np.float32), alpha, image.format]
        return self.pictures[i][0]

    def write(self, out):
        from PIL import Image

        for i, (colour, alpha, kind) in self.pictures.items():
            image, raw = Image.fromarray(colour.clip(0, 255).round().astype("u1")), io.BytesIO()
            if alpha is not None:
                image.putalpha(alpha)
            image.save(raw, kind, **({} if kind == "PNG" else {"quality": 95}))
            self.data.extend(b"\0" * (-len(self.data) % 4))
            self.doc["bufferViews"].append({"buffer": 0, "byteOffset": len(self.data), "byteLength": len(raw.getvalue())})
            self.data.extend(raw.getvalue())
            self.doc["images"][i]["bufferView"] = len(self.doc["bufferViews"]) - 1
        self.doc["buffers"][0]["byteLength"] = len(self.data)
        doc, data = compact(self.doc, bytes(self.data))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(write_glb(doc, bytes(data)))


def find_face(parts):
    """The part with the most face shapes, and its jaw shape. Teeth move further with the jaw, but do little else."""
    best = ((0, 0), None, None)
    for part in parts:
        jaw = next((n for n in JAW if n in part.shapes), None)
        if jaw and not part.outline:
            score = (len(part.shapes), int((np.abs(part.shape(jaw)).max(1) > 5e-4).sum()))
            if score[1] and score > best[0]:
                best = (score, part, jaw)
    return best[1:]


def skin_group(face, parts, chin):
    """The face and the skin joined to it: the same material, or touching it below the chin and going on downward."""
    from scipy.spatial import cKDTree

    material = face.q.get("material")
    group = [face] + [x for x in parts if x is not face and not x.outline and x.q.get("material") == material]
    points = np.concatenate([x.p for x in group])
    points = points[points[:, 1] < chin + .005]
    if not len(points):
        return group
    tree = cKDTree(points)
    joined = []
    for x in parts:
        if x.outline or any(x is y for y in group):
            continue
        touching = tree.query(x.p, distance_upper_bound=5e-4)[0] < 5e-4
        if touching.sum() >= 12 and x.p[:, 1].min() < x.p[touching, 1].min() - .01:
            joined.append(x)
    # A neck exported in two pieces (with and without shapes) comes along whole.
    known = {x.q.get("material") for x in joined}
    return group + [x for x in parts if not x.outline and x.q.get("material") in known]


class _Skeleton:
    def __init__(self, file, face, chosen=()):
        doc, skin = file.doc, file.doc["skins"][face.node["skin"]]
        by_name = {n.get("name"): i for i, n in enumerate(doc["nodes"])}
        given = {}
        for item in chosen:
            canonical, _, actual = item.partition("=")
            if actual not in by_name:
                raise ValueError("--bone %s: the file has no bone named %r" % (item, actual))
            given[canonical] = by_name[actual]
        bones = bone_map(doc, given)
        inverse = file.read(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
        self.index = {j: k for k, j in enumerate(skin["joints"])}
        self.at = {j: np.linalg.inv(m)[:3, 3] for j, m in zip(skin["joints"], inverse)}
        parent = {c: i for i, n in enumerate(doc["nodes"]) for c in n.get("children", [])}
        self.head = bones["head"]
        above, j = [], parent.get(self.head)
        while j in self.index:
            above.append(j)
            j = parent.get(j)
        if not above:
            raise ValueError("The head bone hangs from nothing in this skeleton")
        # From the head down to the bone called the neck; whatever that hangs from is the chest.
        n = above.index(bones["neck"]) + 1 if bones.get("neck") in above[:-1] else 0
        self.necks, self.chest = above[:n][::-1], above[n]
        self.count = len(skin["joints"])

    def weights(self, part):
        w = np.zeros((len(part.p), self.count))
        joints = part.file.read(part.q["attributes"]["JOINTS_0"]).astype(int)
        amount = part.file.read(part.q["attributes"]["WEIGHTS_0"])
        for k in range(4):
            np.add.at(w, (np.arange(len(w)), joints[:, k]), amount[:, k])
        return w

    def give(self, part, w):
        top = np.argsort(-w, 1)[:, :4]
        v = np.take_along_axis(w, top, 1)
        part.q["attributes"]["JOINTS_0"] = part.file.add(top, "VEC4", 5123)
        part.q["attributes"]["WEIGHTS_0"] = part.file.add(v / np.maximum(v.sum(1, keepdims=True), 1e-9), "VEC4")


def _bends(points, tri):
    """Every edge between two triangles, and the angle in degrees the surface turns there."""
    f = points[tri]
    n = _unit(np.cross(f[:, 1] - f[:, 0], f[:, 2] - f[:, 0]))
    e = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1)
    order = np.lexsort(e.T)
    e, of = e[order], np.tile(np.arange(len(tri)), 3)[order]
    same = (e[1:] == e[:-1]).all(1)
    return e[1:][same], np.degrees(np.arccos((n[of[1:][same]] * n[of[:-1][same]]).sum(1).clip(-1, 1)))


class _Surface:
    """Several parts as one surface: points that coincide, or nearly, are one."""

    def __init__(self, parts, join):
        from scipy.sparse import coo_matrix
        from scipy.sparse.csgraph import connected_components
        from scipy.spatial import cKDTree

        self.parts, self.start = parts, np.cumsum([0] + [len(x.p) for x in parts])
        points = np.concatenate([x.p for x in parts])
        unique, back = np.unique(np.round(points, 6), axis=0, return_inverse=True)
        pairs = cKDTree(unique).query_pairs(join, output_type="ndarray") if join else np.zeros((0, 2), int)
        one = coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(unique),) * 2)
        self.of = connected_components(one, directed=False)[1][back.ravel()]
        self.N = int(self.of.max()) + 1
        self.X = self.mean(points)
        self.F = self.of[np.concatenate([x.F + s for x, s in zip(parts, self.start)])]
        self.E = _edges(self.F)

    def mean(self, v):
        v = np.asarray(v, float)
        total = np.stack([np.bincount(self.of, v[:, k], minlength=self.N) for k in range(v.shape[1])], 1)
        return total / np.bincount(self.of, minlength=self.N)[:, None]

    def ids(self, k):
        return self.of[self.start[k]:self.start[k + 1]]


def finish_neck(file, face, skeleton, *, tone=True) -> dict:
    """One neck out of a head and a chest.

    A value is fixed on the head (above a line from under the chin to the base of the skull) and on the chest (below
    the collarbones) and spread evenly over the skin between, across the join. It is used three times: how far each
    point follows the head, what skin tone it has, and how smoothly the surface runs. Each of the three is measured
    first and left as it was when it is already sound: spreading a good neck evenly makes it worse."""
    from scipy.sparse import coo_matrix, diags
    from scipy.sparse.linalg import splu
    from scipy.spatial import cKDTree

    head, base = skeleton.at[skeleton.head], skeleton.at[(skeleton.necks or [skeleton.chest])[0]]
    unit = max(head[1] - base[1], .05)
    front = face.p[(face.p[:, 2] > head[2] + .6 * unit) & (np.abs(face.p[:, 0] - head[0]) < .012)]
    if not len(front):
        return {"skipped": "no chin found in front of the head bone; the character must face +z, in metres"}
    chin = front[:, 1].min()
    front = front[front[:, 1] < chin + .02][:, 2].max()
    group = skin_group(face, file.parts, chin)
    s = _Surface(group, 4e-4)
    X, was, N, E = s.X.copy(), s.X, s.N, s.E
    c = 1 / np.maximum(np.linalg.norm(X[E[:, 0]] - X[E[:, 1]], axis=1), 3e-4)
    A = coo_matrix((np.r_[c, c], (np.r_[E[:, 0], E[:, 1]], np.r_[E[:, 1], E[:, 0]])), shape=(N, N)).tocsr()
    total = np.maximum(np.asarray(A.sum(1)).ravel(), 1e-9)
    L, D = diags(total + 1e-9) - A, diags(1 / total) @ A
    # From just under the chin, rising to the skull at the back. The chin's own pad always goes with the head.
    above = X[:, 1] - (chin - .003 + .5 * (front - .014 - X[:, 2]).clip(0))
    bottom = max(base[1] - .75 * unit, X[:, 1].min() + .012)
    high, low = above > 0, X[:, 1] < bottom
    free = ~(high | low)
    if free.sum() < 20 or not low.any():
        return {"skipped": "no neck skin joined to the head was found below the chin"}
    solver = splu(L[free][:, free].tocsc())

    def between(v):
        v = np.asarray(v, float).copy()
        fixed = L[free][:, ~free]
        v[free] = np.stack([solver.solve(-(fixed @ v[~free][:, k])) for k in range(v.shape[1])], 1)
        return v

    def blur(v, reach):
        for _ in range(int((reach / np.median(1 / c)) ** 2 * 2) + 1):
            v = .5 * v + .5 * (D @ v)
        return v

    follow = between(high[:, None].astype(float))[:, 0].clip(0, 1)
    # The join is where two materials meet. A neck in one piece has none, and keeps its surface and normals.
    owner = np.zeros(N, int)
    for k, part in enumerate(group):
        owner[s.ids(k)] |= 1 if part.q.get("material") == face.q.get("material") else 2
    near = (owner == 3) & (X[:, 1] < chin + .01)
    # Only a join that bends more than the neck around it is a step. A good one is left exactly as it was modelled.
    edge, angle = _bends(X, s.F)
    beside = (above[edge] < -.003).all(1) & (X[edge, 1] > chin - .5 * unit).all(1) & ~near[edge].any(1)
    bend_join = float(np.median(angle[near[edge].all(1)])) if near[edge].all(1).any() else 0.
    bend_neck = float(np.median(angle[beside])) if beside.any() else 0.
    step = bend_join > max(2 * bend_neck, 3)
    rim = cKDTree(X[near]).query(X)[0] if step else np.full(N, 1.)
    band = (rim < .024) & (above < -.003)
    if band.any():
        bend = (L.T @ diags(1 / total) @ L).tocsr()
        X[band] = splu(bend[band][:, band].tocsc()).solve(-(bend[band][:, ~band] @ X[~band]))
    moved = X - was

    # Bend: spread from the collarbones to the jaw, over every neck bone there is.
    at = skeleton.index
    chain = [at[j] for j in skeleton.necks] + [at[skeleton.head]]
    w = s.mean(np.concatenate([skeleton.weights(x) for x in group]))
    w /= np.maximum(w.sum(1, keepdims=True), 1e-9)
    body = w.copy()
    body[:, at[skeleton.chest]] += body[:, chain].sum(1)
    body[:, chain] = 0
    source = body.copy()
    source[high] = 0
    source[high, at[skeleton.chest]] = 1
    spread = np.maximum(between(source), 0)
    spread /= np.maximum(spread.sum(1, keepdims=True), 1e-9)
    knots = {1: [0, 1], 2: [0, .5, 1], 3: [0, .3, .66, 1]}.get(len(chain), np.linspace(0, 1, len(chain) + 1))
    share = np.stack([np.interp(follow, knots, np.eye(len(knots))[k]) for k in range(len(knots))], 1)
    new = spread * share[:, :1]
    for k, j in enumerate(chain):
        new[:, j] += share[:, k + 1]
    new[low] = body[low]
    new[high] = np.eye(skeleton.count)[at[skeleton.head]]
    # Bones the head carries (a jaw, an ear) stay in charge of their own skin.
    carried = np.setdiff1d(np.arange(skeleton.count), [*chain, *np.where((body[low] > .01).any(0))[0], at[skeleton.chest]])
    own_bone = high & (w[:, carried].sum(1) > .02) if len(carried) else np.zeros(N, bool)
    new[own_bone] = w[own_bone]
    e = E[((X[E, 1] < chin + .05) & (X[E, 1] > chin - unit)).all(1)]
    before = w[:, chain] @ np.array(knots[1:])
    bend = np.abs(before[e[:, 0]] - before[e[:, 1]]) / np.maximum(np.linalg.norm(was[e[:, 0]] - was[e[:, 1]], axis=1), .002)
    bend = float(np.percentile(bend, 99.5)) / 100
    rebend = bend > STEEP or step
    report = {"parts": [x.name for x in group], "chin_height": round(float(chin), 4),
              "bend_from": round(float(bottom), 4), "neck_bones": len(chain) - 1, "points_between": int(free.sum()),
              "join_points": int(near.sum()),
              "join_bend_degrees": round(bend_join, 1), "neck_bend_degrees": round(bend_neck, 1), "join_reshaped": step,
              "bend_change_per_cm": round(bend, 3), "bend_spread": rebend,
              "join_moved_mm": round(float(np.linalg.norm(moved, axis=1).max() * 1e3), 2)}

    normals = [file.read(x.q["attributes"]["NORMAL"]) for x in group]
    own = _unit(s.mean(np.concatenate(normals)))
    facing = _normals(X, s.F)
    if (facing * own).sum(1).mean() < 0:
        facing = -facing
    k = (1 - _step(rim, .018, .028))[:, None]
    joined = _unit(own * (1 - k) + _unit(blur(facing, .003)) * k)
    if tone:
        report.update(_tone(file, s, X, joined, follow, high, low, chin, bottom, base, head, blur, between))
    _outline(file, s, X, moved, new if rebend else None, skeleton, facing, chin, front, report)
    for i, part in enumerate(group):
        g = s.ids(i)
        part.q["attributes"]["NORMAL"] = file.add(np.where(k[g] > 0, joined[g], normals[i]), "VEC3")
        part.p = part.p + moved[g]
        part.q["attributes"]["POSITION"] = file.add(part.p, "VEC3")
        if rebend:
            skeleton.give(part, new[g])
    return report


def _tone(file, s, X, normal, follow, high, low, chin, bottom, base, head, blur, between):
    """Skin tone running evenly from the jaw to the chest, with one soft shadow under the jaw."""
    from scipy.ndimage import distance_transform_edt

    images = [x.texture() for x in s.parts]
    if None in images:
        return {"tone_evened": False}
    uv, colour = [], []
    for part, i in zip(s.parts, images):
        T = file.picture(i)
        size = np.array([T.shape[1], T.shape[0]])
        t = file.read(part.q["attributes"]["TEXCOORD_0"]) * size
        uv.append(t)
        x, y = np.clip(t.astype(int), 0, size - 1).T
        colour.append(T[y, x])
    level = np.log(np.maximum(s.mean(np.concatenate(colour)), 4) / 255)
    seen = (normal[:, 2] > .35) & (np.abs(X[:, 0] - head[0]) < .05)
    jaw, chest = high & (X[:, 1] < chin + .07) & seen, low & (X[:, 1] > bottom - .07) & seen
    if jaw.sum() < 8 or chest.sum() < 8:
        return {"tone_evened": False}
    # Is there a step or a painted band to take out? Fine brushwork does not count.
    e = s.E[((normal[:, 2] > .2) & (X[:, 2] > base[2]) & ~high & ~low)[s.E].all(1)]
    band = blur(level, .006)
    change = np.abs(band[e[:, 0]] - band[e[:, 1]]).mean(1) / np.maximum(np.linalg.norm(X[e[:, 0]] - X[e[:, 1]], axis=1), .001)
    change = float(np.percentile(change, 98)) / 100 if len(e) else 0.
    report = {"tone_change_per_cm": round(change, 3), "tone_evened": change > STEEP}
    if change <= STEEP:
        return report
    fine, wide = blur(level, .0045), blur(level, .02)
    # Tones come from the jaw and the chest without their own painted shadow: the upper half of what is there.
    up, down = (np.percentile(level[k], 60, axis=0) for k in (jaw, chest))
    most = np.maximum(level, wide)
    ends = np.where(high[:, None], np.maximum(most, up - .12), np.maximum(most, down - .12))
    tone = between(blur(np.where((high | low)[:, None], ends, level), .012))
    shadow = _step(-normal[:, 1], .15, .8) * _step(1 - follow, 0, .3) * _step(follow, .3, .7)
    tone -= .08 * shadow[:, None]
    mix = _step(1 - follow, 0, .12) * _step(follow, 0, .35)
    mix[high | low] = 0
    mix = blur(mix[:, None], .005)[:, 0]
    keep = blur(np.where(X[:, 1] < base[1] - .008, .8, .3)[:, None], .006)[:, 0]
    before = {i: file.picture(i).copy() for i in set(images)}
    done = {i: np.zeros(T.shape[:2], bool) for i, T in before.items()}
    covered = {i: d.copy() for i, d in done.items()}
    # Paint projected from the front is shared with the back: the front is written last, so it wins.
    order = sorted((z, k, n) for k, part in enumerate(s.parts) for n, z in enumerate(part.p[part.F].mean(1)[:, 2]))
    for _, k, n in order:
        i, tri = images[k], s.parts[k].F[n]
        hit = _texels(uv[k][tri], done[i].shape)
        if hit is None:
            continue
        y, x, share = hit
        covered[i][y, x] = True
        g = s.ids(k)[tri]
        if not (mix[g] > 0).any():
            continue
        old = before[i][y, x]
        detail = (np.log(np.maximum(old, 4) / 255) - share @ fine[g]).clip(-.5, .5) * (share @ keep[g])[:, None]
        m = (share @ mix[g])[:, None].clip(0, 1)
        file.picture(i)[y, x] = old * (1 - m) + np.exp(share @ tone[g] + detail) * 255 * m
        done[i][y, x] = True
    for i in done:
        far, (iy, ix) = distance_transform_edt(~covered[i], return_indices=True)
        edge = ~covered[i] & (far < 10) & done[i][iy, ix]
        T = file.picture(i)
        T[edge] = T[iy[edge], ix[edge]]
    return {**report, "texels_toned": int(sum(d.sum() for d in done.values()))}


def _outline(file, s, X, moved, new, skeleton, facing, chin, front, report):
    """Ink follows the skin it is drawn round, and is left out of the hollow under the jaw, where it only scribbles."""
    from scipy.spatial import cKDTree

    group = s.parts
    outlines = [x for x in file.parts if x.outline and x.node["skin"] == group[0].node["skin"]]
    if not outlines:
        return
    others = [x for x in file.parts if not x.outline and not any(x is y for y in group)]
    count = int(s.start[-1])
    tree = cKDTree(np.concatenate([x.p for x in group] + [x.p for x in others]))
    hollow, depth = np.zeros(s.N, bool), np.zeros(s.N)
    look = np.where((X[:, 1] < chin + .075) & ((X[:, 2] < front - .02) | (X[:, 1] < chin)))[0]
    around = cKDTree(X)
    for v, js in zip(look, around.query_ball_point(X[look], .007)):
        depth[v] = ((X[js] - X[v]) @ facing[v]).mean()
    # Averaged over a finger's width, so that a coarse mesh does not turn a jaw line into dashes.
    hollow[look] = [depth[js].mean() > .00035 for js in around.query_ball_point(X[look], .012)]
    left_out = 0
    for part in outlines:
        j = tree.query(part.p)[1]
        mine = j < count
        if not mine.any():
            continue
        g = s.of[np.where(mine, j, 0)]
        gone = (hollow[g] & mine)[part.F].any(1)
        if gone.any() and not gone.all():
            left_out += int(gone.sum())
            part.F = part.F[~gone]
            part.q["indices"] = file.add(part.F.ravel(), "SCALAR", 5125, 34963)
        if new is not None:
            w = skeleton.weights(part)
            w[mine] = new[g[mine]]
            skeleton.give(part, w)
        part.p = part.p + moved[g] * mine[:, None]
        part.q["attributes"]["POSITION"] = file.add(part.p, "VEC3")
    report["outline_faces_left_out"] = left_out


def finish_face(file, face, jaw, *, painted=False, eyes="auto") -> dict:
    """Lips that should touch stay together, an open mouth is a U, and light follows the moving skin a little."""
    from scipy.spatial import cKDTree

    names, q = face.shapes, face.q
    s = _Surface([face], 0)
    of, N, P = s.of, s.N, s.X
    first = np.zeros(N, int)
    first[of] = np.arange(len(of))
    before = [file.read(t["POSITION"]) for t in q["targets"]]
    shape = {n: before[i][first].copy() for i, n in enumerate(names)}
    rest = P + (REST * shape["rest_neutral"] if "rest_neutral" in shape else 0)
    report = {"part": face.name, "jaw": jaw, "shapes": len(names)}

    # Which lip is which: the lower one goes with the jaw. Points of the two that face each other are pairs.
    drop = -shape[jaw][:, 1]
    lower = drop > .35 * drop.max()
    puckers = [shape[n] for n in names if re.fullmatch(r"lip_pucker_[lr]|mouthPucker|mouth-pursing", n)]
    pairs = np.zeros((0, 2), int)
    if puckers:
        mouth = np.linalg.norm(sum(puckers), axis=1) > .002
        lo, up = np.where(lower & mouth)[0], np.where(~lower & mouth)[0]
        if len(lo) and len(up):
            far, j = cKDTree(rest[lo]).query(rest[up])
            back, k = cKDTree(rest[up]).query(rest[lo])
            pairs = np.unique(np.r_[np.c_[up, lo[j]][far < .0022], np.c_[up[k], lo][back < .0022]], axis=0)
    report["lip_pairs"] = len(pairs)

    def ease(at, change, who, reach=.0035):
        """Changes at some points, eased out over the skin around them on the same lip."""
        out = np.zeros((N, 3))
        index, tree = np.where(who)[0], cKDTree(rest[at])
        for v, js in zip(index, tree.query_ball_point(rest[index], 3 * reach)):
            if js:
                w = np.exp(-((rest[at[js]] - rest[v]) ** 2).sum(1) / (2 * reach * reach))
                out[v] = w @ change[js] / max(w.sum(), 1e-9) * _step(w.max(), 0, .8)
        return out

    if len(pairs) >= 12:
        upper_, lower_ = pairs.T
        sealed = {}
        for n in names:
            fits = [k for k in SEAL if n == k or n.startswith(k + "_") or re.fullmatch(k + "(Left|Right)", n)]
            if not fits:
                continue
            amount = SEAL[max(fits, key=len)]
            gap = shape[n][upper_, 1] - shape[n][lower_, 1]
            if gap.max() * amount < 2e-4:
                continue
            wanted = gap - np.maximum(gap, 0) * amount
            for _ in range(6):
                close = np.maximum(shape[n][upper_, 1] - shape[n][lower_, 1] - wanted, 0)
                close = np.c_[0 * close, -close / 2, 0 * close]
                shape[n] += ease(upper_, close, ~lower) + ease(lower_, -close, lower)
            now = shape[n][upper_, 1] - shape[n][lower_, 1]
            sealed[n] = [round(float(gap.max() * 1e3), 2), round(float(now.max() * 1e3), 2)]
        report["lips_parted_mm"] = sealed
        # The lower lip's edge hangs in a U between the corners, not in a V.
        edge = np.unique(lower_)
        hang = rest[edge] + shape[jaw][edge]
        middle, half = (hang[:, 0].max() + hang[:, 0].min()) / 2, np.ptp(hang[:, 0]) / 2
        across, grid = (hang[:, 0] - middle) / half, np.linspace(-1, 1, 17)
        line = np.array([hang[np.abs(across - g) < .12, 1].min(initial=np.inf) for g in grid])
        ok = np.isfinite(line)
        top, bottom = (line[ok][0] + line[ok][-1]) / 2, line[ok].min()
        wanted = top + (bottom - top) * np.maximum(1 - np.abs(across) ** 2.6, 0) ** .7
        fix = np.minimum(wanted - np.interp(across, grid[ok], line[ok]), 0) * .75
        report["lower_lip_lowered_mm"] = round(float(-fix.min() * 1e3), 2)
        shape[jaw] += ease(edge, np.c_[0 * fix, fix, 0 * fix], lower, .005)
    if "rest_neutral" in shape:                                # a `rac face-rig` head
        for n in names:
            key = next((k for k in GNM_STRENGTH if re.fullmatch(k + "(_[lrtb])?", n)), None)
            if key:
                shape[n] *= GNM_STRENGTH[key]
        for n in names:
            if n.startswith("nose_wrinkler"):
                shape[n] = _smooth(shape[n], s.E, 8)
            side = re.fullmatch(r"lip_funneler_([lr])[tb]", n)
            if side and f"lip_pucker_{side[1]}" in shape:
                shape[n] = shape[n] * [1, .4, 1] + shape[f"lip_pucker_{side[1]}"] * [.2, .1, .12]
    if painted:
        report["paint_softened"] = _soften_paint(file, face, s, rest, shape, pairs)

    # Light: a share of how far each shape turns the skin.
    own = file.read(q["attributes"]["NORMAL"])
    still = _normals(P, s.F)
    sign = 1 if (still[of] * own).sum(1).mean() > 0 else -1
    change = []
    for i, n in enumerate(names):
        turned = np.zeros((N, 3))
        if np.linalg.norm(shape[n], axis=1).max() > .0012:
            turned = (_normals(P + shape[n], s.F) - still) * sign
            size = np.linalg.norm(turned, axis=1, keepdims=True)
            turned = LIGHT * _smooth(turned * np.minimum(1, .7 / np.maximum(size, 1e-9)), s.E, 3)
            turned[np.abs(turned).max(1) < .002] = 0
        after = shape[n][of]
        change.append(after - before[i])
        q["targets"][i] = {"POSITION": _sparse(file.doc, file.data, after),
                           "NORMAL": _sparse(file.doc, file.data, turned[of])}
    _ink_shapes(file, face, names, change)
    report["eyes"] = _tuck_eyes(file, face, rest[of], eyes)
    return report


def _ink_shapes(file, face, names, change):
    from scipy.spatial import cKDTree

    tree = cKDTree(face.p)
    for part in file.parts:
        if not part.outline or not part.shapes:
            continue
        far, j = tree.query(part.p)
        near = (far < .0025)[:, None]
        for n, c in zip(names, change):
            if n in part.shapes and np.abs(c).max() > 1e-6:
                target = part.q["targets"][part.shapes.index(n)]
                target["POSITION"] = _sparse(file.doc, file.data, file.read(target["POSITION"]) + c[j] * near)


def _soften_paint(file, face, s, rest, shape, pairs):
    """Smudges painted for a still face travel and turn grey as the skin moves: mouth corners, chin hollow, lids."""
    from scipy.ndimage import gaussian_filter

    i = face.texture()
    if i is None or len(pairs) < 12:
        return False
    T, of = file.picture(i), s.of
    h, w = T.shape[:2]
    uv = file.read(face.q["attributes"]["TEXCOORD_0"]) * [w, h]
    grain = w / 4096

    def spread(v):
        mask, value = np.zeros((h, w), np.float32), v[of]
        for tri in face.F[(value[face.F] > .01).any(1)]:
            hit = _texels(uv[tri], (h, w), .01)
            if hit:
                mask[hit[0], hit[1]] = hit[2] @ value[tri]
        return gaussian_filter(mask, 6 * grain)

    def around(good, reach):
        reach *= grain
        amount = gaussian_filter(good.astype(np.float32), reach)
        mean = np.stack([gaussian_filter(T[..., c] * good, reach) for c in range(3)], -1)
        return mean / np.maximum(amount, 1e-4)[..., None], amount

    def spot(at, inner, soft):
        return 1 - _step(np.linalg.norm(rest - at, axis=1), inner, inner + soft)

    up, lo = pairs.T
    corners = [rest[up[np.argmin(rest[up, 0])]], rest[up[np.argmax(rest[up, 0])]]]
    centre = rest[lo[np.argmin(np.abs(rest[lo, 0] - (corners[0][0] + corners[1][0]) / 2))]]
    lum = T.mean(2)
    usual = np.median(lum[lum > 40]) if (lum > 40).any() else 128
    where = spread(np.clip(sum(spot(c, .004, .004) for c in corners), 0, 1))
    near, amount = around(lum > .6 * usual, 38)
    dark = _step((near.mean(2) - lum) / np.maximum(near.mean(2), 1), .08, .35)
    T += (near - T) * (where * dark * .62 * _step(amount, .02, .1))[..., None]
    lips = np.isin(np.arange(s.N), pairs)
    where, lum = spread(spot(centre - [0, .0095, 0], .007, .008) * ~lips), T.mean(2)
    near, _ = around(lum > .75 * usual, 60)
    dark = _step((near.mean(2) - lum) / np.maximum(near.mean(2), 1), .05, .3)
    T += (near - T) * (where * dark * .15)[..., None]
    for n in shape:
        if re.fullmatch(r"eyes_closed_[lr]|eyeBlink(Left|Right)|eye-(left|right)-closure", n):
            lid = _smooth(_step(-shape[n][:, 1], .0006, .002)[:, None], s.E, 10)[:, 0]
            lum = T.mean(2)
            ink = gaussian_filter(((lum < .5 * usual) & (np.ptp(T, 2) < 52)).astype(np.float32), 5 * grain) > .04
            near, amount = around(~ink, 26)
            where = spread(np.clip(lid * 1.6, 0, 1)) * (1 - gaussian_filter(ink.astype(np.float32), 5 * grain))
            T += (near - T) * (where * .9 * _step(amount, .02, .15))[..., None]
    return True


def _finer(tri, streams, looks):
    """Every triangle becomes four. New points take the middle of an edge, and one end's bones."""
    corner = np.sort(np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]), 1)
    edge, back = np.unique(corner, axis=0, return_inverse=True)
    a, b, c = back.reshape(3, -1) + len(streams["POSITION"])
    i, j = edge.T
    x, y, z = tri.T

    def middle(v):
        return np.r_[v, (v[i].astype(float) + v[j]) / 2]

    streams = {k: np.r_[v, v[i]] if k.startswith(("JOINTS", "WEIGHTS")) else middle(v) for k, v in streams.items()}
    looks = [{k: middle(v) for k, v in t.items()} for t in looks]
    return np.r_[np.c_[x, a, c], np.c_[a, y, b], np.c_[c, b, z], np.c_[a, b, c]], streams, looks


def _cover(eye, eye_tri, skin, tri, cell=2e-4, poke=.004):
    """A function that keeps points behind the skin in front of one eye, or None if there is no skin there.

    An eyeball may come through a lid by up to `poke`. Skin further behind the front of the eye is socket lining."""
    from scipy.ndimage import distance_transform_edt, label, minimum_filter

    low, top = eye.min(0) - .006, eye.max(0) + .006
    shape = np.ceil((top - low)[:2] / cell).astype(int)

    def nearest(f):
        depth = np.full(shape, np.nan)
        for t in f:
            # Grid points sit on whole cells, texels at their middles: hence the half.
            hit = _texels(((t[:, :2] - low[:2]) / cell)[:, ::-1] + .5, tuple(shape), .02)
            if hit:
                depth[hit[0], hit[1]] = np.fmax(depth[hit[0], hit[1]], hit[2] @ t[:, 2])
        return depth

    f = skin[tri]
    over = ((f[..., :2].max(1) > low[:2]) & (f[..., :2].min(1) < top[:2])).all(1) & (f[..., 2].min(1) > low[2] - .01)
    depth, ball = nearest(f[over]), np.nan_to_num(nearest(eye[eye_tri]), nan=-9)
    depth[depth < ball - poke] = np.nan
    # What is left of the lining does not join the outer face without a step.
    known = np.where(np.isnan(depth), -9, depth)
    jump = np.zeros(depth.shape)
    for axis in (0, 1):
        d = np.abs(np.diff(known, axis=axis))
        pad = [(0, 0), (0, 0)]
        pad[axis] = (1, 0)
        jump = np.maximum(jump, np.pad(d, pad))
        pad[axis] = (0, 1)
        jump = np.maximum(jump, np.pad(d, pad))
    region = label(jump < 4e-4)[0]
    border = region[:, -1][region[:, -1] > 0]
    if not len(border):
        return None
    depth[region != np.bincount(border).argmax()] = np.nan
    hole = np.isnan(depth)
    if hole.all():
        return None
    limit = minimum_filter(np.where(hole, 9, depth), 11)
    far, (ix, iy) = distance_transform_edt(hole, return_indices=True)
    limit = np.where(hole, np.where(far < 14, limit[ix, iy] + far * cell * 1.2, 9), limit)

    def tuck(p):
        at = np.clip(((p[:, :2] - low[:2]) / cell).round().astype(int), 0, shape - 1)
        return np.c_[p[:, :2], np.minimum(p[:, 2], limit[at[:, 0], at[:, 1]] - .0009)]
    # How far the eye stands out over the skin it would go behind.
    proud = (ball - depth)[(ball > -9) & (ball > np.nan_to_num(depth, nan=9))]
    tuck.proud = float(np.percentile(proud, 95)) if len(proud) else 0.
    return tuck


def _tuck_eyes(file, face, skin, eyes="auto"):
    """An eyeball never comes through the skin round the eye, whichever way it looks. `skin`: the face at rest.

    An eye that stands well proud of its lids was built that way, and tucking it would eat into its whites: "auto"
    leaves that one alone."""
    if eyes == "keep":
        return []
    found = []
    for part in file.parts:
        name = part.material.get("name", "") + " " + part.node.get("name", "")
        if part is face or part.outline or not EYE.search(name) or NOT_EYE.search(name) or len(part.p) > 20000:
            continue
        q, tri = part.q, part.F
        streams = {k: file.read(i) for k, i in q["attributes"].items()}
        looks = [{k: file.read(i) for k, i in t.items()} for t in q.get("targets", [])]
        while len(streams["POSITION"]) < 4000:                 # fine enough to follow the lids closely
            tri, streams, looks = _finer(tri, streams, looks)
        eye = streams["POSITION"]
        result, worst = eye.copy(), 0.
        middle = (eye[:, 0].min() + eye[:, 0].max()) / 2
        sides = [eye[:, 0] < middle, eye[:, 0] >= middle] if np.ptp(eye[:, 0]) > .045 else [np.ones(len(eye), bool)]
        tucks = [_cover(eye[side], (np.cumsum(side) - 1)[tri[side[tri].all(1)]], skin, face.F) for side in sides]
        proud = max((t.proud for t in tucks if t), default=0)
        if eyes == "auto" and proud > PROUD:
            found.append({"part": part.name, "left_alone": "it stands %.1f mm proud of its lids, so it was built that "
                          "way; --eyes tuck forces it" % (proud * 1e3)})
            continue
        for side, tuck in zip(sides, tucks):
            if tuck is None:
                continue
            still = tuck(eye[side])
            worst = max(worst, float((eye[side] - still)[:, 2].max()))
            result[side] = still
            for t in looks:
                v = t["POSITION"]
                looking = np.abs(v[side]).sum(1, keepdims=True) > 1e-7
                v[side] = np.where(looking, tuck(eye[side] + v[side]) - still, 0)
        found.append({"part": part.name, "points": len(eye), "tucked_mm": round(worst * 1e3, 2),
                      "points_tucked": int(((eye - result)[:, 2] > 1e-5).sum())})
        streams["POSITION"] = result
        for k, v in streams.items():
            q["attributes"][k] = file.add(v, "VEC%d" % v.shape[1], 5123 if k.startswith("JOINTS") else 5126)
        q["indices"] = file.add(tri.ravel(), "SCALAR", 5125, 34963)
        for t, look in zip(q.get("targets", []), looks):
            t.update({k: _sparse(file.doc, file.data, v) for k, v in look.items()})
        part.p, part.F = result, tri
    return found


def run(args: argparse.Namespace) -> dict:
    source, out = args.glb.resolve(strict=True), args.out.resolve()
    if out == source:
        raise ValueError("--out would overwrite the character")
    file = _File(source)
    face, jaw = find_face(file.parts)
    if face is None:
        raise ValueError("No part of this file has a jaw shape (looked for %s). Run rac face-rig first" % ", ".join(JAW))
    height = max(x.p[:, 1].max() for x in file.parts)
    if not .3 < height < 4:
        raise ValueError("The character is %.2f units tall; this works in metres" % height)
    report = {"glb": str(source), "sha256": sha256_file(source), "out": str(out)}
    if not args.no_neck:
        report["neck"] = finish_neck(file, face, _Skeleton(file, face, args.bone), tone=not args.no_tone)
    if not args.no_face:
        report["face"] = finish_face(file, face, jaw, painted=args.painted, eyes=args.eyes)
    file.write(out)
    return {**report, "out_sha256": sha256_file(out)}


def add_cli(commands) -> None:
    p = commands.add_parser("live-finish", help="Make a rigged character's neck and expressions hold up in motion")
    p.add_argument("glb", type=Path, help="A rigged GLB with face shapes, such as body_live_export.py makes")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--painted", action="store_true",
                   help="A painted face: soften smudges at the mouth corners, chin and lids, which turn grey as they move")
    p.add_argument("--eyes", choices=("auto", "tuck", "keep"), default="auto",
                   help="auto: tuck an eyeball that pokes through a lid, leave one built to stand proud")
    p.add_argument("--no-tone", action="store_true", help="Leave the skin colour of the neck alone")
    p.add_argument("--no-neck", action="store_true")
    p.add_argument("--no-face", action="store_true")
    p.add_argument("--bone", action="append", default=[], metavar="PART=NAME", help="As for rac body-live")
