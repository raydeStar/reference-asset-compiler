"""Fine strands along the locks of a sculpted head of hair, for the setting `"hair": "strands"`. Used by materials.py; nothing to run by hand.

No picture looks down on a head, so the crown is painted from pictures that see it edge on and comes out blotched, with specks of
backdrop. Here the hair takes one colour, its own, and the light and dark of it follow the sculpt: strands run along every
lock, lighter on its back and darker down between two of them. The drawing still says how light each region is, within bounds.
"""
import numpy as np
from numba import njit, prange
from scipy.spatial import cKDTree


@njit(cache=True)
def _dot(i, j, k):
    """A random number for each cell of space, the same every time."""
    h = (np.int64(i) * 73856093) ^ (np.int64(j) * 19349663) ^ (np.int64(k) * 83492791)
    h = (h ^ (h >> 13)) * 1274126177
    return ((h ^ (h >> 16)) & 0xFFFF) / 65535.


@njit(parallel=True, cache=True)
def streaks(P, D, cell, long, steps):
    """Noise of `cell` metres averaged along each point's own direction over `long` metres: streaks, evened to mean 0, spread 1."""
    out = np.empty(len(P), np.float32)
    for n in prange(len(P)):
        t = 0.
        for s in range(steps):
            a = ((s + .5) / steps - .5) * long
            x, y, z = (P[n, 0] + D[n, 0] * a) / cell, (P[n, 1] + D[n, 1] * a) / cell, (P[n, 2] + D[n, 2] * a) / cell
            i, j, k = np.floor(x), np.floor(y), np.floor(z)
            u, v, w = x - i, y - j, z - k
            u, v, w = u * u * (3 - 2 * u), v * v * (3 - 2 * v), w * w * (3 - 2 * w)
            i, j, k = int(i), int(j), int(k)
            for p in range(2):
                for q in range(2):
                    for r in range(2):
                        t += _dot(i + p, j + q, k + r) * (u if p else 1 - u) * (v if q else 1 - v) * (w if r else 1 - w)
        out[n] = t / steps
    m, d = out.mean(), out.std() + 1e-9
    return (out - m) / d


def directions(V, T, N, reach=.004, plain=.12):
    """Which way the hair runs at each vertex: along a lock, the way the surface bends least; on a smooth patch away from the crown."""
    a, b, c = V[T[:, 0]], V[T[:, 1]], V[T[:, 2]]
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1) + 1e-15
    n /= area[:, None]
    x = b - a
    x /= np.linalg.norm(x, axis=1, keepdims=True) + 1e-12
    y = np.cross(n, x)
    A, r = np.zeros((len(T), 3, 3)), np.zeros((len(T), 3))
    for i, j in ((0, 1), (1, 2), (2, 0)):                          # how the normal turns along each side
        e, d = V[T[:, j]] - V[T[:, i]], N[T[:, j]] - N[T[:, i]]
        u, v, p, q = (e * x).sum(1), (e * y).sum(1), (d * x).sum(1), (d * y).sum(1)
        for row, w in ((np.stack([u, v, 0 * u], 1), p), (np.stack([0 * u, u, v], 1), q)):
            A += row[:, :, None] * row[:, None, :]
            r += row * w[:, None]
    A += np.eye(3) * (A.trace(axis1=1, axis2=2)[:, None, None] * 1e-4 + 1e-18)
    s = np.linalg.solve(A, r[..., None])[..., 0]
    half, mid = np.hypot((s[:, 0] - s[:, 2]) / 2, s[:, 1]), (s[:, 0] + s[:, 2]) / 2
    turn = .5 * np.arctan2(2 * s[:, 1], s[:, 0] - s[:, 2])          # the way of the greater curvature
    turn = np.where(mid + half > -(mid - half), turn + np.pi / 2, turn)   # the lock runs across the stronger of the two
    d = x * np.cos(turn)[:, None] + y * np.sin(turn)[:, None]
    sure = np.clip(np.abs(mid) * 2 / 400, 0, 1) * (half / (half + np.abs(mid) + 1e-9))
    at = (a + b + c) / 3
    crown = V[V[:, 2] > V[:, 2].max() - .02].mean(0)
    crown[1] += .25 * np.ptp(V[:, 1])
    down = at - crown - np.array([0, 0, .06])
    down -= n * (down * n).sum(1)[:, None]
    down /= np.linalg.norm(down, axis=1, keepdims=True) + 1e-9
    G = (d[:, :, None] * d[:, None, :]) * sure[:, None, None] + (down[:, :, None] * down[:, None, :]) * plain * (1 - sure)[:, None, None]
    G *= area[:, None, None]
    dist, k = cKDTree(np.c_[at, n * .003]).query(np.c_[V, N * .003], k=24, distance_upper_bound=2 * reach, workers=8)
    w = np.where(np.isfinite(dist), np.exp(-(np.minimum(dist, 1) / reach) ** 2), 0)
    M = (np.concatenate([G, np.zeros((1, 3, 3))])[np.where(np.isfinite(dist), k, len(G))] * w[..., None, None]).sum(1)
    return np.linalg.eigh(M + np.eye(3) * 1e-20)[1][:, :, 2]


def at_texels(V, N, D, P, NP):
    """The vertices' directions carried to the texels, along the surface there."""
    out = np.empty_like(P)
    tree = cKDTree(np.c_[V, N * .002])
    for s in np.array_split(np.arange(len(P)), len(P) // 1000000 + 1):
        d, k = tree.query(np.c_[P[s], NP[s] * .002], k=4, workers=8)
        w, e = 1 / np.maximum(d, 1e-5) ** 2, D[k]
        e = e * np.sign((e * e[:, :1]).sum(2) + 1e-12)[..., None]      # a direction has no front end
        q = (e * w[..., None]).sum(1)
        q -= NP[s] * (q * NP[s]).sum(1)[:, None]
        out[s] = q / (np.linalg.norm(q, axis=1, keepdims=True) + 1e-9)
    return out


def comb(P, N, V, T, NV, L, sky, light=8.5, fine=3.8, bounds=3.5):
    """(lightness, height 0 to 1, shine -1 to 1) of combed hair. `L`: the painted lightness, blurred; `sky`: how open each point lies."""
    D = at_texels(V, NV, directions(V, T, NV), P, N).astype(np.float32)
    P = P.astype(np.float32)
    thin, lock = streaks(P, D, .00034, .012, 26), streaks(P, D, .0013, .022, 26)
    own = np.median(L)
    open_ = np.clip((sky - np.quantile(sky, .1)) / (np.quantile(sky, .9) - np.quantile(sky, .1) + 1e-6), 0, 1)
    out = own + bounds * np.tanh((L - own) / bounds) + light * (open_ - .55) + fine * np.tanh(thin * .8) * (.45 + .55 * open_) + .6 * fine * np.tanh(lock * .8)
    return np.maximum(out, 3.), np.clip(.5 + .22 * thin + .12 * lock, 0, 1), np.tanh(.7 * thin + .5 * lock)
