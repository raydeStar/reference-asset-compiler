"""The two scans, a pair of drawn-to-measure ears and two template hands -> the pieces the game mesh is made of.

  python pieces.py <character.json> --prepare      then fuse.py in Blender, then      python pieces.py <character.json>

`--prepare` leans the head scan onto the body scan; fuse.py makes one closed surface of them; this then cuts that surface
into outfit, hair, face and arms along smooth lines. Neighbours share their border exactly, so nothing shows between them.
Writes body/pieces.npz and scratch/lab-cut.jpg.
"""
import json
import os
import sys

import cv2
import numpy as np
from common import CLOTH, CORES, HAIR, SKIN, Character, at_neckline, averaging, backdrop_mask, big_pieces, compact, drawn_shape, graph, head_rules, islands, look, normals, on_the_neck, vp, zbuf
from joblib import Parallel, delayed
from joblib.externals.loky import get_reusable_executor
from PIL import Image
from reference_asset_compiler import template_hands as th
from scipy import sparse
from scipy.interpolate import RBFInterpolator
from scipy.sparse.csgraph import connected_components
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

FINGERS = ('thumb', 'index', 'middle', 'ring', 'pinky')
BODY_VERTS = 13380        # hm08's own skin; the rest are helper shapes
out = {}


def piece(P, T, m, name):
    piece_of(P, T[m[T].all(1)], name)


def piece_of(P, T, name):
    V, t, _ = compact(P, T)
    out[name + '_V'], out[name + '_T'] = V.astype(np.float32), t
    print(name, len(V))


def split(P, T, F):
    """Cut the triangles where one class gives way to another, so a border is a smooth line and not a row of teeth.

    F holds how strongly each vertex belongs to each class, smooth over the surface. Returns the mesh with the new vertices
    and each triangle's class."""
    F = F.copy()
    kind = np.full(len(T), -1)
    for k in range(F.shape[1] - 1):
        d = F[:, k] - F[:, k + 1:].max(1)
        live = kind < 0
        e0 = np.abs(d)
        # a vertex almost on the line goes onto it: no slivers
        E = np.unique(np.sort(np.concatenate([T[live][:, [0, 1]], T[live][:, [1, 2]], T[live][:, [2, 0]]]), 1), axis=0)
        X = E[d[E[:, 0]] * d[E[:, 1]] < 0]
        t = e0[X[:, 0]] / (e0[X[:, 0]] + e0[X[:, 1]])
        d[X[t < .12, 0]] = 0
        d[X[t > .88, 1]] = 0
        X = X[d[X[:, 0]] * d[X[:, 1]] < 0]
        t = np.abs(d[X[:, 0]]) / (np.abs(d[X[:, 0]]) + np.abs(d[X[:, 1]]))
        n = len(P)
        P = np.concatenate([P, P[X[:, 0]] * (1 - t)[:, None] + P[X[:, 1]] * t[:, None]])
        F = np.concatenate([F, F[X[:, 0]] * (1 - t)[:, None] + F[X[:, 1]] * t[:, None]])
        d = np.r_[d, np.zeros(len(X))]
        key = X[:, 0].astype(np.int64) * n + X[:, 1]                # sorted, as np.unique leaves them

        def on(i, j):
            q = np.minimum(i, j).astype(np.int64) * n + np.maximum(i, j)
            at = np.minimum(np.searchsorted(key, q), max(len(key) - 1, 0))
            return np.where(key[at] == q, n + at, -1) if len(key) else np.full(len(i), -1)
        out_T, out_k = [T[~live]], [kind[~live]]
        t0 = T[live]
        m = np.stack([on(t0[:, i], t0[:, (i + 1) % 3]) for i in range(3)], 1)
        c = (m >= 0).sum(1)
        out_T.append(t0[c == 0])
        for i in range(3):
            u, v, w, a = t0[:, i], t0[:, (i + 1) % 3], t0[:, (i + 2) % 3], m[:, i]
            q = (c == 1) & (a >= 0)                                # the line runs into the opposite corner
            out_T += [np.stack([u, a, w], 1)[q], np.stack([a, v, w], 1)[q]]
            q = (c == 2) & (m[:, (i + 1) % 3] < 0)                 # it crosses the two edges that meet at u
            b_ = m[:, (i + 2) % 3]
            out_T += [np.stack([u, a, b_], 1)[q], np.stack([a, v, w], 1)[q], np.stack([a, w, b_], 1)[q]]
        new = np.concatenate(out_T[1:])
        kind = np.r_[out_k[0], np.where(d[new].sum(1) > 0, k, -1)]
        T = np.concatenate([out_T[0], new]).astype(np.int32)
    kind[kind < 0] = F.shape[1] - 1
    return P, T, kind


def folds(P, T):
    """Averaging over the surface that hardly passes a crease."""
    N, g = normals(P, T), graph(T, len(P)).tocoo()
    i, j = g.row, g.col
    d = P[j] - P[i]
    fold = np.einsum('ij,ij->i', N[i] - N[j], d) / (np.einsum('ij,ij->i', d, d) + 1e-12)    # above 0 in a crease, per metre
    W = sparse.csr_matrix((np.exp(-np.clip(fold, 0, 600) / 60), (i, j)), g.shape)
    return sparse.diags(1 / np.maximum(np.asarray(W.sum(1)).ravel(), 1e-9)) @ W


