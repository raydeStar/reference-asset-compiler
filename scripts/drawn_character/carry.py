"""A finished character's skin, laid onto the face that has replaced its own: every line stays where it was approved.

  python carry.py <character.json> <finished folder>

After face.py, reduce.py --keep and paint.py --only Skin. A face that talks has a new surface a fraction of a millimetre from the
old one. Each point of it takes the colour, the shine and the relief of the nearest point of the old. The new paint stays where
the old has nothing to lend: in the mouth, on a lid folded away, and where the drawn eye was. Rewrites tex/final/Skin_*.jpg.
"""
import os
import sys

import cv2
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import materials  # noqa: E402
from common import CORES, Character, normals, zbuf  # noqa: E402
from paint import Painter  # noqa: E402

NEAR, FAR = .003, .006                       # the old surface counts in full this close, and not at all that far off


def tangents(V, T, uv):
    """Which way a sheet's u runs over the surface, at each corner; and its handedness."""
    e1, e2 = V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]
    d1, d2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    det = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    s = np.where(det < 0, -1., 1.)
    t = (e1 * d2[:, 1:] - e2 * d1[:, 1:]) * s[:, None]
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-15
    area = np.linalg.norm(np.cross(e1, e2), axis=1)
    key = np.c_[T.ravel(), np.round(uv.reshape(-1, 2) * 65536).astype(np.int64), np.repeat(s, 3).astype(np.int64)]
    _, k = np.unique(key, axis=0, return_inverse=True)
    k = k.reshape(-1)
    w = np.repeat(t * area[:, None], 3, axis=0)
    mean = np.stack([np.bincount(k, w[:, i]) for i in range(3)], 1)[k]
    return mean.reshape(-1, 3, 3), s


def frame(N, t, s):
    """Tangent, bitangent and normal at each texel."""
    t = t - (t * N).sum(1, keepdims=True) * N
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-9
    return t, np.cross(N, t) * s[:, None], N


class Old:
    """The finished skin: ask it for what lies nearest to a point."""
    def __init__(self, folder):
        z = np.load(f'{folder}/body/low.npz')
        self.V, self.T, self.uv = z['Skin_V'].astype(float), z['Skin_T'], z['Skin_uv'].reshape(-1, 3, 2)
        self.N = normals(self.V, self.T)
        self.t, self.s = tangents(self.V, self.T, self.uv)
        a = np.linalg.norm(np.cross(self.V[self.T[:, 1]] - self.V[self.T[:, 0]], self.V[self.T[:, 2]] - self.V[self.T[:, 0]]), axis=1)
        some = np.random.default_rng(0)
        self.of = np.concatenate([np.arange(len(a)), some.choice(len(a), 600000, p=a / a.sum())])
        b = np.sqrt(some.random((len(self.of), 1)))
        c = some.random((len(self.of), 1))
        w = np.c_[1 - b, b * (1 - c), b * c]
        w[:len(a)] = 1 / 3
        P, N = (np.einsum('nk,nkj->nj', w, x[self.T[self.of]]) for x in (self.V, self.N))
        self.tree = cKDTree(np.c_[P, N * .002])                 # of two sides of an ear, the one that faces the same way
        self.maps = [cv2.imread(f'{folder}/tex/final/Skin_{k}.jpg').astype(np.float32)[..., ::-1] / 255 for k in ('C', 'N', 'ORM')]

    def ahead(self, P, N, view):
        """The same points moved straight back or forth, as seen from the front, onto the old skin. The nearest point jumps about where
        that is ridged, and frays the drawn line of a brow; seen from the front every line stays where it was. Turned away, nothing moves."""
        h, w = view.image.shape[:2]
        Z = zbuf(view.pixels(self.V) - .5, self.V[:, 1], self.T, h, w).astype(np.float32)
        x, y = ((view.pixels(P) - .5).astype(np.float32)).T
        i, j = x.round().astype(int), y.round().astype(int)
        inside = (i >= 1) & (j >= 1) & (i < w - 1) & (j < h - 1)
        z = Z[j.clip(0, h - 1), i.clip(0, w - 1)]
        k = np.clip((-N[:, 1] - .45) / .3, 0, 1) * np.clip((FAR - np.abs(z - P[:, 1])) / (FAR - NEAR), 0, 1) * inside
        out = P.copy()
        out[:, 1] += k * np.where(k > 0, z - P[:, 1], 0)
        return out

    def at(self, P, N):
        _, k = self.tree.query(np.c_[P, N * .002], k=4, workers=CORES)
        best, tri, bary = np.full(len(P), np.inf), np.zeros(len(P), int), np.zeros((len(P), 3))
        for j in range(4):
            t = self.of[k[:, j]]
            w = closest(P, *(self.V[self.T[t, i]] for i in range(3)))
            d = np.linalg.norm(np.einsum('nk,nkj->nj', w, self.V[self.T[t]]) - P, axis=1)
            q = d < best
            best[q], tri[q], bary[q] = d[q], t[q], w[q]
        uv = np.einsum('nk,nkj->nj', bary, self.uv[tri])
        n = len(self.maps[0])
        x, y = ((uv * [n, -n] + [0, n] - .5).astype(np.float32)).T
        side = 4096                                              # remap wants a picture, not a list
        pad = -len(x) % side
        x, y = (np.pad(q, (0, pad)).reshape(-1, side) for q in (x, y))
        C, R, M = (np.concatenate([cv2.remap(m, x[i:i + 4096], y[i:i + 4096], cv2.INTER_CUBIC) for i in range(0, len(x), 4096)]).reshape(-1, 3)[:len(P)] for m in self.maps)
        n = np.einsum('nk,nkj->nj', bary, self.N[self.T[tri]])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
        t, b, n = frame(n, np.einsum('nk,nkj->nj', bary, self.t[tri]), self.s[tri])
        r = R * 2 - 1
        lean = t * r[:, :1] + b * r[:, 1:2] + n * r[:, 2:]
        return best, C.clip(0, 1), lean / (np.linalg.norm(lean, axis=1, keepdims=True) + 1e-9), M.clip(0, 1)


