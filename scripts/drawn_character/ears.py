"""Whole ears for a head whose scan buried them under curls: the human template's own, laid over the drawn ear.

A scan made from pictures often lets hair run across an ear. The template's ear (hm08, the same one the hands come from) is
moved, stretched and turned until its hollows sit on the hollows of the ear in the side picture. Used by label.py and
fuse.py; nothing to run by hand.
"""
import os

import cv2
import numpy as np
from common import SKIN, compact, graph, zbuf
from scipy.optimize import differential_evolution, minimize
from scipy.sparse import csgraph

BODY_VERTS = 13380
RIM = 4               # rings of cheek and scalp kept round the ear, to blend into the head


def finer(V, T, times):
    """Each triangle into four, then eased, so the template's facets do not show."""
    for _ in range(times):
        E = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1)
        u, i = np.unique(E, axis=0, return_inverse=True)
        a, b, c = (i.reshape(3, -1) + len(V))
        T = np.concatenate([np.stack(q, 1) for q in ((T[:, 0], a, c), (a, T[:, 1], b), (c, b, T[:, 2]), (a, b, c))])
        V = np.concatenate([V, V[u].mean(1)])
        g = graph(T, len(V))
        d = np.asarray(g.sum(1))
        for s in (.5, -.52, .5, -.52):
            V = V + s * (g @ V / d - V)
    return V, T.astype(np.int32)


def template():
    """The left ear with its rim: vertices, triangles, and how surely each vertex is ear (1) or only rim (0)."""
    z = np.load(os.environ['RAC_HUMAN_TEMPLATE'], allow_pickle=True)
    V, L = z['verts'][:BODY_VERTS].astype(float), z['loops']
    T = np.array([[L[a], L[a + i], L[a + i + 1]] for a, n in zip(z['loop_starts'], z['loop_totals']) if L[a:a + n].max() < BODY_VERTS for i in range(1, n - 1)])
    ear = np.zeros(BODY_VERTS)
    e = z['vg__ears']
    ear[e[V[e, 0] > 0]] = 1
    g, ring = graph(T, BODY_VERTS), ear.copy()
    for _ in range(RIM):
        ring = np.maximum(ring, (g @ ring > 0) * 1.)
    P, t, u = compact(np.c_[V, ear], T[(ring > 0)[T].all(1)])
    P, t = finer(P, t, 2)
    return P[:, :3], t, np.clip(P[:, 3], 0, 1)


def hollows(V, T, ear, n=160):
    """The template ear from the side as a small picture, light where it stands out and dark in its hollows."""
    q = V[ear > .5][:, [1, 2]]
    lo, hi = q.min(0), q.max(0)
    mid, size = (lo + hi) / 2, hi[1] - lo[1]
    s = n * .72 / size
    px = np.stack([(V[:, 1] - mid[0]) * s + n / 2, n / 2 - (V[:, 2] - mid[1]) * s], 1)
    Z = zbuf(px - .5, -V[:, 0] * s, T, n, n)
    ok = Z < 1e8
    Z = np.where(ok, Z, Z[ok].max()).astype(np.float32)
    E = zbuf(px - .5, -V[:, 0] * s, T[ear[T].min(1) > .5], n, n) < 1e8
    use = ok & (cv2.dilate(E.astype(np.uint8), np.ones((13, 13))) > 0)
    return cv2.GaussianBlur(Z, (0, 0), n / 9) - Z, use, mid, size, E


