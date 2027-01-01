"""Paint the character from the pictures: each texel takes the picture(s) that see it squarely, the rest is filled over the surface.

  python paint.py <character.json> [--size 4096]

The drawing leads. A redrawn side or back picture is first brought to the drawing's own colours, cloth by cloth. Fine grain
in the filled areas is borrowed from the nearest painted cloth. No light is added.
"""
import argparse
import copy
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import cv2
import materials
import numpy as np
from common import CLOTH, CORES, HAIR, SKIN, Character, backdrop_mask, head_rules, normals, texels, vp, zbuf
from label import arm_models, hairy, skin_picture
from lids import ASIDE
from numba import njit, prange
from scipy import ndimage, sparse
from scipy.interpolate import RBFInterpolator
from scipy.sparse import csgraph
from scipy.spatial import cKDTree
from sklearn.cluster import KMeans

MATERIALS = ('Skin', 'Hair', 'Outfit')


def rgb(path):
    return cv2.imread(path)[..., ::-1].astype(np.float32) / 255


def larger(m, size):
    """A yes/no picture enlarged with smooth edges; size is (rows, columns)."""
    m = cv2.GaussianBlur(cv2.resize(m.astype(np.float32), size[::-1], interpolation=cv2.INTER_CUBIC), (0, 0), .4 * size[0] / len(m))
    return (m > .5).astype(np.uint8)


def twice(im):
    return cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC).clip(0, 1)


def lab(im):
    return cv2.cvtColor(im.astype(np.float32), cv2.COLOR_RGB2LAB)


@njit(parallel=True, cache=True)
def _soft_mean(X, P, C, r, least):
    out = np.empty((len(X), 3))
    for i in prange(len(X)):
        near = np.float32(np.inf)
        if least == 0:                                         # measured from the nearest, so that far away it does not come to nothing
            for j in range(len(P)):
                near = min(near, (X[i, 0] - P[j, 0]) ** 2 + (X[i, 1] - P[j, 1]) ** 2 + (X[i, 2] - P[j, 2]) ** 2)
        else:
            near = np.float32(0)
        a, b, c, s = 0., 0., 0., 0.
        for j in range(len(P)):
            d2 = (X[i, 0] - P[j, 0]) ** 2 + (X[i, 1] - P[j, 1]) ** 2 + (X[i, 2] - P[j, 2]) ** 2
            w = np.exp(-(d2 - near) / (r * r)) + least
            a, b, c, s = a + w * C[j, 0], b + w * C[j, 1], c + w * C[j, 2], s + w
        out[i, 0], out[i, 1], out[i, 2] = a / s, b / s, c / s
    return out


def soft_mean(X, P, C, r, least=0.):
    """The colours C of the points P, averaged round each point of X with a reach of r metres. `least` is a weight they all have."""
    return _soft_mean(X.astype(np.float32), P.astype(np.float32), C.astype(np.float32), float(r), float(least))