def closest(P, A, B, C):
    """Weights of the point of each triangle nearest to P."""
    ab, ac, ap = B - A, C - A, P - A
    d = lambda x, y: (x * y).sum(1)  # noqa: E731
    d00, d01, d11, d20, d21 = d(ab, ab), d(ab, ac), d(ac, ac), d(ap, ab), d(ap, ac)
    m = np.maximum(d00 * d11 - d01 * d01, 1e-20)
    v, w = (d11 * d20 - d01 * d21) / m, (d00 * d21 - d01 * d20) / m
    out = np.c_[1 - v - w, v, w]
    off = (out < 0).any(1)
    if off.any():                                                # outside: the nearest point of its three edges
        tri, p, best = [x[off] for x in (A, B, C)], P[off], np.full(off.sum(), np.inf)
        got = np.zeros((off.sum(), 3))
        for i in range(3):
            j = (i + 1) % 3
            e = tri[j] - tri[i]
            t = np.clip(d(p - tri[i], e) / np.maximum(d(e, e), 1e-20), 0, 1)
            far = np.linalg.norm(tri[i] + t[:, None] * e - p, axis=1)
            q = far < best
            best[q], got[q] = far[q], 0
            got[q, i], got[q, j] = 1 - t[q], t[q]
        out[off] = got
    return out


def lent(painter, s, d):
    """How far each texel may take the old paint: 1 in full, 0 where only the new will do.
    And how far the lids round each eye take the drawing itself."""
    c = painter.c
    share = np.clip((FAR - d) / (FAR - NEAR), 0, 1)
    q = np.flatnonzero(s.part == painter.part_names['Skin'].index('face'))
    P, N = s.P[q], s.N[q]
    lining, g = painter.in_the_mouth(P)
    k = np.clip((g - .15) / .2, 0, 1) * ~lining                 # the drawn line between the lips stays as fine as it was
    low, view = painter.low, painter.head['front']
    px = view.pixels(low['Skin_V'].astype(float)) / 2
    Z = zbuf(px, low['Skin_V'][:, 1].astype(float), low['Skin_T'], 1024, 1024)
    at = view.pixels(P) / 2
    i = at.round().astype(int).clip(0, 1023)
    seen = (P[:, 1] < ndimage.minimum_filter(Z, 3)[i[:, 1], i[:, 0]] + .0015) & (N[:, 1] < -.05)
    opening = np.any(painter.eye_masks, 0)
    mid = [c.head_metres(np.argwhere(e)[:, ::-1].mean(0)[None])[0] for e in painter.eye_masks]
    wide = max(np.ptp(np.flatnonzero(e.any(0))) for e in painter.eye_masks) / view.scale * 2
    by = np.min([np.hypot(P[:, 0] - m[0], P[:, 2] - m[1]) for m in mid], 0) < .75 * wide
    if (by & seen).any():
        by &= P[:, 1] < np.median(P[by & seen][:, 1]) + .03
    share[q] = np.where(by & ~seen, 0, share[q] * k)
    out = cv2.distanceTransform((~opening).astype(np.uint8), cv2.DIST_L2, 5)[i[:, 1], i[:, 0]]
    span = wide * view.scale / 2                                 # an eye's width in the close-up's pixels
    lid = np.zeros(len(share))
    im = cv2.resize(view.image, (1024, 1024), interpolation=cv2.INTER_AREA).max(2)
    brow = cv2.morphologyEx(((im < .45 * np.median(im[opening | (cv2.dilate(opening.astype(np.uint8), np.ones((61, 61))) > 0)])) &
                             ~(cv2.dilate(opening.astype(np.uint8), np.ones((15, 15))) > 0)).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9)))
    off = cv2.distanceTransform(1 - brow, cv2.DIST_L2, 5)[i[:, 1], i[:, 0]]                      # an eyebrow stays as it was approved
    lid[q] = np.where(by & seen, np.clip((.42 * span - out) / (.2 * span), 0, 1) * np.clip((off - 2) / 8, 0, 1), 0)
    return share, lid