def borders(P, T, lab, sure, classes, rounds=150, plain=12):
    """Labels -> smooth class strengths whose borders settle into the creases, where cloth really meets skin.

    Where no picture saw the surface (`sure` near 0: the inside of a collar) it follows what it is joined to without a crease."""
    g, M = graph(T, len(P)), folds(P, T)
    X0 = np.eye(classes, dtype=np.float32)[lab]
    M = M.astype(np.float32)
    keep = (.002 + .06 * sure[:, None]).astype(np.float32)
    X = X0 * (sure[:, None] > .2)
    for _ in range(rounds):
        X = (1 - keep) * (M @ X) + keep * X0 * (sure[:, None] > .2)
    X /= X.sum(1, keepdims=True) + 1e-9
    M = averaging(g.tocsr()).astype(np.float32)
    for _ in range(plain):
        X = M @ X
    return X


def drape(c, P, T, fr, bare=()):
    """Trousers read skin tight at the seat in a scan: let the cloth hang. And taper the forearms, which come out round."""
    if c.creature:                                                 # neither is so of a cartoon body, drawn round
        return P
    k, hip = c.k, c.joint('l_hip')[1]
    M = averaging(graph(T, len(P)))
    seat = c.opt('seat_z', .846) * hip
    w = np.clip(1 - np.abs(P[:, 2] - seat) / (.16 * k), 0, 1) * np.clip((P[:, 1] - .02) / .03, 0, 1) * np.clip((.155 * k - np.abs(P[:, 0])) / .03, 0, 1)
    w = np.sqrt(np.clip(w * 1.6, 0, 1))[:, None]
    for _ in range(c.opt('seat_rounds', 500)):
        P = P + w * (M @ P - P)
    for s, sd in (('l', 1), ('r', -1)):
        if s in bare:                                              # no sleeve to be tapered
            continue
        wr, el = c.metres(c.points['hands'][s][0]), c.joint(f'{s}_elbow')
        ln = np.linalg.norm(wr - el)
        a = (wr - el) / ln
        q = (fr > -.03) & (P[:, 0] * sd > .5 * abs(el[0]))
        al = (P[:, [0, 2]] - el) @ a
        bins = np.linspace(max(.03, al[q].min() + .01), ln + .01, 16)
        mid, dep, wide = [], [], []
        for x in bins:
            y = P[q & (np.abs(al - x) < .006)]
            u = (y[:, [0, 2]] - el) @ [-a[1], a[0]]
            mid.append((y[:, 1].min() + y[:, 1].max()) / 2), dep.append(np.ptp(y[:, 1])), wide.append(np.ptp(u))
        # a forearm is about as deep as it is wide, less at the wrist
        want = np.array(wide) * np.interp(bins / ln, [.2, .6, 1.], [1.05, .95, .80])
        f = np.clip(want / np.array(dep), .6, 1)
        print(s, 'forearm depth cm', (np.array(dep) * 100).round(1)[::3], '->', (np.array(dep) * f * 100).round(1)[::3])
        m, z = np.interp(al, bins, mid), np.interp(al, bins, f)
        P[q, 1] = (m + (P[:, 1] - m) * z)[q]
    return P


def apart(P, lab, B, lb, zs, cell=.004):
    """On a grid round the head: above 0 nearer to skin and hair than to cloth, in metres from the middle between them. With
    `collar: body` the close-up rules there only. Its own copy of a standing collar, cut off flat, never lies on the body's."""
    high = B[:, 2] > zs
    own = cKDTree(np.concatenate([P[lab != CLOTH], B[high & (lb != 0)]]))
    worn = cKDTree(np.concatenate([P[lab == CLOTH], B[(B[:, 2] > zs - .1) & (lb == 0)]]))
    lo, hi = P.min(0) - .03, P.max(0) + .03
    ax = [np.arange(a, b, cell) for a, b in zip(lo, hi)]
    q = np.stack(np.meshgrid(*ax, indexing='ij'), -1).reshape(-1, 3)
    d = (worn.query(q, workers=CORES)[0] - own.query(q, workers=CORES)[0]) / 2
    return {'apart': d.reshape([len(a) for a in ax]).astype(np.float32), 'apart_at': np.array([*lo, cell])}


