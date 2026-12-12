"""Fold registered face and crosscut photographs across a bounded acquired board.

Coordinates are in mesh-local metres. No grain is drawn here. The long edges
use the margins of the face photograph. Its joint locations anchor both end cuts.
"""

import cv2
import numpy as np
from PIL import Image

from surface_atlas import unit


def _ramp(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def _photo(path, width_m, height_m, relief_m):
    """Use pores and short cuts for slope, without embossing a board's overall colour."""
    rgb = np.asarray(Image.open(path).convert("RGB"))
    h, w = rgb.shape[:2]
    if min(h, w) < 8 or max(w, h) > 8192:
        raise ValueError("Timber references must be between 8 and 8192 pixels per axis")
    dx, dy = width_m / w, height_m / h
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype("f") / 255

    def blur(sigma_m):
        sx, sy = np.clip([sigma_m / dx, sigma_m / dy], 0.4, 24)
        return cv2.GaussianBlur(gray, (0, 0), float(sx), sigmaY=float(sy))

    # Gradients are in metres per metre. Very broad stain is pigment, not a trench.
    fine, soft = blur(0.00026), blur(0.0022)
    contrast = fine - soft
    gy, gx = np.gradient(contrast * relief_m, dy, dx)
    pores = np.tanh(-8 * contrast + 1.8 * (np.median(soft) - soft))
    return rgb, cv2.merge((gx, gy, pores))


def prepare(timber, face_path, ends_path):
    """Validate the frame and monotone correspondences before allocating an atlas."""
    origin = np.asarray(timber["origin"], "f")
    frame = np.asarray([timber["along"], timber["across"]], "f")
    dims = np.asarray(timber["size_m"], "f")
    if (
        origin.shape != (3,)
        or not np.isfinite(origin).all()
        or frame.shape != (2, 3)
        or not np.allclose(frame @ frame.T, np.eye(2), atol=1e-5)
    ):
        raise ValueError("Timber needs a finite origin and orthonormal along and across vectors")
    if dims.shape != (3,) or not np.isfinite(dims).all() or np.any(dims <= 0):
        raise ValueError("Timber size_m must be three positive lengths")
    length, width, thickness = dims
    margin = float(timber["margin_m"])
    relief = float(timber["relief_m"])
    if not 0 < thickness <= margin < min(length, width) / 2 or not 0 < relief <= 0.005:
        raise ValueError("Timber margins must cover the edges and relief_m must be in (0, 0.005]")
    rough = np.asarray(timber["roughness"], "f")
    specular = float(timber["specular"])
    if rough.shape != (2,) or not 0 <= rough[0] < rough[1] <= 1 or not 0 <= specular <= 1:
        raise ValueError("Expected an increasing timber roughness range and specular in [0, 1]")
    full = width + 2 * margin
    joints = np.asarray([[margin / full, 0], *timber["joints"], [1 - margin / full, 1]], "f")
    if joints.ndim != 2 or joints.shape[1] != 2 or not np.all(np.diff(joints, axis=0) > 0):
        raise ValueError("Timber joint pairs must increase strictly within both photos")
    frame = np.vstack((frame, np.cross(*frame)))
    return dict(
        origin=origin,
        frame=frame,
        size=dims,
        margin=margin,
        joints=joints,
        rough=rough,
        specular=specular,
        face=_photo(face_path, length, full, relief),
        ends=_photo(ends_path, width, 2 * thickness, relief),
    )


def coordinates(job, local):
    """Smooth spatial registration across a bevel, independent of triangle shading splits."""
    length, width, thick = job["size"]
    margin = job["margin"]
    x, y, z = local.T
    edge = np.minimum(y, width - y)
    along = np.minimum(x, length - x)
    # Unroll only the two outer margins. A join should not climb over every dent.
    turn = min(thick * 0.46, width * 0.1)
    fold = np.sign(y - width * 0.5) * _ramp(1 - edge / turn)
    depth = np.clip(z, 0, thick)
    flat = (y + margin) / (width + 2 * margin)
    v = flat + fold * depth / (width + 2 * margin)
    # Keep the two end photos separate, leaving a little room at their common border.
    cut_u = np.interp(flat, *job["joints"].T).astype("f")
    cut_v = 0.015 + depth * (0.47 / thick) + 0.5 * (x > length / 2)
    bevel = thick * 0.20
    end = _ramp(0.5 + (np.minimum(np.minimum(depth, edge), bevel) - along) / bevel)
    return np.c_[x / length, v], np.c_[cut_u, cut_v], fold, end


def apply(job, pos, tangent, bitangent, blend, retain, color, normals, response, sample):
    """Restrict the bake to scoped texels. Leave the rest of the workbench to its own devices."""
    indices = np.flatnonzero(blend > 0)
    if not len(indices):
        raise ValueError("Timber scope misses every occupied texel")
    frame = job["frame"]
    lo, hi = job["rough"]
    end_count = 0
    for ix in np.array_split(indices, (len(indices) + 249999) // 250000):
        local = (pos[ix] - job["origin"]) @ frame.T
        uv, ends, fold, ew = coordinates(job, local)
        end_count += int((ew > 0.5).sum())
        face = sample(job["face"][0], uv).astype("f")
        cut = sample(job["ends"][0], ends).astype("f")
        rgb = face + (cut - face) * ew[:, None]
        front = sample(job["face"][1], uv)
        side = sample(job["ends"][1], ends)
        gx, gy, pore = front.T
        # Bend the transverse fibre slope round the long edge, then transition to
        # crosscut slopes on the two ends. Transform only after the two frames agree.
        dy = gy / np.sqrt(1 + fold * fold)
        gradient = (
            np.c_[gx, dy, dy * fold] * (1 - ew[:, None])
            + np.c_[np.zeros_like(ew), side[:, 0], side[:, 1]] * ew[:, None]
        ) @ frame
        slope = -np.c_[np.sum(gradient * tangent[ix], 1), np.sum(gradient * bitangent[ix], 1)]
        slope += normals[ix, :2] * retain
        slope *= 0.28 / np.maximum(0.28, np.linalg.norm(slope, axis=1, keepdims=True))
        target = unit(np.c_[slope, np.ones_like(ew)])
        rough = (hi + lo) * 0.5 + (hi - lo) * 0.5 * (pore + ew * (side[:, 2] - pore))
        pack = np.c_[rough, np.zeros_like(ew), np.full_like(ew, job["specular"])] * 255
        amount = blend[ix, None]
        color[ix, :3] += (rgb - color[ix, :3]) * amount
        normals[ix] = unit(normals[ix] + (target - normals[ix]) * amount)
        response[ix, 1:] += (pack - response[ix, 1:]) * amount
    return dict(texels=len(indices), end_texels=end_count, registered_joints=len(job["joints"]) - 2)