def lids(painter, s, lid, old):
    """The skin round an eye, as it is drawn: the lash line on the very edge of the lid. The finished model's own paint there lies on
    a lid the scan made up, and is as broken as that was. Matched to the colours the finished skin has round about."""
    v = painter.head['front']
    im, big = v.image.astype(np.float32), cv2.resize(np.any(painter.eye_masks, 0).astype(np.uint8), v.image.shape[1::-1], interpolation=cv2.INTER_LINEAR) > 0
    big = cv2.dilate(big.astype(np.uint8), np.ones((5, 5))) > 0
    j = ndimage.distance_transform_edt(big, return_distances=False, return_indices=True)
    im = im[j[0], j[1]]                                          # the opening filled from the lids round it
    im = np.where(big[..., None], cv2.GaussianBlur(im, (0, 0), 2), im)
    i = np.flatnonzero(lid > 0)
    px = (v.pixels(s.P[i].astype(float)) - .5).astype(np.float32)
    col = np.concatenate([cv2.remap(im, *(q[:, None] for q in p.T), cv2.INTER_CUBIC)[:, 0] for p in np.array_split(px, len(px) // 30000 + 1)]).clip(0, 1)
    ring = (lid[i] < .6) & (lid[i] > .02)
    tone = np.median(old[i][ring], 0) / np.maximum(np.median(col[ring], 0), 1e-3)
    print('CARRY lids as drawn, colours times', tone.round(2))
    return i, (col * tone).clip(0, 1)


def carry(painter, folder):
    c = painter.c
    painter.eye_masks = [m > 0 for m in np.load(c.f('face/openings.npz'))['eye_masks']]
    s, old = materials.Sheet(painter, 'Skin', 4096), Old(folder)
    out = [materials.picture(c.f(f'tex/final/Skin_{k}.jpg'), s)[s.ok] for k in ('C', 'N', 'ORM')]
    d, C, lean, M = old.at(old.ahead(s.P.astype(float), s.N, painter.head['front']), s.N)
    d = np.maximum(d, old.tree.query(np.c_[s.P, s.N * .002], workers=CORES)[0])
    share, lid = lent(painter, s, d)
    if (lid > 0).any():
        i, drawn = lids(painter, s, lid, C)
        k = lid[i][:, None]
        share[i] = np.maximum(share[i], lid[i])
        C[i] = (1 - k) * C[i] + k * drawn
        lean[i] = (1 - k) * lean[i] + k * s.N[i]                # smooth: the scan's folds there belonged to another lid
        lean[i] /= np.linalg.norm(lean[i], axis=1, keepdims=True) + 1e-9
        M[i] = (1 - k) * M[i] + k * out[2][i]
    k = s.soft(s.full(share), 1.5)[s.ok][:, None]
    low = painter.low
    V, T = low['Skin_V'].astype(float), low['Skin_T']
    t, hand = tangents(V, T, low['Skin_uv'].reshape(-1, 3, 2))
    tri = s.tri[s.ok]
    e = V[T[tri]]
    w = closest(s.P.astype(float), e[:, 0], e[:, 1], e[:, 2])
    x, y, n = frame(s.N.astype(float), np.einsum('nk,nkj->nj', w, t[tri]), hand[tri])
    r = np.stack([(lean * q).sum(1) for q in (x, y, n)], 1)
    r[:, 2] = np.maximum(r[:, 2], .25)                          # never round the horizon
    r /= np.linalg.norm(r, axis=1, keepdims=True)
    new = [C, r * .5 + .5, M]
    for name, a, b in zip(('C', 'N', 'ORM'), out, new):
        v = (1 - k) * a + k * b
        if name == 'N':
            v = v * 2 - 1
            v = v / np.linalg.norm(v, axis=1, keepdims=True) * .5 + .5
        s.save(c.f(f'tex/final/Skin_{name}.jpg'), v)
    face = s.part == painter.part_names['Skin'].index('face')
    print(f'CARRY {100 * share[face].mean():.0f}% of the face and {100 * share[~face].mean():.0f}% of the rest keep their paint; '
          f'the new surface lies {1000 * np.median(d[face]):.2f} mm off it (half), {1000 * np.percentile(d[face & (share > .5)], 95):.2f} mm (95%)')


if __name__ == '__main__':
    carry(Painter(Character(sys.argv[1]), 4096), sys.argv[2])
