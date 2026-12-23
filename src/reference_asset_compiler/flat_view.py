"""Unlit straight-on pictures of a GLB, drawn in NumPy: what the paint itself looks like, with no light on it.

`rac match-artwork` compares a character with the drawing it was made from. That comparison needs the model and the
drawing in the same frame, and has to run anywhere, so nothing here needs Blender, an engine or a graphics card.

World axes are the pipeline's: x to the character's left, y away from the viewer, z up. glTF's (x, y up, z toward the
viewer) is converted on the way in and out.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np

from .polish_glb import accessor, faces
from .view_projection import VIEW_AXES

TO_WORLD = np.array([[1.0, 0, 0], [0, 0, -1.0], [0, 1.0, 0]])      # glTF -> x, y (away), z (up)


@dataclass
class Part:
    """One glTF primitive in world axes."""
    mesh: str
    material: str
    primitive: dict
    mesh_index: int
    points: np.ndarray
    normals: np.ndarray
    uv: np.ndarray | None
    triangles: np.ndarray
    to_world: np.ndarray                      # 4x4, glTF local -> world axes
    colour: np.ndarray | None = None          # per-vertex linear RGB
    morphs: dict[str, int] = field(default_factory=dict)


def node_matrices(doc) -> dict[int, np.ndarray]:
    """World matrix of every node of the first scene."""
    def local(node):
        if "matrix" in node:
            return np.array(node["matrix"], float).reshape(4, 4).T
        m = np.eye(4)
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        m[:3, :3] = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                              [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                              [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m[:3, :3] *= np.array(node.get("scale", [1, 1, 1]), float)
        m[:3, 3] = node.get("translation", [0, 0, 0])
        return m

    out: dict[int, np.ndarray] = {}
    stack = [(i, np.eye(4)) for i in doc["scenes"][doc.get("scene", 0)]["nodes"]]
    while stack:
        i, parent = stack.pop()
        out[i] = parent @ local(doc["nodes"][i])
        stack += [(c, out[i]) for c in doc["nodes"][i].get("children", [])]
    return out


def vertex_normals(points, triangles) -> np.ndarray:
    n = np.zeros_like(points)
    c = np.cross(points[triangles[:, 1]] - points[triangles[:, 0]], points[triangles[:, 2]] - points[triangles[:, 0]])
    for k in range(3):
        np.add.at(n, triangles[:, k], c)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-20)


def load_parts(doc, binary) -> list[Part]:
    """Every triangle primitive placed in the scene. A mesh placed twice is refused: one edit cannot fit both."""
    axes = np.eye(4)
    axes[:3, :3] = TO_WORLD
    placed: dict[int, np.ndarray] = {}
    for i, matrix in node_matrices(doc).items():
        node = doc["nodes"][i]
        if "mesh" not in node:
            continue
        if node["mesh"] in placed:
            raise ValueError(f"Mesh {doc['meshes'][node['mesh']].get('name')!r} is placed more than once")
        # A skinned mesh stands where its bind pose puts it; its node's own matrix is ignored by glTF.
        placed[node["mesh"]] = axes if "skin" in node else axes @ matrix
    parts = []
    for index, matrix in sorted(placed.items()):
        mesh = doc["meshes"][index]
        for p in mesh["primitives"]:
            a = p["attributes"]
            tri = faces(doc, binary, p).astype(np.int64)
            pts = accessor(doc, binary, a["POSITION"]).astype(float) @ matrix[:3, :3].T + matrix[:3, 3]
            if "NORMAL" in a:
                nrm = accessor(doc, binary, a["NORMAL"]).astype(float) @ np.linalg.inv(matrix[:3, :3])
                nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-20)
            else:
                nrm = vertex_normals(pts, tri)
            names = mesh.get("extras", {}).get("targetNames") or [str(k) for k in range(len(p.get("targets", [])))]
            parts.append(Part(
                mesh=mesh.get("name", str(index)), mesh_index=index, primitive=p, points=pts, normals=nrm,
                material=doc["materials"][p["material"]].get("name", str(p["material"])) if "material" in p else "",
                uv=accessor(doc, binary, a["TEXCOORD_0"]).astype(float) if "TEXCOORD_0" in a else None,
                triangles=tri, to_world=matrix,
                colour=accessor(doc, binary, a["COLOR_0"])[:, :3].astype(float) if "COLOR_0" in a else None,
                morphs={n: k for k, n in enumerate(names[:len(p.get("targets", []))])}))
    if not parts:
        raise ValueError("The GLB places no mesh in its scene")
    return parts


def posed(doc, binary, part: Part, expression: dict[str, float]) -> np.ndarray:
    """The part's points with some of its face shapes on."""
    delta = np.zeros_like(part.points)
    for name, value in expression.items():
        if name in part.morphs and value:
            target = part.primitive["targets"][part.morphs[name]]
            if "POSITION" in target:
                delta += value * accessor(doc, binary, target["POSITION"])
    return part.points + delta @ part.to_world[:3, :3].T