def onto_body(c, P, T, B, BT, bare=(), hair=None, lab=None, lb=None):
    """Where the close-up head meets the body scan it leans onto the body's own shirt. Returns the join too, the height
    above which all of the close-up counts, and what `apart` found."""
    N, NB = normals(P, T), normals(B, BT)
    zs = P[:, 2].min() + .013
    if c.creature:                                   # a big head's close-up shows his elbows too: it rules from the shoulders up
        zs = max(zs, c.joint('l_shoulder')[1])
    xs = np.percentile(np.abs(P[(P[:, 2] < zs + .01) & (P[:, 2] > zs - .02), 0]), 99.5) - .022
    over, room = c.chin_z, {}
    if c.opt('collar', 'close-up') == 'body':        # the join goes round the neck, under the chin
        zs = max(zs, c.chin_z - .035 * c.r)
        room = apart(P, lab, B, lb, zs)
        over = max(over, np.percentile(B[lb == 0, 2], 99.99) + .02)      # a standing collar is higher than the chin
    if len(bare):                                    # clear of an armhole, where two scans never quite agree, but with all of a wide head of hair
        far = np.abs(c.joint('l_shoulder')[0])
        q = (np.abs(np.abs(B[:, 0]) - far) < .01) & (B[:, 2] < c.joint('l_shoulder')[1] + .08)
        xs, over = min(xs, .8 * far), min(over, B[q, 2].max() + .012)

    def inside(X):                                   # above 0 the head's scan rules, below it the body's
        low = head_rules({'join': (zs, xs, 0), **room}, X)
        return np.maximum(low, X[:, 2] - over) if len(bare) else low
    in_ = inside(P)
    near = np.flatnonzero(in_ < .10)
    pick = near[(np.abs(in_[near]) < .012) & ((lab[near] == SKIN) if room else True)]
    pick = np.random.default_rng(1).choice(pick, min(4000, len(pick)), replace=False)
    d, j = cKDTree(np.c_[B, NB * .02]).query(np.c_[P[pick], N[pick] * .02], workers=CORES)
    o = B[j] - P[pick]
    ok = (np.linalg.norm(o, axis=1) < .06) & ((NB[j] * N[pick]).sum(1) > .6)
    o = (o * NB[j]).sum(1, keepdims=True) * NB[j]    # towards or away from the shirt, never along it
    print('collar moves mm', np.percentile(np.linalg.norm(o[ok], axis=1) * 1000, [5, 50, 95]).round(1), 'join at', round(zs, 3), round(xs, 3))
    rb = RBFInterpolator(P[pick][ok], o[ok], kernel='linear', smoothing=.1, neighbors=150)
    mv = np.concatenate(Parallel(CORES)(delayed(rb)(q) for q in np.array_split(P[near], 30)))      # a small system for every point: each core takes a share
    get_reusable_executor().shutdown(wait=True)      # or its helpers hold this step's log open after it has ended
    _, jj = cKDTree(P[near]).query(P[near], k=24, workers=CORES)
    mv = mv[jj].mean(1)[jj].mean(1)
    w = np.clip(1 - (in_[near] - .008) / .09, 0, 1)
    if len(bare) and hair is not None:               # strands and braids hang in front of the shirt; they are no part of it
        w = w * ~hair[near]
    P = P.copy()
    P[near] += mv * (w * w * (3 - 2 * w))[:, None]
    return P, (zs, xs, .012), over, room


def own_hands(c, B, fr):
    """The scan keeps its hands (a creature's, a glove's): only where the drawn joints lie inside them, for the paint."""
    wrists = []
    for s, sd in (('l', 1), ('r', -1)):
        a2, el = c.metres(c.points['hands'][s]), c.joint(f'{s}_elbow')
        A = B[(fr > -.02) & (B[:, 0] * sd > .5 * abs(el[0]))]
        d, j = cKDTree(A[:, [0, 2]]).query(a2, k=60)
        y = A[j, 1]
        out[f'hand_{s}_J'] = np.c_[a2[:, 0], (y.min(1) + y.max(1)) / 2, a2[:, 1]]
        wrists.append((s, sd, el, a2[0], None))
    return wrists


def finger_width(c, V, w, ix, s, J, most=1.4):
    """How much thicker the drawn fingers are than the template's, over the outer two joints of all four, where they stand apart."""
    art = backdrop_mask(np.asarray(Image.open(c.f('ref/front.png')).convert('RGB')))
    got = []
    for i, f in enumerate(FINGERS[1:], 1):
        for q in (1, 2):
            a, b = J[1 + 4 * i + q][[0, 2]], J[2 + 4 * i + q][[0, 2]]
            on, e = w[:, ix[f'{f}_0{q + 1}_{s}']] > .5, (b - a) / np.linalg.norm(b - a)
            side, along = np.array([-e[1], e[0]]), (V[:, [0, 2]] - a) @ e / np.linalg.norm(b - a)
            for at in (.35, .6):
                m = on & (np.abs(along - at) < .3)
                if m.sum() < 6:
                    continue
                t = np.arange(0, .02 * c.k, .0002)
                p = a + (b - a) * at + np.stack([side, -side])[:, None] * t[:, None]
                px = np.stack([p[..., 0] * c.S + c.cx, c.floor - p[..., 1] * c.S], -1).round().astype(int)
                off = ~art[px[..., 1].clip(0, art.shape[0] - 1), px[..., 0].clip(0, art.shape[1] - 1)]
                if off.any(1).all() and not off[:, 0].any():               # open backdrop on both sides
                    got.append(t[off.argmax(1)].sum() / np.ptp((V[m][:, [0, 2]] - a) @ side))
    return float(np.clip(np.median(got), 1, most)) if len(got) > 3 else 1.


def thicker(V, w, ix, s, J, by):
    """The fingers grown about their own bones, the palm and the lengths left alone."""
    move = np.zeros_like(V)
    for i, f in enumerate(FINGERS):
        for q in range(f == 'thumb', 3):                            # the thumb's first bone lies in the palm
            a, b = J[1 + 4 * i + q], J[2 + 4 * i + q]
            e = (b - a) / np.linalg.norm(b - a)
            r = V - a
            move += w[:, ix[f'{f}_0{q + 1}_{s}']][:, None] * (r - np.outer(r @ e, e)) * (by - 1)
    return V + move


def web(was, V, T, w, rounds=30):
    """Where a finger meets the palm the two were moved differently: the move is evened out there, or the skin between folds."""
    f = w.reshape(len(w), 5, 3).sum(2).max(1)                       # 1 on a finger, 0 on the palm
    soft = np.clip(4 * f * (1 - f), 0, 1)
    M = averaging(graph(T, len(V)))
    for _ in range(3):                                              # and a little way round
        soft = np.maximum(soft, .8 * (M @ soft))
    move = V - was
    for _ in range(rounds):
        move += soft[:, None] * (M @ move - move)
    return was + move


