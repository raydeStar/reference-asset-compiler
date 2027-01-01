"""A face that can talk: Google's GNM Head bent onto this character, whatever his proportions.

  python face.py <character.json>

GNM brings what a scan never has: lids that close, a mouth that opens, teeth, a tongue, eyeballs, and 68 expressions. Its
eyes, mouth, nose, jaw and brows are laid on the drawn ones, its skin is pressed onto the scan, and every expression is bent
the same way. The middle of the scan's face is then replaced by it. Off unless the character file says `"face": "talking"`.

Reads body/pieces.npz, head/front.png and a baked GNM average (`face/shapes.npz`, made here when missing: `RAC_GNM_PYTHON`).
Writes body/pieces.npz (with the new face in it) and face/fitted.npz, the shapes `rac face-rig` takes as they are.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import cv2
import face_marks
import lids as lids_
import lips as lips_
import numpy as np
import teeth
import tusk
from common import CORES, Character, averaging, compact, graph, normals, zbuf
from numba import njit
from scipy import ndimage, sparse
from scipy.interpolate import RBFInterpolator
from scipy.sparse import csgraph
from scipy.sparse.linalg import spsolve
from scipy.spatial import cKDTree

to_char = lambda p: np.stack([p[..., 0], -p[..., 2], p[..., 1]], -1)  # noqa: E731   GNM's y up, z forward -> z up, facing -y
to_gltf = lambda p: np.stack([p[..., 0], p[..., 2], -p[..., 1]], -1)  # noqa: E731


def bake(c):
    """GNM's average head and what each of its 68 expressions does to it."""
    f = c.work / 'face/shapes.npz'
    if f.exists():
        return np.load(f)
    gnm = os.environ.get('RAC_GNM_PYTHON')
    if not gnm:
        raise SystemExit('FACE: a talking face needs GNM. Set RAC_GNM_PYTHON (docs/BODY_FIT.md says how), or take "face" out of the character file.')
    f.parent.mkdir(exist_ok=True)
    np.savez(c.f('face/average.npz'), identity=np.zeros(253, np.float32))
    worker = Path(__file__).resolve().parents[2] / 'src/reference_asset_compiler/face_rig_worker.py'
    sys.path.insert(0, str(worker.parents[1]))
    from reference_asset_compiler.face_rig import _gnm_env
    env = _gnm_env(os.environ.get('RAC_GNM_ROOT'), os.environ.get('GNM_CACHE_DIR'))
    subprocess.run([gnm, '-P', str(worker), c.f('face/average.npz'), '-', 'expr', str(f.parent)], check=True, env=env)
    return np.load(f)


def chain(F, inner, rim):
    """The rim of an opening as a closed loop of vertices."""
    a, b = inner[F].all(1), ~inner[F].all(1)
    e = lambda f: {tuple(sorted(x)) for t in f for x in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))}  # noqa: E731
    both = e(F[a & rim[F].any(1)]) & e(F[b & rim[F].any(1)])
    return ordered(both)


def ordered(edges):
    nb = {}
    for i, j in edges:
        nb.setdefault(i, []).append(j)
        nb.setdefault(j, []).append(i)
    loops, left = [], set(nb)
    while left:
        at = [min(left)]
        left.discard(at[0])
        while True:
            go = [j for j in nb[at[-1]] if j in left]
            if not go:
                break
            at.append(go[0])
            left.discard(go[0])
        loops.append(np.array(at))
    return loops


def halves(X, loop):
    """A loop as two paths, both from its left corner to its right one: the upper and the lower. X is (x, height)."""
    i, j = X[loop, 0].argmin(), X[loop, 0].argmax()
    n = len(loop)
    a = loop[[(i + k) % n for k in range((j - i) % n + 1)]]
    b = loop[[(i - k) % n for k in range((i - j) % n + 1)]]
    return (a, b) if X[a, 1].mean() > X[b, 1].mean() else (b, a)


def along(line, t):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    return np.stack([np.interp(t, s / s[-1], line[:, k]) for k in range(line.shape[1])], -1)


