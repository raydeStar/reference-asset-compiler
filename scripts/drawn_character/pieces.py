"""The labelled scans -> pieces: outfit, forearms, chest behind the collar, face, hair, and template hands with real fingers.

  python pieces.py <character.json>

The close-up scan's collar lands on the body's shirt; pieces overlap by a few millimetres so no view sees between them.
Hands are the MakeHuman hm08 template's (scripts/blender/export_human_template.py; RAC_HUMAN_TEMPLATE names the .npz): each
finger bone turns and stretches onto the drawing's, and the wrist runs into the scan's own forearm.
"""
import os
import sys

import numpy as np
from common import CLOTH, HAIR, SKIN, Character, averaging, compact, graph, normals
from reference_asset_compiler import template_hands as th
from scipy.interpolate import RBFInterpolator
from scipy.spatial import cKDTree

FINGERS = ('thumb', 'index', 'middle', 'ring', 'pinky')
BODY_VERTS = 13380        # hm08's own skin; the rest are helper shapes
out = {}


def piece(P, T, m, name, sink=None):
    V = P if sink is None else P + sink
    V, t, _ = compact(V, T[m[T].all(1)])
    out[name + '_V'], out[name + '_T'] = V.astype(np.float32), t
    print(name, len(V))


def grow(m, T, P, rings, dist):
    """The mask spread over the surface, and how far each vertex is from where it began."""
    g, cur = graph(T, len(P)), m.copy()
    for _ in range(rings):
        cur |= (g @ cur.astype(np.float32)) > 0
    d, _ = cKDTree(P[m][::3]).query(P, workers=-1, distance_upper_bound=dist * 1.5)
    return (cur & (d < dist)) | m, np.where(m, 0, np.minimum(d, dist))


def drape(c, P, T, fr):
    """Trousers read skin tight at the seat in a scan: let the cloth hang. And taper the forearms, which come out round."""
    k, hip = c.k, c.joint('l_hip')[1]
    M = averaging(graph(T, len(P)))
    seat = c.opt('seat_z', .846) * hip
    w = np.clip(1 - np.abs(P[:, 2] - seat) / (.16 * k), 0, 1) * np.clip((P[:, 1] - .02) / .03, 0, 1) * np.clip((.155 * k - np.abs(P[:, 0])) / .03, 0, 1)
    w = np.sqrt(np.clip(w * 1.6, 0, 1))[:, None]
    for _ in range(c.opt('seat_rounds', 500)):
        P = P + w * (M @ P - P)
    for s, sd in (('l', 1), ('r', -1)):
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


def head_pieces(c, P, T, lab, B, NB, lb):
    r, hz = c.r, c.hz
    n0 = (lab == HAIR) & (np.abs(P[:, 0]) < .045 * r) & (P[:, 2] < hz(1.545)) & (P[:, 1] < c.face_y)
    lab = np.where(n0, SKIN, lab)
    N = normals(P, T)

    def inside(X):      # above this line: the close-up's collar and neck; below it the body's shirt
        return np.minimum(X[:, 2] - hz(1.352), .128 * r - np.abs(X[:, 0]))
    near = np.flatnonzero((lab != HAIR) & (P[:, 2] < hz(1.44)) & (inside(P) > -.012))
    up = np.flatnonzero((B[:, 2] > hz(1.28)) & (B[:, 2] < hz(1.45)) & (lb != 2) & (np.abs(B[:, 0]) < .2 * r))
    w = np.clip(1 - (inside(P[near]) - .004) / .030, 0, 1)
    w = w * w * (3 - 2 * w)
    band = near[(inside(P[near]) < .034) & (np.abs(N[near, 1]) > .35)]
    band = np.random.default_rng(1).choice(band, min(2500, len(band)), replace=False)
    Q, R = [], []
    for sg in (-1, 1):
        i, k = band[N[band, 1] * sg > .35], up[NB[up, 1] * sg > .2]
        d, j = cKDTree(B[k][:, [0, 2]]).query(P[i][:, [0, 2]], k=4)
        y = B[k][j, 1]
        o = (y.min(1) if sg < 0 else y.max(1)) - P[i, 1]
        ok = (d[:, 3] < .006) & (np.abs(o) < .04)
        Q.append(P[i][ok]), R.append(o[ok])
    Q, R = np.concatenate(Q), np.concatenate(R)
    print('collar moves mm', np.percentile(R * 1000, [5, 50, 95]).round(1))
    rb = RBFInterpolator(Q, R, kernel='linear', smoothing=.05, neighbors=200)
    dy = np.concatenate([rb(q) for q in np.array_split(P[near], 30)])
    _, jj = cKDTree(P[near]).query(P[near], k=24)
    dy = dy[jj].mean(1)[jj].mean(1)
    P[near, 1] += dy * w
    N = normals(P, T)
    P[near] += N[near][jj].mean(1) * (w * np.interp(inside(P[near]), [-.006, .004], [-.0012, .0009]))[:, None]
    N = normals(P, T)
    low = (inside(P) > -.006) | (P[:, 2] > hz(1.44))
    skin = (lab == SKIN) & low
    g, d = grow(skin, T, P, 30, .007)
    g &= low & ((lab != CLOTH) | ((P[:, 2] < hz(1.44)) & (d < .0035)))     # further under, it comes out through a thin collar
    piece(P, T, g, 'face', -N * np.where(skin, 0, np.clip(d / .003, 0, 1) * .0025)[:, None])
    piece(P, T, grow(lab == HAIR, T, P, 2, .002)[0], 'hair')
    piece(P, T, grow((lab == CLOTH) & low, T, P, 2, .002)[0], 'collar')
    return inside