def tucked(V, T, H, F, al):
    """The forearm's end drawn in under the hand's skin over its last centimetre, so the two cross without a step."""
    e = np.clip((al + .054) / .012, 0, 1)
    e, N = e * e * (3 - 2 * e), normals(V, T)
    q = np.flatnonzero(e > 0)
    if not len(q):
        return V
    M = H[F]
    pts = np.concatenate([M[:, 0] * a + M[:, 1] * b + M[:, 2] * (1 - a - b) for a in np.linspace(0, 1, 7) for b in np.linspace(0, 1 - a, 7)])
    pts = pts[cKDTree(V[q]).query(pts, distance_upper_bound=.012)[0] < .012]
    if len(pts) < 50:
        return V
    near = pts[cKDTree(pts).query(V[q], k=4)[1]].mean(1)
    h = np.clip(((near - V[q]) * N[q]).sum(1) - .0008, -.006, .003)
    V = V.copy()
    V[q] += N[q] * (h * e[q])[:, None]
    return V


def hands(c, B, N, T, fr):
    if c.opt('hands', 'scan' if c.creature else 'template') == 'scan':
        return own_hands(c, B, fr)
    path = os.environ.get('RAC_HUMAN_TEMPLATE')
    if not path:
        raise SystemExit('set RAC_HUMAN_TEMPLATE to the hm08 template (.npz from scripts/blender/export_human_template.py)')
    z = np.load(path, allow_pickle=True)
    ix = {str(x): i for i, x in enumerate(z['bone_names'])}
    tv, tw = z['verts'].astype(float), z['weights'].astype(float)
    wrists = []
    for s, sd in (('l', 1), ('r', -1)):
        a2 = c.metres(c.points['hands'][s])
        m = th.hand_vertices(tv, tw, ix, s, .3, .07)
        m[BODY_VERTS:] = False
        k = th.polygons_within(m, z['loops'], z['loop_starts'], z['loop_totals'])
        poly = [z['loops'][a:a + n] for a, n in zip(z['loop_starts'][k], z['loop_totals'][k])]
        tri = np.array([[p[0], p[i], p[i + 1]] for p in poly for i in range(1, len(p) - 1)])
        J = [th.landmarks(tv, tw, ix, s)['wrist']]
        for f in FINGERS:                                   # a joint is where two bones' weights meet
            w, prev = [tw[:, ix[f'{f}_0{i}_{s}']] for i in (1, 2, 3)], tw[:, ix[f'hand_{s}']]
            for i in range(3):
                q = prev * w[i]
                J.append((tv * q[:, None]).sum(0) / q.sum())
                prev = w[i]
            dv = J[-1] - J[-2]
            dv /= np.linalg.norm(dv)
            J.append(J[-1] + dv * ((tv[w[2] > .5] - J[-1]) @ dv).max())
        J = np.array(J)
        arm = (fr > 0) & (B[:, 0] * sd > 0)
        el, wa = c.joint(f'{s}_elbow'), a2[0]
        ax = (wa - el) / np.linalg.norm(wa - el)

        def mid(o):
            y = B[arm & (np.abs((B[:, [0, 2]] - wa) @ ax - o) < .006), 1]
            return (y.min() + y.max()) / 2
        y0 = mid(-.005)
        slope = np.clip((y0 - mid(-.06)) / .055, -.3, .3)
        tgt = {q: np.array([a2[i][0], y0 + (slope * .09 if i else 0), a2[i][1]]) for q, i in (('wrist', 0), ('index', 5), ('middle', 9), ('pinky', 17))}
        src = {'wrist': J[0], 'index': J[5], 'middle': J[9], 'pinky': J[17]}
        if c.opt('palms', 'as drawn') == 'as drawn':
            tgt = turned(c, s, a2, tgt, src)
        rot, sc = th.fit(src, tgt)
        V, Q = th.place(tv, src, tgt, rot, sc), th.place(J, src, tgt, rot, sc)
        u = np.unique(tri)
        X, Q2, kn, placed = V[u][:, [0, 2]], Q[:, [0, 2]], [0, 5, 9, 13, 17], V[u].copy()
        print(s, 'hand scale', round(sc, 3), 'fingers off by mm', (np.linalg.norm(Q2 - a2, axis=1) * 1000).round().astype(int).tolist())
        D = RBFInterpolator(Q2[kn], a2[kn] - Q2[kn], kernel='thin_plate_spline', smoothing=1e-6)(X)
        fw, own = np.zeros(len(u)), np.zeros_like(D)
        for i, f in enumerate(FINGERS):
            for q in range(3):
                j = 1 + 4 * i + q
                a, b, p, e = Q2[j], Q2[j + 1], a2[j], a2[j + 1]
                e0, e1 = (b - a) / np.linalg.norm(b - a), (e - p) / np.linalg.norm(e - p)
                st = np.clip(np.linalg.norm(e - p) / np.linalg.norm(b - a), .6, 1.15 if q == 2 else 1.5)
                rel = X - a
                Y = p + np.outer(rel @ e0 * st, e1) + np.outer(rel @ [-e0[1], e0[0]], [-e1[1], e1[0]])
                w = tw[u][:, ix[f'{f}_0{q + 1}_{s}']]
                own += w[:, None] * (Y - X)
                fw += w
        back = np.clip(1 + ((X - wa) @ ax) / .02, 0, 1)[:, None]
        V[u[:, None], [0, 2]] += (D * (1 - fw[:, None]) + own) * back
        J3 = Q.copy()
        J3[:, [0, 2]] = a2
        fat = finger_width(c, V[u], tw[u], ix, s, J3)
        print(s, 'fingers', round(fat, 2), 'times as thick as the template\'s')
        V[u] = thicker(V[u], tw[u], ix, s, J3, fat)
        V[u] = web(placed, V[u], np.searchsorted(u, tri), tw[u][:, [ix[f'{f}_0{q}_{s}'] for f in FINGERS for q in (1, 2, 3)]])
        # behind the wrist it becomes the scan's own forearm, then slips just under it
        al = (V[u][:, [0, 2]] - wa) @ ax
        bw = np.clip((-.004 - al) / .032, 0, 1)
        bw = (bw * bw * (3 - 2 * bw))[:, None]
        A, An = B[arm], N[arm]
        ring = lambda X, Y: round_the_arm((Y[:, [0, 2]] - wa) @ ax, Y, X, wa, ax)  # noqa: E731
        near_ = np.abs((A[:, [0, 2]] - wa) @ ax + .036) < .04
        A, An = A[near_], An[near_]
        d, jj = cKDTree(ring(A, A)).query(ring(V[u], V[u]), k=6)
        g = 1 / (d + .02)
        g = (g / g.sum(1, keepdims=True))[..., None]
        under = (A[jj] * g).sum(1) - (An[jj] * g).sum(1) * (.0015 * np.clip((-al - .042) / .015, 0, 1))[:, None]
        V[u] = V[u] * (1 - bw) + under * bw
        use = np.zeros(len(V), bool)
        use[u] = al > -.064
        used = tri[use[tri].all(1)]
        piece(V, used, use, 'hand_' + s)
        out[f'hand_{s}_w'] = tw[np.unique(used)].astype(np.float32)
        out[f'hand_{s}_J'] = J3
        wrists.append((s, sd, el, wa, ax))
    return wrists