def in_steps(src, dst, X, steps=10, eps=2e-4):
    """The space round `src` bent so that it lands on `dst`: X where it goes, and how a small move of each point turns out.

    In one go a wide smile under big eyes bends the cheek between them into folds. Many small bends, each hardly more than
    nothing, cannot fold anything over."""
    A = np.linalg.lstsq(np.c_[src, np.ones(len(src))], dst, rcond=None)[0]
    fit = lambda p: np.c_[p, np.ones(len(p))] @ A  # noqa: E731
    P = np.concatenate([fit(X)] + [fit(X + eps * e) for e in np.eye(3)])
    a = fit(src)
    for k in range(steps):
        go = (dst - a) / (steps - k)
        bend = RBFInterpolator(a, go, kernel='thin_plate_spline', smoothing=1e-7)
        P = P + np.concatenate([bend(q) for q in np.array_split(P, 1 + len(P) // 90000)])
        a = a + go
    P = P.reshape(4, -1, 3)
    return P[0], np.stack([(P[k] - P[0]) / eps for k in (1, 2, 3)], -1)


def no_folds(P, go, T, least=.12, rounds=6):
    """P moved by `go`, but for the points that would turn a triangle over or squeeze it to nothing: they stay."""
    cross = lambda X: np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])  # noqa: E731
    n0, k = cross(P), np.ones(len(P))
    a0 = (n0 * n0).sum(1) + 1e-30
    for i in range(rounds):
        bad = (cross(P + k[:, None] * go) * n0).sum(1) < least * a0
        if not bad.any():
            break
        k[np.unique(T[bad])] *= .4 if i < rounds - 2 else 0
    return P + k[:, None] * go


def share(line):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    return s / s[-1]


def sphere(p):
    a = np.linalg.lstsq(np.c_[2 * p, np.ones(len(p))], (p ** 2).sum(1), rcond=None)[0]
    return a[:3], np.sqrt(a[3] + a[:3] @ a[:3])


class Fit:
    BLINK = 1.2                                                    # what rac face-rig multiplies a blink by

    def __init__(self, c):
        self.c, z = c, bake(c)
        self.names = [str(n) for n in z['names']]
        self.B, self.F, self.D = to_char(z['rest'].astype(float)), z['faces'].astype(int), to_char(z['delta'].astype(float))
        self.G = {k[2:]: z[k] for k in z.files if k.startswith('g_')}
        # the rows of the lips behind the one where they touch belong inside the mouth: only that one goes on the drawn line
        skin, lining = self.inset('skin'), self.inset('mouth_sock')
        T = self.F[(skin | lining)[self.F].all(1)]
        self.rows = lips_.rows(T, lining, chain)
        self.G['lining'], self.G['mouth_sock'] = self.G['mouth_sock'], np.unique(np.concatenate([self.G['mouth_sock'], *self.rows[:lips_.MEET]]))
        up, low = halves(self.B[:, [0, 2]], self.rows[lips_.MEET])
        self.lips = (up, low) if self.inset('upper_lip')[up].sum() > self.inset('upper_lip')[low].sum() else (low, up)
        self.J = {str(n): to_char(p.astype(float)) for n, p in zip(z['joint_names'], z['joints'])}
        q = np.load(c.f('body/pieces.npz'))
        self.pieces = {k: q[k] for k in q.files}
        self.V, self.T = q['face_V'].astype(float), q['face_T'].astype(int)
        self.N = normals(self.V, self.T)
        self.marks = face_marks.find(c)
        self.person = all(w is not None for w in self.marks['whites'])   # eyes, lips and all: a scan with features of its own
        self.view = c.head_view(None)
        depth = lambda: zbuf(self.view.pixels(self.V) - .5, self.view.depth(self.V), self.T, 1024, 1024)  # noqa: E731
        self.Z = depth()
        self.Z[self.Z > 1e8] = np.inf
        if self.person:
            self.V = self.calm_lids()
            self.N, self.Z = normals(self.V, self.T), depth()
            self.Z[self.Z > 1e8] = np.inf

    def inset(self, *names):
        m = np.zeros(len(self.B), bool)
        for n in names:
            m[self.G[n]] = True
        return m

    def lift(self, px, reach=3):
        """Close-up pixels -> points on the front of the scan."""
        px = np.atleast_2d(px)
        xz = self.c.head_metres(px)
        w = 2 * reach + 1
        pad = np.pad(self.Z, reach, constant_values=np.inf)
        x, y = (np.clip(np.round(px[:, i]).astype(int), 0, 1023) for i in (0, 1))
        d = np.stack([pad[y + i, x + j] for i in range(w) for j in range(w)], 1)
        d = np.where(np.isfinite(d), d, np.nan)
        with np.errstate(all='ignore'):
            y_ = np.array([np.median(q[~np.isnan(q)]) if (~np.isnan(q)).any() else np.nan for q in d])
        if np.isnan(y_).any():                                   # beside the scan's face: its nearest point's depth
            _, j = cKDTree(self.V[:, [0, 2]]).query(xz)
            y_ = np.where(np.isnan(y_), self.V[j, 1], y_)
        return np.c_[xz[:, 0], y_, xz[:, 1]]

    def nose(self, eyes_z, mouth_z, apart):
        """Tip, both sides, root and foot of the scan's nose, from how far it stands out of the face."""
        S, Z, tr = self.view.scale, self.Z, self.view.translation
        n = int(.5 * apart * S)
        x0, y0, y1 = int(tr[0] + self.mid * S), int(tr[1] - (eyes_z + .15 * apart) * S), int(tr[1] - (mouth_z + .03 * apart) * S)
        box = Z[y0:y1, x0 - n:x0 + n + 1]
        box = np.where(np.isfinite(box), box, np.nanmax(np.where(np.isfinite(box), box, np.nan)))
        inner = box[:, int(.4 * n):int(1.6 * n)]
        top = np.percentile(inner, 1)
        row = int(np.median(np.nonzero(inner <= top)[0]))
        cheek = np.median(box[row][[0, 1, 2, 3, -4, -3, -2, -1]])
        m = ((box - top) < .45 * (cheek - top)).astype(np.uint8)
        _, cc = cv2.connectedComponents(m)
        m = ndimage.binary_fill_holes(cc == np.bincount(cc[m > 0]).argmax())
        wide = m.sum(1)
        row = int(np.flatnonzero(wide > .92 * wide.max()).mean())
        cols, rows = np.flatnonzero(m[row]), np.flatnonzero(m.any(1))
        mid = int(cols.mean())
        at = lambda x, y: self.lift(np.array([x + x0 - n, y + y0]), 1)[0]  # noqa: E731
        tip = at(mid, int(np.median(np.nonzero(box[:, mid - 2:mid + 3] <= np.percentile(box[:, mid - 2:mid + 3], 5))[0])))
        inset = max(2, int(.02 * n))
        self.around['nose'] = ndimage.binary_dilation(np.pad(m, ((y0, 1024 - y1), (x0 - n, 1024 - x0 - n - 1))), iterations=int(.04 * apart * S))
        return {'tip': tip, 'right': at(cols[0] + inset, row), 'left': at(cols[-1] - inset, row), 'top': self.lift(self.pixels(np.array([[self.mid, eyes_z]])))[0], 'foot': at(mid, rows[-1])}

    def pairs(self):
        """Matching points: GNM's vertices (or places on it) and where they belong on the character."""
        c, B, F, k = self.c, self.B, self.F, self.marks
        X = B[:, [0, 2]]
        src, dst = [], []

        def add(a, b, name):
            a, b = np.atleast_2d(a), np.atleast_2d(b)
            src.append(a), dst.append(b)
            self.used[name] = len(a)
        self.used, self.rims, self.eyes, self.pin, self.around = {}, {}, {}, {}, {}
        sockets, sock = self.inset('eye_sockets'), self.inset('mouth_sock')
        rim = np.zeros(len(B), bool)
        rim[self.G['eyelid_shrinkwrap']] = True
        lids = {('r' if B[q, 0].mean() < 0 else 'l'): q for q in chain(F, sockets, rim)}
        centre = {s: c.head_metres(np.mean(e, 0)) for s, e in zip('rl', k['eyes'])}
        self.cartoon = lids_.is_big(k['eyes'])                   # such eyes get lids of their own, and room for them behind the skin
        self.clear = lids_.ROOM if self.cartoon else .0014
        print('FACE', "a cartoon's eyes: lids of their own" if self.cartoon else "eyes a person's skin can close")
        self.mid = (centre['r'][0] + centre['l'][0]) / 2
        apart = centre['l'][0] - centre['r'][0]
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        front = self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .004
        # both eyeballs are one size: the scan's bulge says how large, within reason, and how far forward each sits
        half, bulge, on = max(np.ptp(e, 0).max() for e in k['eyes']) / 2 / self.view.scale, [], {}
        for s, m in zip('rl', k['eye_masks']):
            size = int(.16 * np.sqrt(m.sum()))
            on[s] = self.V[front & (cv2.erode(m, np.ones((size, size)))[px[:, 1], px[:, 0]] > 0)]
            bulge.append(sphere(on[s])[1])
        size, balls = float(np.clip(np.mean(bulge), (1.05 if self.person else 1.38) * half, (1.12 if self.person else 1.7) * half)), {}
        for s, e in zip('rl', k['eyes']):
            x, z = c.head_metres((e.min(0) + e.max(0)) / 2)
            d2 = (on[s][:, 0] - x) ** 2 + (on[s][:, 2] - z) ** 2
            balls[s] = np.array([x, np.median((on[s][:, 1] + np.sqrt(np.maximum(size ** 2 - d2, 0)))[d2 < (.7 * half) ** 2]), z]), size
        for s, e, m in zip('rl', k['eyes'], k['eye_masks']):
            C, r = balls[s]
            self.eyes[s] = C, r
            up, low = halves(X, lids[s])
            o = np.c_[c.head_metres(e)]
            U, L = halves(o, np.arange(len(o)))
            for path, line in ((up, o[U]), (low, o[L])):
                xz = along(line, share(B[path]))
                y = self.lift(self.pixels(xz))[:, 1]
                d2 = ((xz - C[[0, 2]]) ** 2).sum(1)
                ball = C[1] - np.sqrt(np.maximum((r + self.clear + .0002) ** 2 - d2, 0))
                y = np.where(d2 < r * r, np.where(ball - y < .5 * r, ball, y), y)            # a lid lies on its eyeball
                p = np.c_[xz[:, 0], y, xz[:, 1]]
                self.pin.update(zip(path.tolist(), p))
                add(B[path], p, f'lid {s} {len(self.used)}')
            self.rims[s] = lids[s]
        ring = self.rows[lips_.MEET]
        self.rims['mouth'] = ring
        line = c.head_metres(k['mouth'])
        laid = self.lip_rows(line)
        if self.person:                                          # the scan has lips: only where they touch is laid down, in the crease between them
            q = self.rows[lips_.MEET]
            for path in self.lips:
                y = self.lift(self.pixels(laid[path][:, [0, 2]]), 2)[:, 1]
                laid[path, 1] = np.polynomial.Polynomial.fit(share(laid[path]), y, 6)(share(laid[path])) + .0005      # without the crease's own ups and downs
        for n, q in enumerate(self.rows):
            if self.person and n != lips_.MEET:
                continue
            self.pin.update(zip(q.tolist(), laid[q]))
            if n >= lips_.MEET:
                add(B[q], laid[q], f'lip row {n}')
        # nose
        skin = self.inset('skin') & ~sockets & ~sock
        m = skin & (np.abs(B[:, 0]) < .004)
        eye_z, lip_z = self.J['left_eye'][2], B[self.G['upper_lip'], 2].max()
        q = np.flatnonzero(m & (B[:, 2] > lip_z + .004) & (B[:, 2] < eye_z - .01) & (B[:, 1] < 0))
        tip = q[B[q, 1].argmin()]
        foot = q[(B[q, 2] < B[tip, 2] - .003)]
        foot = foot[B[foot, 1].argmax()]
        root = np.flatnonzero(m & (np.abs(B[:, 2] - eye_z - .004) < .004) & (B[:, 1] < 0))
        root = root[B[root, 1].argmin()]
        side = np.flatnonzero(skin & (np.abs(B[:, 2] - B[tip, 2]) < .004) & (np.abs(B[:, 0]) < .022) & (B[:, 1] < B[tip, 1] + .027))
        n = self.nose(np.mean([v[1] for v in centre.values()]), line[:, 1].mean(), apart)
        for v, w in ((tip, 'tip'), (foot, 'foot'), (root, 'top'), (side[B[side, 0].argmin()], 'right'), (side[B[side, 0].argmax()], 'left')):
            add(B[v], n[w], f'nose {w}')
        # the jaw's outline, chin to mouth
        sil = np.flatnonzero(skin & (B[:, 1] < .0))
        low = B[self.G['lower_lip'], 2].min()
        chin = sil[(np.abs(B[sil, 0]) < .004) & (B[sil, 2] < low - .012) & (B[sil, 2] > low - .06)]
        chin = chin[B[chin, 1] < B[chin, 1].min() + .008]              # the boss of the chin, and its lowest point
        chin = chin[B[chin, 2].argmin()]
        chin_px = np.array([self.view.pixels(np.array([[self.mid, 0, 0]]))[0, 0], k['chin'][1]])
        add(B[chin], self.lift(chin_px - [0, .04 * k['unit']])[0], 'chin')
        seg = cv2.imread(c.f('head/seg-front.png'), 0) == 1
        gm, cm = B[ring, 2].mean(), line[:, 1].mean()
        for t in (.25, .45, .65, .85, 1.05):
            gz, cz = B[chin, 2] + t * (gm - B[chin, 2]), c.chin_z + t * (cm - c.chin_z)
            for sd in (1, -1):
                g = sil[(np.abs(B[sil, 2] - gz) < .003) & (B[sil, 0] * sd > 0) & (np.abs(B[sil, 0]) < .075)]
                g = g[np.abs(B[g, 0]).argmax()]
                x = self.mid + sd * self.half_width(seg, cz, sd)
                s = self.V[(np.abs(self.V[:, 2] - cz) < .004) & (np.abs(self.V[:, 0] - x) < .006)]
                if len(s):
                    add(B[g], s[np.abs(s[:, 0]).argsort()[-40:]].mean(0), f'jaw {t} {sd}')
        # brows
        im = cv2.imread(c.f('head/front.png'))
        L = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)
        for (s, e), sd in zip(zip('rl', k['eyes']), (-1, 1)):
            mid, ew, eh = e.mean(0), np.ptp(e[:, 0]), np.ptp(e[:, 1])
            y0, y1, x0, x1 = int(mid[1] - 1.7 * eh), int(mid[1] - .52 * eh), int(mid[0] - .75 * ew), int(mid[0] + .75 * ew)
            box = L[y0:y1, x0:x1]
            skin_l = np.percentile(box[..., 0], 75)
            dark = cv2.morphologyEx(((box[..., 0] < .62 * skin_l) & seg[y0:y1, x0:x1]).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9)))
            _, cc, st, _ = cv2.connectedComponentsWithStats(dark)
            if len(st) > 1:
                dark = (cc == 1 + st[1:, 4].argmax()).astype(np.uint8)
            xs = np.flatnonzero(dark.sum(0) > 3)
            gz = lambda x: eye_z + .020 - 12 * (abs(x) - .034) ** 2  # noqa: E731    GNM's brow ridge
            for t, gx in ((.15, .016), (.5, .032), (.85, .046)):
                if len(xs) > .4 * ew:
                    x = int(np.quantile(xs, t if sd > 0 else 1 - t))
                    y = np.flatnonzero(dark[:, x])
                    if not len(y):
                        continue
                    p = np.array([x0 + x, y0 + np.median(y)])
                else:
                    p = mid + [(t - .5) * ew * 1.1 * sd, -.85 * eh]
                g = sil[cKDTree(B[sil][:, [0, 2]]).query([gx * sd, gz(gx)])[1]]
                add(B[g], self.lift(p), f'brow {s} {t}')
        fin = np.isfinite(self.Z)
        gy, gx = np.gradient(np.where(fin, self.Z, np.nan))
        see = np.dstack([np.where(np.isfinite(gx + gy), np.clip(150 + np.nan_to_num(gx + .5 * gy) * 4e4, 30, 250), 40)] * 3).astype(np.uint8)
        for x, y in self.view.pixels(np.concatenate(dst)).astype(int):
            cv2.circle(see, (int(x), int(y)), 4, (0, 0, 255), -1)
        cv2.imwrite(c.f('scratch/face-points.jpg'), see)
        return np.concatenate(src), np.concatenate(dst)

    def half_width(self, seg, z, sd):
        """From the middle of the face out to its edge, at one height: where the skin ends or an ear begins, set further back."""
        x0, y = self.pixels(np.array([[self.mid, z]]))[0].astype(int)
        line = slice(x0, None) if sd > 0 else slice(x0, None, -1)
        skin, depth = seg[y][line], self.Z[y][line]
        with np.errstate(invalid='ignore'):
            stop = ~skin[1:] | ~np.isfinite(depth[1:]) | (np.abs(np.diff(depth)) > .006)
        return (stop.argmax() if stop.any() else len(stop)) / self.view.scale

    def pixels(self, xz):
        v = self.view
        return np.c_[v.translation[0] + xz[:, 0] * v.scale, v.translation[1] - xz[:, 1] * v.scale]

    def out_of_eyes(self, P, w, clear=None):
        """Lids slide over the eyeballs, never through them. `w` marks who has to keep out."""
        P, clear = P.copy(), clear or self.clear
        for s, (C, r) in self.eyes.items():
            d = P - C
            n = np.linalg.norm(d, axis=1)
            i = np.flatnonzero(w & (n < r + clear) & (n > .3 * r))
            to = self.tuck(s, C + d[i] / n[i, None] * (r + clear))
            i, to = (q[np.linalg.norm(to - C, axis=1) > n[i]] for q in (i, to))
            P[i] = to
        return P

    def run(self):
        B, F, c = self.B, self.F, self.c
        src, dst = self.pairs()
        _, u = np.unique(src.round(5), axis=0, return_index=True)
        src, dst = src[u], dst[u]
        P, J = in_steps(src, dst, B)
        skin, inner = self.inset('skin'), self.inset('eye_sockets', 'mouth_sock')
        pin = np.array(sorted(self.pin))
        P[pin] = np.array([self.pin[i] for i in pin])
        outer = skin & ~inner
        outer[pin] = False
        # press the skin onto the scan, less its tusks and eyeballs
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        off = np.zeros((1024, 1024), bool)
        for m in self.marks['tusks']:
            off |= cv2.dilate(m.astype(np.uint8), np.ones((13, 13))) > 0
        for m in self.marks['eye_masks']:
            off |= cv2.dilate(m, np.ones((3, 3))) > 0
        front = self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .02
        ok = ~(off[px[:, 1], px[:, 0]] & front)
        S, Sn = self.V[ok], self.N[ok]
        tree = cKDTree(S)
        g = graph(F, len(B))
        M = averaging(g)
        part = self.near_face(P)
        # the lips lie on the face already: pressing and evening out would draw the cheeks over the tips of a smile
        _, t, d = lips_.nearest(self.c.head_metres(self.marks['mouth']), P[:, [0, 2]])
        loose = np.clip((d / self.lip_radius - 3) / (1.5 + 4.5 * np.clip(2 - np.minimum(t, 1 - t) / .12, 0, 1)), 0, 1)
        Fs = F[(skin & part)[F].all(1)]
        if self.person:
            P = self.slide(P, pin, outer & part, S, Sn, tree)
        else:
            for rounds, reach in ((60, .03), (30, .02), (15, .012), (8, .008), (4, .006), (2, .005), (1, .004)):
                Pn = normals(P, F)
                d, j = tree.query(P, k=6, workers=CORES)
                fits = np.einsum('ijk,ik->ij', Sn[j], Pn)
                d = np.where(fits > .3, d, 9)
                b = d.argmin(1)
                i = np.arange(len(P))
                j, d = j[i, b], d[i, b]
                use = outer & part & (d < reach)
                to = np.where(use[:, None], ((S[j] - P) * Sn[j]).sum(1)[:, None] * Sn[j], 0)
                w = use.astype(float)
                w[pin] = 1
                for _ in range(rounds):                         # what has no scan to go to follows its neighbours
                    q = np.maximum(M @ w, 1e-6)
                    to, w = (M @ (to * w[:, None])) / q[:, None], np.maximum(q * .98, use * 1.)
                    to[pin], w[pin] = 0, 1
                P = self.untangle(no_folds(P, to * (skin * loose)[:, None], Fs), M, outer & part & (loose > .3), tree, Sn)
                Pn = normals(P, F)                              # and spreads evenly along the surface: a big smile leaves little cheek
                for _ in range(2 * rounds if reach > .006 else 0):
                    go = M @ P - P
                    P = no_folds(P, ((outer & part) * .5 * loose)[:, None] * (go - (go * Pn).sum(1, keepdims=True) * Pn), Fs)
            for _ in range(3):                                 # what still lies folded between the lips and the pressed cheek
                P = self.untangle(P, M, outer & part & (loose < 1), tree, Sn)
            clear = np.min([np.linalg.norm(P - C, axis=1) - r for C, r in self.eyes.values()], 0) > .018        # the lids are seen to below
            P = self.lay_down(P, M, outer & part & clear, loose, tree, S, Sn)
        self.P = P
        P = self.out_of_eyes(P, skin & ~inner)
        if self.cartoon:
            P = self.even_rings(P, outer | np.isin(np.arange(len(P)), np.concatenate([self.rims[q] for q in 'rl'])))
        P[pin] = self.out_of_eyes(P[pin], np.ones(len(pin), bool))
        self.P = P
        d, _ = tree.query(P[outer & part])
        print('skin lies on the scan within mm (half, 95%)', (np.percentile(d, [50, 95]) * 1000).round(2))
        # every expression bent the same way
        for _ in range(60):                                # as large as the face is there, not as the thin lips came out
            J = (M @ J.reshape(-1, 9)).reshape(-1, 3, 3)
        D = np.einsum('nij,knj->kni', J, self.D)
        # a mouth drawn smiling from ear to ear has little left to stretch: nothing moves further than the rest of the face would
        was, now = np.linalg.norm(self.D, axis=2), np.linalg.norm(D, axis=2)
        moves = skin & (was > .001)
        most = 1.15 * np.median(now[moves] / was[moves])
        print('FACE expressions as big as', round(most / 1.15, 2), 'times a person\'s;', f'{(now[moves] > most * was[moves]).mean():.0%} held back')
        D *= np.minimum(most * was / np.maximum(now, 1e-9), 1)[..., None]
        side = most / 1.15 * (np.abs(self.D[..., 0]) + .1 * was)               # nor sideways, where a jaw only drops
        D[:, skin, 0] = np.clip(D[..., 0], -side, side)[:, skin]
        D = self.as_large_as_the_features(D, M, loose)
        D = self.against_the_drawing(P, D)
        D = self.round_the_cheeks(P, self.pull_along(P, self.lips_meet(P, D, most / 1.15)))
        lid = skin & (np.min([np.linalg.norm(P - C, axis=1) - r for C, r in self.eyes.values()], 0) < .02)
        D = np.stack([self.out_of_eyes(P + d, lid) - P for d in D])
        P, D = self.mouth_parts(P, D)
        D = self.close(P, D, skin & ~inner)
        P, D = self.sockets(P, D)
        D = self.unfold(P, self.sealed_corners(P, self.stay_inside(P, D)))
        P = self.shut(P)
        P, D = self.teeth_in_cheeks(P, D)
        for s, name in (('r', 'right_eye'), ('l', 'left_eye')):   # true balls
            C, r = self.eyes[s]
            v = self.G['eyes'][(B[self.G['eyes'], 0] < 0) == (s == 'r')]
            C0, r0 = sphere(B[v])
            P[v] = C + (B[v] - C0) * r / r0
            self.J[name] = C
        D[:, self.G['eyes']] = 0
        z = np.load(c.f('body/fuse-in.npz'))['join'][0]
        neck = self.V[np.abs(self.V[:, 2] - (c.chin_z - .02)) < .01]
        nk = np.array([self.mid, np.median(neck[:, 1]) if len(neck) else 0, max(z, c.chin_z - .06)])
        self.J['neck'], self.J['head'] = nk, np.array([self.mid, nk[1], c.chin_z + .02])
        self.P, self.D = P, D
        return self

    def slide(self, P, pin, on, S, Sn, tree):
        """A person's face onto the scan as one sheet: every point is drawn straight towards it and free to slide along it, and
        neighbours keep their places to each other, more loosely each time. Nothing folds, so nothing needs untangling."""
        F, n = self.F, len(P)
        e = np.unique(np.sort(F[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2), 1), axis=0)
        E = sparse.coo_matrix((np.r_[np.ones(len(e)), -np.ones(len(e))], (np.tile(np.arange(len(e)), 2), np.r_[e[:, 0], e[:, 1]])), (len(e), n)).tocsr()
        rim = np.concatenate([self.rims['r'], self.rims['l']])
        lids = np.clip((cKDTree(P[rim]).query(P)[0] - .002) / .006, 0, 1)                    # the scan's own lids are not where these are
        hold = np.zeros(n)
        hold[pin] = 1e4
        for stiff in (30, 30, 15, 15, 8, 8, 4, 4, 2, 2, 1, 1, 1):
            N = normals(P, F)
            d, j = tree.query(P, k=6, workers=CORES)
            fits = np.einsum('ijk,ik->ij', Sn[j], N)
            b = np.where(fits > .5, d, 9).argmin(1)
            i = np.arange(n)
            j, d, fits = j[i, b], d[i, b], fits[i, b]
            w = on * lids * (fits > .5) * np.clip(2 - d / .008, 0, 1)
            L = E.T @ E * stiff
            # along the scan's normal in full, across it hardly at all: three coordinates, one system
            q = Sn[j]
            W = [[sparse.diags(w * (q[:, a] * q[:, b_] + (.02 if a == b_ else 0)) + (hold + 1e-6 if a == b_ else 0)) + (L if a == b_ else 0) for b_ in range(3)] for a in range(3)]
            go = ((S[j] - P) * q).sum(1) * w
            right = np.concatenate([go * q[:, a] for a in range(3)])                         # pinned points are where they belong already
            P = P + spsolve(sparse.bmat(W, format='csc'), right).reshape(3, n).T
        P = self.smooth_lids(P, E, on)
        t = F[on[F].all(1)]
        c = np.cross(P[t[:, 1]] - P[t[:, 0]], P[t[:, 2]] - P[t[:, 0]])
        c /= np.linalg.norm(c, axis=1, keepdims=True) + 1e-15
        bent = ((c * normals(P, F)[t].mean(1)).sum(1) < .5).sum()
        print(f'FACE slid onto the scan as one sheet, {bent} of {len(t)} triangles folded')
        return P

    def flatten_folds(self, P, faces):
        """Folds the fit left behind, flattened: wherever two neighbouring faces turn on each other and GNM's own do not, the skin
        round there is stretched smooth between what lies about it. Nostrils and lips are folded in GNM too and stay."""
        P, n = P.copy(), len(P)
        T = self.F[faces]
        e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1)
        own, o = np.tile(np.arange(len(T)), 3), np.lexsort((e[:, 1], e[:, 0]))
        e, own = e[o], own[o]
        s = (e[1:] == e[:-1]).all(1)
        a, b = own[:-1][s], own[1:][s]

        def turn(X):
            f = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
            f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-15
            return (f[a] * f[b]).sum(1)
        own_folds = turn(self.B) < .4
        M = averaging(graph(T, n))
        fixed = np.zeros(n, bool)
        fixed[np.concatenate([self.border, *self.rims.values()])] = True
        fixed |= self.inset('eye_sockets', 'mouth_sock')
        for _ in range(2):                                       # the edges of lids and lips are meant to be sharp
            fixed |= (M @ fixed.astype(float)) > 0
        own_folds |= fixed[T[a]].any(1) | fixed[T[b]].any(1)
        nose = self.c.metres(self.c.face[30:36])            # the creases beside its wings are the face's own: there only what lies folded, and no further
        d, _ = cKDTree(nose).query(P[:, [0, 2]])
        nose = (d < .6 * np.linalg.norm(nose[1] - nose[5])) & (P[:, 1] < np.median(P[np.concatenate([self.rims['r'], self.rims['l']]), 1]) + .02)
        least = np.where(nose[T[a]].any(1), .15, .3)
        first = None
        for round_ in range(8):
            bad = (turn(P) < least) & ~own_folds
            first = bad.sum() if first is None else first
            if not bad.any():
                break
            near = np.zeros(n)
            near[np.unique(T[np.r_[a[bad], b[bad]]])] = 1
            for _ in range(1 + round_ // 2):
                near = np.maximum(near, (M @ near > 0) * ~nose)
            u = np.flatnonzero((near > 0) & ~fixed)
            if not len(u):
                break
            for k in range(60):
                go = u if k < 6 else u[~nose[u]]
                P[go] += .7 * ((M @ P)[go] - P[go])
            some = np.zeros(n, bool)
            some[u] = True
            P = self.out_of_eyes(P, some)
        print(f'FACE folds flattened: {first} before, {((turn(P) < least) & ~own_folds).sum()} left')
        return P

    def smooth_lids(self, P, E, on, wide=.0100):
        """The skin between a lid's edge and its crease, stretched smooth over the eyeball. GNM's eyes are wide open; squeezed into a
        narrow drawn eye their lids crumple, and a crumpled lid does not close."""
        P, rim = P.copy(), np.concatenate([self.rims['r'], self.rims['l']])
        free = on & (cKDTree(self.B[rim]).query(self.B)[0] < wide)
        free[rim] = False
        # only what the open skin holds from outside: the strip ends where it still lies as it was pressed
        A = (E.T @ E).tocsr()
        skin = self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock') | np.isin(np.arange(len(P)), rim)
        keep = sparse.diags(skin.astype(float))
        A = keep @ (A - sparse.diags(A.diagonal())) @ keep
        A = A - sparse.diags(np.asarray(A.sum(1)).ravel())
        u, held = np.flatnonzero(free), np.flatnonzero(~free)
        d = cKDTree(P[rim]).query(P)[0]                          # and past the crease the scan has the folds of its own, broken lid
        w = np.where(on & ~np.isin(np.arange(len(P)), rim), np.clip((.018 - d) / .009, 0, 1), 0)[:, None]
        G = -A.copy()
        G.setdiag(0)
        G = sparse.diags(1 / np.maximum(np.asarray(G.sum(1)).ravel(), 1)) @ G
        for _ in range(8):
            P += .5 * w * (G @ P - P)
        P[u] = spsolve(A[u][:, u].tocsc(), -(A[u][:, held] @ P[held]))
        for C, r in self.eyes.values():
            v = P[u] - C
            d = np.linalg.norm(v, axis=1)
            q = d < r + self.clear + .0004
            P[u[q]] = C + v[q] / d[q, None] * (r + self.clear + .0004)
        return P

    def lip_rows(self, line):
        """Lips with a body, whatever the scan has there: often no more than a scratch, and a tusk across it."""
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        off = np.zeros((1024, 1024), bool)
        for m in self.marks['tusks']:
            off |= cv2.dilate(m.astype(np.uint8), np.ones((21, 21))) > 0
        r = self.lip_radius = .024 * self.marks['unit'] / self.view.scale
        S = self.V[(self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .004) & ~off[px[:, 1], px[:, 0]]]
        _, _, d = lips_.nearest(line, S[:, [0, 2]])
        S = S[(d > 1.2 * r) & (d < 20 * r)]
        _, i = np.unique((S / (.3 * r)).astype(int), axis=0, return_index=True)     # thinned out: it has to see across the mouth
        S = S[i]
        tree = cKDTree(S[:, [0, 2]])

        def surface(xz):                                         # a plane through what lies round about
            d, j = tree.query(xz, k=200, workers=CORES)
            w = np.exp(-(d / (2 * r)) ** 2) + 1e-6
            A = np.concatenate([S[j][..., [0, 2]] - xz[:, None], np.ones((*j.shape, 1))], 2)
            G = np.einsum('nki,nk,nkj->nij', A, w, A) + np.diag([1e-6, 1e-6, 1e-9])
            return np.linalg.solve(G, np.einsum('nki,nk,nk->ni', A, w, S[j, 1])[..., None])[:, 2, 0]
        print('FACE lips rolled over', round(1000 * r, 1), 'mm')
        ups = [lips_.upper(self.B[:, [0, 2]], q, halves, self.inset('upper_lip')) for q in self.rows]
        return lips_.lay(self.B, self.B, self.rows, ups, line, surface, r)

    def untangle(self, P, M, free, tree, Sn):
        """Skin squeezed into a crease, folded over itself, is let go until it lies flat again."""
        F = self.F[free[self.F].any(1)]
        for _ in range(12):
            f = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
            _, j = tree.query(P[F].mean(1), k=4, workers=CORES)
            to = Sn[j].mean(1)
            bad = (f * to).sum(1) < .15 * np.linalg.norm(f, axis=1) * np.linalg.norm(to, axis=1)
            if not bad.any():
                break
            w = np.zeros(len(P))
            w[F[bad]] = 1
            for _ in range(2):
                w = np.maximum(w, M @ w)
            w = np.minimum(w * 2, 1) * free
            for _ in range(6):
                P = P + w[:, None] * (M @ P - P)
        return P

    def lay_down(self, P, M, free, loose, tree, S, Sn, off=.0015, rounds=80):
        """Skin still propped off the scan: a person's smile line, squeezed between a wide nose and a wide mouth, stands as a ridge
        that cannot sink without folding. There it spreads evenly over the scan instead, with a few rings round it."""
        def rise(P):
            _, j = tree.query(P, k=8, workers=CORES)                   # over a few points: beside a nostril one alone jumps between nose and cheek
            n = Sn[j].mean(1)
            return ((P[:, None] - S[j]) * Sn[j]).sum(2).mean(1), n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
        far = free & (loose > .1) & (np.abs(rise(P)[0]) > off)
        if not far.any():
            return P
        w = far.astype(float)
        for _ in range(4):
            w = np.maximum(w, .75 * (M @ w > .05))
        w *= free
        Q = P
        for _ in range(rounds):
            Q = Q + w[:, None] * (M @ Q - Q)
            h, n = rise(Q)
            Q = Q - (w * np.clip(h, -.004, .004))[:, None] * n
        by = np.clip((loose - .1) / .7, 0, 1)                       # and passes gently into the lips, which keep their own shape
        by = by * by * (3 - 2 * by) * (w > 0)
        for _ in range(4):
            by = np.where(free, M @ by, by)
        print('FACE', int(far.sum()), 'points stood off the scan, now', int((far & (np.abs(rise(Q)[0]) > off)).sum()))
        return P + by[:, None] * (Q - P)

    def even_rings(self, P, skin, margin=np.radians(12), near=.016):
        """GNM's lids belong to a narrow slit; round an eye this big their skin lay in folds and shards along the edge.
        What lies on the ball or close by is let go and spans evenly from the opening to the face round it."""
        g = graph(self.F[skin[self.F].all(1)], len(P)).astype(bool).astype(float).tolil()
        g.setdiag(0)
        g = g.tocsr()
        L = (sparse.diags(np.asarray(g.sum(1)).ravel()) - g).tocsr()
        for s, (C, r) in self.eyes.items():
            rim = np.asarray(self.rims[s])
            v = P - C
            around, away = np.arctan2(v[:, 2], v[:, 0]), np.arctan2(np.hypot(v[:, 0], v[:, 2]), -v[:, 1])
            o = rim[np.argsort(around[rim])]
            past = away - np.interp(around, around[o], away[o], period=2 * np.pi)
            free = skin & (past < margin) & (np.linalg.norm(v, axis=1) < r + near)         # not the brow or the nose, which stand over it
            free[rim] = True
            _, part = csgraph.connected_components(g.multiply(free[:, None]).multiply(free[None]).tocsr(), directed=False)
            free &= part == part[rim[0]]
            free[rim] = False
            i, j = np.flatnonzero(free), np.flatnonzero(~free)
            if len(i):
                # by direction and height over the ball: straight lines would cut through it, and what is pushed out again lies in one layer
                X = np.c_[away * np.cos(around), away * np.sin(around), np.linalg.norm(v, axis=1)]
                X[i] = spsolve(L[i][:, i].tocsc(), -(L[i][:, j] @ X[j]))
                step, ring = np.zeros(len(P)), np.isin(np.arange(len(P)), rim)          # how many edges from the opening
                for n in range(1, 9):
                    new = (g @ ring > 0) & ~ring
                    step[new], ring = n, ring | new
                step[~ring] = 9
                M = sparse.diags(1 / np.maximum(np.asarray(g[i].sum(1)).ravel(), 1)) @ g[i]
                for _ in range(200):                           # and no skin inside the opening but what rises over it
                    X[i] = M @ X
                    w, a = np.hypot(X[i, 0], X[i, 1]), np.arctan2(X[i, 1], X[i, 0])
                    least = np.interp(a, around[o], away[o], period=2 * np.pi) + np.radians(.7) * step[i]
                    k = np.clip(1.3 - (X[i, 2] - r - self.clear) / .006, 0, 1)
                    w = np.where(w < least, w + k * (least - w), w)
                    X[i, :2] = np.c_[w * np.cos(a), w * np.sin(a)]
                X = X[i]
                P = P.copy()
                P[i] = C + X[:, 2:] * np.c_[np.sin(w) * np.cos(a), -np.cos(w), np.sin(w) * np.sin(a)]
        return self.out_of_eyes(P, skin)

    def tuck(self, s, X, margin=np.radians(10)):
        """An eyeball as big as a cartoon's would show through the temple. Beyond what the lids and a sideways look can ever
        uncover, it and the lining behind it narrow towards the back."""
        C, _ = self.eyes[s]
        rim = self.P[self.rims[s]] - C
        around = lambda v: np.arctan2(v[:, 2], v[:, 0])  # noqa: E731
        away = lambda v: np.arctan2(np.hypot(v[:, 0], v[:, 2]), -v[:, 1])  # noqa: E731
        v = X - C
        o = np.argsort(around(rim))
        free = np.interp(around(v), around(rim)[o], away(rim)[o], period=2 * np.pi) + margin
        t, far, lat = away(v), np.linalg.norm(v, axis=1), np.hypot(v[:, 0], v[:, 2])
        want = far * np.clip(np.sin(np.minimum(free, np.pi / 2)) - .5 * (t - free) / (np.pi / 2), .25, 1)
        k = np.where(t > free, np.minimum(want / np.maximum(lat, 1e-9), 1), 1)
        dip = 1 - .035 * np.clip((t - free + margin * .7) / margin, 0, 1)                # and a hair's breadth back under the lids' edge
        return C + v * np.stack([k, np.ones(len(k)), k], 1) * dip[:, None]

    def sockets(self, P, D):
        """Behind the lids the skin follows the eyeball back into the head, however wide the drawn eye is open."""
        B = self.B
        near = np.setdiff1d(self.G['eye_sockets'], np.concatenate([self.rims['r'], self.rims['l']]))
        for s, sd in (('r', -1), ('l', 1)):
            q, rim, (C, r) = near[B[near, 0] * sd > 0], self.rims[s], self.eyes[s]
            r0 = sphere(B[self.G['eyes'][B[self.G['eyes'], 0] * sd > 0]])[1]
            g, j = cKDTree(B[rim]).query(B[q])
            g, j = g * r / r0, rim[j]
            n = P[j] - C
            far = np.linalg.norm(n, axis=1)
            n /= far[:, None]
            t = np.array([0, 1., 0]) - n[:, [1]] * n
            t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-9
            a = np.minimum(g / r, 1.3)[:, None]
            # from the lid's edge straight in under the ball's surface: outside it, wide faces would poke through the lids
            P[q] = C + (np.cos(a) * n + np.sin(a) * t) * (.94 * r + (far - .94 * r) * np.exp(-(g / .0025) ** 2))[:, None]
            P[q] = self.tuck(s, P[q])
            D[:, q] = 0
        return P, D

    def close(self, P, D, skin):
        """A closed eye is closed: the upper lid comes down to just above the lower one, over the ball, and takes its skin along."""
        for s in 'rl':
            if f'eyes_closed_{s}' not in self.names:
                continue
            n, (C, r) = self.names.index(f'eyes_closed_{s}'), self.eyes[s]
            if self.cartoon:                                     # its own lids do it; the skin round the eye stays
                D[n] = 0
                continue
            up, low = halves(P[:, [0, 2]], self.rims[s])
            tu, tl = share(P[up]), share(P[low])
            meet = along(P[low], tu) + np.c_[0 * tu, 0 * tu, (-.0002 if self.person else .0012) * np.sin(np.pi * tu)]       # a person's lids overlap by a hair
            rise = along(P[low] + 0, tl) * 0
            rise[:, 2] = .0008 * np.sin(np.pi * tl)
            mid = (P[up].mean(0) + P[low].mean(0)) / 2
            turn = lambda X: np.arctan2(X[:, 2] - mid[2], X[:, 0] - mid[0])  # noqa: E731
            wide = lambda X: np.hypot(X[:, 2] - mid[2], X[:, 0] - mid[0])  # noqa: E731
            rim, to = np.r_[up[1:-1], low], np.concatenate([(meet - P[up])[1:-1], rise])
            to_edge, o = to, np.argsort(turn(P[rim]))
            q = np.flatnonzero(skin & (np.linalg.norm(P - C, axis=1) < 2.4 * r) & (P[:, 1] < C[1] + .2 * r))
            f = turn(P[q])
            want = np.stack([np.interp(f, turn(P[rim[o]]), to[o, i], period=2 * np.pi) for i in range(3)], 1)
            out = wide(P[q]) / np.interp(f, turn(P[rim[o]]), wide(P[rim[o]]), period=2 * np.pi)
            fade = np.clip((2. - out) / 1., 0, 1)
            fade = fade * fade * (3 - 2 * fade)
            over = P[q, 2] > np.interp(P[q, 0], *self.middle(P, up, low))
            if over.any():                                           # the upper lid: by height over its own edge, evenly from the lashes to the brow
                band, brow, edge = self.lid_rows(P[up])
                x = P[q[over], 0]
                h = P[q[over], 2] - np.interp(x, *edge)
                k = np.clip((np.interp(x, edge[0], brow) - h) / np.interp(x, edge[0], brow - band), 0, 1)
                row = np.argsort(P[up, 0])
                want[over] = np.stack([np.interp(x, P[up[row], 0], (meet - P[up])[row, i]) for i in range(3)], 1)
                side = np.maximum(np.maximum(edge[0][0] - x, x - edge[0][-1]), 0)
                fade[over] = (k * k * (1.6 - .6 * k)) * np.clip(1 - side / .004, 0, 1)
            fade = fade[:, None]
            new = np.zeros_like(P)
            new[q] = want * fade
            at = P + new
            v = at[q] - C
            d = np.linalg.norm(v, axis=1, keepdims=True)
            extra = np.where(np.isin(q, rim), 0, .0012)[:, None] if self.person else .0026                        # the edges of small lids meet where they are
            clear = r + .0014 + extra * np.minimum(np.linalg.norm(new[q], axis=1, keepdims=True) / (.3 * r), 1)      # wide faces cut the corner of a ball
            to = self.tuck(s, C + v / d * clear)
            at[q] = np.where((d < np.linalg.norm(to - C, axis=1, keepdims=True)) & (fade > 0), to, at[q])
            if self.person:                                          # edge on edge, into both corners
                v = P[rim] + to_edge - C
                d = np.linalg.norm(v, axis=1, keepdims=True)
                at[rim] = C + v / d * np.maximum(d, r + .0010)
            D[n] = (at - P) / self.BLINK
            D[n][self.G['eyes']] = 0
        return D

    def middle(self, P, up, low, n=60):
        """The line half way between the two edges of an eye, from corner to corner."""
        x = np.linspace(P[up][:, 0].min(), P[up][:, 0].max(), n)
        z = [np.interp(x, *P[e][np.argsort(P[e][:, 0])][:, [0, 2]].T) for e in (up, low)]
        return x, (z[0] + z[1]) / 2

    def lid_rows(self, edge, n=60):
        """Over each point of an upper lid's edge, corner to corner: how high the drawn lashes reach, and how high the brow begins."""
        u = np.linspace(0, 1, n)
        E = along(edge, u)
        E = E if E[0, 0] < E[-1, 0] else E[::-1]
        E[:, 0] = np.maximum.accumulate(E[:, 0]) + 1e-7 * np.arange(n)
        im = cv2.resize(cv2.imread(self.c.f('head/front.png')), (1024, 1024), interpolation=cv2.INTER_AREA)
        L = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)[..., 0].astype(np.float32)
        skin = cv2.imread(self.c.f('head/seg-front.png'), 0) == 1
        tone, r = np.median(L[skin]), np.mean([r for _, r in self.eyes.values()])
        eyes = np.any([cv2.dilate(np.asarray(m, np.uint8), np.ones((11, 11))) > 0 for m in self.marks['eye_masks']], 0)
        hair = cv2.morphologyEx((skin & ~eyes & (L < .62 * tone)).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9))).astype(np.float32)
        h = np.arange(-.0004, 1.2 * r, .0001)
        px = self.pixels(np.stack([np.repeat(E[:, 0], len(h)), (E[:, 2:] + h).ravel()], 1)).reshape(n, len(h), 2).astype(np.float32)
        dark, brows = (cv2.remap(m, px[..., 0], px[..., 1], cv2.INTER_LINEAR) for m in (L, hair))
        band, brow = np.full(n, .0008), np.full(n, .75 * r)
        for i in range(n):
            on = np.flatnonzero((dark[i] < .6 * tone) & (h < .15 * r))
            if len(on):
                off = np.flatnonzero(dark[i][on[0]:] >= .6 * tone)
                band[i] = h[on[0] + off[0]] if len(off) else .0008
            on = np.flatnonzero((brows[i] > .5) & (h > .2 * r))
            if len(on):
                brow[i] = min(brow[i], h[on[0]])
        band = ndimage.gaussian_filter1d(ndimage.maximum_filter1d(ndimage.median_filter(band, 3), 7), 4) + .0002        # the tips of the lashes, not the dips between
        brow = ndimage.gaussian_filter1d(ndimage.percentile_filter(brow, 30, 15), 5)
        band = np.minimum(band, .65 * brow)
        print(f'FACE lid: lashes {1000 * np.median(band):.1f} mm high, brow {1000 * np.median(brow):.1f} mm over the edge')
        return band, brow, (E[:, 0], E[:, 2])

    def lip_lines(self, P, D, n=200):
        """The upper and the lower lip's edge, evenly spaced, and how every expression moves it."""
        t, out = np.linspace(0, 1, n), []
        for loop in self.lips:
            s = share(P[loop])
            X = np.stack([np.interp(t, s, P[loop][:, i]) for i in range(3)], 1)
            E = np.stack([np.interp(t, s, e[loop][:, i]) for e in D for i in range(3)], 1)
            out.append((X, ndimage.gaussian_filter1d(E, n / 40, axis=0, mode='nearest').reshape(n, len(D), 3)))
        return out

    def pull_along(self, P, D):
        """The skin beside the lips goes with them, less the further off: squeezed next to a wide mouth, GNM's own cheek stayed behind."""
        q = np.flatnonzero(self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock'))
        rows, near = [], []
        for X, E in self.lip_lines(P, D):
            g, j = cKDTree(X).query(P[q])
            rows.append(E[j])
            near.append(g)
        # its own lip's line; round the corners a share of both
        g = np.array(near)
        w = 1 / (g + 5e-4) ** 2
        lip = np.stack([self.inset(k)[q] for k in ('upper_lip', 'lower_lip')])
        w = np.where(lip.any(0), lip, w)
        w = w / w.sum(0)
        E = (np.array(rows) * w[..., None, None]).sum(0).transpose(1, 0, 2)
        size = .22 * np.ptp(P[self.rims['mouth'], 0]) / 2
        k = np.exp(-(g.min(0) / size) ** 2)[None, :, None]
        out = D.copy()
        out[:, q] = k * E + (1 - k) * D[:, q]
        return out

    def as_large_as_the_features(self, D, M, loose, most=2.5):
        """A brow lifted as far as a person's is lost over an eye four times as big: brows move by the size of the eyes, a frown and
        puffed cheeks by the width of the mouth. On a person's face this changes nothing."""
        skin = self.inset('skin')
        far = lambda X: np.percentile(np.linalg.norm(X[skin], axis=1), 99.8)  # noqa: E731
        ball = self.G['eyes'][self.B[self.G['eyes'], 0] > 0]
        eye = np.mean([r for _, r in self.eyes.values()]) / sphere(self.B[ball])[1]
        ring = self.rows[lips_.MEET]
        mouth = np.ptp(self.c.head_metres(self.marks['mouth'])[:, 0]) / np.ptp(self.B[ring, 0])
        if max(eye, mouth) < 1.5:
            return D
        D, said = D.copy(), {}
        for k, n in enumerate(self.names):
            if n.startswith('cheek_puff'):                  # one soft bulge: bent round a wide mouth it came out in ridges
                for _ in range(40):
                    D[k] += (loose * skin)[:, None] * (M @ D[k] - D[k])
            size = 2.2 * eye if n.startswith('inner_brow') else .8 * eye if 'brow_raiser' in n else mouth if n.startswith('lip_corner_depressor') else .6 * mouth if n.startswith('cheek_puff') else 0
            by = np.clip(size * far(self.D[k]) / max(far(D[k]), 1e-6), 1, 1.7 * most if n.startswith('inner_brow') else most) if size else 1
            by = 1.5 if n.startswith('brow_lowerer') and eye >= 1.5 else 1.4 if n.startswith('lip_corner_puller') and mouth >= 1.5 else by
            if by > 1.05:
                D[k], said[n] = D[k] * by, round(float(by), 1)
        print('FACE eyes', round(float(eye), 1), 'and mouth', round(float(mouth), 1), "times a person's; moved more:", said or 'nothing')
        return D

    def against_the_drawing(self, P, D):
        """A character drawn with a grin and a scowl has to get out of them: a person's frown, added to a grin, is still a grin. A frown takes
        the corners of a wide mouth below its middle, puckered lips draw them in and level, and raised brows stop short of the hair.
        Both lips slide as one over the face, so nothing tears at the corners."""
        c, out = self.c, D.copy()
        skin = self.inset('skin', 'mouth_sock')
        line = c.head_metres(self.marks['mouth'])
        line = line[np.argsort(line[:, 0])]
        half, mid = np.ptp(line[:, 0]) / 2, (line[0, 0] + line[-1, 0]) / 2
        person = np.ptp(self.B[self.rows[lips_.MEET], 0]) / 2
        seg = cv2.imread(c.f('head/seg-front.png'), 0) == 1
        brow = np.flatnonzero([('brow_raiser' in n) for n in self.names])
        if np.mean([r for _, r in self.eyes.values()]) > 1.5 * sphere(self.B[self.G['eyes'][self.B[self.G['eyes'], 0] > 0]])[1]:
            top = c.head_metres(np.array([[512., np.percentile(np.nonzero(seg)[0], .5)]]))[0, 1]
            room = .8 * np.maximum(top - P[:, 2], 0) + 1e-6
            for k in brow:                                      # up to the hair and not through it
                up = np.maximum(out[k][:, 2], 0)
                out[k] *= np.where(up > 1e-6, room * np.tanh(up / room) / np.maximum(up, 1e-9), 1)[:, None] ** (skin[:, None])
        if half < 1.5 * person:
            return out
        x = np.linspace(line[0, 0], line[-1, 0], 200)
        curve = np.c_[x, np.interp(x, line[:, 0], line[:, 1])]
        grin = max((curve[0, 1] + curve[-1, 1]) / 2 - curve[90:110, 1].mean(), 0)
        g, j = cKDTree(curve).query(P[:, [0, 2]])
        below = P[:, 2] < curve[j, 1]
        near = np.exp(-(np.maximum(g - .05 * half, 0) / np.where(below, .55, .32) / half) ** 2) * skin * (P[:, 1] < np.percentile(P[self.rims['mouth'], 1], 95) + .5 * half)
        lids = np.min([(np.linalg.norm(P - C, axis=1) - r) / r for C, r in self.eyes.values()], 0)
        k = np.clip((lids - .12) / .6, 0, 1)
        near *= k * k * (3 - 2 * k)                             # the lower lids stay on the eyes
        t = np.clip((x[j] - mid) / half, -1, 1)
        ends = np.clip((np.abs(t) - .15) / .85, 0, 1)
        ends = ends * ends * (3 - 2 * ends)
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        front = self.V[self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .004]
        front = front[np.abs(front[:, 2] - curve[:, 1].mean()) < 1.2 * half]
        tree = cKDTree(front[:, [0, 2]])

        def depth(X):
            d, i = tree.query(X, k=16, workers=CORES)
            w = 1 / (d + .003)
            return (front[i, 1] * w).sum(1) / w.sum(1)
        q = np.flatnonzero(near > .01)
        was, said = depth(P[q][:, [0, 2]]), []
        for k, n in enumerate(self.names):
            side = 1 if n[-1] == 'l' or n.startswith('lip_funneler_l') else -1
            mine = np.clip(.5 + side * t / .5, 0, 1)
            if n.startswith('lip_corner_depressor'):
                go = np.stack([-side * .10 * half * ends, -(1.15 * grin + .05 * half) * ends], 1) * mine[:, None]
            elif n.startswith(('lip_pucker', 'lip_funneler')):
                part = 1 if n.startswith('lip_pucker') else .35     # four of them make one funnel, two a pucker
                go = np.stack([-.40 * (np.clip(P[:, 0], x[0], x[-1]) - mid), -.75 * grin * ends], 1) * mine[:, None] * part
            else:
                continue
            go = (go * near[:, None])[q]
            y = np.clip(depth(P[q][:, [0, 2]] + go) - was, -np.linalg.norm(go, axis=1), np.linalg.norm(go, axis=1))
            if n.startswith('lip_corner_depressor'):
                out[k][q] *= (1 - near[q] * ends[q])[:, None]       # GNM's own only stretches such a mouth
            out[k][q] += np.c_[go[:, 0], y, go[:, 1]]
            said.append(n)
        print(f'FACE drawn with a grin {100 * grin:.1f} cm deep; a frown and a pucker take it out')
        return out

    def round_the_cheeks(self, P, D):
        """What moves sideways follows the curve of the face, and never past its side: a mouth already near the ears has no room to widen."""
        c = self.c
        q = np.flatnonzero(self.inset('skin') & (P[:, 2] < min(C[2] - .6 * r for C, r in self.eyes.values())) & (P[:, 2] > c.chin_z))
        seg = cv2.imread(c.f('head/seg-front.png'), 0) == 1
        z = np.linspace(P[q, 2].min(), P[q, 2].max(), 12)
        out = D.copy()
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        front = self.V[self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .004]
        tree = cKDTree(front[:, [0, 2]])

        def depth(X):
            d, j = tree.query(X[:, [0, 2]], k=12, workers=CORES)
            w = 1 / (d + .002)
            return (front[j, 1] * w).sum(1) / w.sum(1)
        was = depth(P[q])
        for sd in (1, -1):
            wide = np.interp(P[q, 2], z, [self.half_width(seg, h, sd) for h in z]) * .93
            room = np.maximum(wide - sd * (P[q, 0] - self.mid), 0)
            go = sd * D[:, q, 0]
            most = .85 * room + 1e-6
            fit = np.where(go > 1e-6, most * np.tanh(go / most) / np.maximum(go, 1e-9), 1)
            t = np.where(sd * (P[q, 0] - self.mid) > 0, np.clip(fit, 0, 1), 1)
            out[:, q] = out[:, q] * np.stack([t, .5 + .5 * t, .5 + .5 * t], -1)
        for n in range(len(D)):
            m = np.abs(out[n][q, 0]) > 3e-4
            X = P[q[m]] + out[n][q[m]] * [1, 0, 0]
            back = np.clip(depth(X) - was[m], 0, 1.2 * np.abs(out[n][q[m], 0]))      # at the side the face drops away: no further back than it goes across
            out[n][q[m], 1] = np.maximum(out[n][q[m], 1], back)
        return out

    def lips_meet(self, P, D, big):
        """Lips part only as far as GNM's own do in the same expression: a grin does not split a wide mouth at its corners."""
        up, low = self.lips
        tu, tl = share(P[up]), share(P[low])
        at = lambda t, s, X: np.stack([np.interp(t, s, X[:, i]) for i in range(3)], 1)  # noqa: E731
        rim = np.r_[up, low]
        q = np.flatnonzero(self.inset('skin'))
        g, j = cKDTree(P[rim]).query(P[q])
        q, g, j = (x[g < .04] for x in (q, g, j))
        fade = np.exp(-(g / .014) ** 2)[:, None]
        out = D.copy()
        for n in range(len(D)):
            fix = []
            for a, ta, b, tb in ((up, tu, low, tl), (low, tl, up, tu)):
                rel = D[n][a] - at(ta, tb, D[n][b])
                own = np.linalg.norm(self.D[n][a] - at(ta, tb, self.D[n][b]), axis=1)
                far = np.linalg.norm(rel, axis=1)
                fix.append(-.5 * rel * (1 - np.minimum((big * own + .0002) / np.maximum(far, 1e-9), 1))[:, None])
            out[n][q] += np.concatenate(fix)[j] * fade
        return out

    def sealed_corners(self, P, D, end=.16):
        """The ends of a wide mouth stay shut and move as one: it opens between them, or the thin corners tear into flaps."""
        out, (up, low) = D.copy(), self.lip_lines(P, D)
        q = np.flatnonzero(self.inset('skin') & ~self.inset('eye_sockets'))
        g, j = cKDTree((up[0] + low[0]) / 2).query(P[q])
        t = j / (len(up[0]) - 1)
        k = 1 - np.clip(np.minimum(t, 1 - t) / end, 0, 1)
        w = (k * k * (3 - 2 * k) * np.exp(-(g / .014) ** 2))[None, :, None]
        out[:, q] = (1 - w) * D[:, q] + w * ((up[1] + low[1]) / 2)[j].transpose(1, 0, 2)
        return out

    def unfold(self, P, D, rounds=60):
        """No expression turns a bit of skin over or squeezes it to nothing: there the skin moves as its neighbours do."""
        out, outer = D.copy(), self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock')
        T = self.F[outer[self.F].all(1)]
        M = averaging(graph(T, len(P)))
        cross = lambda X: np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])  # noqa: E731
        n0 = cross(P)
        a0 = np.linalg.norm(n0, axis=1) + 1e-15
        was = left = 0
        for k, name in enumerate(self.names):
            if str(name).startswith('eyes_closed'):              # a lid does slide in under the brow
                continue
            for r in range(rounds):
                bad = (cross(P + out[k]) * n0).sum(1) < .15 * a0 ** 2
                was += int(bad.sum()) if not r else 0
                if not bad.any():
                    break
                w = np.zeros(len(P))
                w[np.unique(T[bad])] = 1
                for _ in range(2):
                    w = np.maximum(w, .7 * ((M @ w) > 0))
                out[k] += (w * outer)[:, None] * (M @ out[k] - out[k])
            else:
                left += int(bad.sum())
        print(f'FACE unfolded {was} bits of skin over all expressions, {left} left')
        return out

    def shut(self, P, by=.0008):
        """A closed mouth is closed: the lower lip's edge lies a hair above and behind the upper one's, so no teeth glint through."""
        _, low = self.lips
        g, j = cKDTree(P[low]).query(P)
        g[~self.inset('lower_lip', 'mouth_sock') & ~np.isin(np.arange(len(P)), low)] = 9
        t = np.sin(np.pi * np.clip(share(P[low]), 0, 1))[j] ** .5
        go = by * t * np.exp(-(g / .0025) ** 2)
        P = P + go[:, None] * [0, .6, 1]
        # towards the corners the lining keeps well behind the lips
        up, low = self.lips
        q = np.flatnonzero(self.inset('mouth_sock') & ~np.isin(np.arange(len(P)), np.r_[up, low]))
        g, j = cKDTree(P[up]).query(P[q])
        s = share(P[up])[j]
        P[q, 1] += .004 * np.clip(1 - np.minimum(s, 1 - s) / .2, 0, 1) * np.minimum(g / .002, 1)
        return P

    def stay_inside(self, P, D):
        """Towards the corners the inner lips and the lining go where the lip in front of them goes, or a grin turns them out."""
        ring = P[self.rims['mouth']]
        mid, half = (ring[:, 0].min() + ring[:, 0].max()) / 2, np.ptp(ring[:, 0]) / 2
        px = self.view.pixels(P).astype(int).clip(0, 1023)
        T = self.F[(self.inset('skin') & ~self.inset('mouth_sock'))[self.F].all(1)]
        Z = zbuf(self.view.pixels(P) - .5, P[:, 1], T, 1024, 1024)
        shown = P[:, 1] < Z[px[:, 1], px[:, 0]] + .0012
        lines = self.lip_lines(P, D)
        g = np.stack([cKDTree(X).query(P)[0] for X, _ in lines])
        out, bag, lips = D.copy(), self.inset('mouth_sock'), [self.inset(k) for k in ('upper_lip', 'lower_lip')]
        for k, (X, E) in enumerate(lines):
            q = np.flatnonzero((lips[k] & ~shown) | (bag & ~lips[1 - k] & (g[k] <= g[1 - k])))
            _, j = cKDTree(X).query(P[q])
            t = np.clip((np.abs(P[q, 0] - mid) / half - .5) / .3, 0, 1) * np.clip(1 - (g[k][q] - .02) / .03, 0, 1)
            out[:, q] = (1 - t)[:, None] * D[:, q] + t[:, None] * E[j].transpose(1, 0, 2)
        return out

    def mouth_parts(self, P, D):
        """Teeth and tongue keep their shape: they are sized to the mouth, set behind the lips, and move with the jaw."""
        B, ring = self.B, self.rims['mouth']
        parts = np.concatenate([self.G[g] for g in ('upper_teeth_and_gums', 'lower_teeth_and_gums', 'tongue')])
        wide = np.ptp(P[ring, 0]) / np.ptp(B[ring, 0])
        mid0, mid1 = B[ring].mean(0), P[ring].mean(0)
        i = np.abs(B[ring, 0] - mid0[0]).argsort()[:6]
        k = np.array([min(wide, 2.2), min(wide, 1.7), np.clip(wide, 1, 1.35)])
        at = mid1 + [0, 0, 0]
        at[1], at[2] = P[ring[i], 1].mean(), P[ring[i], 2].mean()
        frm = np.array([mid0[0], B[ring[i], 1].mean(), B[ring[i], 2].mean()])
        P[parts] = at + (B[parts] - frm) * k
        P[parts, 1] += max(np.percentile(self.behind(P[parts], .006), 99.5), 0)
        D[:, parts] = self.D[:, parts] * k
        # so does the bag they stand in, but for its rim, which is the lips'
        bag = np.setdiff1d(self.G['mouth_sock'], ring)
        d, _ = cKDTree(B[ring]).query(B[bag])
        w = np.exp(-(d / .008) ** 2)[:, None]
        P[bag] = w * P[bag] + (1 - w) * (at + (B[bag] - frm) * k)
        P[bag, 1] += np.maximum(self.behind(P[bag], .0025), 0) * np.clip(d / .002, 0, 1)
        D[:, bag] = w * D[:, bag] + (1 - w) * self.D[:, bag] * k
        # and close behind the cheek it goes where the cheek goes, or a grin pulls the skin off it
        over = np.flatnonzero(self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock'))
        gap, j = cKDTree(P[over]).query(P[bag], k=6)
        t = np.clip(1 - (gap[:, 0] - .005) / .015, 0, 1)[:, None] * (1 - w)
        g = 1 / (gap + 1e-3)
        skin_d = (D[:, over[j]] * (g / g.sum(1, keepdims=True))[None, ..., None]).sum(2)
        D[:, bag] = t * skin_d + (1 - t) * D[:, bag]
        # a jaw that drops takes the lower teeth along as far as the lip goes
        for n, name in enumerate(self.names):
            if 'jaw' in name:
                low = self.G['lower_lip']
                low = low[np.abs(B[low, 0]) < .008]
                have = np.abs(self.D[n][low]).max(0)
                got = D[n][low].mean(0) / np.where(have > 1e-3, self.D[n][low].mean(0), np.inf)
                f = np.where(have > 1e-3, np.clip(got, .5, 3), k)
                q = np.concatenate([self.G['lower_teeth_and_gums'], self.G['tongue']])
                D[n][q] = self.D[n][q] * f
        return P, D

    def teeth_in_cheeks(self, P, D, by=.0025):
        """Sized to a wide mouth, the back teeth can stand out through the cheeks. The arch is drawn in there, as little as every
        expression, and the blends that talking makes of them, need."""
        G, n = self.G, self.names
        teeth_ = np.concatenate([G['upper_teeth_and_gums'], G['lower_teeth_and_gums']])
        every = np.concatenate([teeth_, G['tongue']])
        outer = self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock') & self.near_face(P)
        T = self.F[outer[self.F].all(1)]
        T = T[cKDTree(P[teeth_]).query(P[T].mean(1))[0] < .04]
        lip = self.inset('upper_lip', 'lower_lip')[T].any(1)
        blends = [{i: v for i, x in enumerate(n) for k, v in w.items() if x.startswith(k)} for w in (
            {'lip_pucker': 1}, {'lip_pucker': .8, 'jaw_drop': .3}, {'lip_corner_puller': 1}, {'lip_corner_puller': .7, 'jaw_drop': .6})]
        single = [{i: 1} for i in range(len(n)) if np.abs(D[i][T]).max() > .002]
        poses = [0 * P, *(sum(v * D[i] for i, v in w.items()) for w in single + blends if w)]
        scan = (np.linalg.norm(self.V - P[teeth_].mean(0), axis=1) < .12) & (self.V[:, 1] < P[teeth_, 1].max() + .03)
        stands = cKDTree(self.V[scan]), self.V[scan], self.N[scan]
        x, y = P[teeth_, 0], P[teeth_, 1]
        mid = np.array([(x.min() + x.max()) / 2, y.max()])

        def polar(X):
            d = X[:, :2] - mid
            return np.degrees(np.abs(np.arctan2(d[:, 0], -d[:, 1]))).clip(0, 90), np.hypot(*d.T)

        def out(d, which):
            """How far out through the skin these points come when the face moves by d; -1 where they lie behind the lips."""
            X = P + d
            f = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
            f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-12
            C = X[T].mean(1)
            e, j = cKDTree(C).query(X[which], k=6)
            return np.where(~lip[j].any(1) & (e[:, 0] < .02), ((X[which][:, None] - C[j]) * f[j]).sum(2).min(1), -1)
        grid, size = np.linspace(0, 90, 46), np.ones(46)
        P0 = P.copy()
        for _ in range(8):
            need = np.max([out(d, teeth_) for d in poses], 0)
            e, j = stands[0].query(P[teeth_], k=6)                          # and the scan's own cheek, further back
            need = np.maximum(need, np.where(e[:, 0] < .02, ((P[teeth_][:, None] - stands[1][j]) * stands[2][j]).sum(2).min(1), -1))
            a, far = polar(P[teeth_])
            need = np.maximum(need + by, 0) * np.clip((a - 18) / 17, 0, 1)      # the front teeth stay behind the lips
            if need.max() < .0002:
                break
            less = np.zeros(46)
            np.maximum.at(less, np.round(a / 2).astype(int), need / np.maximum(far, .01))
            less = ndimage.gaussian_filter1d(ndimage.maximum_filter1d(less, 7, mode='nearest'), 2, mode='nearest')
            size = np.maximum(size * (1 - less * np.clip((grid - 12) / 20, 0, 1)), .6)
            a, _ = polar(P0[every])
            P[every, :2] = mid + (P0[every, :2] - mid) * np.interp(a, grid, size)[:, None]
        # a mouth slid to one side takes its corner across the front teeth: there both sets go back a little, and in a blend each has its share
        D, back = D.copy(), 0
        for w in single + [w for w in blends if w]:
            for g in (G['upper_teeth_and_gums'], np.concatenate([G['lower_teeth_and_gums'], G['tongue']])):
                go = float(np.clip(out(sum(v * D[i] for i, v in w.items()), g).max() + .001, 0, .006))
                for i, v in w.items():
                    D[i][g] += [0, go * v / sum(q * q for q in w.values()), 0]
                back = max(back, go)
        print(f'FACE back teeth drawn in to {size.min():.0%} of their width, front teeth up to {back * 1e3:.1f} mm back in one expression')
        return P, D

    def behind(self, P, by):
        """How far each point must go back to lie `by` metres behind the front of the face."""
        px = self.view.pixels(P).astype(int).clip(0, 1023)
        z = self.Z[px[:, 1], px[:, 0]]
        return np.where(np.isfinite(z), z + by - P[:, 1], 0)

    def near_face(self, P):
        """The part of GNM's skin that takes over: the face from hairline to chin, not the ears, neck or scalp."""
        c = self.c
        e = [C for C, _ in self.eyes.values()]
        apart = np.linalg.norm(e[0] - e[1])
        y = np.mean([q[1] for q in e])
        return (P[:, 1] < y + .9 * apart) & (P[:, 2] > c.chin_z - .1 * apart)

    def patch(self):
        """Which of GNM's faces go in, well inside the scan's own skin, with one clean border."""
        c, P, F = self.c, self.P, self.F
        skin, inner = self.inset('skin'), self.inset('eye_sockets', 'mouth_sock')
        others = np.concatenate([self.pieces[k][::3] for k in ('hair_V', 'outfit_V')]).astype(float)
        far, _ = cKDTree(others).query(P)
        d, _ = cKDTree(self.V).query(P)
        px = self.view.pixels(P).astype(int).clip(0, 1023)
        opening = np.zeros((1024, 1024), bool)
        for m in self.marks['tusks'] + list(self.marks['eye_masks']):
            opening |= cv2.dilate(np.asarray(m, np.uint8), np.ones((15, 15))) > 0
        seg = cv2.imread(c.f('head/seg-front.png'), 0) == 1
        chin, mouth = c.chin_z, c.head_metres(self.marks['mouth'])[:, 1].mean()
        low = np.mean([self.half_width(seg, .5 * chin + .5 * mouth, sd) for sd in (1, -1)])
        hs = np.linspace(chin, max(C[2] for C, _ in self.eyes.values()), 14)           # as wide as the face is there: round cheeks move with a grin
        wide = np.array([min(self.half_width(seg, h, sd) for sd in (1, -1)) for h in hs])
        wide = ndimage.gaussian_filter1d(ndimage.median_filter(wide, 3, mode='nearest'), 1, mode='nearest')
        half = np.interp(P[:, 2], hs, np.clip(wide * .86, low, 1.5 * low))
        print('FACE goes in as wide as cm', (np.array([low, *np.clip(wide * .86, low, 1.5 * low)]) * 100).round(1))
        ends = P[[self.lips[0][0], self.lips[0][-1]]]                # a smile from ear to ear: enough cheek past its ends to take up a grin
        cheek = (cKDTree(ends).query(P)[0] < 12 * self.lip_radius) & (d < .002)
        ok = skin & self.near_face(P) & (far > .007) & ((d < .003) | opening[px[:, 1], px[:, 0]]) & (cheek | (np.abs(P[:, 0] - self.mid) < .93 * half))
        # nor where its faces came out squeezed: the scan's own skin is better there
        size = lambda Q: np.linalg.norm(np.cross(Q[F[:, 1]] - Q[F[:, 0]], Q[F[:, 2]] - Q[F[:, 0]]), axis=1)  # noqa: E731
        rate = size(P) / np.maximum(size(self.B), 1e-12)
        side = np.abs(P[F].mean(1)[:, 0] - self.mid) > .62 * half[F].mean(1)
        ok[F[(rate < .04 * np.median(rate[ok[F].all(1)])) & side]] = False
        M = averaging(graph(F, len(P)))
        s = ok.astype(float)
        for _ in range(4):
            s = M @ s
        ok = (s > .6) & skin & (far > .005)
        # all round the eyes: the scan's own lids are lumps against a cartoon's ball, and a border at a person's lid would be evened out, lid and all
        d, _ = cKDTree(P[np.concatenate([self.rims[s] for s in 'rl'])]).query(P)
        ok |= skin & (d < .018) & (far > .004) if self.cartoon else skin & (d < .012) & (far > .002)
        if self.person:                                          # but never up to where the scan's skin ends: the hole for the face would run out into that edge
            e = np.sort(np.concatenate([self.T[:, [0, 1]], self.T[:, [1, 2]], self.T[:, [2, 0]]]), 1)
            e, used = np.unique(e, axis=0, return_counts=True)
            ends = np.unique(e[used == 1])
            if len(ends):
                ok &= (cKDTree(self.V[ends]).query(P)[0] > .006) | (d < .003)
        _, _, d = lips_.nearest(c.head_metres(self.marks['mouth']), P[:, [0, 2]])
        ok |= inner | skin & self.near_face(P) & (far > .004) & (d < 5 * self.lip_radius)
        ok[self.rims['mouth']] = ok[self.rims['l']] = ok[self.rims['r']] = True
        keep = self.closed(ok[F].all(1) & skin[F].all(1), (chin + mouth) / 2)
        for _ in range(12 if self.person else 0):                # a face that hangs on by one side folds over when the border is evened
            nxt = np.full(len(P), -1)
            nxt[self.border] = np.roll(self.border, -1)
            on = sum((nxt[F[:, i]] == F[:, j]).astype(int) + (nxt[F[:, j]] == F[:, i]) for i, j in ((0, 1), (1, 2), (2, 0)))
            if not (keep & (on > 1)).any():
                break
            keep = self.closed(keep & (on < 2), (chin + mouth) / 2)
        return keep

    def calm_lids(self, near=.011, gone=.021, soft=.004):
        """The scan where the lids end at the outer corners: a lid it made up, all crumples, that a new one can neither lie on nor
        be sewn to. Smoothed out before anything is fitted; the drawn lines there are in the paint."""
        V, T = self.V.copy(), self.T
        eyes = [self.c.head_metres(q) for q in self.marks['eyes']]
        mid = np.mean([q[:, 0].mean() for q in eyes])
        ends = np.array([q[np.abs(q[:, 0] - mid).argmax()] for q in eyes])
        px = self.view.pixels(V).astype(int).clip(0, 1023)
        front = V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .02
        d = np.where(front, cKDTree(ends).query(V[:, [0, 2]])[0], 9)
        i = np.unique(T[(d[T] < 1.5 * gone).any(1)])
        w = np.clip((gone - d[i]) / (gone - near), 0, 1)
        w = (w * w * (3 - 2 * w))[:, None]
        g = graph(T, len(V))[i][:, i]
        e = sparse.coo_matrix(sparse.triu(g))
        step = np.median(np.linalg.norm(V[i][e.row] - V[i][e.col], axis=1))
        L = sparse.diags(np.asarray(g.sum(1)).ravel()) - g
        V[i] += w * (spsolve((sparse.eye(len(i)) + (soft / step) ** 2 / 2 * L).tocsc(), V[i]) - V[i])
        print('FACE the scan\'s lids calmed at the outer corners, at most mm', (np.linalg.norm(V[i] - self.V[i], axis=1).max() * 1000).round(1))
        return V

    def fade_to_the_side(self, P, D, keep, over=.02, least=.3):
        """At the side of the cheeks the moving face meets skin that keeps still: a smile dies away towards there, or the seam is
        pinched into specks. A jaw takes its side along as before."""
        ring = along(P[np.r_[self.border, self.border[:1]]], np.linspace(0, 1, 2000))
        d, _ = cKDTree(ring).query(P)
        t = np.clip(d / over, 0, 1)
        side = np.clip((np.abs(normals(P, self.F)[:, 0]) - .35) / .3, 0, 1) * (self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock'))
        w = 1 - side * (1 - least) * (1 - t * t * (3 - 2 * t))
        skin, bag = np.flatnonzero(self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock')), self.G['mouth_sock']
        gap, j = cKDTree(P[skin]).query(P[bag], k=6)           # the lining close behind the cheek keeps behind it
        still = np.setdiff1d(skin, np.unique(self.F[keep]))    # past the seam lies the scan's cheek, which hardly moves
        w[still] = least * np.clip(1 - d[still] / .04, 0, 1)
        near = np.clip((.02 - gap[:, 0]) / .008, 0, 1)
        w[bag] = 1 - near * (1 - w[skin[j]].min(1))
        out = D * w[None, :, None]
        for k, name in enumerate(self.names):
            if 'jaw' in str(name):
                out[k] = D[k]
        return out

    def closed(self, keep, under):
        """`keep` with one clean border. On a bare neck the skin `under` the mouth can run on under the chin and meet itself at the
        nape, a ring with two borders; then, and only then, what lies far behind the face is left to the scan."""
        P, eyes = self.P[self.F].mean(1), [C for C, _ in self.eyes.values()]
        apart = np.linalg.norm(eyes[0] - eyes[1])
        for back in (9, .5, .3, .1):
            try:
                return self.one_piece(keep & ~((P[:, 2] < under) & (P[:, 1] > np.mean([C[1] for C in eyes]) + back * apart)))
            except SystemExit:
                if back == .1:
                    raise

    def one_piece(self, keep):
        from scipy import sparse
        F, n = self.F, len(self.P)
        for _ in range(12):
            f = F[keep]
            e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
            _, cc = csgraph.connected_components(sparse.coo_matrix((np.ones(len(e)), e.T), (n, n)), directed=False)
            big = np.bincount(cc[f[:, 0]]).argmax()
            keep &= cc[F[:, 0]] == big
            s, q = np.unique(np.sort(np.concatenate([F[keep][:, [0, 1]], F[keep][:, [1, 2]], F[keep][:, [2, 0]]]), 1), axis=0, return_counts=True)
            rim = s[q == 1]
            loops = ordered({tuple(x) for x in rim})
            count = np.bincount(rim.ravel(), minlength=n)
            if len(loops) == 1 and count.max() == 2:
                self.border = loops[0]
                return keep
            outer = max(loops, key=lambda q: np.ptp(self.P[q, 0]))
            for q in loops:                                       # a hole inside is filled again, a pinched corner cut off
                if q is not outer and len(q) < 60:
                    inside = np.isin(F, q).any(1) & ~keep & self.inset('skin')[F].all(1)
                    keep |= inside
            keep &= ~(count > 2)[F].any(1)
        raise SystemExit('FACE: the talking face has no clean border on this scan. Look at scratch/face-fit.jpg; hair or an ear may cover the cheeks.')

    def own_lids(self, P):
        """An upper and a lower lid for each eye, open, and how every expression moves them."""
        out, skin = [], self.F[(self.inset('skin') & ~self.inset('eye_sockets', 'mouth_sock'))[self.F].all(1)]
        for s in 'rl':
            C, r = self.eyes[s]
            up, low = halves(P[:, [0, 2]], self.rims[s])
            near = skin[(np.linalg.norm(P[skin].mean(1) - C, axis=1) < 2 * r)]
            for path, (A, T, B, at) in zip((up, low), lids_.lids(P[up], P[low], C, r)):
                A, B = (lids_.under(self.tuck(s, X), C, r, P, near) for X in (A, B))
                D = np.stack([lids_.follow(A, C, at, P[path], d[path]) for d in self.D])
                if f'eyes_closed_{s}' in self.names:
                    D[self.names.index(f'eyes_closed_{s}')] = (B - A) / self.BLINK
                out.append((A, T, D))
        return out

    def tusk_pieces(self):
        """The drawn tusks, each a tooth of its own that rides on the lip it stands in."""
        out = []
        T = self.F[(self.inset('skin') & ~self.inset('mouth_sock', 'eye_sockets'))[self.F].all(1)]
        Z = zbuf(self.view.pixels(self.P) - .5, self.P[:, 1], T, 1024, 1024)

        def surface(xz):
            px = self.pixels(np.asarray(xz)).astype(int).clip(0, 1023)
            z = Z[px[:, 1], px[:, 0]]
            return np.where(z < 1e8, z, np.nan)
        for m in self.marks['tusks']:
            y, x = np.nonzero(m)
            if len(x) < 30:
                continue
            o = tusk.outline(self.c.head_metres(np.c_[x + .5, y + .5]), 1 / self.view.scale)
            made = tusk.build(o, surface)
            if made is None:
                continue
            V, T_, ends = made
            lip = self.G['lower_lip' if o['long'][1] > 0 else 'upper_lip']
            j = lip[cKDTree(self.P[lip]).query(ends[0])[1]]
            out.append((V, T_, self.D[:, j], ends))
        return out

    def even_border(self, keep):
        """GNM's squares end in teeth like a saw's. Their tips are drawn onto one smooth line, still on the scan."""
        P, ring, tree = self.P.copy(), np.asarray(self.border), cKDTree(self.V)

        def on_scan(X):
            _, j = tree.query(X, k=6)
            n = self.N[j].mean(1)
            n /= np.linalg.norm(n, axis=1, keepdims=True)
            return X + ((self.V[j].mean(1) - X) * n).sum(1, keepdims=True) * n
        Q = P[ring]
        for _ in range(25):
            for step in (.5, -.52):
                Q = Q + step * ((np.roll(Q, 1, 0) + np.roll(Q, -1, 0)) / 2 - Q)
        P[ring] = on_scan(Q)
        M, w = averaging(graph(self.F[keep], len(P))), np.zeros(len(P))
        w[ring] = 1
        for _ in range(4):
            w = np.maximum(w, .8 * ((M @ (w > 0)) > 0) * (w == 0))
        w[ring] = w[np.concatenate(list(self.rims.values()))] = w[self.inset('eye_sockets', 'mouth_sock')] = 0
        if self.person:                                          # the border may pass close by a lid, which lies smooth already
            d, _ = cKDTree(P[np.concatenate([self.rims[s] for s in 'rl'])]).query(P)
            w *= np.clip((d - .005) / .004, 0, 1)
        near = np.flatnonzero(w)
        for _ in range(12):
            P[near] += (w[near] * .6)[:, None] * ((M @ P)[near] - P[near])
        P[near] = on_scan(P[near])
        self.P = self.out_of_eyes(P, w > 0)
        if self.person:
            self.P = self.flatten_folds(self.ease_under_lids(self.P, keep, on_scan), keep)
        return self.P

    def ease_under_lids(self, P, keep, on_scan, wide=.016):
        """An eyeball pushes the lower lid off the scan, and the skin under it stays behind: a ledge. What the lid stands off is handed
        on to the skin below, less and less down to the border, so the cheek keeps its form."""
        T = self.F[keep]
        rim = np.concatenate([self.rims[s] for s in 'rl'])
        M, n = averaging(graph(T, len(P))), np.zeros_like(P)
        on = np.zeros(len(P), bool)
        on[T] = True
        n[on] = normals(P, self.F)[on]
        off = np.zeros(len(P))
        off[on] = ((P[on] - on_scan(P[on])) * n[on]).sum(1)      # how far it stands out from the scan
        d, j = cKDTree(P[rim]).query(P)
        lining = self.inset('eye_sockets', 'mouth_sock')
        free = on & ~lining & (d < wide) & (d > .0025) & (P[:, 2] < P[rim][j, 2])
        held = np.isin(np.arange(len(P)), self.border)
        free &= ~held
        want = off.copy()
        for _ in range(400):
            want[free] = (M @ want)[free]
        up = np.where(free, np.clip(want - off, 0, None), 0)
        print('FACE skin under the lids lifted to meet them, at most mm', round(up.max() * 1000, 1))
        return P + up[:, None] * n

    def save(self):
        c, F, keep = self.c, self.F, self.patch()
        P = self.even_border(keep)
        self.D = self.fade_to_the_side(P, self.D, keep)
        used, f = np.unique(F[keep], return_inverse=True)
        f = f.reshape(-1, 3)
        # the scan's face without its middle, a few millimetres short of the new one's border
        rim = np.zeros(len(P), bool)
        rim[self.border] = True
        body = used[~self.inset('eye_sockets', 'mouth_sock')[used]]
        d, j = cKDTree(P[body]).query(self.V)
        db, _ = cKDTree(along(np.r_[P[self.border], P[self.border[:1]]], np.linspace(0, 1, 4000))).query(self.V)
        N = normals(P, F)
        over = (~rim[body[j]]) & (d < .02) & ((N[body[j]] * self.N).sum(1) > -.2) | (db < .0028)
        px = self.view.pixels(self.V).astype(int).clip(0, 1023)
        gone = np.zeros((1024, 1024), bool)
        for m in self.marks['tusks'] + list(self.marks['eye_masks']):
            gone |= cv2.dilate(np.asarray(m, np.uint8), np.ones((9, 9))) > 0
        over |= gone[px[:, 1], px[:, 0]] & (self.V[:, 1] < self.Z[px[:, 1], px[:, 0]] + .02)
        front = (self.V[:, 1] < max(C[1] for C, _ in self.eyes.values())) & (self.V[:, 2] > c.chin_z)
        RV = self.out_of_eyes(self.V, front, self.clear + .0016)                                 # wide faces once it is reduced
        RV, RT, _ = compact(RV, crumbs_out(self.T, over, len(RV)))
        out = dict(self.pieces)
        tusks, own = self.tusk_pieces(), self.own_lids(P) if self.cartoon else []
        tv = [q[0] for q in tusks + own]
        out.update(talk_V=P[used].astype(np.float32), talk_T=f.astype(np.int32), talk_ids=used.astype(np.int32),
                   talk_border=np.searchsorted(used, self.border).astype(np.int32), rest_V=RV.astype(np.float32), rest_T=RT.astype(np.int32))
        for i, (v, t, *_) in enumerate(tusks):
            out[f'tusk{i}_V'], out[f'tusk{i}_T'] = v.astype(np.float32), t.astype(np.int32)
        for k in [k for k in out if k.startswith('lid')]:         # of an earlier run
            del out[k]
        for i, (v, t, d) in enumerate(own):                       # unwrapped and painted shut, where nothing hides them; export_glb.py opens them
            blink = sum(d[n] for n, name in enumerate(self.names) if name.startswith('eyes_closed')) * self.BLINK
            out[f'lid{i}_V'], out[f'lid{i}_T'] = (v + blink + [0, 0, lids_.ASIDE]).astype(np.float32), t.astype(np.int32)
            out[f'lid{i}_open'] = v.astype(np.float32)
        if own:
            out['lid_room'] = np.float32(self.clear)
            out['lid_rims'] = np.concatenate([along(P[np.r_[q, q[0]]], np.linspace(0, 1, 600)) for q in (self.rims['r'], self.rims['l'])]).astype(np.float32)
        eye, z = {}, np.load(c.f('face/shapes.npz'))
        for name, g in (('Teeth_upper', 'upper_teeth_and_gums'), ('Teeth_lower', 'lower_teeth_and_gums'), ('Tongue', 'tongue')):
            m = np.zeros(len(P), bool)
            m[self.G[g]] = True
            u, t = np.unique(F[m[F].all(1)], return_inverse=True)
            eye[name + '_V'], eye[name + '_T'] = P[u].astype(np.float32), t.reshape(-1, 3).astype(np.int32)
        if c.spec.get('teeth') == 'pointed':
            for name, up in (('Teeth_upper', -1), ('Teeth_lower', 1)):
                v, n = teeth.pointed(eye[name + '_V'], eye[name + '_T'], up)
                eye[name + '_V'] = v.astype(np.float32)
                print(f'FACE {name.lower()}: {n} pointed')
        eye.update(self.eyeballs())
        wide = lambda ms, k: cv2.dilate(np.any([np.asarray(m) > 0 for m in ms], 0).astype(np.uint8), np.ones((k, k))) if len(ms) else np.zeros((1024, 1024), np.uint8)  # noqa: E731
        # the drawn line of the mouth: the lips have a crease of their own, and on their fronts it would tear open with every word
        ends, line = np.zeros((1024, 1024), np.uint8), np.asarray(self.marks['mouth'], float)
        cv2.polylines(ends, [np.round(along(line, np.linspace(0, 1, 100))).astype(np.int32)], False, 1, 13)
        lid = np.max([np.linalg.norm(self.D[self.names.index(f'eyes_closed_{s}')], axis=1) for s in 'lr' if f'eyes_closed_{s}' in self.names] or [np.zeros(len(P))], 0)
        c.save('face/openings.npz', eyes=wide(self.marks['eye_masks'], 7), eye_masks=np.array([np.asarray(m) > 0 for m in self.marks['eye_masks']]), tusks=wide(self.marks['tusks'], 9), corners=ends, tusk_ends=np.array([q[3] for q in tusks]).reshape(-1, 2, 3),
               lips=np.concatenate([along(P[q], np.linspace(0, 1, 1500)) for q in self.lips]), mouth_line=line, lip_radius=self.lip_radius, lining=self.inset('mouth_sock')[used],
               lids_V=P[used], lids=lid[used] / max(lid.max(), 1e-9), tusk=np.any([np.asarray(m) > 0 for m in self.marks['tusks']] or [ends * 0 > 1], 0).astype(np.uint8))
        out.update(balls=np.array([[*C, r] for C, r in self.eyes.values()]), talk_lining=self.inset('eye_sockets', 'mouth_sock')[used])
        c.save('face/parts.npz', **eye)
        c.save('body/pieces.npz', **out)
        # what rac face-rig takes: every GNM vertex where it now lies, tusks added at the end as skin
        every = np.concatenate([P, *tv])
        D = np.concatenate([self.D, *[np.repeat(d[:, None], len(v), 1) for v, _, d, _ in tusks], *[d for _, _, d in own]], 1)
        new = {k: z[k] for k in z.files}
        new.update(rest=to_gltf(every).astype(np.float32), base=to_gltf(every).astype(np.float32), neutral=to_gltf(every).astype(np.float32),
                   delta=to_gltf(D).astype(np.float32), joints=np.array([to_gltf(self.J[str(n)]) for n in z['joint_names']], np.float32),
                   g_skin=np.r_[z['g_skin'], np.arange(len(P), len(every))].astype(np.int32))
        np.savez(c.f('face/fitted.npz'), **new)
        json.dump({'scale': [1, 1, 1], 'source_origin': [0, 0, 0], 'target_origin': [0, 0, 0]}, open(c.f('face/placement.json'), 'w'))
        self.picture(keep, eye, own)
        print('FACE', len(used), 'GNM points in, border', len(self.border), 'eyes cm', [round(2 * r * 100, 1) for _, r in self.eyes.values()], len(tusks), 'tusks; look at scratch/face-fit.jpg')

    def eyeballs(self, n=2048):
        """Two balls that can look about. Their irises come from the drawing, without the glints painted on it and whole
        where a lid covers them there."""
        c, k = self.c, self.marks
        im = cv2.resize(cv2.imread(c.f('head/front.png')), (1024, 1024), interpolation=cv2.INTER_AREA).astype(np.float32) / 255
        lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)
        V, T, UV, sheet = [], [], [], []
        th = np.r_[0, np.linspace(.12, 1, 21) ** 1.3] * np.pi
        ph = np.arange(48) / 48 * 2 * np.pi
        for q, s in enumerate('rl'):
            C, r = self.eyes[s]
            m = np.asarray(k['eye_masks'][q]) > 0
            person = k['whites'][q] is not None
            if person:                                           # narrow, its iris half under a lid: a circle on the edge that shows
                *a, R = face_marks.iris(m, k['whites'][q])
                a = np.array(a)
                y, x = np.mgrid[:1024, :1024]
                white = m & k['whites'][q] & (np.hypot(x - a[0], y - a[1]) > 1.12 * R)
                m = cv2.erode(m.astype(np.uint8), np.ones((3, 3))) > 0
            else:
                m = cv2.erode(m.astype(np.uint8), np.ones((5, 5))) > 0
                white = m & (lab[..., 0] > 66) & (np.hypot(lab[..., 1], lab[..., 2]) < 18)
                dark = cv2.morphologyEx((m & ~white).astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
                _, cc, st, _ = cv2.connectedComponentsWithStats(dark)
                iris = ndimage.binary_fill_holes(cc == 1 + st[1:, 4].argmax())
                cs, _ = cv2.findContours(iris.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
                p = max(cs, key=cv2.contourArea)[:, 0].astype(float)
                p = p[cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5)[p[:, 1].astype(int), p[:, 0].astype(int)] > 4]      # its own edge, not a lid's
                for _ in range(4):
                    a = np.linalg.lstsq(np.c_[2 * p, np.ones(len(p))], (p ** 2).sum(1), rcond=None)[0]
                    R = np.sqrt(a[2] + a[:2] @ a[:2])
                    off = np.abs(np.linalg.norm(p - a[:2], axis=1) - R)
                    p = p[off < max(1.5, np.percentile(off, 85))]
            mid = (c.head_metres(a[:2]) - C[[0, 2]]) / r
            d = np.array([mid[0], -np.sqrt(max(1 - mid @ mid, .1)), mid[1]])
            d /= np.linalg.norm(d)
            e1 = np.array([1., 0, 0]) - d[0] * d
            e1 /= np.linalg.norm(e1)
            e2 = np.cross(e1, d)
            e2 *= np.sign(e2[2])
            wide = float(np.arcsin(min(R / self.view.scale / r, .9)))
            # the drawing round the iris, by distance from its middle and by angle
            t, f = np.meshgrid(np.linspace(0, 1.25, 200), np.arange(720) / 720 * 2 * np.pi, indexing='ij')
            ray = np.cos(t * wide)[..., None] * d + np.sin(t * wide)[..., None] * (np.cos(f)[..., None] * e1 + np.sin(f)[..., None] * e2)
            px = self.pixels((C + r * ray).reshape(-1, 3)[:, [0, 2]]).reshape(*t.shape, 2).astype(np.float32)
            got = cv2.remap(im, px[..., 0], px[..., 1], cv2.INTER_CUBIC)
            L = cv2.cvtColor(got, cv2.COLOR_BGR2LAB)
            ok = cv2.remap(m.astype(np.float32), px[..., 0], px[..., 1], cv2.INTER_LINEAR) > .95
            glint = (t < .93) & (L[..., 0] > 60) & (np.hypot(L[..., 1], L[..., 2]) < 30)
            if person:                                           # not the lid's shade over its top, nor the glint in the pupil
                ok &= (px[..., 1] > a[1] + .2 * R) | (t < .3)
                glint = (t < .93) & (L[..., 0] > np.median(L[..., 0][ok & (t > .4) & (t < .8)]) + 14)
            ok &= ~(cv2.dilate(glint.astype(np.uint8), np.ones((13, 25))) > 0)
            row = np.array([np.median(got[i][ok[i]], 0) if ok[i].sum() > 40 else np.full(3, np.nan) for i in range(len(t))])
            for j in range(3):
                bad = np.isnan(row[:, j])
                row[bad, j] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), row[~bad, j])
            w = ok.astype(np.float32)
            if person:                                           # what shows is its lower half: the ring colours found there go all round
                row, w[:] = ndimage.gaussian_filter1d(row, 2, axis=0, mode='nearest'), 0
            blur = lambda z: ndimage.gaussian_filter(z, (1.5, 14), mode=('nearest', 'wrap'))  # noqa: E731
            near = np.dstack([blur((got[..., j] - row[:, None, j]) * w) / (blur(w) + .15) for j in range(3)])
            iris_map = np.clip(row[:, None] + near, 0, 1)
            z = np.random.default_rng(q).standard_normal(720)
            fibre = ndimage.gaussian_filter1d(z, 1.2, mode='wrap') + .7 * ndimage.gaussian_filter1d(z[::-1], 3, mode='wrap')
            lit = cv2.cvtColor(iris_map.astype(np.float32), cv2.COLOR_BGR2LAB)[..., 0]
            iris_map *= 1 + .16 * fibre[None, :, None] * (np.clip((lit - 12) / 14, 0, 1) * (t < .95))[..., None]
            if person:                                           # dark under the upper lid, bright below: as much as it is drawn
                y, x = np.nonzero(m & (np.hypot(*(np.indices(m.shape)[::-1] - a[:, None, None])) < .9 * R))
                far, down = np.hypot(x - a[0], y - a[1]) / R, (y - a[1]) / R
                shade = im[y, x].sum(1) / np.maximum(np.interp(far, t[:, 0], row.sum(1)), .05)
                use = (far > .45) & (shade < 1.6)
                cells = [(down[q].mean(), np.median(shade[q])) for lo in np.arange(-.9, .9, .15) for q in [use & (down >= lo) & (down < lo + .15)] if q.sum() > 15]
                k1, k0 = np.polyfit(*np.array(cells).T, 1) if len(cells) > 3 else (.3, 1.)
                k0, k1 = np.clip(k0, .74, 1.1), np.clip(k1, 0, .45)                 # no darker: the real lid throws a shade too
                print(f'FACE iris {s} drawn with shade {k0:.2f} {k1:+.2f} downwards')
                iris_map *= np.clip(k0 - k1 * np.sin(f) * np.sign(e2[2]) * np.minimum(t, 1), .25, 1.3)[..., None]
            bright = np.median(im[white], 0) if not person else np.percentile(im[white], 65, axis=0)
            y, x = np.mgrid[:n, :n].astype(np.float32)
            u, v = (x + .5) / n - .5, .5 - (y + .5) / n
            theta, phi = np.hypot(u, v) / .48 * np.radians(115), np.arctan2(v, u) % (2 * np.pi)
            tt = theta / wide
            tex = cv2.remap(np.concatenate([iris_map, iris_map[:, :1]], 1).astype(np.float32), (phi / 2 / np.pi * 720).astype(np.float32), (tt / 1.25 * 199).astype(np.float32),
                            cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            out = np.clip((tt - 1.02) / .15, 0, 1)[..., None]
            sheet.append((tex, out, bright))
            pts, uv = [C + r * d], [[.5, .5]]
            for a_ in th[1:-1]:
                pts += list(C + r * (np.cos(a_) * d + np.sin(a_) * (np.cos(ph)[:, None] * e1 + np.sin(ph)[:, None] * e2)))
                k_ = min(a_ / np.radians(115), 1.03) * .48
                uv += np.c_[.5 + k_ * np.cos(ph), .5 + k_ * np.sin(ph)].tolist()
            pts.append(C - r * d)
            uv.append([.5, .005])
            rings, tri = len(th) - 2, []
            around = len(ph)
            i, j = np.arange(around), (np.arange(around) + 1) % around
            tri.append(np.c_[0 * i, 1 + i, 1 + j])
            for g in range(rings - 1):
                a_, b_ = 1 + g * around, 1 + (g + 1) * around
                tri += [np.c_[a_ + i, b_ + i, b_ + j], np.c_[a_ + i, b_ + j, a_ + j]]
            tri.append(np.c_[1 + (rings - 1) * around + i, 0 * i + len(pts) - 1, 1 + (rings - 1) * around + j])
            pts, tri = np.array(pts), np.concatenate(tri)
            nn = np.cross(pts[tri[:, 1]] - pts[tri[:, 0]], pts[tri[:, 2]] - pts[tri[:, 0]])
            if (nn * (pts[tri].mean(1) - C)).sum() < 0:
                tri = tri[:, ::-1]
            T.append(tri + sum(map(len, V)))
            pts = self.tuck(s, pts)
            V.append(pts)
            UV.append(np.array(uv) * [.5, 1] + [.5 * q, 0])
            print(f'FACE eye {s}: ball {2 * r * 100:.1f} cm, iris {np.degrees(wide):.0f} degrees, looking {np.degrees(np.arcsin(d[0])):+.0f} across {np.degrees(np.arcsin(d[2])):+.0f} up')
        (c.work / 'tex').mkdir(exist_ok=True)
        same = person and np.mean([q[2] for q in sheet], 0)       # one person, one white
        sheet = [tex * (1 - out) + (same if person else own) * out for tex, out, own in sheet]
        cv2.imwrite(c.f('tex/Eyes_C.jpg'), (np.hstack(sheet) * 255 + .5).clip(0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 94])
        return {'Eyes_V': np.concatenate(V).astype(np.float32), 'Eyes_T': np.concatenate(T).astype(np.int32), 'Eyes_uv': np.concatenate(UV).astype(np.float32)}

    def picture(self, keep, balls, own=()):
        """At rest and with the expressions that go wrong first: seen from the front and three quarters on."""
        c, P, F = self.c, self.P, self.F
        parts = {k: self.inset(k)[F].all(1) for k in ('upper_teeth_and_gums', 'lower_teeth_and_gums', 'tongue')}
        use = keep | np.any(list(parts.values()), 0)
        T = np.concatenate([F[use], balls['Eyes_T'] + len(P)])
        col = np.tile(np.array([225, 190, 165]), (len(P), 1))
        for g, k in (('upper_teeth_and_gums', (250, 250, 230)), ('lower_teeth_and_gums', (250, 250, 230)), ('tongue', (210, 90, 100)), ('mouth_sock', (120, 40, 40))):
            col[self.G[g]] = k
        im = cv2.imread(c.f('tex/Eyes_C.jpg'))[..., ::-1]
        q = (balls['Eyes_uv'] * [im.shape[1], -im.shape[0]] + [0, im.shape[0]]).astype(int)
        col = np.concatenate([col, im[q[:, 1].clip(0, len(im) - 1), q[:, 0].clip(0, im.shape[1] - 1)]])
        P, still = np.concatenate([P, balls['Eyes_V']]), np.zeros((len(balls['Eyes_V']), 3))
        still = np.repeat(still[None], len(self.names), 0)
        for v, t, d in own:
            T, P, still = np.concatenate([T, t + len(P)]), np.concatenate([P, v]), np.concatenate([still, d], 1)
            col = np.concatenate([col, np.tile([215, 170, 145], (len(v), 1))])
        lo, hi = P[np.unique(F[keep])].min(0), P[np.unique(F[keep])].max(0)
        a = np.radians(35)
        R = np.array([[np.cos(a), -np.sin(a), 0], [np.sin(a), np.cos(a), 0], [0, 0, 1]])
        tiles = []
        shut = {'eyes_closed_l': self.BLINK, 'eyes_closed_r': self.BLINK}
        for n in ({}, {'jaw_drop': 1}, shut, {k: v / 2 for k, v in shut.items()}, {'lip_corner_puller_l': 1, 'lip_corner_puller_r': 1},
                  {x: 1 for x in self.names if 'pucker' in x}):
            D = sum((np.concatenate([self.D[i], still[i]]) * v for i, v in ((self.names.index(x), v) for x, v in n.items())), np.zeros_like(P))
            col_ = []
            for r in (np.eye(3), R):
                X = (P + D - [self.mid, 0, 0]) @ r.T
                col_.append(shot(X, T, col, (-.55 * np.ptp([lo[0], hi[0]]), lo[2] - .02), (hi[2] - lo[2] + .04) / 520, 520))
            tiles.append(np.vstack(col_))
        cv2.imwrite(c.f('scratch/face-fit.jpg'), np.hstack(tiles)[..., ::-1])


def crumbs_out(T, over, n, least=1500, own=50):
    """The faces left when the points `over` are cut away, without the crumbs the cut made. A piece that lay by itself before, such as
    the strip of skin that shows between two collars, is the character's own."""
    rest = T[~over[T].any(1)]
    before = csgraph.connected_components(graph(T, n), directed=False)[1]
    after = csgraph.connected_components(graph(rest, n), directed=False)[1]
    cut = np.bincount(before, over) > 0
    size = np.bincount(after)[after]
    return rest[np.where(cut[before], size > least, size > own)[rest].all(1)]


@njit(cache=True)
def nearest(px, d, T, h, w):
    """Which triangle shows at each pixel."""
    Z, which = np.full((h, w), 1e9), np.full((h, w), -1)
    for t in range(len(T)):
        a, b, c = T[t]
        ax, ay, bx, by, cx, cy = px[a, 0], px[a, 1], px[b, 0], px[b, 1], px[c, 0], px[c, 1]
        q = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(q) < 1e-12:
            continue
        for y in range(max(int(min(ay, by, cy)), 0), min(int(max(ay, by, cy)) + 1, h - 1) + 1):
            for x in range(max(int(min(ax, bx, cx)), 0), min(int(max(ax, bx, cx)) + 1, w - 1) + 1):
                u = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / q
                v = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / q
                if u >= -.01 and v >= -.01 and u + v <= 1.01:
                    z = u * d[a] + v * d[b] + (1 - u - v) * d[c]
                    if z < Z[y, x]:
                        Z[y, x], which[y, x] = z, t
    return which


def shot(P, T, col, at, step, n):
    px = np.c_[(P[:, 0] - at[0]) / step, n - (P[:, 2] - at[1]) / step]
    w = int(-2 * at[0] / step)
    i = nearest(px, P[:, 1], T, n, w)
    N = normals(P, T)[T].mean(1)
    s = np.clip(.45 - .5 * N[:, 1] + .2 * N[:, 2] - .15 * N[:, 0], .12, 1)[:, None]
    return np.where((i >= 0)[..., None], (col[T].mean(1) * s)[i], 60).astype(np.uint8)


if __name__ == '__main__':
    ch = Character(sys.argv[1])
    if ch.spec.get('face') == 'talking':
        Fit(ch).run().save()
    else:
        print('no talking face asked for')