def rasterize(px, depth, triangles, shape, batch=4_000_000, edge=1e-3):
    """Nearest triangle and its barycentric weights at each pixel centre. Returns (triangle or -1, (h, w, 3), depth)."""
    h, w = shape
    ids = np.full(h * w, -1, np.int64)
    bary = np.zeros((h * w, 3), np.float32)
    near = np.full(h * w, np.inf)
    a, b, c = (px[triangles[:, k]] for k in range(3))
    lo = np.maximum(np.floor(np.minimum(np.minimum(a, b), c) - 0.5).astype(np.int64), 0)
    hi = np.minimum(np.ceil(np.maximum(np.maximum(a, b), c) - 0.5).astype(np.int64), [w - 1, h - 1])
    den = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])
    live = np.flatnonzero((np.abs(den) > 1e-12) & (lo <= hi).all(1))
    span = hi[live] - lo[live] + 1
    total = np.cumsum(span[:, 0] * span[:, 1])
    start = 0
    while start < len(live):
        base = total[start - 1] if start else 0
        stop = max(int(np.searchsorted(total, base + batch, side="right")), start + 1)
        t, s = live[start:stop], span[start:stop]
        count = s[:, 0] * s[:, 1]
        which = np.repeat(np.arange(len(t)), count)
        n = np.arange(count.sum()) - np.repeat(np.cumsum(count) - count, count)
        x, y = lo[t][which, 0] + n % s[which, 0], lo[t][which, 1] + n // s[which, 0]
        t = t[which]
        dx, dy = x + 0.5 - a[t, 0], y + 0.5 - a[t, 1]
        w1 = (dx * (c[t, 1] - a[t, 1]) - (c[t, 0] - a[t, 0]) * dy) / den[t]
        w2 = ((b[t, 0] - a[t, 0]) * dy - dx * (b[t, 1] - a[t, 1])) / den[t]
        w0 = 1 - w1 - w2
        inside = (w0 >= -edge) & (w1 >= -edge) & (w2 >= -edge)
        t, weights, cell = t[inside], np.c_[w0, w1, w2][inside], (y * w + x)[inside]
        z = (weights * depth[triangles[t]]).sum(1)
        np.minimum.at(near, cell, z)
        won = z == near[cell]
        ids[cell[won]], bary[cell[won]] = t[won], weights[won]
        start = stop
    return ids.reshape(h, w), bary.reshape(h, w, 3), near.reshape(h, w)


def image_of(doc, binary, texture_info):
    """An embedded texture as float sRGB(A) 0..1."""
    from PIL import Image
    source = doc["images"][doc["textures"][texture_info["index"]]["source"]]
    view = doc["bufferViews"][source["bufferView"]]
    start = view.get("byteOffset", 0)
    picture = Image.open(io.BytesIO(bytes(binary[start:start + view["byteLength"]])))
    return np.asarray(picture.convert("RGBA" if "A" in picture.getbands() else "RGB"), np.float32) / 255


def texture_at(picture, uv) -> np.ndarray:
    """Bilinear, repeating, glTF's v down."""
    h, w = picture.shape[:2]
    x, y = (uv[:, 0] % 1) * w - 0.5, (uv[:, 1] % 1) * h - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[:, None], (y - y0)[:, None]
    x1, y1, x0, y0 = (x0 + 1) % w, (y0 + 1) % h, x0 % w, y0 % h
    return ((picture[y0, x0] * (1 - fx) + picture[y0, x1] * fx) * (1 - fy)
            + (picture[y1, x0] * (1 - fx) + picture[y1, x1] * fx) * fy)