def round_the_arm(al, X, body, wa, ax):
    """Places on a forearm as height along it and direction round its own middle, so a thin wrist finds the whole outline."""
    bl = (body[:, [0, 2]] - wa) @ ax
    at = np.arange(-.08, .0201, .004)
    u = np.c_[(body[:, [0, 2]] - wa) @ [-ax[1], ax[0]], body[:, 1]]
    lo, hi = (np.array([[f(u[np.abs(bl - a) < .006, i]) if (np.abs(bl - a) < .006).sum() > 5 else np.nan for i in (0, 1)] for a in at]) for f in (np.min, np.max))
    ok = np.isfinite(lo[:, 0])
    x = np.c_[(X[:, [0, 2]] - wa) @ [-ax[1], ax[0]], X[:, 1]]
    v = np.stack([(x[:, i] - np.interp(al, at[ok], (lo + hi)[ok, i] / 2)) / np.interp(al, at[ok], (hi - lo)[ok, i] / 2) for i in (0, 1)], 1)
    v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    return np.c_[al / .02, v]


def turned(c, s, a2, tgt, src):
    """Give the hand its turn about its own axis: a palm drawn narrower than the template's is turned away from the viewer.

    The knuckle line's drawn width against its true width gives the angle; the thumb's side says which way."""
    across = lambda m: np.linalg.norm(m['index'] - m['pinky']) / np.linalg.norm(m['middle'] - m['wrist'])  # noqa: E731
    # .85: what a palm drawn square to the viewer measures, the detector's knuckles being closer together than the template's
    ratio = across({k: np.array([v[0], 0, v[2]]) for k, v in tgt.items()}) / across(src) / .85
    ang = np.degrees(np.arccos(np.clip(ratio, .3, 1)))
    ax = (a2[9] - a2[0]) / np.linalg.norm(a2[9] - a2[0])
    side = a2[5] - a2[17]
    side = side - ax * (side @ ax)
    thumb = (a2[4] - a2[5]) @ side / (side @ side)          # how far the thumb stands out beyond the index knuckle
    toward = -1 if thumb < .55 else 1                       # tucked in front of the palm: the index side has come forward
    if ang < 22:
        return tgt
    width = np.linalg.norm(side) * np.tan(np.radians(ang))
    out_ = dict(tgt)
    out_['index'] = tgt['index'] + [0, toward * width / 2, 0]
    out_['pinky'] = tgt['pinky'] - [0, toward * width / 2, 0]
    print(s, f'palm turned {ang:.0f} degrees', 'index side forward' if toward < 0 else 'index side back')
    return out_


