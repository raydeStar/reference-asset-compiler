"""Lips with a body: GNM's rows round the mouth, laid as a rolled edge along a drawn line.

A drawn cartoon mouth is often one line, and a scan of it is a scratch. Skin pressed onto that has an edge like cut paper.
GNM's mouth is a stack of closed rows: the lining begins at row 0, the lips touch along row MEET, and the rows after that
climb over the lip. Only the row where they touch belongs on the drawn line; the two before it lie inside.
"""
import numpy as np
from scipy.spatial import cKDTree

MEET = 2
GNM_RADIUS = .0036                                                      # how round GNM's own lips are, in metres
#          row: how far off the line, how far behind the face; both in lip radii
ROLL = {3: (.30, .30), 4: (1., 0.), 5: (1.9, -.16), 6: (2.8, -.06)}
INNER = {1: (.02, 2.1), 0: (.45, 3.2)}


def rows(F, lining, chain, upto=6):
    """Closed loops of vertices round the mouth, from the rim of the lining outwards."""
    inside, out = lining.copy(), []
    for _ in range(upto + 1):
        rim = np.zeros(len(inside), bool)
        rim[np.intersect1d(F[inside[F].all(1)], F[~inside[F].all(1)])] = True
        out.append(max(chain(F, inside, rim), key=len))
        inside[np.unique(F[inside[F].any(1)])] = True
    return out


def upper(X, row, halves, lip):
    """Which vertices of a row belong to the upper lip. X: (x, height) of the mouth at rest, whose lips press a little into each
    other: there height says the wrong thing, and `lip`, the vertices known as the upper lip's, decides."""
    a, b = halves(X, row)
    if lip[a].mean() < lip[b].mean():
        a, b = b, a
    return np.isin(row, a)


def taper(t, least=.35):
    """How full a lip is along the mouth: whole in the middle, thin at the corners. `t` runs from 0 to 1."""
    return least + (1 - least) * np.sin(np.pi * np.clip(t, 0, 1)) ** .6


def even(line, n):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    return np.stack([np.interp(np.linspace(0, s[-1], n), s, line[:, k]) for k in range(line.shape[1])], 1)


def nearest(line, X, n=2000):
    """For points (x, height): the nearest place on a line, the share of the line that lies left of it, and the way there."""
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line[:, :2], axis=0), axis=1))]
    t = np.linspace(0, 1, n)
    L = np.stack([np.interp(t, s / s[-1], line[:, k]) for k in range(line.shape[1])], 1)
    d, j = cKDTree(L[:, :2]).query(X)
    return L[j], t[j], d


def lay(P, X, loops, ups, line, surface, radius):
    """Every row at its own distance from the line and its own depth. P: the vertices, x, y (forwards is negative), z.

    `X` is GNM's own mouth, like P: where a vertex stands along it, and which way round the corner, is read there. `ups`
    says which of each row are the upper lip's, `line` (x, height) is where the lips touch, `surface(xz)` the depth of the
    face without its scratch of a mouth, `radius` how round a lip is, in metres. The corners, where the lips grow together in a
    small pocket, are GNM's own, sized to the lips."""
    P, deep, X = P.copy(), X[:, 1], X[:, [0, 2]]
    a, b = (X[loops[MEET][u]] for u in (ups[MEET], ~ups[MEET]))
    a, b = (q[q[:, 0].argsort()] for q in (a, b))
    x = np.linspace(max(a[0, 0], b[0, 0]), min(a[-1, 0], b[-1, 0]), 400)
    own = np.c_[x, (np.interp(x, *a.T) + np.interp(x, *b.T)) / 2]                       # GNM's line between its lips
    frame = lambda q: (lambda t: t / np.linalg.norm(t, axis=1, keepdims=True))(np.gradient(q, axis=0))  # noqa: E731
    line = even(line, 400)
    from_, to = np.c_[own, frame(own)], np.c_[line, frame(line)]
    behind = {}                                                        # how far GNM's corners lie behind its cheek
    for sd in (0, -1):
        q = loops[-1][np.linalg.norm(X[loops[-1]] - own[sd], axis=1).argsort()[:16]]
        behind[sd] = np.linalg.lstsq(np.c_[X[q], np.ones(len(q))], deep[q], rcond=None)[0]
    size = radius / GNM_RADIUS
    for k in range(len(loops)):
        q, up = loops[k], np.where(ups[k], 1., -1.)
        off, back = {**INNER, MEET: (0., 1.), **ROLL}[k]
        at, t, d = nearest(from_, X[q])
        way = X[q] - at[:, :2]
        end = (t < 1e-9) | (t > 1 - 1e-9)                              # past the corner a row goes round it
        ahead = np.where(end, (way * at[:, 2:]).sum(1), 0)
        aside = np.abs(way[:, 1] * at[:, 2] - way[:, 0] * at[:, 3]) * up + 1e-9 * up
        here = np.stack([np.interp(t, np.linspace(0, 1, 400), to[:, i]) for i in range(4)], 1)
        r = radius * taper(t)
        n = off * r / np.maximum(np.hypot(ahead, aside), 1e-9)
        c = np.clip(1 - (np.minimum(t, 1 - t) - .02) / .13, 0, 1)      # a corner, and the way into it
        c = c * c * (3 - 2 * c)
        n = c * size + (1 - c) * n
        pocket = deep[q] - np.where(t < .5, np.c_[X[q], np.ones(len(q))] @ behind[0], np.c_[X[q], np.ones(len(q))] @ behind[-1])
        xz = here[:, :2] + (n * ahead)[:, None] * here[:, 2:] + (n * aside)[:, None] * np.c_[-here[:, 3], here[:, 2]]
        P[q] = np.c_[xz[:, 0], surface(xz) + c * pocket * size + (1 - c) * back * r, xz[:, 1]]
    return P