def fit(picture, seg, around, tall, tpl=None):
    """Lay the template's ear on the one in the side picture (nose to the left).

    `around` and `tall`: where to look and how tall an ear should be, in pixels. Gives the 2 x 3 matrix from the template's
    (y, z) metres to picture pixels and how well the two agree, 0 to 1 (.35 is a clear match)."""
    V, T, ear = tpl or template()
    shade, use, mid, size, solid = hollows(V, T, ear)
    n = len(shade)
    L = cv2.cvtColor(picture, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
    skin = seg == SKIN
    x0, y0 = np.maximum(np.array(around) - tall, 0).astype(int)
    near = np.zeros_like(skin)
    near[y0:y0 + int(2 * tall), x0:x0 + int(2 * tall)] = True
    L = np.where(skin, L, np.percentile(L[skin & near], 5))         # hair behind an ear is only "deep", whatever its shine
    yy, xx = np.nonzero(use)
    inside = solid[yy, xx]
    r = n // 14 | 1                                               # just behind and above an ear there is hair, if there is any
    ring = (cv2.dilate(solid.astype(np.uint8), np.ones((r, r))) > 0) & ~solid & use
    ry, rx = np.nonzero(solid)
    ring[:, :int(np.median(rx))] = False
    ring[int(ry.min() + .6 * np.ptp(ry)):] = False
    ring = ring[yy, xx]
    s0 = n * .72 / size
    Y, Zt = (xx + .5 - n / 2) / s0, (n / 2 - yy - .5) / s0          # metres about the ear's middle

    def matrix(p):
        x, y, h, a, t = p
        k = h / size
        c, s = np.cos(t), np.sin(t)
        return np.array([[c * k * a, s * k, x], [s * k * a, -c * k, y]])

    def score(p, im, sh):
        M = matrix(p)
        px = np.stack([Y, Zt, np.ones_like(Y)], 1) @ M.T
        v = cv2.remap(im, px[None, :, 0].astype(np.float32), px[None, :, 1].astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[0]
        v = v - v.mean()
        on = cv2.remap(skin_, px[None, inside, 0].astype(np.float32), px[None, inside, 1].astype(np.float32), cv2.INTER_LINEAR)[0].mean()
        out = cv2.remap(skin_, px[None, ring, 0].astype(np.float32), px[None, ring, 1].astype(np.float32), cv2.INTER_LINEAR)[0].mean()
        far = max(0, np.hypot(x_(p), y_(p)) - .35)
        return float((v * sh).sum() / (np.linalg.norm(v) * np.linalg.norm(sh) + 1e-6)) - .5 * max(0, abs(np.log(p[3])) - .25) - .4 * max(0, abs(p[4]) - .35) \
            - 2. * np.log(p[2] / tall) ** 2 - 1.5 * (1 - on) - .5 * out - far
    skin_ = cv2.GaussianBlur(skin.astype(np.float32), (0, 0), 1)
    x_, y_ = (lambda p: (p[0] - around[0]) / tall), (lambda p: (p[1] - around[1]) / tall)
    def soft(k):
        q = cv2.GaussianBlur(shade, (0, 0), k * n * .72)[yy, xx]
        return cv2.GaussianBlur(L, (0, 0), k * tall), q - q.mean()
    bounds = [(around[0] - .5 * tall, around[0] + .5 * tall), (around[1] - .5 * tall, around[1] + .5 * tall), (.75 * tall, 1.3 * tall), (.7, 1.5), (-.4, .5)]
    im, sh = soft(.035)
    r = differential_evolution(lambda p: -score(p, im, sh), bounds, popsize=20, maxiter=60, seed=0, tol=1e-4, polish=False)
    im, sh = soft(.015)
    r = minimize(lambda p: -score(p, im, sh), r.x, method='Nelder-Mead')
    best, res = [r.x], [r]
    M = matrix(best[0])
    M[:, 2] -= M[:, :2] @ mid
    return M, -res[0].fun, best[0]


def drawn(c, seg_front):
    """On the front close-up: the height of the lobes and how far the ears stand out, in metres, or None if hair hides them."""
    px = (c.face * 1. - c.head_box[:2]) * len(seg_front) / c.head_box[2]
    F = c.head_view(None, len(seg_front) / 1024)
    unit = px[8, 1] - px[36:48, 1].mean()
    lobes, outs = [], []
    for edge, sg in ((px[0:4, 0].min(), -1), (px[13:17, 0].max(), 1)):
        col = np.round(edge + sg * unit * np.linspace(.03, .10, 6)).astype(int)
        rows = np.arange(int(px[27, 1]), int(px[8, 1]))
        m = seg_front[rows][:, col] == SKIN
        if m.any(0).sum() < 4 or m.sum(0).max() < .15 * unit:
            return None
        lobes.append(np.max([rows[np.flatnonzero(q)].max() for q in m.T if q.any()]))
        band = seg_front[rows[0]:int(lobes[-1])] == SKIN
        x = np.flatnonzero(band.sum(0) > .05 * unit)
        outs.append(abs((x.max() if sg > 0 else x.min()) - F.translation[0]) / F.scale)
    return (F.translation[1] - np.mean(lobes)) / F.scale, float(np.mean(outs))


def shifted(im, at, tall, rise, nearest=False):
    """The picture with its ear moved up by `rise` pixels and everything a full ear away left alone."""
    y, x = np.mgrid[:im.shape[0], :im.shape[1]].astype(np.float32)
    d = np.hypot((x - at[0]) / (.75 * tall), (y - at[1]) / tall)
    w = np.clip((1.7 - d) / 1.0, 0, 1)
    w = w * w * (3 - 2 * w)
    return cv2.remap(im, x, y + (w * rise).astype(np.float32), cv2.INTER_NEAREST if nearest else cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def flatten(P, T, inside):
    """The scan's own ear pulled flat: the marked patch becomes the calm surface its border asks for."""
    from scipy.sparse import diags
    from scipy.sparse.linalg import cg
    i = np.flatnonzero(inside)
    g = graph(T, len(P))
    A = diags(np.asarray(g.sum(1)).ravel()) - g
    A = A[i]
    lhs = A[:, i] + diags(np.full(len(i), 1e-5))
    P = P.copy()
    far = np.flatnonzero(~inside)
    B = -(A[:, far] @ P[far]) + 1e-5 * P[i]
    jac = diags(1 / lhs.diagonal())
    P[i] = np.stack([cg(lhs, B[:, k], x0=P[i, k], rtol=1e-6, maxiter=2000, M=jac)[0] for k in range(3)], 1)
    return P


def place(P, T, M, view, rise, out, sign, tpl=None):
    """One closed ear on the flattened head. Returns its vertices, triangles and how surely each is ear."""
    V, t, ear = tpl or template()
    A = np.array([[M[0, 0], M[0, 1]], [M[1, 0], M[1, 1]]])
    q = np.c_[V[:, 1:], np.ones(len(V))] @ M.T                      # left picture pixels -> the head's own y and z
    s = view.scale
    y, z = (q[:, 0] - view.translation[0]) / s, (view.translation[1] - q[:, 1]) / s + rise
    k = np.sqrt(abs(np.linalg.det(A))) / s                          # as much as it grew in the picture
    # the head's side under the ear, as a height map
    res = 1500.
    lo = np.array([y.min(), z.min()]) - .01
    n = int((max(np.ptp(y), np.ptp(z)) + .02) * res)
    side = zbuf(np.stack([(P[:, 1] - lo[0]) * res, (P[:, 2] - lo[1]) * res], 1), -sign * P[:, 0], T, n, n)
    side = -np.where(side < 1e8, side, 0).astype(np.float32)
    head = cv2.remap(side, ((y - lo[0]) * res)[None].astype(np.float32), ((z - lo[1]) * res)[None].astype(np.float32), cv2.INTER_LINEAR)[0]
    g = graph(t, len(V))
    d = np.asarray(g.sum(1)).ravel()
    base = V[:, 0].copy()
    inner = np.flatnonzero(ear > .5)
    from scipy.sparse import diags
    from scipy.sparse.linalg import spsolve
    L = (diags(d) - g).tocsr()[inner]
    rest = np.setdiff1d(np.arange(len(V)), inner)
    base[inner] = spsolve(L[:, inner].tocsc(), -(L[:, rest] @ base[rest]))
    stand = (V[:, 0] - base) * k
    if out:
        stand *= np.clip((out - head[inner].mean()) / stand.max(), .75, 1.5)
    e = np.sort(np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]]), 1)
    u, cnt = np.unique(e, axis=0, return_counts=True)
    rim = np.unique(u[cnt == 1])
    dist = csgraph.dijkstra(g, indices=rim, min_only=True, unweighted=True)
    sink = .0025 * np.clip(1 - dist / 9, 0, 1) ** 2                 # the outer rim dips under the cheek and scalp
    x = head + stand - sink
    W = np.stack([sign * x, y, z], 1)
    # closed at the back, inside the head
    deep = W.copy()
    deep[:, 0] = sign * (head.min() - .008)
    f = np.concatenate([t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]]])
    rimset = {tuple(p) for p in u[cnt == 1]}
    b = np.array([p for p in f if tuple(sorted(p)) in rimset])
    m = len(V)
    wall = np.concatenate([np.stack([b[:, 1], b[:, 0], b[:, 0] + m], 1), np.stack([b[:, 1], b[:, 0] + m, b[:, 1] + m], 1)])
    tt = np.concatenate([t, t[:, ::-1] + m, wall])
    return np.concatenate([W, deep]), (tt if sign > 0 else tt[:, ::-1]).astype(np.int32), np.r_[ear, np.zeros(m)]
