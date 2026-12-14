"""Choose sparse tapered accents near the outline, with clearance from other portrait surfaces."""

import subprocess
from pathlib import Path

import cv2
import numpy as np
from scipy.spatial import cKDTree
from scipy.ndimage import gaussian_filter1d

from .flow import unit, dot


def wisps(dest, blender, keys, skin, hair, cool):
    """Rank the traced curves in three views and taper the best into two-strip filaments."""
    subprocess.run(
        [
            blender,
            "--background",
            "--factory-startup",
            "--offline-mode",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            Path(__file__).with_name("trace.py"),
            "--",
            dest,
            *keys,
        ],
        check=True,
    )
    rng = np.random.default_rng(8291 if cool else 2593)
    tree = cKDTree(np.vstack(skin))
    rasters = []
    for i, j in [(0, 1), (2, 1), (0, 2)]:
        mask = np.zeros((896, 896), "u1")
        for p, t in hair:
            xy = np.rint(p[:, [i, j]] * 2560 + 448).astype("i4")
            for row in xy[t]:
                cv2.fillConvexPoly(mask, row, 255)
        rasters.append((i, j, cv2.distanceTransform(mask, cv2.DIST_L2, 5)))
    u = np.linspace(0, 1, 17)[:, None]
    seeds = []
    complete = []
    info = []
    for key in keys:
        with np.load(dest / (key + "-paths.npz")) as archive:
            f = dict(archive)
        if not len(f["lines"]):
            continue
        p = f["lines"][:, :, :3]
        normals = unit(f["lines"][:, :, 3:])
        gap = tree.query(p, workers=4)[0]
        length = np.linalg.norm(np.diff(p, axis=1), axis=-1).sum(axis=1)
        outward = unit(p[:, 8] - [0.0, 0.03, 0.0])
        score = dot(outward, normals[:, 8]).ravel()
        visibility = np.zeros(len(p))
        for i, j, mask in rasters:
            xy = np.rint(p[:, 8, [i, j]] * 2560 + 448).astype("i4")
            if np.min(xy) < 0 or np.max(xy) >= len(mask):
                raise ValueError("Traced hair is outside the head-centred portrait bounds")
            proximity = mask[xy[:, 1], xy[:, 0]]
            visibility += np.exp(-proximity / 13.0)
        bends = (
            dot(unit(np.diff(p, axis=1)[:, 1:]), unit(np.diff(p, axis=1)[:, :-1]))
            .min(axis=1)
            .ravel()
        )
        # Distances are to sampled portrait vertices, an advisory check only.
        legit = (gap.min(1) > 0.0045) & (score > 0.45) & (length > 0.023) & (bends > 0.8)
        if key == "sweep":
            legit &= ~((p[:, 8, 0] > 0.03) & (p[:, 8, 1] < 0.06) & (p[:, 8, 2] > 0.035))
        if key == "fringe":
            legit &= p[:, :, 1].min(axis=1) > 0.02
        rank = score * 0.22 + 0.55 * visibility + rng.uniform(0, 0.43, len(p))
        goal = {"sweep": 28, "fringe": 13, "crown": 16}[key]
        current = 0
        for ix in np.argsort(-rank):
            if not legit[ix]:
                continue
            if any(np.linalg.norm(p[ix, 8] - s) < (0.017 if cool else 0.014) for s in seeds):
                continue
            seeds.append(p[ix, 8])
            root = p[ix, 0]
            base = gaussian_filter1d(p[ix], 1.3, axis=0, mode="nearest")
            base += (root - base[0]) * (1.0 - u) ** 5
            n = unit(gaussian_filter1d(normals[ix], 2.0, axis=0, mode="nearest"))
            vel = unit(np.gradient(base, axis=0))
            side = unit(np.cross(vel, n))
            height = rng.uniform(0.002, 0.0055)
            if key == "fringe":
                height *= 0.72
            sweep = rng.uniform(-0.004, 0.004)
            floats = current % 4 != 1
            env = np.sin(u * np.pi * 0.69) ** 1.23 if floats else np.sin(u * np.pi) ** 1.22
            offset = env * height - 0.00038 * (1 - u) ** 5
            if not floats:
                base += (p[ix, -1] - base[-1]) * u**5
                offset -= 0.00035 * u**6
            curve = base + offset * n + env * side * sweep * (0.45 + u * 0.65)
            if floats:
                curve[:, 1] -= 0.0018 * u[:, 0] ** 3
            if tree.query(curve)[0].min() < 0.003:
                continue
            width = rng.uniform(0.00036, 0.00068)
            pigment = rng.uniform(0.78, 1.65)
            complete.append((curve, n, width, pigment))
            info.append(
                dict(
                    region=key,
                    sourceTriangle=int(f["ids"][ix]),
                    trace=int(ix),
                    tipFree=floats,
                    widthMm=1000 * width,
                    heightMm=1000 * height,
                    rootGapMm=1000 * float(np.linalg.norm(curve[0] - root)),
                )
            )
            current += 1
            if current == goal:
                break
        print(key, "kept", current, "of", len(p), "accents. No wigs today.")
    verts = []
    faces = []
    colors = []
    norms = []
    for curve, n, width, pigment in complete:
        vel = unit(np.gradient(curve, axis=0))
        s = unit(np.cross(vel, n))
        n = unit(np.cross(s, vel))
        angle = rng.uniform(0.1, 0.8) + u * rng.uniform(-1.0, 1.0)
        axis = s * np.cos(angle) + n * np.sin(angle)
        lifted = unit(np.cross(axis, vel))
        off = width * (0.06 + 0.94 * (1 - u**1.65)) * 0.5
        # A shallow V keeps each tapered filament readable at grazing angles.
        xyz = np.stack(
            (curve - axis * off, curve + lifted * off * 0.40, curve + axis * off), axis=1
        )
        norm = np.stack((unit(lifted - axis * 0.49), lifted, unit(lifted + axis * 0.49)), axis=1)
        ix = len(verts)
        verts.extend(xyz.reshape(-1, 3))
        norms.extend(norm.reshape(-1, 3))
        tint = np.array([0.013, 0.012, 0.016] if cool else [0.022, 0.013, 0.009]) * pigment
        colors.extend(np.repeat(tint * (0.8 + 0.3 * u), 3, axis=0))
        for j in range(len(u) - 1):
            for k in [0, 1]:
                a = ix + j * 3 + k
                faces.extend([(a, a + 1, a + 3), (a + 1, a + 4, a + 3)])

    if not complete:
        raise ValueError("No safe flyaway paths found for this portrait")
    return (
        dict(POSITION=np.array(verts), NORMAL=np.array(norms), COLOR_0=np.array(colors)),
        np.array(faces),
        info,
    )