def no_lip(P, T, H, cell=.0008, over=.0015):
    """The body without the paper-thin lip a scan leaves round the soles, where the drawing has a shadow on the floor: what lies
    lower than a hundredth of the height comes in to the outline a little further up."""
    up, floor = .016 * H, P[:, 2].min()
    tri = P[T[(P[T][..., 2].min(1) < floor + up) & (P[T][..., 2].max(1) >= floor + up)]]
    low = np.flatnonzero(P[:, 2] < floor + .012 * H)
    if not len(tri) or not len(low):
        return P
    s = tri[..., 2] - floor - up
    q = [np.where((s[:, i] * s[:, j] < 0)[:, None], tri[:, i] + (tri[:, j] - tri[:, i]) * (s[:, i] / np.where(s[:, i] == s[:, j], 1, s[:, i] - s[:, j]))[:, None], np.nan)[:, :2]
         for i, j in ((0, 1), (1, 2), (2, 0))]
    at = P[low][:, :2].min(0) - 8 * cell
    size = np.ceil((P[low][:, :2].max(0) - at) / cell).astype(int) + 8
    im = np.zeros(size[::-1], np.uint8)
    for e in np.stack(q, 1):
        e = e[np.isfinite(e[:, 0])]
        if len(e) == 2:
            a, b = np.round((e - at) / cell).astype(int).tolist()
            cv2.line(im, a, b, 1)
    ring, _ = cv2.findContours(im, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    inside = cv2.drawContours(np.zeros_like(im), ring, -1, 1, -1)
    px = np.round((P[low][:, :2] - at) / cell).astype(int).clip(0, size - 1)
    out = inside[px[:, 1], px[:, 0]] == 0
    edge = np.concatenate([r[:, 0] for r in ring]) * cell + at
    d, j = cKDTree(edge).query(P[low][:, :2], workers=CORES)
    far = out & (d > over)
    P = P.copy()
    away = (P[low[far]][:, :2] - edge[j[far]]) / d[far][:, None]
    P[low[far], :2] = edge[j[far]] + away * over
    print(f'a lip round the soles, {1000 * d[far].max():.0f} mm wide at most, taken in' if far.any() else 'no lip round the soles')
    return P


def facing(c, name):
    """(which axis runs across a picture of the body and which away from it, with their signs; its scale; where the pictures' 0, 0 is)"""
    S, tx, ty = (c.S, c.cx, c.floor) if name == 'front' else json.load(open(c.f('body/views.json')))[name][:3]
    across, _, away = vp.VIEW_AXES[name]
    (h, hs), (d, ds) = ((int(np.abs(a).argmax()), float(np.sign(a[np.abs(a).argmax()]))) for a in (across, away))
    return (h, hs, d, ds), S, tx, ty


def levels(c, d):
    """`level`: where the scan has lumps and cords the drawing does not. In each region, outlined on the front drawing or the picture
    `in` names, the surface nearest to it runs evenly from edge to edge, and what `raised` lists (a `line`, a `ring` of x, y, radius, an `area`) stands up from it by `mm`. For fuse.py."""
    up = lambda X: head_rules(d, X) > 0  # noqa: E731
    V, T, n = [], [], 0
    for k, keep in (('body', False), ('head', True)):
        P, t = d[k + '_V'].astype(float), d[k + '_T']
        V.append(P)
        T.append(t[(up(P) == keep)[t].all(1)] + n)
        n += len(P)
    V, T = np.concatenate(V), np.concatenate(T)
    out = {}
    for i, g in enumerate(c.opt('level', [])):
        ring = np.array(g['points'], float)
        k = 2                                                      # cells to a drawing pixel
        (h_, hs, d_, ds), S, tx, ty = side = facing(c, g.get('in', 'front'))
        U, D = V[:, h_] * hs, V[:, d_] * ds
        x0, y0 = ring.min(0) - 6
        w, h = (((ring.max(0) + 6) - [x0, y0]) * k).astype(int)
        px = (np.c_[U * S + tx, ty - V[:, 2] * S] - [x0, y0]) * k
        t = T[((px > -9) & (px < [w + 9, h + 9])).all(1)[T].all(1)]
        t = t[D[t].mean(1) < np.median(D[t]) + .12]
        Z = zbuf(px - .5, D, t, h, w)
        mask = np.zeros((h, w), np.uint8)
        cv2.fillPoly(mask, [np.round((ring - [x0, y0]) * k).astype(np.int32)], 1)
        inside = (mask > 0) | (Z > 1e6)
        at = -np.ones((h, w), int)
        at[inside] = np.arange(inside.sum())
        A, b = sparse.lil_matrix((inside.sum(),) * 2), np.zeros(inside.sum())
        for y, x in zip(*np.nonzero(inside)):
            j = at[y, x]
            for v, u in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= v < h and 0 <= u < w:
                    A[j, j] += 1
                    if inside[v, u]:
                        A[j, at[v, u]] -= 1
                    else:
                        b[j] += Z[v, u]
        Z[inside] = spsolve(A.tocsr(), b)
        for r in g.get('raised', []):                               # round in section: `half` pixels to either side of its line, or in from its edge
            f, half = 8, r.get('half', 1.5)
            m = drawn_shape(r, (h * f, w * f), lambda q: (q - [x0, y0]) * k * f, k * f)
            far = cv2.resize(cv2.distanceTransform(m, cv2.DIST_L2, 5), (w, h), interpolation=cv2.INTER_AREA) / f / k / half
            Z -= np.where(mask > 0, np.sqrt(np.clip(1 - (1 - np.clip(far, 0, 1)) ** 2, 0, 1)) * r['mm'] / 1000, 0)
        out[f'level{i}_H'], out[f'level{i}_in'] = Z.astype(np.float32), mask
        out[f'level{i}_at'], out[f'level{i}_side'] = np.array([(x0 - tx) / S, (ty - y0) / S, 1 / (S * k)]), np.array(side[0])
        print('levelled', g.get('what', i), f'{mask.sum() / (S * k) ** 2 * 1e4:.0f} cm2')
    return out


def smoothed(c, P, T):
    """`smooth`: wrinkles the drawing does not have eased away inside a region of the front drawing, front and back alike."""
    for g in c.opt('smooth', []):
        ring = np.array(g['points'], np.float32)
        px = np.c_[P[:, 0] * c.S + c.cx, c.floor - P[:, 2] * c.S].astype(np.float32)
        q = np.flatnonzero(((px > ring.min(0)) & (px < ring.max(0))).all(1))
        if not len(q):
            raise SystemExit(f"SMOOTH: nothing of the figure is inside {g['points']} on the front drawing.")
        w = np.zeros(len(P))
        w[q] = np.clip([cv2.pointPolygonTest(ring, (float(a), float(b)), True) / 6 for a, b in px[q]], 0, 1)
        N, Q = normals(P, T), ease(P, T, w, g.get('rounds', 60))
        near = cKDTree(P[q])                                        # evened out, not thinner: what a whole patch lost comes back
        lost = np.einsum('ij,ij->i', P[q] - Q[q], N[q])
        ball = np.array([lost[j].mean() for j in near.query(P[q], k=min(400, len(q)), workers=CORES)[1]])
        Q[q] += N[q] * (ball * w[q])[:, None]
        P = Q
    return P


def prepare(c):
    h, b = np.load(c.f('head/labelled.npz')), np.load(c.f('body/labelled.npz'))
    shift = np.array([0, float(np.load(c.f('head/shift.npy'))), 0])
    P, HT, lab = h['P'].astype(float) + shift, h['T'], h['l']
    r, hz = c.r, c.hz
    nose = P[(np.abs(P[:, 0]) < .01 * r) & (P[:, 2] > hz(1.45)) & (P[:, 2] < hz(1.52)), 1].min()
    if not c.creature:                                             # a lock may hang over a cartoon's brow
        lab = np.where((lab == HAIR) & (np.abs(P[:, 0]) < .045 * r) & (P[:, 2] < hz(1.545)) & (P[:, 1] < nose + .1145 * r), SKIN, lab)
    B, T, lb, fr = drape(c, b['P'].astype(float), b['T'], b['fr'], b['bare']), b['T'], b['l'], b['fr']
    B = no_lip(B, T, np.ptp(B[:, 2]))
    np.savez(c.f('body/clean.npz'), P=B.astype(np.float32), T=T, l=lb, fr=fr, sure=b['sure'], bare=b['bare'])
    P, join, over, room = onto_body(c, P, HT, B, T, b['bare'], lab == HAIR, lab, lb)
    d = {'body_V': B.astype(np.float32), 'body_T': T, 'head_V': P.astype(np.float32), 'head_T': HT, 'head_l': lab, 'head_s': h['sure'], 'join': np.array(join), 'chin': np.array(over), **room}
    if (c.work / 'head/ears.npz').exists():
        e = np.load(c.f('head/ears.npz'))
        for s in 'lr':
            d[f'ear_{s}_V'], d[f'ear_{s}_T'], d[f'ear_{s}_e'] = (e[s + '_V'] + shift).astype(np.float32), e[s + '_T'], e[s + '_e']
    np.savez(c.f('body/fuse-in.npz'), **d, **levels(c, d))


def ease(P, T, w, rounds):
    """Smooth the surface where w is above 0."""
    i, P = np.flatnonzero(w > 0), P.copy()
    M = averaging(graph(T, len(P)))[i].astype(np.float64)
    for _ in range(rounds):
        P[i] += (w[i] * .8)[:, None] * (M @ P - P[i])
    return P


def calm(c, P, T, skin, z):
    """Beside and behind the ears a scan leaves crumbs of hair on the skin: smooth them away, ears and face untouched."""
    w = np.clip((np.abs(P[:, 0]) / c.r - .045) / .012, 0, 1) * np.clip((P[:, 2] - c.hz(1.425)) / .01, 0, 1) * np.clip(skin * 2 - .6, 0, 1)
    nape = (P[:, 1] > np.median(P[P[:, 2] > c.hz(1.5), 1])) & (P[:, 2] > c.hz(1.40))
    w = np.maximum(w, nape * np.clip(skin * 2 - .6, 0, 1)) * ('ear_l_V' in z)                # a scan's own ears are left alone
    for s in 'lr':
        if f'ear_{s}_V' in z:
            e = z[f'ear_{s}_e'] > .6
            d, _ = cKDTree(z[f'ear_{s}_V'][e]).query(P, workers=CORES, distance_upper_bound=.02)
            w *= np.clip((d - .0015) / .004, 0, 1)
    # and across the back, where the two scans disagree most, ease the join
    behind = np.clip((P[:, 1] - np.median(P[P[:, 2] > c.hz(1.5), 1])) / .03, 0, 1)
    w = np.maximum(w, behind * np.clip(1.4 - np.abs(head_rules(z, P)) / .02, 0, 1) * np.clip(1 - skin * 4, 0, 1))
    return ease(P, T, w, 120)


def strands(P, T, hair, rounds=250, thick=.007):
    """Loose strands of hair a few millimetres thick come out of a scan as strings of beads. Smooth them, as thick as they were."""
    N, tree, thin = normals(P, T), cKDTree(P), np.zeros(len(P))
    q = np.flatnonzero(hair > .5)
    for d in np.arange(.002, thick + 1e-6, .001):                  # thin: the far side, facing away, is near
        e, j = tree.query(P[q] - N[q] * d, workers=CORES)
        thin[q[(np.einsum('ij,ij->i', N[j], N[q]) < -.3) & (e < .0015)]] = 1
    g = graph(T, len(P))
    M = sparse.diags(1 / np.maximum(np.asarray(g.sum(1)).ravel(), 1)) @ g
    for _ in range(6):
        thin = .5 * thin + .5 * (M @ thin)
    w = np.clip((thin - .3) / .4, 0, 1) * np.clip(hair * 2 - 1, 0, 1)
    at = np.flatnonzero(M @ w + w > 0)                             # only these and their neighbours need the work
    m, v, Q = M[at], w[at, None], P.copy()
    for _ in range(rounds):
        for k in (.5, -.507):
            Q[at] = Q[at] + k * v * (m @ Q - Q[at])
    n = normals(Q, T)
    lost = np.einsum('ij,ij->i', P - Q, n) * w
    for _ in range(40):
        lost[at] = m @ lost
    return Q + n * (np.clip(lost, 0, None) * w)[:, None]


def loose(T, n):
    """Which connected patch each triangle is of."""
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]]])
    return connected_components(sparse.coo_matrix((np.ones(len(e)), (e[:, 0], e[:, 1])), (n, n)), directed=False)[1][T[:, 0]]