@dataclass
class Frame:
    """A straight-on camera: `centre` (across, height) in metres at the middle of a w x h picture."""
    centre: tuple[float, float]
    metres_tall: float
    size: tuple[int, int]                    # w, h

    @property
    def scale(self):
        return self.size[1] / self.metres_tall

    def pixels(self, plane):
        return (plane - [self.centre[0], -self.centre[1]]) * self.scale + [self.size[0] / 2, self.size[1] / 2]


def plane_of(points, view: str) -> np.ndarray:
    ax, ay, _ = VIEW_AXES[view]
    return np.stack([points @ ax, points @ ay], 1)


class Model:
    """A GLB ready to be drawn: its parts and the textures and factors they show."""

    def __init__(self, doc, binary, samples=2):
        from .paint_match import linear_to_srgb, srgb_to_linear
        self.doc, self.binary, self.samples = doc, binary, samples
        self.parts = load_parts(doc, binary)
        self._srgb, self._linear = linear_to_srgb, srgb_to_linear
        self._pictures: dict[int, np.ndarray] = {}

    def material(self, part: Part) -> dict:
        return self.doc["materials"][part.primitive["material"]] if "material" in part.primitive else {}

    def picture(self, part: Part):
        info = self.material(part).get("pbrMetallicRoughness", {}).get("baseColorTexture")
        if info is None:
            return None
        if info["index"] not in self._pictures:
            self._pictures[info["index"]] = image_of(self.doc, self.binary, info)
        return self._pictures[info["index"]]

    def draw(self, view: str, frame: Frame, expression=None, background=(0.80, 0.81, 0.80)):
        """Returns (picture 0..1, which part shows at each pixel or -1)."""
        s = self.samples
        w, h = frame.size[0] * s, frame.size[1] * s
        big = Frame(frame.centre, frame.metres_tall, (w, h))
        look = VIEW_AXES[view][2]
        near = np.full((h, w), np.inf)
        shown = np.full((h, w), -1)
        out = np.tile(np.asarray(background, float), (h, w, 1))
        for number, part in enumerate(self.parts):
            material = self.material(part)
            if material.get("alphaMode") == "BLEND":
                continue                      # eyelash and wetness overlays: not paint, and never the outline
            pts = posed(self.doc, self.binary, part, expression) if expression else part.points
            tri = part.triangles
            if not material.get("doubleSided"):
                p = big.pixels(plane_of(pts, view))
                turn = np.cross(pts[tri[:, 1]] - pts[tri[:, 0]], pts[tri[:, 2]] - pts[tri[:, 0]]) @ look
                if np.linalg.det(part.to_world[:3, :3]) < 0:
                    turn = -turn
                tri = tri[turn < 0]
                if not len(tri):
                    continue
            p = big.pixels(plane_of(pts, view))
            ids, bary, depth = rasterize(p, pts @ look, tri, (h, w))
            hit = (ids >= 0) & (depth < near)
            corner, weight = tri[ids[hit]], bary[hit][..., None]
            pbr = material.get("pbrMetallicRoughness", {})
            colour = np.tile(np.asarray(pbr.get("baseColorFactor", [1, 1, 1, 1])[:3], float), (len(corner), 1))
            solid = np.ones(len(corner), bool)
            picture = self.picture(part)
            if picture is not None and part.uv is not None:
                texel = texture_at(picture, (part.uv[corner] * weight).sum(1))
                colour *= self._linear(texel[:, :3])
                if material.get("alphaMode") == "MASK" and texel.shape[1] == 4:
                    solid = texel[:, 3] >= material.get("alphaCutoff", 0.5)
            if part.colour is not None:
                colour *= (part.colour[corner] * weight).sum(1)
            y, x = np.nonzero(hit)
            y, x = y[solid], x[solid]
            out[y, x], near[y, x], shown[y, x] = self._srgb(colour[solid]), depth[y, x], number
        out = out.reshape(frame.size[1], s, frame.size[0], s, 3).mean((1, 3))
        return out, shown[::s, ::s]

    def frame(self, view: str, size, pad=1.06, box=None) -> Frame:
        """A frame round the whole model, or round `box` (across0, height0, across1, height1)."""
        if box is None:
            p = np.concatenate([plane_of(q.points, view) for q in self.parts])
            lo, hi = p.min(0), p.max(0)
            box = (lo[0], -hi[1], hi[0], -lo[1])
        tall = max(box[3] - box[1], (box[2] - box[0]) * size[1] / size[0]) * pad
        return Frame(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), tall, size)
