"""Paint the character from the pictures: each texel takes the picture(s) that see it squarely, the rest is filled over the surface.

  python paint.py <character.json> [--size 4096]

The drawing leads. A redrawn side or back picture is first brought to the drawing's own colours, cloth by cloth. Fine grain
in the filled areas is borrowed from the nearest painted cloth. No light is added.
"""
import argparse
import json

import cv2
import numpy as np
from common import CLOTH, HAIR, SKIN, Character, backdrop_mask, normals, texels, vp, zbuf
from label import arm_models, hairy, skin_picture
from scipy import ndimage
from scipy.interpolate import RBFInterpolator
from scipy.spatial import cKDTree
from sklearn.cluster import KMeans

MATERIALS = ('Skin', 'Hair', 'Outfit')


def rgb(path):
    return cv2.imread(path)[..., ::-1].astype(np.float32) / 255


def twice(im):
    return cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC).clip(0, 1)


def lab(im):
    return cv2.cvtColor(im.astype(np.float32), cv2.COLOR_RGB2LAB)


class Painter:
    def __init__(self, c, size):
        self.c, self.n = c, size
        self.low, self.pieces = np.load(c.f('body/low.npz')), np.load(c.f('body/pieces.npz'))
        self.part_names = json.load(open(c.f('body/low-parts.json')))
        V, T, off = [], [], 0
        for m in MATERIALS:
            V.append(self.low[m + '_V'])
            T.append(self.low[m + '_T'] + off)
            off += len(V[-1])
        self.V, self.T = np.concatenate(V).astype(float), np.concatenate(T).astype(np.int32)
        self.body, self.head = self.body_views(), self.head_views()

    def view(self, v, cls, weight, sharpness, shrink):
        v.weight, v.sharpness, v.cls = weight, sharpness, cls
        v.mask = cv2.erode((v.mask > 0).astype(np.uint8), np.ones((shrink, shrink))) > 0
        v.Z = zbuf(v.pixels(self.V) - .5, v.depth(self.V), self.T, *v.image.shape[:2])
        v.soft = np.clip(cv2.distanceTransform(v.mask.astype(np.uint8), cv2.DIST_L2, 5) / (v.image.shape[0] / 70), .05, 1)
        return v

    def body_views(self):
        c = self.c
        front = (rgb(c.f('ref/front.png')) * 255).round().astype(np.uint8)
        h, w = front.shape[:2]
        models = arm_models(c, front)

        def classes(img8, big, side=False):
            s = skin_picture(c, img8, c.S, c.floor, c.cx, models)
            s = cv2.resize(s, big[::-1], interpolation=cv2.INTER_NEAREST)
            r = max(3, big[0] // 170 | 1)
            k = (s == 2).astype(np.uint8)
            hip = np.abs(np.arange(big[1]) / big[1] * w - c.cx) < .16 * c.spec['height_m'] * c.S
            low = np.arange(big[0]) / big[0] * h > c.floor - .6 * c.spec['height_m'] * c.S
            if not side:                                   # no bare skin on the hips: that is worn cloth
                k[np.outer(low, hip)] = 0
            hair = cv2.resize(hairy(c, img8, models).astype(np.uint8), big[::-1], interpolation=cv2.INTER_NEAREST)
            k[hair > 0] = 2
            return np.where(k == 2, 0, np.where(cv2.erode(k, np.ones((3, 3))) > 0, SKIN, np.where(cv2.dilate(k, np.ones((r, r))) > 0, 0, CLOTH))).astype(np.uint8)
        f4 = rgb(c.f('scratch/front4.png'))
        k = f4.shape[0] / h
        fv = c.front_view(f4, k)
        cls = classes(front, f4.shape[:2])
        gap = np.linalg.norm(f4 - np.median(f4[:80].reshape(-1, 3), 0), axis=2) < .16       # backdrop between the fingers
        cls[(cv2.dilate(gap.astype(np.uint8), np.ones((9, 9))) > 0) & (cls == SKIN)] = 0
        fv.mask = cv2.resize(backdrop_mask(front).astype(np.uint8), f4.shape[1::-1], interpolation=cv2.INTER_NEAREST)
        views = {'front': self.view(fv, cls, 1.6, 2., 13)}
        cloth = (cls[::4, ::4] == CLOTH) & (views['front'].mask[::4, ::4])
        cloth[:int((c.floor - c.hz(1.40) * c.S))] = False
        fl = lab(f4[::4, ::4])
        km = KMeans(c.opt('cloth_colours', 5), n_init=4, random_state=0).fit((fl[cloth] * [.6, 1, 1])[::7])
        reg = json.load(open(c.f('body/views.json')))
        for n, (s, tx, ty, _) in reg.items():
            im8 = cv2.imread(c.f(f'body/{n}.png'))[..., ::-1]
            cl = classes(im8, (h * 2, w * 2), n in ('left', 'right'))
            im = twice(im8.astype(np.float32) / 255)
            im = self.recolour(im, cl == CLOTH, km, fl, cloth, n)
            v = vp.View(n, im, s * 2, np.eye(2), np.array([tx * 2, ty * 2]))
            v.mask = cv2.resize(backdrop_mask(im8).astype(np.uint8), (w * 2, h * 2), interpolation=cv2.INTER_NEAREST)
            if n in ('left', 'right'):                     # the drawn arm hangs over the hip: it is not the hip's cloth
                arm = (cl == SKIN).astype(np.uint8)
                arm[:int((c.floor - c.hz(1.25) * c.S) * 2)] = 0
                arm = cv2.morphologyEx(arm, cv2.MORPH_OPEN, np.ones((9, 9)))
                arm = ndimage.binary_fill_holes(cv2.dilate(arm, np.ones((61, 61))))
                v.mask = v.mask * ~arm
            views[n] = self.view(v, cl, 1., 3., 9)
        if 'right' not in views:
            m = views['left']
            r = vp.mirrored(m)
            r.cls, r.mask = m.cls[:, ::-1], m.mask[:, ::-1]
            views['right'] = self.view(r, r.cls, 1., 3., 1)
        return views

    def recolour(self, im, cloth, km, fl, fcloth, name):
        """Each cloth colour in this picture -> the same cloth's colour on the drawing."""
        L = lab(im)
        small = cv2.GaussianBlur(L, (0, 0), 4)
        near = km.transform((small * [.6, 1, 1]).reshape(-1, 3)).reshape(*L.shape[:2], -1)
        soft = np.exp(-(near - near.min(2, keepdims=True)) / 4.)
        soft /= soft.sum(2, keepdims=True)
        f_id = km.predict(fl[fcloth] * [.6, 1, 1])
        shift = np.zeros_like(L)
        for i in range(km.n_clusters):
            mine = cloth & (near.argmin(2) == i)
            if mine.sum() < 4000 or (f_id == i).sum() < 1000:
                continue
            d = np.median(fl[fcloth][f_id == i], 0) - np.median(L[mine], 0)
            d = np.clip(d, [-14, -10, -10], [14, 10, 10])
            shift += soft[..., [i]] * d
        print('  recoloured', name, np.abs(shift[cloth]).mean(0).round(1))
        out = cv2.cvtColor((L + shift).astype(np.float32), cv2.COLOR_LAB2RGB).clip(0, 1)
        return np.where(cloth[..., None], out, im)

    def head_views(self):
        c = self.c
        shift, reg, views, tone = float(np.load(c.f('head/shift.npy'))), json.load(open(c.f('head/views.json'))), {}, None
        for n, f, weight, sharp in (('front', 'head/front.png', 2., 2.), ('left', 'ref/head-left.png', 1., 3.), ('back', 'head/back.png', 1., 3.)):
            im = twice(cv2.resize(rgb(c.f(f)), (1024, 1024), interpolation=cv2.INTER_AREA))
            seg = cv2.resize(cv2.imread(c.f(f'head/seg-{n}.png'), 0), (2048, 2048), interpolation=cv2.INTER_NEAREST)
            # the backdrop seen between the curls is not a highlight
            gap = (np.linalg.norm(im - np.median(im[:40].reshape(-1, 3), 0), axis=2) < .16) & (seg == HAIR)
            seg[(cv2.dilate(gap.astype(np.uint8), np.ones((9, 9))) > 0) & (seg == HAIR)] = 0
            hair = np.median(im[seg == HAIR], 0)
            tone = hair if n == 'front' else tone
            im[seg == HAIR] = np.clip(im[seg == HAIR] * np.clip(tone / np.maximum(hair, .01), .75, 1.4), 0, 1)     # one head, one hair colour
            s, tx, ty = reg[n]
            tx -= s * shift if n == 'left' else 0
            v = vp.View(n, im, s * 2, np.eye(2), np.array([tx * 2, ty * 2]), mask=seg > 0)
            views[n] = self.view(v, seg, weight, sharp, 7)
        m = views['left']
        r = vp.mirrored(m)
        views['right'] = self.view(r, m.cls[:, ::-1], 1., 3., 1)
        return views

    def look(self, v, P, N, want, px=None, tol=.004):
        at = v.pixels(P)
        px = at if px is None else px
        h, w = v.image.shape[:2]
        cos = N @ -vp.VIEW_AXES[v.name][2]
        x, y = np.floor(px[:, 0]).astype(int), np.floor(px[:, 1]).astype(int)
        ok = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (cos > .22)
        X, Y = np.clip(at[:, 0].astype(int), 0, w - 1), np.clip(at[:, 1].astype(int), 0, h - 1)
        ok &= v.depth(P) < v.Z[Y, X] + tol
        i = np.flatnonzero(ok)
        ok[i] &= v.mask[y[i], x[i]] & np.isin(v.cls[y[i], x[i]], want)
        col, wt = np.zeros((len(P), 3), np.float32), np.zeros(len(P))
        col[ok] = vp.sample(v.image, px[ok])
        wt[ok] = v.soft[y[ok], x[ok]] * v.weight * np.clip((cos[ok] - .22) / .78, 0, 1) ** v.sharpness
        return col, wt

    def blend(self, looks, match):
        """The first picture leads; with `match` the others are brought to its colours where both see the surface."""
        c0, w0 = looks[0]
        if match:
            for col, w in looks[1:]:
                a, b = w > 0, (w > .02) & (w0 > .02)
                if b.sum() > 1500:
                    g = np.median(c0[b], 0) / np.maximum(np.median(col[b], 0), .01)
                elif a.sum() and (w0 > .3).sum() > 1500:
                    g = np.median(c0[w0 > .3], 0) / np.maximum(np.median(col[a], 0), .01)
                else:
                    continue
                col[a] = np.clip(col[a] * np.clip(g, .65, 1.5), 0, 1)
        m = np.max([w for _, w in looks], 0) + 1e-9
        acc, ws = np.zeros_like(c0), np.zeros(len(c0))
        for col, w in looks:
            q = w * (w / m) ** 3
            acc += col * q[:, None]
            ws += q
        return acc / np.maximum(ws, 1e-9)[:, None], m

    def colours(self, M, P, N, part):
        c, B, H = self.c, self.body, self.head
        col, wt = np.zeros((len(P), 3), np.float32), np.zeros(len(P))
        if M == 'Hair':
            return self.blend([self.look(H[n], P, N, (HAIR,)) for n in ('front', 'left', 'right', 'back')], False)
        if M == 'Outfit':
            return self.blend([self.look(B[n], P, N, (CLOTH,), tol=.006) for n in ('front', 'left', 'right', 'back')], False)
        names = self.part_names['Skin']
        is_ = lambda *k: np.isin(part, [names.index(x) for x in k if x in names])  # noqa: E731
        f = is_('face')
        L = [self.look(H[n], P[f], N[f], (SKIN,)) for n in ('front', 'left', 'right', 'back')]
        ax = np.abs(P[f, 0]) / c.r
        sd = np.where(P[f, 2] < c.hz(1.45), 1, np.clip((ax - .022) / .022, 0, 1))     # the drawing alone paints the middle of the face
        L[1:3] = [(q, w * sd) for q, w in L[1:3]]
        col[f], wt[f] = self.blend(L, True)
        for q in (is_('chest'), f & (P[:, 2] < c.hz(1.349))):
            a, w = self.look(B['front'], P[q], N[q], (SKIN, CLOTH) if not (q & f).any() else (SKIN,))
            col[q] = np.where(w[:, None] > 0, a, col[q])
            wt[q] = np.maximum(wt[q], w)
        for s in 'lr':
            q = is_('hand_' + s, 'arm_' + s)
            J, v = self.pieces[f'hand_{s}_J'], B['back']
            looks = [self.look(B['front'], P[q], N[q], (SKIN,))]
            tp = c.points.get('back_hands', {}).get(s)
            if tp:                                            # the back picture's fingers onto the hand's own
                b0, k = v.pixels(J), [0, *range(5, 21)]
                rr = RBFInterpolator(b0[k], (np.array(tp) * 2 - b0)[k], kernel='thin_plate_spline', smoothing=20.)
                el = c.joint(f'{s}_elbow')
                a = J[0, [0, 2]] - el
                a /= np.linalg.norm(a)
                fade = np.clip(((P[q][:, [0, 2]] - J[0, [0, 2]]) @ a + .06) / .05, 0, 1)[:, None]
                px = v.pixels(P[q])
                looks.append(self.look(v, P[q], N[q], (SKIN,), px=px + np.concatenate([rr(u) for u in np.array_split(px, 20)]) * fade))
            col[q], wt[q] = self.blend(looks, True)
        return col, wt

    def paint(self, M):
        V, T, n = self.low[M + '_V'].astype(float), self.low[M + '_T'], self.n
        q = self.low[M + '_uv'].reshape(-1, 2) * [n, -n] + [0, n] - .5
        tri, bc = texels(q, np.arange(len(q), dtype=np.int32).reshape(-1, 3), n)
        ok = tri >= 0
        t, w = tri[ok], bc[ok].astype(float)
        P = np.einsum('nk,nkj->nj', w, V[T[t]])
        N = np.einsum('nk,nkj->nj', w, normals(V, T)[T[t]])
        N /= np.linalg.norm(N, axis=1, keepdims=True) + 1e-9
        C, W = self.colours(M, P, N, self.low[M + '_part'][t])
        tex, keep, pos = np.zeros((n, n, 3), np.float32), np.zeros((n, n)), np.zeros((n, n, 3), np.float32)
        tex[ok], keep[ok], pos[ok] = C, np.clip((W - .01) / .05, 0, 1), P
        print(M, 'seen squarely %.0f%%' % (100 * (keep[ok] >= 1).mean()))
        # the fill crosses the seams between pieces: weld by place first
        _, wi = np.unique(np.round(V / .0004), axis=0, return_inverse=True)
        wi = wi.reshape(-1)
        wt, wv = wi[T].astype(np.int64), np.zeros((wi.max() + 1, 3))
        wv[wi] = V
        tex, _ = vp.fill_unseen_surface(tex, keep, tri, bc, wv, wt)
        self.grain(tex, keep, ok, pos)
        d, (iy, ix) = ndimage.distance_transform_edt(~ok, return_indices=True)
        tex = np.where((d < 24)[..., None], np.clip(tex, 0, 1)[iy, ix], tex[ok].mean(0))
        cv2.imwrite(self.c.f(f'tex/{M}_C.png'), (tex[..., ::-1] * 255).round().astype(np.uint8))

    def grain(self, tex, keep, ok, pos, cell=48):
        fill, src = ok & (keep < 1), ok & (keep >= 1)
        far = np.maximum(ndimage.gaussian_filter(src.astype(np.float32), 6), 1e-3)[..., None]
        blur = np.stack([ndimage.gaussian_filter(tex[..., i] * src, 6) for i in range(3)], -1) / far
        fine = np.clip((tex - blur) * src[..., None], -.022, .022)
        A, F, n = np.argwhere(ndimage.binary_erosion(src, iterations=8))[::7], np.argwhere(fill), self.n
        if not len(A) or not len(F):
            return
        key = (F // cell) @ [1000, 1]                          # whole patches, so the grain stays continuous
        uk, inv = np.unique(key, return_inverse=True)
        cen = np.stack([np.bincount(inv, pos[F[:, 0], F[:, 1]][:, i]) / np.bincount(inv) for i in range(3)], 1)
        _, j = cKDTree(pos[A[:, 0], A[:, 1]]).query(cen)
        off = A[j] - np.stack([uk // 1000 * cell + cell // 2, uk % 1000 * cell + cell // 2], 1)
        s = np.clip(F + off[inv], 0, n - 1)
        tex[F[:, 0], F[:, 1]] += fine[s[:, 0], s[:, 1]] * (1 - keep[F[:, 0], F[:, 1]])[:, None] * .8


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--size', type=int, default=4096)
    a = p.parse_args()
    painter = Painter(Character(a.character), a.size)
    for m in MATERIALS:
        painter.paint(m)
