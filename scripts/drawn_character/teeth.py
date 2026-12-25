"""Pointed teeth for a creature: every tooth of the GNM set tapers from the gum to a tip ("teeth": "pointed" in character.json).

The set is one skin of gum and teeth on an arch. Laid out flat along the arch, the edge of the teeth dips between two of them:
that finds each tooth, however the set was stretched to fit the mouth. Metres, z up, the face looks to -y."""
import numpy as np
from scipy.signal import find_peaks


def _flat(V, tips):
    """Each point's place along the arch, the outward direction there, and the arch itself. `tips`: points on the crowns."""
    mid = np.array([(V[:, 0].min() + V[:, 0].max()) / 2, V[:, 1].max()])
    d = V[:, :2] - mid
    a = np.arctan2(d[:, 0], -d[:, 1])
    grid = np.linspace(a[tips].min(), a[tips].max(), 120)
    r = np.hypot(*d[tips].T)
    near = np.exp(-.5 * ((grid[:, None] - a[tips]) / .06) ** 2)
    r = (near * r).sum(1) / near.sum(1)
    line = mid + np.stack([np.sin(grid) * r, -np.cos(grid) * r], 1)
    along = np.r_[0, np.linalg.norm(np.diff(line, axis=0), axis=1).cumsum()]
    return np.interp(a, grid, along), along, line


def find(V, T, up):
    """Each tooth as (first, last, dip before, dip after, top) along the arch. `up`: +1 for the lower set, whose teeth point up, -1 for the upper."""
    h = V[:, 2] * up
    s, along, line = _flat(V, h > np.percentile(h, 70))
    n = 12                                                 # the outline of the skin, not of its corners
    w = np.array([(i, j, n - i - j) for i in range(n + 1) for j in range(n + 1 - i)]) / n
    short = np.ptp(s[T], axis=1) < along[-1] / 8           # not the palate, which spans from side to side
    at, high = (w @ s[T[short]].T).ravel(), (w @ h[T[short]].T).ravel()
    bins = np.linspace(0, along[-1], 400)
    edge = np.full(len(bins), -np.inf)
    np.maximum.at(edge, np.round(at / along[-1] * (len(bins) - 1)).astype(int), high)
    edge = np.interp(bins, bins[np.isfinite(edge)], edge[np.isfinite(edge)])
    tall = np.percentile(edge, 95) - np.percentile(edge, 2)
    dips, _ = find_peaks(-edge, prominence=.1 * tall, distance=len(bins) // 40)
    cuts = np.r_[0, dips, len(bins) - 1]
    return s, h, along, line, [(bins[a], bins[b], edge[a], edge[b], edge[a:b + 1].max()) for a, b in zip(cuts, cuts[1:]) if b - a > len(bins) // 50]


def pointed(V, T, up, sharp=.94, longer=1.3):
    """The same points, each tooth drawn to a tip over its own middle."""
    V = np.asarray(V, float)
    s, h, along, line, teeth = find(V, T, up)
    out = V.copy()
    highest = max(t[4] for t in teeth)
    for k, (a, b, ha, hb, top) in enumerate(teeth):
        on = (s >= a) & (s < b)
        dip = min(ha, hb) if 0 < k < len(teeth) - 1 else max(ha, hb)       # the ends of the arch run down into the gum
        base = dip - .7 * (top - dip)                                      # taper from the gum, not from the gap
        u = np.clip((h - base) / (top - base), 0, 1) * on
        keep = 1 - sharp * u ** 1.15
        c = (a + b) / 2
        at = np.array([np.interp(c, along, line[:, i]) for i in (0, 1)])
        crown = on & (u > .6)
        if crown.any():
            at = V[crown, :2].mean(0)
        out[on, :2] = at + (V[on, :2] - at) * keep[on, None]
        tip = min(base + (top - base) * longer, highest + .3 * (top - base))   # they end behind the other lip
        out[on, 2] = (h + u ** 2 * max(tip - top, 0))[on] * up
    return out, len(teeth)
