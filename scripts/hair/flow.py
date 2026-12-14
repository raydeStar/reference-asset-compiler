"""Preserve triangle corners while charting the sculpt and following each lock."""

import subprocess
from pathlib import Path

import numpy as np
import scipy.sparse as sp


def unit(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-12)


def dot(a, b):
    return np.sum(a * b, axis=-1, keepdims=True)


def charts(key, a, t):
    """Chart each section separately, preserving the acquired normals on either side of a seam."""
    pos = a["POSITION"]
    n = a["NORMAL"]
    old = a["TEXCOORD_0"]
    size = {"sweep": 2048, "crown": 1536, "fringe": 1280}[key]
    if key == "crown":
        mapping = np.arange(len(pos))
        uvs = old.copy()
        index = t.copy()
    else:
        # Split the material charts separately. Preserve every source triangle even at old seams.
        p, reverse = np.unique(pos, axis=0, return_inverse=True)
        it = reverse.reshape(-1)[t].astype("u4")

        import xatlas

        x = xatlas.Atlas()
        x.add_mesh(p, it)
        cfg = xatlas.PackOptions()
        cfg.resolution = size
        cfg.padding = 6
        cfg.bilinear = True
        chart = xatlas.ChartOptions()
        chart.max_iterations = 1
        x.generate(chart_options=chart, pack_options=cfg)
        mapping, index, uvs = x[0]

        if not np.array_equal(mapping[index], it):
            raise ValueError("Charting changed welded triangle order")
        # Store the exact original normals across shading discontinuities.
        pairs, inv = np.unique(np.c_[index.ravel(), t.ravel()], axis=0, return_inverse=True)
        index = inv.reshape(t.shape).astype("u4")
        uvs = uvs[pairs[:, 0]]
        mapping = pairs[:, 1]
    # Give zero-area charts their own small texel patches, preserving the source triangles.
    coords = uvs[index].astype("d")
    a1, a2 = (coords[:, 1:] - coords[:, :1]).transpose(1, 0, 2)
    bad = np.where(abs(a1[:, 0] * a2[:, 1] - a1[:, 1] * a2[:, 0]) < 1e-14)[0]
    if len(bad):
        cell = 12 if key == "crown" else 16
        cols = size // cell
        rows = (len(bad) + cols - 1) // cols
        if rows * cell + 6 >= size:
            raise ValueError("Too many collapsed UV triangles for this atlas")
        uvs[:, 1] *= 1 - (rows * cell + 6) / size
        at = np.arange(len(bad))
        uv0 = np.column_stack([(at % cols) * cell, size - (at // cols + 1) * cell])
        tiles = (uv0[:, None, :] + np.array([[3, 3], [cell - 3, 3], [3, cell - 3]])) / size
        mapping = np.r_[mapping, mapping[index[bad]].reshape(-1)]
        index[bad] = len(uvs) + np.arange(len(bad) * 3).reshape(-1, 3)
        uvs = np.concatenate([uvs, tiles.reshape(-1, 2)]).astype("f")
    if not np.array_equal(pos[mapping[index]], pos[t]):
        raise ValueError("Charting moved an original corner")

    return dict(p=pos[mapping], n=n[mapping], t=index, uv=uvs, src=old[t], size=size)


def outer(x):
    return x[:, :, None] * x[:, None, :]


def smooth(a, x, steps):
    for _ in range(steps):
        x = (a @ x.reshape(len(x), -1)).reshape(x.shape)
    return x


def frame(dest, key, data, node):
    """Resolve lock direction in both the new atlas and the shader's tangent frame."""
    x, n, t, uv = (data[k] for k in ["p", "n", "t", "uv"])
    n = unit(n.astype("d"))
    bundle = dest / (key + ".geo")
    np.concatenate([q[t].flatten() for q in [x, n, uv]]).astype("<f4").tofile(bundle)
    subprocess.run([node, Path(__file__).with_name("tangent.mjs"), str(bundle)], check=True)
    tan = np.fromfile(str(bundle) + ".tan", "<f4").reshape(len(t), 3, 4)
    tang = unit(tan[:, :, :3] - dot(n[t], tan[:, :, :3]) * n[t])
    bita = np.cross(n[t], tang) * tan[:, :, 3:]
    # Tabulate the world-space surface derivatives. A spun chart cannot turn a braid into a buzz cut.
    fuv = uv[t].astype("d")
    fp = x[t].astype("d")
    u, v = (fuv[:, 1:] - fuv[:, :1]).transpose(1, 0, 2)
    e, g = (fp[:, 1:] - fp[:, :1]).transpose(1, 0, 2)
    det = (u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])[:, None]
    denom = np.where(abs(det) < 1e-14, 1.0, det)
    pu = (v[:, 1:] * e - u[:, 1:] * g) / denom
    pv = (-v[:, :1] * e + u[:, :1] * g) / denom
    # Ground the sign in increasing glTF v. Blender uses the opposite V convention internally.
    reverse = np.median(dot(bita, pv[:, None, :])) < 0
    if reverse:
        tan[:, :, 3] *= -1
        bita *= -1

    p, ind = np.unique(x, axis=0, return_inverse=True)
    ind = ind.ravel()
    it = ind[t]
    p = p.astype("d")
    vnorm = np.zeros_like(p)
    np.add.at(vnorm, ind, n)
    vnorm = unit(vnorm)
    edges = np.unique(
        np.sort(np.vstack((it[:, [0, 1]], it[:, [1, 2]], it[:, [0, 2]])), axis=1), axis=0
    )
    r, c = np.concatenate([edges, edges[:, ::-1]]).T
    w = np.clip(dot(vnorm[r], vnorm[c]).ravel(), 0, 1) ** 2
    A = sp.coo_matrix((w, (r, c)), shape=(len(p), len(p))).tocsr() + sp.eye(len(p)) * 2.0
    A = sp.diags(1 / (A @ np.ones(len(p)))) @ A
    if key == "crown":
        # Each authored back lock runs along the V axis of its own tile.
        sign = np.where(dot(bita, -pv[:, None, :]) < 0, -1.0, 1.0)
        fiber = unit(bita * sign)
        confidence = np.ones(len(p))
    else:
        # Average orientation tensors rather than signed vectors. Opposing hairs have the same grain.
        smoothed = unit(smooth(A, vnorm, 1))
        dn = smoothed[c] - smoothed[r]
        curvature = np.zeros((len(p), 3, 3))
        np.add.at(
            curvature,
            r,
            outer(dn)
            * w[:, None, None]
            / np.maximum(dot(p[c] - p[r], p[c] - p[r])[:, :, None], 0.0015**2),
        )
        cur = smooth(A, curvature, 3)
        cur /= np.trace(cur, axis1=1, axis2=2)[:, None, None] + 1e-9
        crown = [0.025, 0.144, 0.020] if key == "sweep" else [0.048, 0.141, 0.014]
        v = p - crown
        if key == "fringe":
            v[:, 0] -= 0.029
        aim = unit(v - dot(v, vnorm) * vnorm)
        flow = unit(smooth(A, aim, 3))
        E = np.eye(3) - outer(vnorm)
        orient = E @ (cur - 0.26 * outer(flow)) @ E + outer(vnorm) * 3
        eigenvalues, b = np.linalg.eigh(orient)
        confidence = np.clip(eigenvalues[:, 1] - eigenvalues[:, 0], 0.06, 1)
        orient = smooth(A, outer(b[:, :, 0]) * confidence[:, None, None], 3)
        _, b = np.linalg.eigh(E @ orient @ E)
        fdir = b[:, :, 2]
        fdir *= np.where(dot(fdir, flow) < 0, -1.0, 1.0)
        fiber = fdir[it]
        fiber = unit(fiber - dot(fiber, n[t]) * n[t])
        fiber *= np.where(dot(fiber, fiber[:, :1]) < 0, -1.0, 1.0)
    # Express the field in pixel coordinates for the texture bake and in tangent coordinates for the shader.
    j = np.stack([pu, pv], axis=2)
    inv = np.linalg.pinv(j)
    perPixel = unit(np.einsum("ijk,ilk->ilj", inv, fiber))
    cross = np.cross(n[t], fiber)
    across = unit(np.concatenate([dot(cross, tang), dot(cross, bita)], axis=-1))
    if key == "crown":
        across = np.broadcast_to([1.0, 0.0], across.shape)

    if not np.isfinite(tan).all():
        raise ValueError("Nonfinite MikkTSpace tangent")
    return dict(
        tan=tan,
        pixel=perPixel.astype("f"),
        across=across.astype("f"),
        fiber=fiber.astype("f"),
        confidence=confidence[it].astype("f"),
    )


def vertices(geo, lines):
    # Preserve any Mikk splits while keeping shared vertices everywhere else.
    tangent = lines["tan"].reshape(-1, 4)
    _, idx, inv = np.unique(
        np.column_stack([geo["t"].ravel(), tangent]), axis=0, return_index=True, return_inverse=True
    )
    m = geo["t"].ravel()[idx]
    n = unit(geo["n"][m])
    tan = tangent[idx, :3]
    tan -= dot(tan, n) * n
    bad = np.linalg.norm(tan, axis=-1) < 0.001
    tan[bad] = np.cross(n[bad], np.eye(3)[np.argmin(np.abs(n[bad]), axis=-1)])
    tangent = np.column_stack([unit(tan), np.where(tangent[idx, 3] < 0, -1.0, 1.0)])

    return {
        "POSITION": geo["p"][m],
        "NORMAL": n,
        "TANGENT": tangent,
        "TEXCOORD_0": geo["uv"][m],
    }, inv.reshape(-1, 3)
