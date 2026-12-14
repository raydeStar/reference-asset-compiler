"""Bake line-integral grain, highlight breakup and tangent-space normals into embedded maps."""

from io import BytesIO
import math

import cv2
import numpy as np
from numba import njit, prange
from PIL import Image
from scipy.ndimage import distance_transform_edt

from .flow import unit


@njit(cache=True)
def paint(uv, attrib, N):
    canvas = np.zeros((N, N, attrib.shape[-1]), np.float32)
    for f in range(len(uv)):
        a, b, c = uv[f, 0], uv[f, 1], uv[f, 2]
        x0 = max(0, math.ceil(min(a[0], b[0], c[0])))
        x1 = min(N, math.floor(max(a[0], b[0], c[0])) + 1)
        y0 = max(0, math.ceil(min(a[1], b[1], c[1])))
        y1 = min(N, math.floor(max(a[1], b[1], c[1])) + 1)
        u = b - a
        v = c - a
        det = u[0] * v[1] - u[1] * v[0]
        if abs(det) < 1e-10:
            continue
        for y in range(y0, y1):
            for x in range(x0, x1):
                w1 = ((x - a[0]) * v[1] - (y - a[1]) * v[0]) / det
                w2 = ((y - a[1]) * u[0] - (x - a[0]) * u[1]) / det
                w0 = 1.0 - w1 - w2
                if min(w0, w1, w2) < -1e-6:
                    continue
                for k in range(attrib.shape[-1]):
                    canvas[y, x, k] = (
                        w0 * attrib[f, 0, k] + w1 * attrib[f, 1, k] + w2 * attrib[f, 2, k]
                    )
    return canvas


@njit(cache=True, parallel=True, fastmath=True)
def comb(field, noise, shape, steps):
    """Integrate both ways along the grain. Stop at gaps and abrupt changes of direction."""
    H, W = field.shape[:2]
    a = np.zeros((H, W, 2), np.float32)
    for y in prange(H):
        for x in range(W):
            if not field[y, x, 2]:
                continue
            s = noise[y, x]
            k = shape[y, x]
            mass = 1.0
            vol = 1.0
            for sign in [-1, 1]:
                vx = field[y, x, 0] * sign
                vy = field[y, x, 1] * sign
                px = float(x)
                py = float(y)
                for i in range(1, steps + 1):
                    px += vx
                    py += vy
                    if px < 0 or py < 0 or px >= W - 1 or py >= H - 1:
                        break
                    xx = int(px + 0.5)
                    yy = int(py + 0.5)
                    nx = field[yy, xx, 0]
                    ny = field[yy, xx, 1]
                    if field[yy, xx, 2] == 0 or abs(vx * nx + vy * ny) < 0.8:
                        break
                    if vx * nx + vy * ny < 0:
                        nx = -nx
                        ny = -ny
                    vx = vx * 0.55 + nx * 0.45
                    vy = vy * 0.55 + ny * 0.45
                    fade = 1.0 - i / (steps + 1.0)
                    fx = int(px)
                    fy = int(py)
                    rx = px - fx
                    ry = py - fy
                    val = (noise[fy, fx] * (1 - rx) + noise[fy, fx + 1] * rx) * (1 - ry) + (
                        noise[fy + 1, fx] * (1 - rx) + noise[fy + 1, fx + 1] * rx
                    ) * ry
                    s += val * fade
                    mass += fade * fade
                    k += shape[yy, xx] * fade
                    vol += fade
            a[y, x, 0] = s / math.sqrt(mass)
            a[y, x, 1] = k / vol
    return a