def cut_up(c):
    z, f, b = np.load(c.f('body/fuse-in.npz')), np.load(c.f('body/fused.npz')), np.load(c.f('body/clean.npz'))
    P, T = big_pieces(f['P'].astype(float), f['T'], 3000)
    up = lambda X: head_rules(z, X) > 0  # noqa: E731
    B, H = b['P'].astype(float), z['head_V'].astype(float)
    # every point of the one surface asks the scan it came from
    kb, kh = ~up(B) & (b['l'] != 2), up(H)
    S, L = [B[kb], H[kh]], [np.array([CLOTH, SKIN, CLOTH, HAIR])[b['l'][kb]], z['head_l'][kh]]
    A = [b['sure'][kb], z['head_s'][kh]]
    for s in 'lr':
        if f'ear_{s}_V' in z:
            e = z[f'ear_{s}_e'] > .3
            A.append(np.ones(e.sum()))
            S.append(z[f'ear_{s}_V'][e].astype(float))
            L.append(np.full(e.sum(), SKIN))
    _, j = cKDTree(np.concatenate(S)).query(P, workers=CORES)
    lab, sure = np.concatenate(L)[j], np.concatenate(A)[j]
    order = np.array([0, 1, 2, 0])                                 # skin, hair, cloth -> 1, 2, 0
    lab = islands(order[lab], graph(T, len(P)), (1500, 700, 1500))
    F = borders(P, T, lab, sure, 3)
    if (c.work / 'body/neckline.npz').exists():                    # the drawn edge of an open shirt, to the point of the V
        far, trust = at_neckline(c, P)
        at, dep = np.c_[(P[:, 0] + .2) * 1000, (P[:, 2].max() - P[:, 2]) * 1000], P[:, 1] - P[:, 1].min()
        Z = zbuf(at - .5, dep, T, int(at[:, 1].max()) + 2, 400)
        x, y = np.clip(at[:, 0].astype(int), 0, 399), at[:, 1].astype(int)
        w = (lab != 2) * trust * np.clip(2 - (dep - Z[y, x]) / .010, 0, 1)                 # what the viewer sees, ledges and their undersides too
        if c.opt('collar', 'close-up') == 'body':
            w = w * on_the_neck(P, normals(P, T), H[z['head_l'] == SKIN], c.chin_z, c.r)
        s = np.clip(.5 + far / .012, 0, 1)
        F = F * (1 - w[:, None]) + w[:, None] * np.stack([1 - s, s, 0 * s], 1)
        P = ease(P, T, w * np.clip(far / .002, 0, 1), 500)                    # the scan's own, higher, collar edge is not on his chest
    P = calm(c, P, T, F[:, 1], z)
    if c.opt('strands', 'as scanned') == 'smooth':
        P = strands(P, T, F[:, 2])
    P = smoothed(c, P, T)
    P, T, kind = split(P, T, F)
    N = normals(P, T)
    for k, name in ((0, 'outfit'), (2, 'hair')):
        piece_of(P, T[kind == k], name)
    skin = T[kind == 1]
    mid = P[skin].mean(1)
    face, part = np.ones(len(skin), bool), loose(skin, len(P))
    for s, sd, el, wa, ax in hands(c, B, normals(B, b['T']), b['T'], b['fr']):
        if ax is None:                                              # his own hands: arm and hand stay one piece
            arm = (mid[:, 0] * sd > .5 * abs(el[0])) & (mid[:, 2] < c.joint(f'{s}_shoulder')[1])
            if s in b['bare']:                                      # up to the armhole, where the shirt parts it from the neck
                own = np.unique(part[arm])
                own = [i for i in own if arm[part == i].mean() > .3 and (mid[part == i, 0] * sd).min() > 0]
                arm |= np.isin(part, own)
            face &= ~arm
            piece_of(P, skin[arm], 'arm_' + s)
            continue
        arm = (mid[:, 0] * sd > .5 * abs(el[0])) & (((mid[:, [0, 2]] - el) @ ax) > -.1)
        face &= ~arm
        al = ((P[:, [0, 2]] - wa) @ ax + .036) / .002                # up to just past the wrist, where the hand takes over
        V, t, kk = split(P, skin[arm], np.stack([np.clip(.5 - al, 0, 1), np.clip(.5 + al, 0, 1)], 1))
        t = t[kk == 0]
        V = tucked(V, t, out[f'hand_{s}_V'].astype(float), out[f'hand_{s}_T'], np.where(np.isin(np.arange(len(V)), t), (V[:, [0, 2]] - wa) @ ax, -1.))
        piece_of(V, t, 'arm_' + s)
    piece_of(P, skin[face], 'face')
    look(P, N, np.array([(200, 60, 50), (255, 205, 170), (60, 170, 60)])[F_label(P, T, kind)], c.f('scratch/lab-cut.jpg'),
         (-.18 * c.r, .18 * c.r, c.hz(1.30), c.hz(1.69)))
    c.save('body/pieces.npz', **out)


def F_label(P, T, kind):
    lab = np.zeros(len(P), int)
    for k in range(3):
        lab[T[kind == k]] = k
    return lab


if __name__ == '__main__':
    c = Character(sys.argv[1])
    prepare(c) if '--prepare' in sys.argv else cut_up(c)