def hands(c, B, N, T, fr):
    path = os.environ.get('RAC_HUMAN_TEMPLATE')
    if not path:
        raise SystemExit('set RAC_HUMAN_TEMPLATE to the hm08 template (.npz from scripts/blender/export_human_template.py)')
    z = np.load(path, allow_pickle=True)
    ix = {str(x): i for i, x in enumerate(z['bone_names'])}
    tv, tw = z['verts'].astype(float), z['weights'].astype(float)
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
        X, Q2, kn = V[u][:, [0, 2]], Q[:, [0, 2]], [0, 5, 9, 13, 17]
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
        # behind the wrist it becomes the scan's own forearm, then slips just under it
        al = (V[u][:, [0, 2]] - wa) @ ax
        bw = np.clip((-.004 - al) / .032, 0, 1)
        bw = (bw * bw * (3 - 2 * bw))[:, None]
        _, jj = cKDTree(B[arm]).query(V[u], k=8)
        under = B[arm][jj].mean(1) - N[arm][jj].mean(1) * (.0015 * np.clip((-al - .042) / .015, 0, 1))[:, None]
        V[u] = V[u] * (1 - bw) + under * bw
        use = np.zeros(len(V), bool)
        use[u] = al > -.064
        used = tri[use[tri].all(1)]
        piece(V, used, use, 'hand_' + s)
        out[f'hand_{s}_w'] = tw[np.unique(used)].astype(np.float32)
        J3 = Q.copy()
        J3[:, [0, 2]] = a2
        out[f'hand_{s}_J'] = J3
        cut = (arm & (((B[:, [0, 2]] - wa) @ ax) < -.036)) | ((fr > -.02) & (fr <= 0) & (B[:, 0] * sd > 0))
        piece(B, T, cut, 'arm_' + s, -N * (np.clip(-fr / .004, 0, 1) * .004)[:, None])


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


if __name__ == '__main__':
    c = Character(sys.argv[1])
    h, b = np.load(c.f('head/labelled.npz')), np.load(c.f('body/labelled.npz'))
    shift = float(np.load(c.f('head/shift.npy')))
    P = h['P'].astype(float) + [0, shift, 0]
    nose = P[(np.abs(P[:, 0]) < .01 * c.r) & (P[:, 2] > c.hz(1.45)) & (P[:, 2] < c.hz(1.52)), 1].min()
    c.face_y = nose + .1145 * c.r
    B, T, lb, fr = drape(c, b['P'].astype(float), b['T'], b['fr']), b['T'], b['l'], b['fr']
    N = normals(B, T)
    np.savez(c.f('body/clean.npz'), P=B.astype(np.float32), T=T, l=lb, fr=fr)
    inside = head_pieces(c, P, h['T'], h['l'], B, N, lb)
    keep = ~((inside(B) > .010) & (B[:, 2] < c.hz(1.5))) & (B[:, 2] < c.hz(1.45))
    edge = np.clip((inside(B) + .002) / .010, 0, 1)
    piece(B, T, grow((lb == 0) & keep, T, B, 1, .004)[0] & keep, 'outfit', -N * (edge * .0015)[:, None])
    v = (lb == 1) & (B[:, 2] > c.hz(1.25)) & (np.abs(B[:, 0]) < .16 * c.r)
    if v.sum() > 50:
        piece(B, T, grow(v, T, B, 6, .012)[0] & keep, 'chest', -N * (np.where(v, 0, .002) + edge * .0015)[:, None])
    hands(c, B, N, T, fr)
    c.save('body/pieces.npz', **out)