def surface(key, geom, maps, src):
    N = int(geom["size"])
    values = np.concatenate(
        [
            geom["src"],
            maps["pixel"],
            maps["across"],
            maps["confidence"][:, :, None],
            maps["tan"][:, :, 3:],
            np.ones_like(maps["confidence"])[:, :, None],
        ],
        axis=2,
    )
    out = paint(
        geom["uv"][geom["t"]].astype("d") * N - 0.5, np.ascontiguousarray(values, dtype="f"), N
    )
    inside = out[:, :, -1] > 0.5
    if not inside.any():
        raise ValueError("No hair texels covered by these UVs")
    color = cv2.remap(
        src,
        out[:, :, :2] * np.array([src.shape[1], src.shape[0]], "f") - 0.5,
        None,
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )
    jac = unit(out[:, :, 2:4])
    across = unit(out[:, :, 4:6])
    confidence = np.clip(out[:, :, 6], 0, 1)
    field = np.ascontiguousarray(np.dstack([jac, inside]), dtype="f")
    rng = np.random.default_rng({"sweep": 984, "fringe": 985, "crown": 986}[key])
    noise = rng.standard_normal((N, N), dtype=np.float32)
    shape = cv2.GaussianBlur(noise, (0, 0), 1.75)
    if key == "crown":
        # A gentle deviation within each lock breaks up the perfectly parallel authored tiles.
        xx, yy = np.meshgrid(np.arange(N), np.arange(N))
        field[:, :, 0] = 0.037 * np.sin(xx * 0.031 + yy * 0.046) + 0.021 * np.sin(
            xx * 0.079 - yy * 0.085
        )
        field[:, :, 1] = -1.0
    res = comb(field, noise, shape, 32 if key != "fringe" else 28)

    def center(y):
        q = y[inside]
        return np.clip((y - q.mean()) / max(1e-8, q.std()), -2.8, 2.8)

    grain = center(res[:, :, 0])
    bundle = center(res[:, :, 1])
    # Slope of the same grain drives the highlight breakup and the micro-normal.
    height = grain + 0.52 * bundle
    dx, dy = (cv2.Sobel(height, cv2.CV_32F, i, j, ksize=3) for i, j in [(1, 0), (0, 1)])
    du = jac[:, :, 1]
    dv = -jac[:, :, 0]
    # Use the UV frame's orientation to match the slope to the world direction.
    slope = center(dx * du + dy * dv) * out[:, :, 7]
    slope[cv2.erode(inside.astype("uint8"), np.ones((3, 3), "uint8")) == 0] = 0
    ids = distance_transform_edt(~inside, return_distances=False, return_indices=True)

    # Quantise once, matching the half-precision intermediate of the reviewed finish.
    return dict(
        rgb=color,
        grain=grain.astype("f2"),
        bundle=bundle.astype("f2"),
        slope=slope.astype("f2"),
        across=across.astype("f2"),
        confidence=confidence.astype("f2"),
        ids=ids.astype("u2"),
        inside=inside,
    )


def bake(key, geom, src, cool):
    """Shade all four maps from a single field. Roughness and specular share G and A."""
    rgb = src["rgb"].astype("f")
    grain = src["grain"].astype("f")
    group = src["bundle"].astype("f")
    slope = src["slope"].astype("f")
    conf = src["confidence"].astype("f")
    across = src["across"].astype("f")
    tri = geom["t"]
    size = int(geom["size"])
    altitude = paint(
        geom["uv"][tri].astype("d") * size - 0.5, geom["p"][tri][:, :, 1:2].copy(), size
    )[:, :, 0]
    crown = np.clip((altitude - (0.074 if cool else 0.061)) / 0.065, 0.0, 1.0)
    crown = crown * crown * (3.0 - 2.0 * crown)
    # Fade relief at chart edges to avoid a hard stop in the highlight.
    margin = cv2.distanceTransform(src["inside"].astype("u1"), cv2.DIST_L2, 5)
    soften = 0.25 + 0.75 * np.minimum(1.0, margin / 6.0)
    grain *= soften
    group *= soften
    slope *= soften
    grid = src["ids"]
    fine = 0.76 + 0.24 * conf
    # Dark base tones carry the mass. Split the glints sparingly so the locks still read at a distance.
    high = np.maximum(0.81 * grain + 0.58 * group - 1.13, 0) ** 1.06
    response = (0.163 * grain + 0.087 * group + 0.095 * high) * fine
    if cool:
        tones = np.array([1.008, 1.006, 1.035], dtype="f")
        gleam = np.array([2, 2.8, 4.2], dtype="f")
        amount = 0.077
        baseR = 0.505
        strength = 0.695
        spec = 0.233
    else:
        tones = np.array([1.065, 1.036, 1.01], dtype="f")
        gleam = np.array([4.8, 2.6, 1.75], dtype="f")
        amount = 0.076
        baseR = 0.515
        strength = 0.69
        spec = 0.17
    if key == "crown":
        spec = 0.135

    rgb = rgb * tones * (1 + np.clip(response, -0.49, 0.8))[:, :, None] + high[:, :, None] * gleam
    normal = unit(
        np.dstack((across * slope[:, :, None] * amount * fine[:, :, None], np.ones_like(grain)))
    )
    rough = np.clip(
        baseR - 0.026 * grain - 0.018 * group - 0.021 * high + crown * (0.143 if cool else 0.185),
        0.36,
        0.80,
    )
    mr = np.zeros_like(rgb)
    mr[:, :, 0] = 255
    mr[:, :, 1] = rough * 255
    if key == "crown":
        rough = np.minimum(0.88, rough + 0.155 * crown)
        mr[:, :, 1] = rough * 255
    soft = 0.54 if cool else (0.8 if key == "crown" else 0.46)
    flow = np.dstack((across * 0.5 + 0.5, (0.85 + 0.15 * conf) * (1.0 - crown * soft)))
    mr = np.dstack([mr, (1.0 - crown * soft) * 255])

    def pack(v):
        values = np.clip(v, 0, 255).round().astype("u1")[grid[0], grid[1]]
        out = BytesIO()
        Image.fromarray(values).save(out, format="PNG", compress_level=3)
        return out.getvalue()

    maps = dict(
        base=pack(rgb),
        normal=pack(normal * 127.5 + 127.5),
        roughness=pack(mr),
        anisotropy=pack(flow * 255),
    )
    return maps, strength, spec