def shared(tree, Q, k, reach=np.inf):
    """tree.query, the points shared out in small slices: quicker than its own `workers` when there are many."""
    with ThreadPoolExecutor(CORES) as pool:
        got = list(pool.map(lambda q: tree.query(q, k=k, distance_upper_bound=reach), np.array_split(Q, len(Q) // 10000 + 1)))
    return tuple(np.concatenate(a) for a in zip(*got))


def contradicted(P, looks, reach):
    """The drawn face leads. Where it sees a spot at all, however much from the side, the other pictures may not add a dark line there: a
    brow's end or a lash on a bare temple. The mark goes as a whole, past the edge of what the drawing sees.

    The rim of a drawn face is dark too, so the drawing's own dark is no reason."""
    (first, w0), out = looks[0], list(looks)
    for i, (col, w) in enumerate(looks[1:], 1):
        q = np.flatnonzero((w0 > .003) & (w > 0))
        if not len(q):
            continue
        off = lab(first[q][None])[0][:, 0] - lab(col[q][None])[0][:, 0]
        odd = q[off - np.median(off) > 14]
        if len(odd):
            q = np.flatnonzero(w > 0)
            near = cKDTree(P[odd]).query(P[q], workers=CORES, distance_upper_bound=reach)[0] < reach
            w = w.copy()
            w[q[near]] = 0
            out[i] = col, w
    return out


def elsewhere(P, looks, k, kind=None):
    """A clasp, a strap or a seam that a side picture has elsewhere than the front drawing would be on the clothes twice. It is painted
    over with the side picture's own cloth from round about.

    Only a mark goes: small, and unlike the cloth round it in its own picture. The rest of that picture stays, for at its rim the front
    drawing is a stretched outline. A trim that runs on to where the drawing cannot see stays too."""
    (first, w0), out = looks[0], list(looks)
    front, kind = lab(first[None])[0], np.zeros(len(P), int) if kind is None else np.asarray(kind)
    odd = lambda d: (np.abs(d[:, 0]) > 12) | (np.linalg.norm(d[:, 1:], axis=1) > 12)  # noqa: E731
    cells = lambda X, size: np.unique(np.floor(X / size).astype(np.int64), axis=0, return_index=True, return_inverse=True)  # noqa: E731
    for i, (col, w) in enumerate(looks[1:], 1):
        on = np.flatnonzero(w > .02)
        if not len(on) or not (w0[on] > .003).any():
            continue
        base, mine = col.copy(), lab(col[None])[0]
        for g in np.unique(kind[on]):
            q = on[kind[on] == g]
            few = q[cells(P[q], .004 * k)[1]]                     # the same spacing whatever the size of the texture
            if len(few) < 50:
                continue
            for _ in range(3):                                    # amid a clasp all is gold: again, without what stood out the last time
                near = cKDTree(P[few]).query(P[q], k=min(48, len(few)), distance_upper_bound=.03 * k, workers=CORES)[1]
                near = np.vstack([col[few], np.full(3, np.nan)])[near]
                some = np.isfinite(near[:, :, 0]).any(1)
                base[q[some]] = np.nanmedian(near[some], 1)
                d = mine[few] - lab(base[few][None])[0]
                plain = ~odd(np.c_[np.minimum(d[:, 0], 0), d[:, 1:]])
                if plain.all() or plain.sum() < 50:
                    break
                few = few[plain]
        own, off = mine - lab(base[None])[0], front - mine
        seen = (w0 > .003) & (w > .02)
        off[:, 0] = np.maximum(off[:, 0] - np.median(off[seen, 0]), 0)
        own[:, 0] = np.minimum(own[:, 0], 0)
        m = on[odd(own[on])]
        if not len(m):
            continue
        _, at, cell = cells(P[m], .002 * k)
        cell = cell.ravel()
        pairs = cKDTree(P[m[at]]).query_pairs(.0045 * k, output_type='ndarray')
        mark = csgraph.connected_components(sparse.coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(at),) * 2), False)[1]
        size, mark = np.bincount(mark), mark[cell]
        count = lambda which: np.bincount(mark, which, len(size))  # noqa: E731
        in_sight = count(seen[m])
        gone = (size > 4) & (in_sight > .5 * count(np.ones(len(m)))) & (count(seen[m] & odd(off[m])) > .5 * in_sight)
        m = m[gone[mark]]
        if len(m):
            near = cKDTree(P[m]).query(P[on], workers=CORES, distance_upper_bound=.003 * k)[0] < .003 * k      # with its soft edge
            new = col.copy()
            new[on[near]] = base[on[near]]
            out[i] = new, w
    return out


def no_glint(P, col, keep, near=250):
    """A crease between curls that no picture sees is filled from the hair beside it, but never lighter than the hair all round."""
    some, seen = np.flatnonzero(keep < 1), np.flatnonzero(keep >= 1)
    if not len(some) or len(seen) < 100:
        return col
    rng, L = np.random.default_rng(5), lab(col[None])[0]
    s = rng.permutation(seen)[:40000]
    _, first, back = np.unique(np.round(P[some] / .002).astype(np.int32), axis=0, return_index=True, return_inverse=True)
    _, j = cKDTree(P[s]).query(P[some[first]], k=min(near, len(s)), workers=CORES)
    top = np.percentile(L[s, 0][j], 60, axis=1)
    _, k = cKDTree(P[some[first]]).query(P[some[first]], k=min(12, len(first)), workers=CORES)
    top = (top if k.ndim == 1 else top[k].mean(1))[back.reshape(-1)]
    over = np.maximum(L[some, 0] - top, 0)
    L[some, 0] -= (1 - keep[some]) * over * np.clip(over / 8, 0, 1)         # a little lighter is only a strand
    out = col.copy()
    out[some] = cv2.cvtColor(L[some][None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)
    return out


def all_over(V, T, w, step=.0015):
    """Points all over the triangles, not only their corners, with `w` carried along: a big triangle's middle is far from all three."""
    V, T = V.astype(float), T[(w[T] > 0).any(1)]
    if not len(T):
        return V, w
    size = np.max([np.linalg.norm(V[T[:, i]] - V[T[:, i - 1]], axis=1) for i in range(3)], 0)
    out, ow = [V], [w]
    for n in range(2, 25):
        t = T[np.clip(np.ceil(size / step), 1, 24).astype(int) == n]
        if len(t):
            a, b = (q.ravel() for q in np.meshgrid(np.arange(n + 1), np.arange(n + 1)))
            k = np.stack([a, b, n - a - b], 1)[a + b <= n] / n
            out.append(np.einsum('kc,tcd->tkd', k, V[t]).reshape(-1, 3))
            ow.append(np.einsum('kc,tc->tk', k, w[t]).ravel())
    return np.concatenate(out), np.concatenate(ow)


def stray(im, seg, hair, before=None):
    """Skin pixels of a creature's picture that would leave a mark where they land. From the front: the tip of a lock counted as
    skin. From the side, whose features never line up with the front's: its eye, brow and mouth, all ahead of column `before`."""
    skin, L = (seg == SKIN).astype(np.float32), lab(im)
    s = im.shape[0] / 1024
    w = np.maximum(cv2.GaussianBlur(skin, (0, 0), 18 * s), 1e-3)
    mean = np.stack([cv2.GaussianBlur(L[..., i] * skin, (0, 0), 18 * s) for i in range(3)], 2) / w[..., None]
    odd = ((np.linalg.norm(L - mean, axis=2) > 22) & (skin > 0)).astype(np.uint8)
    n, cc, st, _ = cv2.connectedComponentsWithStats(odd)
    out = np.zeros(seg.shape, np.uint8)
    by = cv2.dilate((seg == hair).astype(np.uint8), np.ones((3, 3)), iterations=int(8 * s)) > 0
    for i in range(1, n):
        x, y, ww, hh, area = st[i]
        if area < 8 * s * s or (before is None and area > 260 * s * s) or (before is not None and x + ww > before):
            continue
        box = np.s_[y:y + hh, x:x + ww]
        m = (cc[box] == i).astype(np.uint8)
        if before is None:
            if not (by[box] & (m > 0)).any():
                continue
        else:
            hull = np.zeros_like(m)
            cv2.fillConvexPoly(hull, cv2.convexHull(cv2.findNonZero(m)), 1)
            m = hull if hull.sum() < 6 * area else m
        out[box] |= m
    return cv2.dilate(out, np.ones((3, 3)), iterations=int(3 * s)) > 0


def plain_shine(im, hair, warm=5.):
    """Light drawn onto hair in another colour than the hair's own (brown glints on black braids) taken back to it.

    Baked in, it stays on the braid whichever way she turns, and reads as streaks. The hair's own lights and darks stay."""
    L = cv2.cvtColor(im.astype(np.float32), cv2.COLOR_RGB2LAB)
    own = np.median(L[hair], 0)
    off = np.linalg.norm(L[..., 1:] - own[1:], axis=2)
    t = np.clip((off - warm) / warm, 0, 1) * hair
    t = np.maximum(cv2.GaussianBlur(cv2.dilate(t.astype(np.float32), np.ones((5, 5))), (0, 0), 2), t)[..., None] * hair[..., None]
    flat = np.concatenate([own[0] + .2 * (L[..., :1] - own[0]), np.broadcast_to(own[1:], L[..., 1:].shape)], 2)
    return cv2.cvtColor((L * (1 - t) + flat * t).astype(np.float32), cv2.COLOR_LAB2RGB).clip(0, 1)


def no_backdrop(image, mask, near=.10, deep=.012):
    """The outline without slivers of the paper behind: what has the backdrop's colour and touches the outside, no further in than
    a hundredth of the picture, so that a white shirt keeps all but its rim."""
    f = max(1, image.shape[0] // 2048)
    im, m = image[::f, ::f], mask[::f, ::f]
    if m.all() or not m.any():
        return mask
    paper = np.median(im[:max(2, im.shape[0] // 50)].reshape(-1, 3), 0)
    pale = (np.abs(im - paper).max(2) < near) & m
    rim = cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5) < deep * im.shape[0]

    def outside(q):
        n, lab = cv2.connectedComponents((q | ~m).astype(np.uint8), connectivity=4)
        out = np.zeros(n, bool)
        out[np.unique(lab[~m])] = True
        out[0] = False
        return out[lab] & m
    cut = outside(pale & rim)
    low = np.zeros_like(m)                                      # by the soles the shadowed floor between the feet goes too
    y = np.flatnonzero(m.any(1))
    low[int(y[-1] - .04 * (y[-1] - y[0])):] = True
    grey = (np.abs(im - paper).max(2) < 3 * near) & (np.ptp(im - paper, axis=2) < near) & m & low
    floor = outside(grey | cut)
    if (floor & low).sum() < .45 * (m & low).sum():             # more than that is a pair of white shoes
        cut |= floor
    cut = cv2.dilate(cut.astype(np.uint8), np.ones((5, 5)))
    return mask & (cv2.resize(cut, mask.shape[::-1], interpolation=cv2.INTER_NEAREST) == 0)


def ivory(P, ends, own):
    """A tusk's colour: the drawn one, a little lighter to the tip, warm and dark where it comes out of the lip. `ends`: foot and tip of each."""
    t = np.stack([(P - a) @ (b - a) / ((b - a) ** 2).sum() for a, b in ends], 1)
    near = np.stack([np.linalg.norm(P - (a + b) / 2, axis=1) for a, b in ends], 1).argmin(1)
    t = t[np.arange(len(P)), near].clip(0, 1)[:, None]
    root = np.clip(1 - t / .45, 0, 1) ** 1.5
    return np.clip(own * (1 + .06 * t) * (1 - root * [.30, .42, .62]), 0, 1).astype(np.float32)


def not_worn(k, worn, exact):
    """Skin (1) and hair (2) without what the coded picture knows as clothes. Only an `exact` one is sure enough to say that a dark coat
    below dark hair is not more of it."""
    return np.where((worn > 0) & (exact | (k == 1)), 0, k).astype(k.dtype)


def no_say(c, name, mask, k):
    """Take what `skip` outlines on this picture out of its mask, k of the mask's pixels to one of the picture's; the others paint it."""
    for g in c.opt('skip', None) or []:
        if g['in'] == name:
            cv2.fillPoly(mask, [np.round(np.array(g['points'], float) * k).astype(np.int32)], 0)


def whole_hand(arm, bare, reach):
    """The arm with its shaded fingertips: what the coded picture says is no cloth, joined to the arm and within `reach` of it."""
    near = cv2.dilate(arm, np.ones((2 * reach + 1, 2 * reach + 1), np.uint8)) & (bare > 0)
    n, cc = cv2.connectedComponents((near | (arm > 0)).astype(np.uint8))
    has = np.bincount(cc[arm > 0], minlength=n) > 0
    has[0] = False
    return has[cc].astype(np.uint8)


def which(at, known, apart):
    """Which of the front drawing's buttons this one is: the nearest, as buttons in a row stand closer than two pictures agree."""
    d = [np.linalg.norm(at - p) for p in known]
    return int(np.argmin(d)) if d and min(d) < apart else None


class Painter:
    wet = ()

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
        join = dict(np.load(c.f('body/fuse-in.npz')))
        join['join'] = join['join'] + [.004, -.01, 0]
        self.calm = 'talk_V' in self.pieces or c.creature        # features drawn from two sides never meet: match colours broadly
        self.close = lambda P: np.clip(.5 + head_rules(join, P) / .012, 0, 1)  # 1 where the close-ups show it

    def view(self, v, cls, weight, sharpness, shrink, edge=70):
        v.weight, v.sharpness, v.cls = weight, sharpness, cls
        v.mask = no_backdrop(v.image, v.mask > 0)
        v.mask = cv2.erode((v.mask > 0).astype(np.uint8), np.ones((shrink, shrink))) > 0
        v.Z = zbuf(v.pixels(self.V) - .5, v.depth(self.V), self.T, *v.image.shape[:2])
        # just behind the edge of something nearer a picture shows that thing, drawn a little wider than it was built
        v.nearer = [(cv2.erode(np.minimum(v.Z, 1e6).astype(np.float32), np.ones((2 * n + 1, 2 * n + 1))), .003 + 2.5 * n / v.scale, (i + .5) / 6)
                    for i, n in enumerate(max(1, round(q * v.scale)) for q in (.0007, .0016, .0025, .0035, .0045, .0055))]
        ease = lambda m, wide: np.clip(cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5) / wide, .05, 1)  # noqa: E731
        v.soft = ease(v.mask, v.image.shape[0] / edge)
        # and to where skin meets hair or cloth, so another picture takes over there without a line
        v.soft_by = {k: np.minimum(v.soft, ease(v.mask & (cls == k), v.image.shape[0] / 100)).astype(np.float32) for k in (SKIN, HAIR, CLOTH)}
        return v

    def body_views(self):
        c = self.c
        front = (rgb(c.f('ref/front.png')) * 255).round().astype(np.uint8)
        h, w = front.shape[:2]
        front = c.pinned('front', front, w)
        models = arm_models(c, front)

        def classes(img8, big, side=False, name='front'):
            s = skin_picture(c, img8, c.S, c.floor, c.cx, models)
            r = max(3, big[0] // 170 | 1)
            k = larger(s == 2, big)
            hip = np.abs(np.arange(big[1]) / big[1] * w - c.cx) < .16 * c.spec['height_m'] * c.S
            low = np.arange(big[0]) / big[0] * h > c.floor - .6 * c.spec['height_m'] * c.S
            if not side:                                   # no bare skin on the hips: that is worn cloth
                k[np.outer(low, hip)] = 0
            hair = larger(hairy(c, img8, models), big)
            k[hair > 0] = 2
            code = cv2.imread(c.f(f'body/map-{name}.png'), 0)
            if code is not None:                           # the coded picture knows a shaded shirt from skin
                worn = larger(code > 0, big)
                low_ = int((c.floor - .1 * c.spec['height_m'] * c.S) * big[0] / h)       # by the soles what is no garment is the shadow on the floor
                r_ = int(.006 * c.S * big[0] / h) | 1
                shade = np.zeros(big, bool)
                shade[low_:] = cv2.dilate(worn[low_:], np.ones((r_, r_))) == 0
                k = not_worn(k, worn, c.opt('maps', 'redrawn') == 'exact')
            wide = cv2.dilate(k, np.ones((r, r)))
            if name == 'front' and (c.work / 'body/neckline.npz').exists():      # there the cut lies on the drawn line itself
                y = int((c.floor - c.hz(1.15) * c.S) * big[0] / h)
                wide[:y] = cv2.dilate(k[:y], np.ones((9, 9)))
            out = np.where(k == 2, 0, np.where(cv2.erode(k, np.ones((3, 3))) > 0, SKIN, np.where(wide > 0, 0, CLOTH))).astype(np.uint8)
            if code is not None:
                out[shade] = 0
                if c.opt('maps', 'redrawn') == 'exact':        # a strand of hair drawn across a shirt is no part of it
                    out[(worn == 0) & (out == CLOTH)] = 0
            return out
        f4 = c.pinned('front', rgb(c.f('scratch/front4.png')), w)
        k = f4.shape[0] / h
        fv = c.front_view(f4, k)
        cls = classes(front, f4.shape[:2])
        gap = np.linalg.norm(f4 - np.median(f4[:80].reshape(-1, 3), 0), axis=2) < .16       # backdrop between the fingers
        cls[(cv2.dilate(gap.astype(np.uint8), np.ones((9, 9))) > 0) & (cls == SKIN)] = 0
        fv.mask = cv2.resize(backdrop_mask(front).astype(np.uint8), f4.shape[1::-1], interpolation=cv2.INTER_NEAREST)
        no_say(c, 'front', fv.mask, k)
        views = {'front': self.view(fv, cls, 1.6, 2., 13)}
        cloth = (cls[::4, ::4] == CLOTH) & (views['front'].mask[::4, ::4])
        cloth[:int((c.floor - c.hz(1.40) * c.S))] = False
        fl = lab(f4[::4, ::4])
        km = KMeans(c.opt('cloth_colours', 5), n_init=4, random_state=0).fit((fl[cloth] * [.6, 1, 1])[::7])
        reg = json.load(open(c.f('body/views.json')))
        for n, (s, tx, ty, _) in reg.items():
            im8 = cv2.imread(c.f(f'body/{n}.png'))[..., ::-1]
            cl = classes(im8, (h * 2, w * 2), n in ('left', 'right'), n)
            im = twice(im8.astype(np.float32) / 255)
            im = self.recolour(im, cl == CLOTH, km, fl, cloth, n)
            v = vp.View(n, im, s * 2, np.eye(2), np.array([tx * 2, ty * 2]))
            v.mask = cv2.resize(backdrop_mask(im8).astype(np.uint8), (w * 2, h * 2), interpolation=cv2.INTER_NEAREST)
            if n in ('left', 'right'):                     # the drawn arm hangs over the hip: it is not the hip's cloth
                arm = (cl == SKIN).astype(np.uint8)
                own = materials.arm_wear(c, list(c.spec.get('materials') or {})) if c.opt('maps', 'redrawn') == 'exact' else np.zeros(1, bool)
                if own.any() and (c.work / f'body/map-{n}.png').exists():      # nor is what is worn on it
                    arm |= larger(np.isin(cv2.imread(c.f(f'body/map-{n}.png'), 0), 1 + np.flatnonzero(own)), arm.shape).astype(np.uint8)
                arm[:int((c.floor - c.hz(1.25) * c.S) * 2)] = 0
                arm = cv2.morphologyEx(arm, cv2.MORPH_OPEN, np.ones((9, 9)))
                if c.opt('maps', 'redrawn') == 'exact' and (c.work / f'body/map-{n}.png').exists():
                    bare = larger(cv2.imread(c.f(f'body/map-{n}.png'), 0) == 0, arm.shape) & v.mask
                    arm = whole_hand(arm, bare, int(.05 * c.k * c.S * 2))
                arm = ndimage.binary_fill_holes(cv2.dilate(arm, np.ones((61, 61))))
                v.mask = v.mask * ~arm
            no_say(c, n, v.mask, 2)
            views[n] = self.view(v, cl, 1., 3., 9)
        if 'right' not in views:
            m = views['left']
            r = vp.mirrored(m)
            r.cls, r.mask = m.cls[:, ::-1], np.ascontiguousarray(m.mask[:, ::-1])
            no_say(c, 'right', r.mask, 2)
            views['right'] = self.view(r, r.cls, 1., 3., 1)
        self.one_button(views)
        return views

    def one_button(self, views, apart=.075):
        """A button seen by two pictures is painted by the one it faces, or it would be there twice, never quite in one place.

        The others get no say there: `v.not_metal` for the paint, `v.metal` for which surface it is."""
        c = self.c
        shiny = [i + 1 for i, k in enumerate((c.spec.get('materials') or {}).values()) if materials.SURFACES[k][4]]
        found = []
        for n, v in views.items():
            f = c.work / ('body/map-front.png' if n == 'front' else f'body/metal-{n}.png')
            flip = n == 'right' and not f.exists()
            code = cv2.imread(str(c.work / 'body/metal-left.png' if flip else f), 0)
            if code is None or not shiny:
                continue
            code = code[:, ::-1] if flip else code
            v.metal = np.zeros(code.shape, np.uint8)
            k = v.image.shape[0] / code.shape[0]
            Z = cv2.resize(np.where(v.Z < 1e8, v.Z, np.nan).astype(np.float32), code.shape[::-1], interpolation=cv2.INTER_AREA)
            gy, gx = np.gradient(cv2.GaussianBlur(np.nan_to_num(Z), (0, 0), 1.5))
            facing = 1 / np.sqrt(1 + (gx ** 2 + gy ** 2) * (v.scale / k) ** 2)
            says = np.ones(code.shape, np.uint8)
            no_say(c, n, says, 1)
            _, cc, st, at = cv2.connectedComponentsWithStats(cv2.dilate(np.isin(code, shiny).astype(np.uint8), np.ones((3, 3))))
            ax, _, dr = vp.VIEW_AXES[n]
            for i in range(1, len(st)):
                m = (cc == i) & np.isfinite(Z)
                if m.sum() < 12:
                    continue
                u, h = (at[i] * k - v.translation) / v.scale
                face = float(np.median(facing[m])) + .15 * (n == 'front') if says[m].mean() > .5 else -1.   # known of, but not its to paint
                found.append((face, n, i, ax * u + dr * np.median(Z[m]) + np.array([0, 0, -h]), cc, int(np.bincount(code[m & (code > 0)]).argmax())))
        kept, off = [], {}
        front = [q[3] for q in found if q[1] == 'front']
        for one in sorted(found, key=lambda q: -q[0]):
            face, n, i, at, cc, _ = one
            same = which(at, front, apart * c.k)
            if same is None:
                continue                                              # nothing the drawing knows of
            if face > .5 and not any(q[1] != n and which(q[3], front, apart * c.k) == same for q in kept):
                kept.append(one)
                views[n].metal[cc == i] = one[5]
            else:
                off.setdefault(n, []).append((i, cc))
        for n, gone in off.items():
            v = views[n]
            m = np.isin(gone[0][1], [i for i, _ in gone]).astype(np.uint8)
            r = int(.006 * v.scale) | 1
            m = cv2.dilate(cv2.resize(m, v.image.shape[1::-1], interpolation=cv2.INTER_NEAREST), np.ones((r, r))) > 0
            v.mask = v.mask & ~m
            v.soft_by = {k: np.where(m, 0, q) for k, q in v.soft_by.items()}
        if found:
            print('  buttons and buckles:', ', '.join(f'{sum(q[1] == n for q in kept)} painted from {n}' for n in views), f'; {sum(map(len, off.values()))} seen twice')

    def recolour(self, im, cloth, km, fl, fcloth, name):
        """Each cloth colour in this picture -> the same cloth's colour on the drawing."""
        L = lab(im)
        code, worn = (cv2.imread(self.c.f(f'body/map-{n}.png'), 0) for n in ('front', name))
        if code is not None and worn is not None:                  # the coded pictures say which garment is which
            code = cv2.resize(code, fcloth.shape[::-1], interpolation=cv2.INTER_NEAREST)
            worn = cv2.resize(worn, L.shape[1::-1], interpolation=cv2.INTER_NEAREST)
            shift, moved = np.zeros_like(L), []
            for i in np.unique(worn[worn > 0]):
                here, there = cloth & (worn == i), fcloth & (code == i)
                if here.sum() > 2000 and there.sum() > 500:
                    d = np.clip(np.median(fl[there], 0) - np.median(L[here], 0), [-20, -14, -14], [20, 14, 14])
                    shift[here] = d
                    moved.append(d.round().astype(int).tolist())
            _, (y, x) = ndimage.distance_transform_edt(~shift.any(-1), return_indices=True)
            shift = np.where(cloth[..., None], shift[y, x], 0)
            print('  recoloured', name, 'garment by garment', moved)
            return np.where(cloth[..., None], cv2.cvtColor((L + shift).astype(np.float32), cv2.COLOR_LAB2RGB).clip(0, 1), im)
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
        for n, f, weight, sharp in (('front', 'head/front.png', 2., 2.), ('left', 'head/left.png', 1., 3.), ('back', 'head/back.png', 1., 3.)):
            im = twice(cv2.resize(rgb(c.f(f)), (1024, 1024), interpolation=cv2.INTER_AREA))
            seg = cv2.resize(cv2.imread(c.f(f'head/seg-{n}.png'), 0), (2048, 2048), interpolation=cv2.INTER_NEAREST)
            # the backdrop seen between the curls is not a highlight
            gap = (np.linalg.norm(im - np.median(im[:40].reshape(-1, 3), 0), axis=2) < .16) & (seg == HAIR)
            seg[(cv2.dilate(gap.astype(np.uint8), np.ones((9, 9))) > 0) & (seg == HAIR)] = 0
            if c.creature or c.opt('maps', 'redrawn') == 'exact':      # nor is the green skin round a lock part of the lock
                L = lab(im)[..., 1:]
                a, b = (np.median(L[seg == k], 0) for k in (SKIN, HAIR))
                green = (np.linalg.norm(L - a, axis=2) < .8 * np.linalg.norm(L - b, axis=2)) & (seg == HAIR)
                seg[(cv2.dilate(green.astype(np.uint8), np.ones((5, 5))) > 0) & (seg == HAIR)] = 0
            if c.creature and n != 'back':
                before, z = None, np.load(c.f('body/fuse-in.npz'))
                if n == 'left':
                    ear = z['ear_l_V'] if 'ear_l_V' in z else None
                    at = reg[n][1] - reg[n][0] * shift
                    q = vp.View(n, im, reg[n][0] * 2, np.eye(2), np.array([at * 2, reg[n][2] * 2])).pixels(ear)[:, 0] if ear is not None else np.array([im.shape[1] * .5])
                    before = np.percentile(q, 1)
                seg[stray(im, seg, HAIR, before) & (seg == SKIN)] = 0
            if c.opt('maps', 'redrawn') == 'exact':        # nor is a lock's edge and its shadow part of the skin or shirt under it
                low = np.arange(2048)[:, None] > (0 if n != 'front' else 2 * (c.face[36:48, 1].max() - c.head_box[1]) * 1024 / c.head_box[2])
                seg[(cv2.dilate((seg == HAIR).astype(np.uint8), np.ones((15, 15))) > 0) & (seg != HAIR) & low] = 0
            if n != 'front' and c.opt('collar', 'close-up') == 'body':
                seg[seg == CLOTH] = 0                       # its coat is made up, without the trims; the body's own pictures have them
            hair = np.median(im[seg == HAIR], 0)
            tone = hair if n == 'front' else tone
            im[seg == HAIR] = np.clip(im[seg == HAIR] * np.clip(tone / np.maximum(hair, .01), .75, 1.4), 0, 1)     # one head, one hair colour
            if c.opt('hair_shine', 'as drawn') == 'plain':
                im = plain_shine(im, seg == HAIR)
            s, tx, ty = reg[n]
            tx -= s * shift if n == 'left' else 0
            for n_ in (n, 'right') if n == 'left' else (n,):         # each ear is moved by its own points
                flip = -1 if n_ != n else 1
                i_, s_ = (c.pinned('head-' + n_, np.ascontiguousarray(q[:, ::flip]), 1024, q is seg) for q in (im, seg))
                v = vp.View(n_, i_, s * 2, np.eye(2), np.array([tx * 2 if flip > 0 else im.shape[1] - 1 - tx * 2, ty * 2]), mask=s_ > 0)
                views[n_] = self.view(v, s_, weight, sharp, 7, 40)      # a painted rim of light is not skin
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
        wt[ok] = v.soft_by.get(want[0], v.soft)[y[ok], x[ok]] * v.weight * np.clip((cos[ok] - .22) / .78, 0, 1) ** v.sharpness
        i, d, edge = np.flatnonzero(ok), v.depth(P[ok]), np.ones(int(ok.sum()))
        for Z, step, k in v.nearer[::-1] if want[0] != HAIR else ():       # every curl has another just in front of it
            edge = np.where(d - Z[Y[i], X[i]] > step, k, edge)
        wt[i] *= edge ** 2
        return col, wt

    def lined_up(self, v, P, w, reach=.025):
        """For `blend`: a picture's colours again, its lines first pulled onto what is already painted.

        A boot's welt drawn from the side never lies quite where the front drawing has it. Where both see the surface the
        painted colours are laid out in this picture's frame and the drawn lines matched; the pull fades out beyond."""
        px, f = v.pixels(P), 1024 / v.image.shape[0] if v.image.shape[0] == v.image.shape[1] else .5
        h, wd = (int(q * f) for q in v.image.shape[:2])
        at = np.floor(px * f).astype(int)
        inside = (at >= 0).all(1) & (at[:, 0] < wd) & (at[:, 1] < h)

        def even(g, m, wide):                              # lines alone: the two pictures' light and colours differ
            b = lambda z: cv2.GaussianBlur(z, (0, 0), wide)  # noqa: E731
            k = b(m) + 1e-3
            z = (g - b(g * m) / k) * m
            return z / np.sqrt(b(z * z) / k + 4.)

        def again(base, bw, col):
            i = np.flatnonzero(inside & (bw > .05) & (w > .05))
            if len(i) < 5000:
                return col
            cell = at[i, 1] * wd + at[i, 0]
            n = np.bincount(cell, minlength=h * wd).astype(np.float32).reshape(h, wd)
            L = lab(base[i][None])[0, :, 0]
            T = np.bincount(cell, L, minlength=h * wd).astype(np.float32).reshape(h, wd) / np.maximum(n, 1)
            m = (n > 0).astype(np.float32)
            I = lab(cv2.resize(v.image, (wd, h), interpolation=cv2.INTER_AREA))[..., 0]  # noqa: E741
            wide = .012 * v.scale * f
            a, b = (np.clip(even(q, m, wide) * 45 + 128, 0, 255).astype(np.uint8) for q in (T, I))
            dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
            flow = dis.calc(a, b, None)
            far = reach * v.scale * f
            flow = np.clip(flow, -far, far)
            sure = m * cv2.GaussianBlur(np.abs(a.astype(np.float32) - 128), (0, 0), 2)
            blur = lambda z, q: cv2.GaussianBlur(z, (0, 0), q)  # noqa: E731
            c1 = blur(sure, wide * .5)
            near = np.dstack([blur(flow[..., q] * sure, wide * .5) for q in (0, 1)]) / (c1[..., None] + 1e-3)
            c2 = blur(m, wide * 1.5)                       # beyond what both see it runs on a little, then fades
            go = np.dstack([blur(near[..., q] * m, wide * 1.5) for q in (0, 1)]) / (c2[..., None] + 1e-3)
            go = np.where(m[..., None] > 0, near, go) * np.clip(blur(m, wide * 2) / .25, 0, 1)[..., None]
            go = np.dstack([blur(go[..., q], wide * .25) for q in (0, 1)]).astype(np.float32)
            y, x = np.mgrid[:h, :wd].astype(np.float32)
            moved = cv2.remap(b, x + go[..., 0], y + go[..., 1], cv2.INTER_LINEAR).astype(np.float32)
            was, now = (np.abs(q - a)[m > 0].mean() for q in (b.astype(np.float32), moved))
            print(f'  {v.name}: lines {"pulled onto" if now < .97 * was else "left as they lie beside"} the painted ones ({was:.1f} -> {now:.1f})')
            if now >= .97 * was:
                return col
            out, q = col.copy(), np.flatnonzero(w > 0)
            p = (px[q] * f - .5).astype(np.float32)
            d = np.concatenate([cv2.remap(go, e[:, :1], e[:, 1:], cv2.INTER_LINEAR)[:, 0] for e in np.array_split(p, len(p) // 30000 + 1)])
            d = d / f
            out[q] = vp.sample(v.image, px[q] + np.where(self.leaves(v, q, px[q], d)[:, None], 0, d))
            return out
        return again

    def clean_jaw(self, P, N, looks):
        """The shadow drawn under a chin, or the end of a strand, that lands a few millimetres up on the jaw: no say there."""
        c, r = self.c, self.c.r
        on = (N[:, 1] < .6) & (N[:, 2] > -.6) & (P[:, 2] > c.hz(1.415)) & (P[:, 2] < np.where(np.abs(P[:, 0]) > .035 * r, c.hz(1.50), c.hz(1.462)))
        out = []
        for col, w in looks:
            q = np.flatnonzero(on & (w > 0))
            w = w.copy()
            if len(q) > 200:
                L = lab(col[q][None])[0, :, 0]
                w[q] *= np.clip((L - np.median(L) + 16) / 6, 0, 1)
            out.append((col, w))
        return out

    def on_the_arm(self, v, P, N, kind, own, look):
        """A bracer from the side: the drawn one's outline laid onto the model's, row by row, as the two arms never hang alike."""
        f = self.c.work / f'body/map-{v.name}.png'
        if not len(own) or not f.exists():
            return look
        col, wt = look
        size = v.image.shape[1::-1]
        for k in own:
            code = cv2.resize((cv2.imread(str(f), 0) == k + 1).astype(np.uint8), size, interpolation=cv2.INTER_NEAREST)
            _, cc, st, _ = cv2.connectedComponentsWithStats(code)
            q = np.flatnonzero((kind == k) & (P[:, 0] * -vp.VIEW_AXES[v.name][2][0] > 0))
            if len(st) < 2 or len(q) < 500:
                continue
            m = (cc == 1 + st[1:, 4].argmax()).astype(np.uint8)
            if m.sum() < 2000:
                continue
            m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9)))
            px, rows = v.pixels(P[q]), np.flatnonzero(m.any(1))
            lo, hi = np.percentile(px[:, 1], [.3, 99.7])
            t = np.clip((px[:, 1] - lo) / (hi - lo), 0, 1)
            b = np.minimum((t * 40).astype(int), 39)
            here = np.array([np.percentile(px[b == i, 0], [1, 99]) if (b == i).sum() > 20 else [np.nan] * 2 for i in range(40)])
            there = np.array([[np.flatnonzero(m[y])[[0, -1]] for y in np.linspace(rows[0] + 2, rows[-1] - 2, 40).astype(int)]])[0].astype(float)
            good = np.isfinite(here[:, 0])
            at = lambda z: np.interp(t * 40 - .5, np.flatnonzero(good), ndimage.gaussian_filter1d(z[good], 1.5))  # noqa: E731
            s = (px[:, 0] - at(here[:, 0])) / np.maximum(at(here[:, 1]) - at(here[:, 0]), 1)
            to = np.c_[at(there[:, 0]) + np.clip(s, .02, .98) * (at(there[:, 1]) - at(there[:, 0])), rows[0] + t * (rows[-1] - rows[0])]
            w = copy.copy(v)
            w.mask, w.cls = m > 0, np.full(m.shape, CLOTH, np.uint8)
            w.soft_by = {CLOTH: np.clip(cv2.distanceTransform(m, cv2.DIST_L2, 5) / 10, .05, 1).astype(np.float32)}
            c2, w2 = self.look(w, P[q], N[q], (CLOTH,), px=to, tol=.006)
            col[q], wt[q] = c2, w2
            v.laid = np.union1d(getattr(v, 'laid', []), q).astype(int)     # `lined_up` would fetch these colours again, from beside it
            print(f'  {v.name}: what is worn on the arm laid onto the model\'s, {(w2 > .1).mean():.0%} of it')
        return col, wt

    def leaves(self, v, q, px, d):
        """Which of these points a pull would take off their own garment: a shirt's hem is not pulled down onto the apron."""
        there, here, own = self.garment(v, px + d), self.garment(v, px), self.kind[q] + 1 if self.kind is not None else 0
        return (there != own) & (here == own) & (here > 0)

    def of_another(self, col, kind, base, w):
        """Where a close-up, which has no coded picture, shows the colour of another garment than the one that is there."""
        out = np.zeros(len(col), bool)
        if kind is None:
            return out
        kinds = [k for k in np.unique(kind) if k >= 0 and k not in self.metal and ((kind == k) & (w > .3)).sum() > 2000]
        if len(kinds) < 2:
            return out
        L = lab(col[None])[0] * [.4, 1.4, 1.4]
        own = [np.median(lab(base[(kind == k) & (w > .3)][None])[0] * [.4, 1.4, 1.4], 0) for k in kinds]
        d = np.stack([np.linalg.norm(L - o, axis=1) for o in own], 1)
        for n, k in enumerate(kinds):
            out |= (kind == k) & (d.min(1) < .5 * d[:, n]) & (d[:, n] > 14)
        return out

    def garment(self, v, px):
        """The coded picture's garment (1, 2, ...) at these pixels of a picture; 0 where it has none."""
        f = self.c.work / f'body/map-{v.name}.png'
        flip = v.name == 'right' and not f.exists()
        code = cv2.imread(str(self.c.work / 'body/map-left.png' if flip else f), 0) if v is self.body.get(v.name) else None
        if code is None:
            return np.zeros(len(px), int)
        code = code[:, ::-1] if flip else code
        at = np.floor(px * np.array(code.shape[::-1]) / v.image.shape[1::-1]).astype(int).clip(0, np.array(code.shape[::-1]) - 1)
        return code[at[:, 1], at[:, 0]].astype(int)

    def agree(self, P, base, bw, col, w, near=48, kind=None, even=False):
        """A picture's colours moved to what is already painted, garment by garment and place by place, where both see the surface.

        `kind` says which garment each point belongs to. Without it lightness has to tell them apart. `even`: one skin, moved as a
        whole and gently, whatever a sideburn or a rim of light at the drawing's edge says."""
        both = np.flatnonzero((bw > .25) & (w > .05))         # not where the drawing itself only has its rim of light
        if len(both) < 4000:
            both = np.flatnonzero((bw > .03) & (w > .03))
        if len(both) < 400:
            return col
        rng = np.random.default_rng(0)
        both = rng.permutation(both)[:60000]
        L = lab(col[None])[0]
        off = lab(base[both][None])[0] - L[both]
        if kind is not None:                                   # one garment seen as another there is no difference in colour
            same = np.linalg.norm(off[:, 1:], axis=1) < 16
            if same.sum() > 400:
                both, off = both[same], off[same]
        if even:
            usual = np.median(off, 0)
            same = np.linalg.norm(off - usual, axis=1) < 14
            if same.sum() > 400:
                both, off = both[same], off[same]
        # 8 steps of lightness count like a centimetre; another garment is a metre away
        key = (lambda i: np.c_[P[i], L[i] * .0012]) if kind is None else (lambda i: np.c_[P[i], L[i] * .0004, kind[i] * 1.])
        tree = cKDTree(key(both))
        some = np.flatnonzero(w > 0)
        pick = rng.permutation(some)[:60000]
        far, j = tree.query(key(pick), k=min(near, len(both)), workers=CORES)
        d = np.median(off[j], 1)
        if (self.calm or even) and kind is None:                # far from where both saw it: what holds for all of it
            usual = np.median(off, 0)
            d = usual + np.clip(d - usual, [-9, -5, -5], [9, 5, 5]) * np.exp(-(np.median(far, 1) / .03) ** 2)[:, None]
            _, j = cKDTree(P[pick]).query(P[pick], k=min(80, len(pick)), workers=CORES)
            d = d[j].mean(1)[j[:, :30]].mean(1)
        if kind is not None:                                   # far from where both saw it: what holds for the whole garment
            t = np.exp(-(np.median(far, 1) / .05) ** 2)[:, None]
            for k in np.unique(kind[pick]):
                m, q = kind[both] == k, kind[pick] == k
                usual = np.median(off[m], 0) if m.sum() > 50 else np.zeros(3)
                d[q] = usual + np.clip(d[q] - usual, [-9, -5, -5], [9, 5, 5]) * t[q]      # a painted glint is not a colour
        dist, j = cKDTree(key(pick)).query(key(some), k=4, workers=CORES)
        g = 1 / (dist + 1e-4)
        L[some] += np.clip((d[j] * g[..., None]).sum(1) / g.sum(1, keepdims=True), [-22, -12, -12], [22, 12, 12])
        return cv2.cvtColor(L[None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)

    def broad(self, P, col, w, skin, kind=None):
        """A picture's broad colour (no strokes), about two centimetres wide, and how well it sees the place as a whole.

        On skin both run on past the picture's edge, so one picture hands over to the next without a line. Cloth keeps to
        what the picture sees, garment by garment."""
        rng, some = np.random.default_rng(1), np.flatnonzero(w > 0)
        low, sure = np.zeros_like(col), np.zeros(len(P), np.float32)
        if len(some) < 2000:
            low[some] = col[some]
            sure[some] = w[some]
            return low, sure
        L = lab(col[None])[0]
        key = (lambda i: P[i]) if skin else (lambda i: np.c_[P[i], L[i] * .0008]) if kind is None else (lambda i: np.c_[P[i], kind[i] * 1.])
        every = rng.permutation(len(P))[:20000 if skin else 100000]
        pick = every[w[every] > 0]
        near = min(200 if skin else 160, len(pick))
        at = every if skin else pick
        d, j = cKDTree(key(pick)).query(key(at), k=near, workers=CORES)
        g = (w[pick][j] + 1e-3) * (np.exp(-(d / .012) ** 2) + 1e-6 if skin else 1)
        mean = (col[pick][j] * g[..., None]).sum(1) / g.sum(1, keepdims=True)
        _, k = cKDTree(P[every]).query(P[at], k=near, workers=CORES)
        seen = w[every][k].mean(1)
        to = np.arange(len(P)) if skin else some
        d, j = cKDTree(key(at)).query(key(to), k=8 if skin else 5, workers=CORES)
        g = 1 / (d + 1e-3)
        g /= g.sum(1, keepdims=True)
        low[to] = (mean[j] * g[..., None]).sum(1)
        sure[to] = (seen[j] * g).sum(1)
        return low, sure

    def blend(self, looks, P=None, skin=False, kind=None):
        """The first picture leads. With `P`, each later one is first brought to the colours already there; then the broad
        colour changes over gently from picture to picture while strokes and pores come from whichever sees best."""
        again = [q[2] if len(q) > 2 else None for q in looks]       # `lined_up`, for a picture whose lines may lie beside the first's
        looks = [(q[0].copy(), q[1]) for q in looks]
        m = np.max([w for _, w in looks], 0) + 1e-9
        if P is None:
            acc, ws = np.zeros_like(looks[0][0]), np.zeros(len(m))
            for col, w in looks:
                q = w * (w / m) ** 3
                acc += col * q[:, None]
                ws += q
            return acc / np.maximum(ws, 1e-9)[:, None], m
        acc, ws, bw = np.zeros_like(looks[0][0]), np.zeros(len(m)), np.zeros(len(m))
        low, ls, fine, strong = np.zeros_like(acc), np.zeros(len(m)), np.zeros_like(acc), np.zeros(len(m))
        raw = np.zeros_like(acc)
        for n, (col, w) in enumerate(looks):
            if n and again[n]:
                col = again[n](acc / np.maximum(ws, 1e-9)[:, None], np.where(ws > 1e-6, bw, 0), col)
            if n:
                col = self.agree(P, acc / np.maximum(ws, 1e-9)[:, None], np.where(ws > 1e-6, bw, 0), col, w, kind=kind, even=skin and self.c.opt('skin_match', 'close') == 'even')
            bw = np.maximum(bw, w)
            q = w * (w / m) ** (3 if skin else 5)               # two drawings of one lace never lie quite alike: take one
            acc += col * q[:, None]
            ws += q
            b, sure = self.broad(P, col, w, skin, kind)
            g = sure ** 2 if skin else np.where(w > 0, sure ** 1.5 * np.minimum(w / .05, 1), 0)
            low += b * g[:, None]
            ls += g
            k = np.minimum(sure / .3, 1)[:, None] if skin else 1     # strokes and pores come in over a finger's width, not at a picture's very edge
            fine += np.where(w[:, None] > 0, col - b, 0) * q[:, None] * k
            strong += np.where(w > 0, np.abs(col - b).max(1), 0) * q
            raw += np.where(w[:, None] > 0, col - b, 0) * q[:, None]
        if skin:                                                # a brow's thin end is a line all the same
            line = np.clip((strong / np.maximum(ws, 1e-9) - .10) / .06, 0, 1)[:, None]
            fine = line * raw + (1 - line) * fine * np.clip(m / .06, 0, 1)[:, None]
        out = low / np.maximum(ls, 1e-9)[:, None] + fine / np.maximum(ws, 1e-9)[:, None]
        return np.where(ls[:, None] > 1e-7, out, acc / np.maximum(ws, 1e-9)[:, None]).clip(0, 1).astype(np.float32), m

    def with_lines(self, v, P, look, front=None, kind=None):
        """A picture, and how `blend` gets its colours again: its lines pulled into place, then without what the drawing has elsewhere.
        In that order, for the pull reads the picture anew."""
        if v.name == 'front':
            return (*look, None)
        again, laid = self.lined_up(v, P, look[1], .010 if v.name == 'back' else .025), v.__dict__.pop('laid', None)

        def keep(base, bw, col):
            out = again(base, bw, col)
            if laid is not None:
                out = out.copy()
                out[laid] = col[laid]
            return out if front is None else elsewhere(P, [front, (out, look[1])], self.c.k, kind)[1][0]
        return (*look, keep)

    def colours(self, M, P, N, part):
        self.kind = None
        c, B, H, four = self.c, self.body, self.head, ('front', 'left', 'right', 'back')
        col, wt = np.zeros((len(P), 3), np.float32), np.zeros(len(P))
        if M == 'Hair':
            return self.blend([self.look(H[n], P, N, (HAIR,)) for n in four])
        up = self.close(P)
        if M == 'Outfit':
            # the drawing sets every colour; round the collar the close-ups then bring their detail in those colours
            names, kind = materials.worn(self, SimpleNamespace(P=P, N=N))
            kind = kind if names else None
            self.kind, self.metal = kind, [i for i, k in enumerate(names) if materials.SURFACES[c.spec['materials'][k]][4]]
            looks = [self.look(B[n], P, N, (CLOTH,), tol=.006) for n in four]
            if kind is not None:                               # where a side picture's hem hangs lower, its shirt is not the apron's colour
                for i in (1, 2, 3):
                    has = self.garment(B[four[i]], B[four[i]].pixels(P))
                    looks[i] = looks[i][0], np.where((has > 0) & (has != kind + 1), 0, looks[i][1])
                if c.opt('maps', 'redrawn') == 'exact':
                    own = np.flatnonzero(materials.arm_wear(c, names))
                    looks[1:3] = [self.on_the_arm(B[four[i]], P, N, kind, own, looks[i]) for i in (1, 2)]
            looks = [self.with_lines(B[n], P, q, looks[0], kind) for n, q in zip(four, looks)]
            col, wt = self.blend(looks, P, kind=kind)
            self.drawn = looks[0][:2]
            q = np.flatnonzero(up > 0)
            a, w, kq = col[q], wt[q], None if kind is None else kind[q]
            close = [self.look(H[n], P[q], N[q], (CLOTH,), tol=.003) for n in four]
            close = [(self.agree(P[q], a, w, *k, kind=kq), k[1]) for k in close]
            close[1:] = [(k[0], k[1] * ~self.of_another(k[0], kq, a, w)) for k in close[1:]]
            hc, hw = self.blend(close, P[q], kind=kq)
            t = up[q] * np.clip(hw / .12, 0, 1)
            k1, k2 = w * (1 - t), hw * t + 1e-9 * up[q]                 # where one of them sees nothing the other has it all
            col[q], wt[q] = (a * k1[:, None] + hc * k2[:, None]) / np.maximum(k1 + k2, 1e-9)[:, None], np.maximum(k1, k2)
            return col, wt
        names = self.part_names['Skin']
        is_ = lambda *k: np.isin(part, [names.index(x) for x in k if x in names])  # noqa: E731
        f = is_('face') | np.array([x.startswith('tusk') for x in names])[part]
        L = [self.look(H[n], P[f], N[f], (SKIN,)) for n in four]
        self.openings(P[f], part[f], L)
        L[0] = L[0][0], L[0][1] * ~self.round_nose(P[f])
        ax = np.abs(P[f, 0]) / c.r
        sd = np.where(P[f, 2] < c.hz(1.45), 1, np.clip((ax - .022) / .022, 0, 1))     # the drawing alone paints the middle of the face
        L[1:3] = [(q, w * sd) for q, w in L[1:3]]
        if c.opt('jaw_shadow', 'as drawn') == 'clean':
            L = self.clean_jaw(P[f], N[f], L)
        z = np.load(c.f('body/fuse-in.npz'))
        ear = np.ones(int(f.sum()))                             # fitted to the side picture: from the front its folds do not line up
        for s in 'lr':
            if f'ear_{s}_V' in z:
                d, _ = cKDTree(z[f'ear_{s}_V'][z[f'ear_{s}_e'] > .5]).query(P[f], workers=CORES, distance_upper_bound=.012)
                ear *= np.clip(d / .008, 0, 1)
        L[1:] = contradicted(P[f], [(L[0][0], L[0][1] * (ear >= 1)), *L[1:]], .006 * c.k)[1:]
        L = [self.with_lines(H[n], P[f], (q, w * up[f])) for n, (q, w) in zip(four, L)]
        if self.calm:
            self.one_face(P[f], N[f], L)
        L[0] = L[0][0], L[0][1] * ear, None
        L.append(self.look(B['front'], P[f], N[f], (SKIN,)))
        last = L[-1:]
        self.openings(P[f], part[f], last)
        if c.opt('jaw_shadow', 'as drawn') == 'clean':
            last = self.clean_jaw(P[f], N[f], last)
        L[-1] = last[0][0], last[0][1] * (1 - up[f])           # below the close-up, the drawing itself
        col[f], wt[f] = self.blend(L, P[f], True)
        q, w = col[f], wt[f]
        self.whole_nose(P[f], q, w)
        col[f], wt[f] = q, w
        if 'talk_V' in self.pieces and self.tusk.any():        # ivory all over, gum and lip nowhere
            i = np.flatnonzero(f)[self.tusk]
            good = wt[i] > .02
            if good.any():
                own = np.median(col[i[good]], 0)
                col[i], wt[i] = ivory(P[i], np.load(self.c.f('face/openings.npz'))['tusk_ends'], own), 1
        if 'talk_V' in self.pieces and (self.lid > .10).any():  # a lid is the colour of the skin round the eye
            i, Q = np.flatnonzero(f), P[f]
            L = lab(col[i][None])[0]
            s = np.flatnonzero((wt[i] > .3) & (self.lid < .01) & ~self.tusk)
            near = s[cKDTree(Q[self.lid > .1][::50]).query(Q[s], workers=CORES, distance_upper_bound=.05)[0] < .05]
            near = near[np.linalg.norm(L[near] - np.median(L[near], 0), axis=1) < 12]
            if len(near) > 500:
                near = np.random.default_rng(3).permutation(near)[:4000]
                j = np.flatnonzero(self.lid > (0 if 'lid_room' in self.pieces else .10))
                k = np.clip((self.lid[j] - .10) / .14, 0, 1)[:, None]             # the brow itself hardly moves, and stays
                soft = soft_mean(Q[j], Q[near], col[i[near]], .018, 1e-9)
                k = k.copy()
                off = np.linalg.norm(L[j] - lab(soft[None])[0], axis=1)
                if 'lid_room' in self.pieces:                             # what is left of a brow there goes, by degrees
                    k = np.maximum(np.clip(self.lid[j] / .6, 0, 1), np.clip((off - 8) / 12, 0, 1) * np.clip(self.lid[j] / .3, 0, 1))[:, None]
                    k[wt[i[j]] < .05] = 1
                else:
                    k[(wt[i[j]] < .05) | (off > 12)] = 1
                col[i[j]], wt[i[j]] = (1 - k) * col[i[j]] + k * soft, np.maximum(wt[i[j]], k[:, 0])
        lid = np.flatnonzero(np.array([x.startswith('lid') for x in names])[part])
        if len(lid):                                           # a cartoon's own lids: no picture shows them, so the skin round the eye lends its colour
            i, Q = np.flatnonzero(f)[~self.tusk], P[lid] - [0, 0, ASIDE]
            i = i[(wt[i] > .3) & (cKDTree(Q[::40]).query(P[i], workers=CORES, distance_upper_bound=.03)[0] < .03)]
            L = lab(col[i][None])[0]
            i = np.random.default_rng(3).permutation(i[np.linalg.norm(L - np.median(L, 0), axis=1) < 9])[:4000]
            col[lid], wt[lid] = soft_mean(Q, P[i], col[i], .02), 1
        if 'talk_V' in self.pieces:
            self.lips(P, col, wt, np.flatnonzero(f)[~self.tusk])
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
            col[q], wt[q] = self.blend(looks, P[q], True)
        return col, wt

    def round_nose(self, P):
        """Skin behind a ball of a nose on which the drawing, whose nose is never quite the modelled one's size, puts the nose's edge."""
        c, v, out = self.c, self.head['front'], np.zeros(len(P), bool)
        if not c.creature:
            return out
        L = cv2.GaussianBlur(lab(cv2.resize(v.image, (512, 512), interpolation=cv2.INTER_AREA)), (0, 0), 1)[..., 1:]
        k = v.image.shape[0] / 512
        skin = cv2.resize((v.cls == SKIN).astype(np.uint8), (512, 512), interpolation=cv2.INTER_NEAREST) > 0
        Z = np.where(v.Z[::int(k), ::int(k)][:512, :512] < 1e6, v.Z[::int(k), ::int(k)][:512, :512], np.inf)
        px = v.pixels(P) / k
        mid = np.abs(P[:, 0]) < .2 * np.ptp(c.metres(c.face[36:48])[:, 0])
        tall = (P[:, 2] < c.metres(c.face[36:48])[:, 1].max()) & (P[:, 2] > c.metres(c.face[48:60])[:, 1].max())
        if not (mid & tall).any():
            return out
        at = px[np.flatnonzero(mid & tall)[v.depth(P[mid & tall]).argmin()]].astype(int).clip(0, 511)
        nose = np.median(L[at[1] - 4:at[1] + 5, at[0] - 4:at[0] + 5].reshape(-1, 2), 0)
        own = np.median(L[skin], 0)
        if np.linalg.norm(nose - own) < 12:                            # a nose of the skin's own colour leaves no edge
            return out
        like = skin & (np.linalg.norm(L - nose, axis=2) < 1.2 * np.linalg.norm(L - own, axis=2))
        _, cc, st, _ = cv2.connectedComponentsWithStats(like.astype(np.uint8))
        j = cc[at[1], at[0]]
        if not j or st[j, 4] > .12 * skin.sum():
            return out
        ball = cv2.dilate((cc == j).astype(np.uint8), np.ones((5, 5))) > 0
        r = np.sqrt(st[j, 4] / np.pi) * k / v.scale
        q = px.astype(int).clip(0, 511)
        y, x = np.nonzero(cc == j)
        self.nose = SimpleNamespace(colour=nose, skin=own, r=r, box=[lo_hi for a, t in ((x, 0), (y, 1)) for lo_hi in
                                                           ((np.percentile(a, [1, 99]) + .5) * k - v.translation[t]) / v.scale * (1, -1)[t]])
        out = ball[q[:, 1], q[:, 0]] & (v.depth(P) > Z[at[1], at[0]] + .95 * r)
        print(f'  a nose {200 * r:.1f} cm across in its own colour; its edge kept off the skin behind it')
        return out

    def nose_ball(self):
        """How far each corner of the skin belongs to the ball of the nose, 0 to 1: cut off the face along the groove round it, the
        cheapest way round for a cut that costs little where the surface folds in."""
        n, V, T = self.nose, self.low['Skin_V'].astype(float), self.low['Skin_T']
        x0, x1, z1, z0 = n.box
        half, tall = (x1 - x0) / 2, (z1 - z0) / 2
        u, h = (V[:, 0] - (x0 + x1) / 2) / half, (V[:, 2] - (z0 + z1) / 2) / tall
        inner = np.hypot(u, h) < .6
        tip = np.percentile(V[inner, 1], 1)
        some = (np.abs(u) < 2.6) & (np.abs(h) < 2.4) & (V[:, 1] < tip + 5 * n.r)
        _, first, w = np.unique(np.round(V / .0004), axis=0, return_index=True, return_inverse=True)
        w = w.reshape(-1)
        F, at = w[T[some[T].all(1)]], V[first]
        F = F[(F[:, 0] != F[:, 1]) & (F[:, 1] != F[:, 2]) & (F[:, 2] != F[:, 0])]
        N = normals(at, F)
        N /= np.linalg.norm(N, axis=1, keepdims=True) + 1e-9
        e = np.unique(np.sort(np.concatenate([F[:, [0, 1]], F[:, [1, 2]], F[:, [2, 0]]]), axis=1), axis=0)
        d = at[e[:, 1]] - at[e[:, 0]]
        bend = ((N[e[:, 1]] - N[e[:, 0]]) * d).sum(1) / np.maximum((d * d).sum(1), 1e-12) * n.r       # below 0 in a groove
        cost = np.round(1000 * np.exp(np.clip(bend, -8, 0))).astype(np.int32) + 1
        k, out = len(at), np.zeros(len(at))
        ball = np.unique(w[inner & (V[:, 1] < tip + .8 * n.r)])
        face = np.setdiff1d(np.unique(w[some & ((np.abs(u) > 2.1) | (np.abs(h) > 1.9) | (V[:, 1] > tip + 4 * n.r))]), ball)
        big = np.int32(10 ** 8)
        a = np.concatenate([e[:, 0], e[:, 1], np.full(len(ball), k), face])
        b = np.concatenate([e[:, 1], e[:, 0], ball, np.full(len(face), k + 1)])
        g = sparse.csr_matrix((np.concatenate([cost, cost, np.full(len(ball) + len(face), big)]), (a, b)), shape=(k + 2, k + 2))
        left = g - csgraph.maximum_flow(g, k, k + 1).flow
        left.data[left.data < 0] = 0
        left.eliminate_zeros()
        out[[q for q in csgraph.breadth_first_order(left, k, return_predecessors=False) if q < k]] = 1
        rim = e[out[e[:, 0]] != out[e[:, 1]]]
        out[rim.ravel()] = 0                                   # the groove itself is the cheek's
        return V, out[w]

    def whole_nose(self, P, col, wt):
        """A nose in a colour of its own wears it right round to the cheek. The modelled one is a little wider than the drawn one,
        and what stands out beyond it would be cheek-coloured with the drawn edge across it."""
        if getattr(self, 'nose', None) is None:
            return
        n, (V, ball) = self.nose, self.nose_ball()
        if not 0 < ball.sum() < .5 * len(ball):
            return
        near = np.flatnonzero(cKDTree(V[ball > 0]).query(P, workers=CORES, distance_upper_bound=.004)[0] < .004)
        d, j = cKDTree(V).query(P[near], k=4, workers=CORES)
        w = 1 / np.maximum(d, 1e-5)
        t = np.clip(((ball[j] * w).sum(1) / w.sum(1) - .25) / .5, 0, 1)
        s, L = t.copy(), lab(col[near][None])[0]
        own = (np.linalg.norm(L[:, 1:] - n.colour, axis=1) < 7) & (t == 1)
        light = np.median(L[own, 0]) if own.any() else 0
        own = near[own & (wt[near] > .5) & (L[:, 0] > .8 * light)]
        if len(own) < 500:
            return
        own = np.random.default_rng(5).permutation(own)[:4000]
        way = n.skin - n.colour
        green = (L[:, 1:] - n.colour) @ way / (way @ way)              # 0 the nose's colour, 1 the cheek's
        hole = np.clip((.8 * light - L[:, 0]) / (.25 * light), 0, 1) * (green < .4)                             # the nostrils stay
        t *= np.clip((green - .08) / .12, 0, 1) * (1 - hole)
        # no picture sees the skin right behind it: that would be filled with the nearest colour, which is the nose's now
        ring = np.flatnonzero(cKDTree(V[ball > 0]).query(P, workers=CORES, distance_upper_bound=.7 * n.r)[0] < .7 * n.r)
        ring = ring[~np.isin(ring, near[s > 0])]
        C = lab(col[ring][None])[0][:, 1:]
        skin = ring[(wt[ring] > .3) & ((C - n.colour) @ way / (way @ way) > .6)]
        dark = ring[wt[ring] < .1]
        if len(skin) > 100 and len(dark):
            d, j = cKDTree(P[skin]).query(P[dark], k=24, workers=CORES)
            w = 1 / (d + .002) ** 2
            col[dark], wt[dark] = (col[skin[j]] * w[..., None]).sum(1) / w.sum(1, keepdims=True), .3
        i, t = near[t > 0], t[t > 0]
        for q in np.array_split(np.arange(len(i)), len(i) // 4000 + 1):        # each share already sees the one before it
            col[i[q]] = (1 - t[q, None]) * col[i[q]] + t[q, None] * soft_mean(P[i[q]], P[own], col[own], .12 * n.r)
            wt[i[q]] = np.maximum(wt[i[q]], t[q])

    def one_face(self, P, N, looks):
        """A second eye, smile or brow on the cheek: the side picture has them where the front drawing does not. What the front
        sees well it paints alone, and in front of the ears nothing but plain skin is taken from the side."""
        ahead = N @ -vp.VIEW_AXES['front'][2]
        sees = np.clip((ahead - .3) / .2, 0, 1) * np.clip(looks[0][1] / .05, 0, 1)
        eyes = self.c.metres(self.c.face[36:48])
        wide = 1.15 * np.abs(eyes[:, 0] - eyes[:, 0].mean()).max()
        face = np.abs(P[:, 0]) < (9 if self.c.creature else wide + .03 * self.c.r)
        back = np.percentile(P[face & (looks[0][1] > .02), 1], 97) + (.7 if self.c.creature else .25) * wide   # as far round as the front drawing reaches, and the temples
        for i, n in ((1, 'left'), (2, 'right')):
            v = self.head[n]
            if not hasattr(v, 'plain'):
                im, skin = cv2.resize(lab(v.image), (512, 512), interpolation=cv2.INTER_AREA), cv2.resize((v.cls == SKIN).astype(np.uint8), (512, 512), interpolation=cv2.INTER_NEAREST)
                own = np.stack([ndimage.generic_filter(np.where(skin[::4, ::4] > 0, im[::4, ::4, k], np.nan), np.nanmedian, size=23) for k in range(3)], -1)
                own = cv2.resize(np.nan_to_num(own).astype(np.float32), (512, 512))
                odd = (np.linalg.norm((im - own) * [.7, 1, 1], axis=2) > 7) & (skin > 0)
                odd = cv2.morphologyEx(odd.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3)))
                far = cv2.distanceTransform(1 - cv2.dilate(odd, np.ones((7, 7))), cv2.DIST_L2, 5)
                v.plain = np.clip(far / 10, 0, 1)
            px = (v.pixels(P) * 512 / v.image.shape[0]).astype(int).clip(0, 511)
            q = np.where(face, v.plain[px[:, 1], px[:, 0]], 1)
            q = (q + (1 - q) * np.clip((P[:, 1] - back) / .02, 0, 1)) * (1 - sees)        # no line where the temples begin
            looks[i] = (looks[i][0], looks[i][1] * q, *looks[i][2:])

    def lips(self, P, col, wt, i, tone=.25):
        """The lips' own colour, the drawn line down in the crease where they touch, and wet dark red behind it."""
        z = np.load(self.c.f('face/openings.npz'))
        v, line, r = self.head['front'], z['mouth_line'] * 2, float(z['lip_radius'])
        at = np.stack([np.interp(np.linspace(.1, .9, 200), np.linspace(0, 1, len(line)), line[:, q]) for q in (0, 1)], 1)
        near = (at[:, None] + [[0, q] for q in range(-8, 9)]).astype(int).clip(0, v.image.shape[0] - 1)
        C = v.image[near[..., 1], near[..., 0]]                         # the darkest across the drawn line, all along it
        dark = np.median(C[np.arange(len(C)), C.sum(2).argmin(1)], 0)
        i = i[cKDTree(z['lips']).query(P[i], workers=CORES, distance_upper_bound=.06)[0] < .06]
        inside, g = self.in_the_mouth(P[i])
        wet = .35 * dark + .65 * np.array([.34, .10, .11])
        soft = lambda x: x * x * (3 - 2 * x)  # noqa: E731
        # the drawings differ in where the line runs and shade its edges: the lips take the clean skin's colour from round them
        ring = np.flatnonzero((g > 3.6) & (g < 6) & ~inside & (wt[i] > 0))
        if len(ring):
            light = col[i[ring]].sum(1)
            ring = ring[light > np.percentile(light, 40)]               # no dimple, no shade under the nose
            ring = ring[np.linspace(0, len(ring) - 1, min(len(ring), 6000)).astype(int)]
            q = np.flatnonzero(g < 3.6)
            d2, j = cKDTree(P[i[ring]]).query(P[i[q]], 60, workers=CORES)
            w = np.exp(-(d2 - d2[:, :1]) / r)
            k = soft(np.clip((3.6 - g[q]) / .8, 0, 1))[:, None]
            col[i[q]] = (1 - k) * col[i[q]] + k * (np.einsum('nk,nkc->nc', w, col[i[ring]][j]) / w.sum(1, keepdims=True))
            wt[i[q]] = np.maximum(wt[i[q]], k[:, 0])
        k = tone * soft(np.clip((3.2 - g) / 2, 0, 1))[:, None]
        lip = col[i] * [.92, .80, .78]                                   # a little blood under whatever colour the skin has
        out = (1 - k) * col[i] + k * lip
        k = soft(np.clip((.6 - g) / .4, 0, 1))[:, None]
        out = (1 - k) * out + k * (.6 * dark + .4 * wet)
        k = np.where(inside, soft(np.clip(g / 1.5, 0, 1)), 0)[:, None]
        out = np.where(inside[:, None], (1 - k) * (.6 * dark + .4 * wet) + k * wet, out)
        col[i], wt[i] = out, np.where(inside | (g < .6), 1, wt[i])
        self.wet = i[inside | (g < .6)]

    def in_the_mouth(self, P):
        """Which points are on the mouth's lining, not on the lip in front of it; and how far each is from where the lips
        touch, in lip thicknesses."""
        z = np.load(self.c.f('face/openings.npz'))
        V, T = self.pieces['talk_V'].astype(float), self.pieces['talk_T']
        inner = z['lining'][T].any(1)
        tree = [cKDTree(all_over(V, t, np.ones(len(V)))[0]) for t in (T[inner], T[~inner])]
        d = tree[0].query(P, workers=CORES, distance_upper_bound=.003)[0]
        on, near = np.zeros(len(P), bool), np.flatnonzero(d < .003)     # most of the skin is nowhere near it
        on[near] = d[near] < tree[1].query(P[near], workers=CORES)[0]
        return on, cKDTree(z['lips']).query(P, workers=CORES)[0] / float(z['lip_radius'])

    def by_the_lips(self, P, near=3., far=5.):
        """1 on the lips of a mouth that opens and on what lies behind them, 0 on the rest of the face."""
        z = np.load(self.c.f('face/openings.npz'))
        g = cKDTree(z['lips']).query(P, workers=CORES)[0] / float(z['lip_radius'])
        inside = cKDTree(self.pieces['talk_V'][z['lining']]).query(P, workers=CORES, distance_upper_bound=.004)[0] < .004
        return np.where(inside, 1, np.clip((far - g) / (far - near), 0, 1))

    def openings(self, P, part, looks):
        """A face that talks has real eyes and a loose tusk: the drawing of them is not painted on the skin round them."""
        if 'talk_V' not in self.pieces:
            return
        z = np.load(self.c.f('face/openings.npz'))
        px = (self.head['front'].pixels(P) / 2).astype(int).clip(0, 1023)
        tusk = np.array([x.startswith('tusk') for x in self.part_names['Skin']])[part]
        hide = (z['eyes'][px[:, 1], px[:, 0]] > 0) | (z['corners'][px[:, 1], px[:, 0]] > 0) & ~tusk | ((z['tusks'][px[:, 1], px[:, 0]] > 0) & ~tusk)
        V, w = all_over(z['lids_V'], self.pieces['talk_T'], z['lids'])                     # nor the brow and its shade on a lid folded in under it
        d, j = cKDTree(V).query(P, workers=CORES, distance_upper_bound=.004)
        lid = np.where(np.isfinite(d), np.r_[w, 0][j], 0) * ~tusk
        ivory = cv2.erode(z['tusk'], np.ones((5, 5)))[px[:, 1], px[:, 0]] > 0
        w = np.where(tusk, ivory, ~hide) * np.clip((.45 - lid) / .3, 0, 1)
        if 'lid_room' in self.pieces:                          # lids of its own: only the skin's edge round the ball turns into theirs, softly
            lid, w = self.eye_edge(P) * ~tusk, np.where(tusk, ivory, ~hide)
        self.tusk, self.lid = tusk, lid
        for i, q in enumerate(looks):
            looks[i] = (q[0], q[1] * w, *q[2:])

    def eye_edge(self, P, close=.004, far=.013, rise=True):
        """1 on the skin's edge against a cartoon's eyeball, 0 where it has risen to the face, the brow or the nose."""
        d, _ = cKDTree(self.pieces['lid_rims']).query(P, workers=CORES, distance_upper_bound=far)
        if rise:
            d = np.maximum(d, np.min([np.abs(np.linalg.norm(P - b[:3], axis=1) - b[3]) for b in self.pieces['balls']], 0))
        k = np.clip((far - d) / (far - close), 0, 1)
        return k * k * (3 - 2 * k)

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
        tex[ok] = self.nearest(P, N, C, keep[ok], tex[ok])
        if M == 'Hair':
            tex[ok] = no_glint(P, tex[ok], keep[ok])
        if self.kind is not None:
            tex[ok] = self.as_drawn(P, tex[ok], keep[ok])
            q = np.flatnonzero(self.plain)
            for k in np.unique(self.kind[q]):                      # the inside of a flap: plain cloth, not its edging drawn out
                seen = (self.kind == k) & (self.drawn[1] > .3)
                if seen.sum() > 1000:
                    i = q[self.kind[q] == k]
                    whole = tex[ok]
                    whole[i] = np.median(self.drawn[0][seen], 0)
                    tex[ok] = whole
        self.grain(tex, keep, ok, pos)
        gap, at = materials.beyond(ok, 24)
        tex = np.clip(tex, 0, 1)
        edge = tex.reshape(-1, 3)[at]
        tex[~ok] = tex[ok].mean(0)
        tex.reshape(-1, 3)[gap] = edge
        cv2.imwrite(self.c.f(f'tex/{M}_C.png'), (tex[..., ::-1] * 255).round().astype(np.uint8))

    def as_drawn(self, P, col, keep):
        """No garment leaves the range of colours the drawing shows for it: a back picture's apron strings may not be a
        brighter green, nor a fold that no picture sees a grey."""
        first, w = self.drawn
        L, spread = lab(col[None])[0], []
        low = lab(self.broad(P, col, np.ones(len(P), np.float32), False, self.kind)[0][None])[0]
        for k in np.unique(self.kind):
            here, there = self.kind == k, (self.kind == k) & (w > .3)
            if k in self.metal or there.sum() < 3000:
                continue
            seen = lab(self.broad(P[there], first[there], w[there], False, self.kind[there])[0][None])[0]
            lo, hi = np.percentile(seen, [4, 96], axis=0)
            d = np.clip(low[here], lo, hi) - low[here]
            L[here] += d
            unseen = here & (keep < .5)
            lo, hi = np.percentile(lab(first[there][None])[0], [2, 98], axis=0)
            L[unseen] = np.clip(L[unseen], lo, hi)
            spread.append([int(k), round(float((np.abs(d).max(1) > 4).mean()) * 100)])
        print('  brought back to the drawing, % of each garment', spread)
        return cv2.cvtColor(L[None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)

    def nearest(self, P, N, C, keep, tex):
        """A fold no picture sees takes the colour of the cloth or skin next to it, not of the dark inside it hangs on to."""
        seen, need = np.flatnonzero(keep >= 1), np.flatnonzero(keep < 1)
        if self.kind is not None:
            seen = seen[~np.isin(self.kind[seen], self.metal)]
        if self.kind is None and len(self.wet):                # a mouth's dark lining lies close under the jaw, and is no skin
            seen = np.setdiff1d(seen, self.wet)
        if len(seen) < 100 or not len(need):
            return tex
        if self.calm and self.kind is None:                    # nor of a brow or a painted line it happens to lie beside
            s = np.random.default_rng(2).permutation(seen)[:60000]
            L = lab(C[s][None])[0]
            _, j = cKDTree(P[s]).query(P[s], k=min(400, len(s)), workers=CORES)
            plain = np.linalg.norm(L - np.median(L[j], 1), axis=1) < 9
            _, j = cKDTree(P[s]).query(P[seen], workers=CORES)
            seen = seen[plain[j] & (np.linalg.norm(lab(C[seen][None])[0] - L[j], axis=1) < 9)]
        s = np.random.default_rng(0).permutation(seen)[:200000 if self.calm and self.kind is None else 1500000]
        kind = np.zeros(len(P)) if self.kind is None else self.kind
        key = lambda i: np.c_[P[i], N[i] * .004, kind[i] * 1.]  # noqa: E731
        calm = self.calm and self.kind is None
        tree, near, t = cKDTree(key(s)), np.zeros((len(need), 3), np.float32), np.zeros((len(need), 1), np.float32)
        every, back = need, None
        few = s[:40000]; wide, thin = cKDTree(key(few)), cKDTree(key(s[:300000]))  # noqa: E702
        far = calm or self.kind is not None                    # what lies between takes the fill, which knows nothing of garments
        if calm:                                               # plain skin changes slowly: one answer for each little cell
            _, first, back = np.unique(np.c_[np.round(P[need] / .0008), np.round(N[need] * 1.5)].astype(np.int32), axis=0, return_index=True, return_inverse=True)
            need, back = need[first], back.reshape(-1)
            near, t = near[:len(need)], t[:len(need)]
        for i in range(0, len(need), 400000):                  # in slices: millions of texels at once do not fit every computer
            part = slice(i, i + 400000)
            Q, reach = key(need[part]), .08 if far else .03
            one, _ = shared(thin, Q, 1, reach)                 # from far off a fifth of the points tell the distance as well, and much sooner
            close = np.flatnonzero((one < .022) | ~np.isfinite(one))
            if len(close):
                one[close] = shared(tree, Q[close], 1, reach)[0]
            t[part, 0] = np.exp(-(np.minimum(one, 1) / (.05 if far else .010)) ** 2) * np.isfinite(one)
            wanted = np.isfinite(one)
            if self.kind is not None:                          # further from it: a soft mix of what lies round about, not one spot drawn out into a patch
                away = np.flatnonzero(wanted & (one > .004))
                m = np.zeros(len(Q))
                if len(away):
                    e, j = shared(wide, Q[away], min(60, len(few)))
                    g = 1 / (e + .004) ** 2 * (kind[few[j]] == kind[need[part][away]][:, None])
                    m[away] = np.clip((one[away] - .004) / .012, 0, 1) * (g.sum(1) > 0)
                    near[part.start + away] = (C[few[j]] * g[..., None]).sum(1) / np.maximum(g.sum(1), 1e-9)[:, None]
                wanted &= m < 1                                # most are so far off that the soft mix is all they get
            w = np.flatnonzero(wanted)
            if len(w):
                d, j = shared(tree, Q[w], 12, reach)
                g = np.where(np.isfinite(d), 1 / (d + 2e-4), 0)
                mean = (C[s[np.minimum(j, len(s) - 1)]] * g[..., None]).sum(1) / np.maximum(g.sum(1), 1e-9)[:, None]
                near[part.start + w] = mean if self.kind is None else mean + m[w][:, None] * (near[part.start + w] - mean)
        if back is not None:
            need, near, t = every, near[back], t[back]
        k = keep[need][:, None]
        fill = (tex[need] - k * C[need]) / np.maximum(1 - k, 1e-3)
        out = tex.copy()
        out[need] = k * C[need] + (1 - k) * (t * near + (1 - t) * fill)
        return out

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
    p.add_argument('--only', choices=MATERIALS, help='one of the three; build.py paints them side by side')
    p.add_argument('--surfaces-only', action='store_true', help='keep the colours already painted; only make the materials again')
    p.add_argument('--carry', metavar='FINISHED', help='then lay the skin of this finished folder over the new one (carry.py)')
    a = p.parse_args()
    painter = Painter(Character(a.character), a.size)
    todo = [a.only] if a.only else MATERIALS
    if not a.surfaces_only:
        for m in todo:
            painter.paint(m)
    materials.run(painter, todo)
    if a.carry:
        import carry
        carry.carry(painter, a.carry)
