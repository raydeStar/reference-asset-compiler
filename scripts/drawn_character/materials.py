"""Real surfaces for the painted character: what is linen, canvas, denim, leather or metal, and skin that is not plastic.

Run by paint.py after the colours. The character file's `materials` says what each thing worn is made of; the colour-coded
pictures (body/map-*.png) say where it is. Each surface gets its own weave or grain in the normal map and its own sheen in the
roughness map. Skin loses the highlights painted into it, so the only shine is the light's own, and gains pores, softer lips,
drier cheeks and wet eyes. Writes tex/final/<Skin|Hair|Outfit>_{C,N,ORM}.jpg; ORM is glTF's: occlusion, roughness, metal.
"""
import copy

import cv2
import numpy as np
from common import CORES, SURFACES, coarse, normals, texels, zbuf
from numba import njit, prange
from scipy import ndimage
from scipy.spatial import cKDTree

from reference_asset_compiler import view_projection as vp

N_TILE = 1024


def blurred(z, s):
    return ndimage.gaussian_filter(z, s, mode='wrap')


def tile(kind, threads=32, seed=3):
    """One seamless square of a surface, heights 0 to 1, `threads` pitches across."""
    n, rng = N_TILE, np.random.default_rng(seed)
    b, a = np.mgrid[:n, :n].astype(np.float32) * threads / n
    slub = blurred(rng.standard_normal((n, n)), n / threads * .8)
    slub /= slub.std()
    if kind in ('plain', 'twill'):
        k = 2 if kind == 'plain' else 4                               # how many threads one passes over and under
        a2, b2 = a + .06 * slub, b + .06 * slub.T
        i, j = np.floor(a2), np.floor(b2)
        prof = lambda t: np.sqrt(np.clip(1 - (2 * (t % 1) - 1) ** 2, 0, 1))  # noqa: E731
        warp = prof(a2) * (.62 + .38 * np.cos(2 * np.pi * (b2 - .5 + i) / k))
        weft = prof(b2) * (.62 + .38 * np.cos(2 * np.pi * (a2 - .5 - j) / k + (np.pi if k == 2 else np.pi)))
        z = np.maximum(warp, weft) * (1 + .10 * slub)
    elif kind == 'knit':
        z = np.abs(np.sin(np.pi * a)) ** .6 * (.6 + .4 * np.sin(2 * np.pi * b + 2.2 * np.abs(((a % 1) - .5) * 2)))
    elif kind in ('grain', 'pores'):
        m = threads * threads
        p = rng.random((m, 2)) * n
        q = np.concatenate([p + [dx * n, dy * n] for dx in (-1, 0, 1) for dy in (-1, 0, 1)])
        y, x = np.mgrid[:n, :n]
        d, _ = cKDTree(q).query(np.stack([x.ravel(), y.ravel()], 1), k=2, workers=CORES)
        cell = n / threads
        if kind == 'grain':                                           # pebbles with creases between
            z = np.clip((d[:, 1] - d[:, 0]) / cell / .35, 0, 1).reshape(n, n) ** .7 * (1 + .12 * slub)
        else:                                                         # pits, with faint creases joining them
            z = 1 - .8 * np.exp(-(d[:, 0] / cell / .20) ** 2).reshape(n, n) - .25 * (1 - np.clip((d[:, 1] - d[:, 0]) / cell / .25, 0, 1)).reshape(n, n)
        z = blurred(z, n / threads * .04)
    else:
        z = blurred(rng.standard_normal((n, n)), 1.2) * .5 / .24 + slub * .3
    lo, hi = np.percentile(z, [1, 99])
    return np.clip((z - lo) / (hi - lo), 0, 1).astype(np.float32)


def lay(kind, pitch_mm, P, N, texel, turn=None, threads=32):
    """The tile laid over the surface from three sides, fading between them where the surface turns. Heights 0 to 1."""
    t = tile(kind, threads)
    size = threads * pitch_mm / 1000
    fine = np.median(texel) / size * N_TILE                            # no finer than a texel can show
    if fine > 1.5:
        t = blurred(t, fine * .4)
    w = np.abs(N) ** 6
    w /= w.sum(1, keepdims=True)
    out = np.zeros(len(P), np.float32)
    X = P if turn is None else turn
    for k, (i, j) in enumerate(((1, 2), (0, 2), (0, 1))):
        q = np.flatnonzero(w[:, k] > .02)
        for s in np.array_split(q, len(q) // 30000 + 1):
            u, v = (X[s, i] / size % 1 * N_TILE).astype(np.float32), (X[s, j] / size % 1 * N_TILE).astype(np.float32)
            out[s] += w[s, k] * cv2.remap(t, u[None], v[None], cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)[0]
    return out


@njit(parallel=True, cache=True)
def _seen(P, N, ax, up, d, Z, s, o, n, tol, acc, tot):
    for i in prange(len(P)):
        cos = -(N[i, 0] * d[0] + N[i, 1] * d[1] + N[i, 2] * d[2])
        if cos <= 0.05:
            continue
        x = int((P[i, 0] * ax[0] + P[i, 1] * ax[1] + P[i, 2] * ax[2]) * s + o[0])
        y = int((P[i, 0] * up[0] + P[i, 1] * up[1] + P[i, 2] * up[2]) * s + o[1])
        tot[i] += cos
        if 0 <= x < n and 0 <= y < n and P[i, 0] * d[0] + P[i, 1] * d[1] + P[i, 2] * d[2] < Z[y, x] + tol:
            acc[i] += cos


def open_sky(V, T, P, N, rays=72, n=1400):
    """How much of the sky each point sees, 0 to 1: folds, the neck inside a collar, the crook of an arm."""
    acc, tot = np.zeros(len(P), np.float32), np.full(len(P), 1e-6, np.float32)
    k = np.arange(rays) + .5
    z, a = 1 - 2 * k / rays, np.pi * (1 + 5 ** .5) * k
    P, N = P.astype(np.float32), N.astype(np.float32)
    for d in np.stack([np.sqrt(1 - z * z) * np.cos(a), np.sqrt(1 - z * z) * np.sin(a), z], 1):
        ax = np.cross(d, [0, 0, 1.] if abs(d[2]) < .9 else [1., 0, 0])
        ax /= np.linalg.norm(ax)
        up = np.cross(ax, d)
        q = np.stack([V @ ax, V @ up], 1)
        s = (n - 8) / np.ptp(q, 0).max()
        o = 4 - q.min(0) * s
        Z = zbuf(q * s + o - .5, V @ d, T, n, n)
        _seen(P, N, ax.astype(np.float32), up.astype(np.float32), d.astype(np.float32), Z.astype(np.float32), s, o, n, .004, acc, tot)
    return acc / tot


def beyond(ok, reach):
    """The gap texels within `reach` of an island, and the island texel nearest to each, as flat indices."""
    d, lab = cv2.distanceTransformWithLabels((~ok).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    gap, own = np.flatnonzero((d > 0) & (d < reach)), np.flatnonzero(ok)
    first = np.zeros(int(lab.max()) + 1, np.int64)
    first[lab.ravel()[own]] = own
    return gap, first[lab.ravel()[gap]]


class Sheet:
    """One material's texels: where each lies on the character, and how big it is."""
    def __init__(self, painter, M, n):
        low = painter.low
        V, T, self.n, self.M = low[M + '_V'].astype(float), low[M + '_T'], n, M
        uv = low[M + '_uv'].reshape(-1, 3, 2)
        q = uv.reshape(-1, 2) * [n, -n] + [0, n] - .5
        tri, bc = texels(q, np.arange(len(q), dtype=np.int32).reshape(-1, 3), n)
        self.ok = tri >= 0
        self.tri = tri
        t, w = tri[self.ok], bc[self.ok]
        self.P = np.einsum('nk,nkj->nj', w, V[T[t]].astype(np.float32))
        N = np.einsum('nk,nkj->nj', w, normals(V, T).astype(np.float32)[T[t]])
        self.N = N / (np.linalg.norm(N, axis=1, keepdims=True) + 1e-9)
        e = V[T[:, 1:]] - V[T[:, :1]]
        a3 = np.linalg.norm(np.cross(e[:, 0], e[:, 1]), axis=1)
        d = uv[:, 1:] - uv[:, :1]
        a2 = np.abs(d[:, 0, 0] * d[:, 1, 1] - d[:, 0, 1] * d[:, 1, 0])
        self.texel = np.clip(np.sqrt(a3 / np.maximum(a2, 1e-14)) / n, 1e-5, .003).astype(np.float32)[t]     # metres
        self.part = low[M + '_part'][t]

    def full(self, x, fill=0.):
        z = np.full((self.n, self.n) + x.shape[1:], fill, np.float32)
        z[self.ok] = x
        return z

    def soft(self, z, s):
        """Blur that does not pull in what lies outside the islands."""
        m = self.ok.astype(np.float32)
        return cv2.GaussianBlur(z * (m if z.ndim == 2 else m[..., None]), (0, 0), s) / np.maximum(cv2.GaussianBlur(m, (0, 0), s), 1e-3)[(...,) + (None,) * (z.ndim - 2)]

    def slopes(self, h):
        """Heights in metres -> how the normal map leans, texture x and y."""
        z = self.full(h)
        ok, out = self.ok, []
        for ax, sg in ((1, -1), (0, 1)):
            f = (np.roll(z, -1, ax) - np.roll(z, 1, ax)) * .5
            f[~(np.roll(ok, -1, ax) & np.roll(ok, 1, ax) & ok)] = 0
            out.append(sg * f[ok] / self.texel)
        return np.stack(out, 1)

    def save(self, name, rgb):
        """0 to 1 colours for the islands, their edges run out into the gaps."""
        if not hasattr(self, 'rim'):
            self.rim = beyond(self.ok, 13)
        gap, at = self.rim
        z = self.full(np.clip(rgb, 0, 1))
        edge = z.reshape(-1, z.shape[-1])[at]
        z[~self.ok] = rgb.mean(0)
        z.reshape(-1, z.shape[-1])[gap] = edge
        cv2.imwrite(name, (z[..., ::-1] * 255 + .5).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 95 if name.endswith('_N.jpg') else 92])


def enlarged(z, small, big):
    """A coarse sheet's values at the texels of a fine one. A strip too thin for the coarse sheet falls between its texels
    and would be left at 0, a black slash on the model: it takes the value of the nearest point on the body."""
    size, m = (big.n, big.n), small.ok.astype(np.float32)
    share = cv2.resize(m, size, interpolation=cv2.INTER_LINEAR)[big.ok]
    out = cv2.resize(z * m, size, interpolation=cv2.INTER_LINEAR)[big.ok] / np.maximum(share, 1e-3)
    lost = share < .25
    if lost.any():
        # same side of the surface: a fold's other face is as near, and may be in the dark
        d, j = cKDTree(np.c_[small.P, small.N * .01]).query(np.c_[big.P[lost], big.N[lost] * .01], k=4, workers=CORES)
        w = 1 / np.maximum(d, 1e-4)
        out[lost] = (z[small.ok][j] * w).sum(1) / w.sum(1)
    return np.clip(out, 0, 1)


def picture(name, sheet):
    z = cv2.imread(name).astype(np.float32)[..., ::-1] / 255
    if len(z) != sheet.n:
        z = cv2.resize(z, (sheet.n, sheet.n), interpolation=cv2.INTER_CUBIC).clip(0, 1)
    return z


def lightness(rgb):
    return cv2.cvtColor(rgb.astype(np.float32), cv2.COLOR_RGB2LAB)[..., 0]


def add_relief(sheet, base, slopes):
    """The baked normal map with finer relief leaning on it."""
    n = base[sheet.ok] * 2 - 1
    n[:, :2] = n[:, :2] / np.maximum(n[:, 2:], .2) + slopes
    n[:, 2] = 1
    return n / np.linalg.norm(n, axis=1, keepdims=True) * .5 + .5


def beside(P, votes, reach=.02):
    """The garment the drawing shows right beside each point, -1 where it shows nothing near. In a crease it cannot see into, a
    side picture's braces, never quite where the drawing's are, would come out as a second, thinner pair."""
    sure = np.flatnonzero(votes.max(1) > .15)
    out = np.full(len(P), -1)
    if len(sure) < 100:
        return out
    s = np.random.default_rng(4).permutation(sure)[:200000]
    d, j = cKDTree(P[s]).query(P, workers=CORES, distance_upper_bound=reach)
    near = np.isfinite(d)
    out[near] = votes[s[j[near]]].argmax(1)
    return out


def over_the_shoulder(P, N, votes, ahead, shoulder, spill=.005):
    """The garments' votes, put right on top of the shoulders. Only the side pictures see there, and a brace as thin as a finger
    lies all over the gentle slope. But what goes over a shoulder goes from front to back: it is no wider there than the
    pictures from ahead and behind (`ahead`: their votes) show it."""
    out, on, m = votes.copy(), P[:, 2] > shoulder - .08, votes.argmax(1)
    sure = np.flatnonzero((ahead.max(1) > .25) & on)
    top = np.flatnonzero((P[:, 2] > shoulder - .02) & (N[:, 2] > .3) & (ahead.max(1) < .25) & (votes.max(1) > 0))
    if len(sure) < 100 or not len(top):
        return out
    sure = np.random.default_rng(5).permutation(sure)[:200000]
    k = ahead[sure].argmax(1)
    share = np.bincount(k, minlength=votes.shape[1]) / len(sure)       # a sliver of belt up here is a misread shadow
    flat = [1, .05, .05]
    far = np.full((len(top), votes.shape[1]), np.inf)
    for q in np.flatnonzero(share > .03):
        far[:, q] = cKDTree(P[sure[k == q]] * flat).query(P[top] * flat, workers=CORES)[0]
    wrong = far[np.arange(len(top)), m[top]] > spill
    q = top[wrong]
    out[q] = 0
    out[q, far[wrong].argmin(1)] = np.maximum(votes[q].max(1), .03)
    return out


def on_an_arm(c, P):
    """Points of a forearm or a hand, seen from the front: the arms stand clear of the body there."""
    out = np.zeros(len(P), bool)
    for s, sd in (('l', 1), ('r', -1)):
        el, wr = c.joint(f'{s}_elbow'), c.joint(f'{s}_wrist')
        a, b = el - .35 * (wr - el), wr + .8 * (wr - el)
        t = np.clip((P[:, [0, 2]] - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
        out |= (np.linalg.norm(P[:, [0, 2]] - a - t[:, None] * (b - a), axis=1) < .32 * np.linalg.norm(wr - el)) & (P[:, 0] * sd > .75 * abs(el[0]))
    return out


def arm_wear(c, names):
    """Which garments are worn on a forearm and nowhere else, by the front picture: a bracer, a glove."""
    k = cv2.imread(c.f('body/map-front.png'), 0)
    out = np.zeros(len(names), bool)
    for m in range(len(names)):
        y, x = np.nonzero(k == m + 1) if k is not None else ([], [])
        if len(y) > 200:
            at = c.metres(np.c_[x, y].astype(float))
            out[m] = on_an_arm(c, np.c_[at[:, 0], 0 * at[:, 0], at[:, 1]]).mean() > .85
    return out


def by_the_creases(painter, P, N, kind, sure, side, names, rounds=1000):
    """Where only a side picture sees the cloth it says about what is worn there, but not where it ends: a side drawing's hem never
    hangs at the model's. There each garment runs on over the surface from where the front and the back show it, up to a crease."""
    from pieces import folds
    V, T = painter.pieces['outfit_V'].astype(float), painter.pieces['outfit_T']
    vv, vt = coarse(V, T, .003)
    M = folds(vv, vt).astype(np.float32)
    n = len(names)
    know = np.flatnonzero((sure > .25) & (kind >= 0))
    d, j = cKDTree(P[know]).query(vv, workers=CORES)
    near = d < .004
    X0 = np.zeros((len(vv), n), np.float32)
    X0[near, kind[know[j[near]]]] = 1
    say = np.flatnonzero(side.max(1) > .02)
    d, j = cKDTree(P[say]).query(vv, workers=CORES)
    hint = ~near & (d < .004)
    X0[hint, side[say[j[hint]]].argmax(1)] = 1
    # nothing sees behind a hanging arm: above the hips what is worn runs level round the body, a belt above all
    blind = np.flatnonzero(~near & ~hint & (vv[:, 2] > painter.c.joint('l_hip')[1] + .02))
    level = [1, 1, 6]
    X0[blind, kind[know[cKDTree(P[know] * level).query(vv[blind] * level, workers=CORES)[1]]]] = 1
    keep = np.where(near, .3, np.where(hint, .0003, 0)).astype(np.float32)[:, None]
    keep[blind] = .01
    X = X0 * near[:, None]
    for _ in range(rounds):
        X = (1 - keep) * (M @ X) + keep * X0
    q = np.flatnonzero(sure <= .25)
    d, j = cKDTree(vv).query(P[q], k=6, workers=CORES)                  # between the points, or the border comes out in steps
    near = np.einsum('ijk,ij->ik', X[j], np.exp(-(d / .003) ** 2))
    ok = near.max(1) > 0
    out = kind.copy()
    out[q[ok]] = near[ok].argmax(1)
    return out


def outline(painter, g, P, N, arm):
    """The points inside an outline `g` drawn on one picture, whatever lies before them; with their pixels, depth and how squarely they face it."""
    v = painter.body[g['in']]
    k = v.image.shape[0] / cv2.imread(painter.c.f(f"body/map-{g['in']}.png"), 0).shape[0]
    px, d, cos = v.pixels(P) / k, v.depth(P), N @ -vp.VIEW_AXES[g['in']][2]
    (x0, y0), (x1, y1) = np.min(g['points'], 0), np.max(g['points'], 0)
    i = np.flatnonzero((px > [x0, y0]).all(1) & (px < [x1, y1]).all(1) & (~arm | bool(g.get('arm'))) & (d < (np.inf if g.get('behind') else -g.get('out', 0))) & (d > -g.get('to', np.inf)))
    shape = np.zeros((int(y1 - y0) * 4 + 5, int(x1 - x0) * 4 + 5), np.uint8)
    cv2.fillPoly(shape, [np.round((np.array(g['points'], float) - [x0, y0]) * 4).astype(np.int32)], 1)
    at = ((px[i] - [x0, y0]) * 4).astype(int)
    i = i[(shape[at[:, 1], at[:, 0]] > 0) & (cos[i] > g.get('face', -2))]
    if g.get('inside'):                                                # and inside this outline on another picture too
        i = np.intersect1d(i, outline(painter, {'arm': True, **g['inside']}, P, N, arm)[0])
    return i, px, d, cos, k


def outlined(painter, g, P, N, arm):
    """The points of the near side inside an outline, for the setting `again`."""
    i, _, _, cos, _ = outline(painter, g, P, N, arm)
    return i[cos[i] > 0]


def said(painter, P, N, kind, names):
    """What the setting `worn` says is worn where no picture sees: on a hip behind the hanging arm, on the inside of a flap (`away`; a number
    takes its rim in too), on the leg close `behind` it. `out`: only what stands
    out so many metres from the middle, `to`: only what stands out no further than that.
    `arm`: a forearm's garments too, else left alone, for the coat close behind a cuff. A `plain` place that is `whole` counts too.
    Returns the garments, and which points take the garment's plain colour."""
    c, kind, plain = painter.c, kind.copy(), np.zeros(len(P), bool)
    arm = on_an_arm(c, P)
    for g in [*(c.opt('worn', None) or []), *(q for q in c.opt('plain', None) or [] if q.get('whole'))]:
        v, m = painter.body[g['in']], [i for i, k in enumerate(names) if g['what'] in k]
        if len(m) != 1:
            raise SystemExit(f"WORN or PLAIN: \"{g['what']}\" fits {len(m)} of the materials, not one.")
        i, px, d, cos, k = outline(painter, g, P, N, arm)
        if g.get('away') or g.get('behind'):                           # the back of the sheet that picture sees, or what is close behind it
            y, x = (px[i, ::-1] * k).astype(int).T
            deep, turned = d[i] - v.Z[y, x], -.2 if g.get('away') is True else g.get('away')
            i = i[(cos[i] < turned) & (deep < .025)] if g.get('away') else i[(cos[i] > 0) & (deep >= .025) & (deep < .12)]
        else:
            i = i[cos[i] > 0]
        kind[i], plain[i] = m[0], bool(g.get('away'))
    return kind, plain


def worn(painter, sheet):
    """Which of the character file's materials each texel of the outfit is; -1 where nothing says."""
    c = painter.c
    names = list(c.spec.get('materials') or {})
    if not names:
        return names, np.full(len(sheet.P), -1)
    votes, front = np.zeros((len(sheet.P), len(names)), np.float32), None
    ahead = votes.copy()
    for n, v in painter.body.items():
        f = c.work / f'body/map-{n}.png'
        flip = n == 'right' and not f.exists()
        k = cv2.imread(str(c.work / 'body/map-left.png' if flip else f), 0)
        if k is None:
            continue
        k = k[:, ::-1] if flip else k
        v = copy.copy(v)
        v.cls, v.soft_by = np.full(v.image.shape[:2], 3, np.uint8), {}
        _, w = painter.look(v, sheet.P, sheet.N, (3,), tol=.006)
        px = v.pixels(sheet.P) * [k.shape[1] / v.image.shape[1], k.shape[0] / v.image.shape[0]]
        i = np.flatnonzero(w > 0)
        for m, x in enumerate(names):                                  # skin and backdrop do not vote
            mine = k == m + 1
            if SURFACES[c.spec['materials'][x]][4]:                    # paint.one_button says which picture has the button
                if not hasattr(v, 'metal'):
                    continue
                mine = (cv2.resize(v.metal, k.shape[::-1], interpolation=cv2.INTER_NEAREST) == m + 1)
            share = cv2.GaussianBlur(mine.astype(np.float32), (0, 0), .8)
            good = w[i] * (w[i] > .25) if SURFACES[c.spec['materials'][x]][4] else w[i]        # nor one on a fold facing away
            good = good * (4 if n == 'front' else 1)                   # the drawing has the last word on where a garment ends
            add = good * np.concatenate([cv2.remap(share, a[:, :1], a[:, 1:], cv2.INTER_LINEAR)[:, 0]
                                                  for a in np.array_split((px[i] - .5).astype(np.float32), len(i) // 30000 + 1)])
            if front is not None and not SURFACES[c.spec['materials'][x]][4]:
                add = add * np.where((front[i] >= 0) & (front[i] != m), 0, 1)
            votes[i, m] += add
            if n in ('front', 'back'):
                ahead[i, m] += add
        if n == 'front':
            front = np.where(sheet.N[:, 2] < .4, beside(sheet.P, votes), -1)       # over the shoulder the side sees best
    votes = over_the_shoulder(sheet.P, sheet.N, votes, ahead, np.mean([c.joint(f'{s}_shoulder')[1] for s in 'lr']))
    exact, solid = c.opt('maps', 'redrawn') == 'exact', np.array([not SURFACES[c.spec['materials'][k]][4] for k in names])
    if exact:
        arm, own = on_an_arm(c, sheet.P), arm_wear(c, names)
        if own.any():                                                  # a side picture's arm hangs before another bit of the hip than the model's
            votes[np.ix_(~arm, own)] = 0
            votes[np.ix_(arm, ~own & solid)] = 0
            ahead[np.ix_(~arm, own)] = ahead[np.ix_(arm, ~own & solid)] = 0
    got = votes.max(1) > .02
    kind = np.where(got, votes.argmax(1), -1)
    if got.any() and not got.all():
        rng = np.random.default_rng(0)
        s = rng.permutation(np.flatnonzero(got))[:300000]
        solid = np.array([not SURFACES[c.spec['materials'][k]][4] for k in names])
        s = s[solid[kind[s]]]                                          # an unseen patch is never a button
        _, j = cKDTree(np.c_[sheet.P[s], sheet.N[s] * .01]).query(np.c_[sheet.P[~got], sheet.N[~got] * .01], workers=CORES)
        kind[~got] = kind[s[j]]
    if exact:
        shiny = np.isin(kind, np.flatnonzero(~solid))
        put = by_the_creases(painter, sheet.P, sheet.N, np.where(shiny, -1, kind), np.where(solid, ahead, 0).max(1), votes * solid, names)
        kind = np.where(shiny, kind, put)
        if own.any():
            kind = np.where(arm & ~own[kind] & solid[kind], np.flatnonzero(own)[0], kind)
    kind, painter.plain = said(painter, sheet.P, sheet.N, kind, names)
    return names, kind


def like_itself(image, own):
    """Of a button found in a side picture, what looks more like the button than like the leather round it."""
    L = lab_of(cv2.resize(np.asarray(image, np.float32), own.shape[::-1], interpolation=cv2.INTER_AREA).reshape(-1, 3)).reshape(*own.shape, 3)
    out, (n, cc) = np.zeros(own.shape, np.uint8), cv2.connectedComponents((own > 0).astype(np.uint8))
    for i in range(1, n):
        m = (cc == i).astype(np.uint8)
        by = (cv2.dilate(m, np.ones((9, 9))) > 0) & (cv2.dilate(m, np.ones((3, 3))) == 0)
        far = np.linalg.norm(L - np.median(L[by], 0), axis=2)
        most = np.percentile(far[m > 0], 85) if by.any() else 0
        out |= ((m > 0) & (far > .4 * most)).astype(np.uint8) if most > 8 else m       # it hardly differs: all of it
    return ndimage.binary_fill_holes(out).astype(np.uint8)


def dots(painter, s):
    """How much of each texel is a button or a buckle, from the fine outline label.py traced on the front drawing."""
    c, got = painter.c, np.zeros(len(s.P), np.float32)
    m = cv2.imread(c.f('body/metal.png'), 0)
    if m is None:
        return got
    for n, v in painter.body.items():
        own = getattr(v, 'metal', None)
        if own is None or not own.any():
            continue
        if n == 'front':                                               # its fine outline, less what another picture paints
            z = m * (cv2.resize(cv2.dilate(own, np.ones((5, 5))), m.shape[::-1], interpolation=cv2.INTER_NEAREST) > 0)
        else:
            z = (np.clip(cv2.GaussianBlur(cv2.resize(like_itself(v.image, own).astype(np.float32), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC), (0, 0), 4) * 4 - 1.5, 0, 1) * 255).astype(np.uint8)
        v = copy.copy(v)
        v.cls, v.soft_by = np.full(v.image.shape[:2], 3, np.uint8), {}
        near, at = cv2.dilate((z > 0).astype(np.uint8), np.ones((5, 5))), []
        for q in np.array_split(np.arange(len(s.P)), len(s.P) // 1000000 + 1):      # the sheet has tens of millions of texels, a button a few thousand
            x, y = np.floor(v.pixels(s.P[q]) * (z.shape[0] / v.image.shape[0])).astype(int).T
            at.append(q[near[y.clip(0, z.shape[0] - 1), x.clip(0, z.shape[1] - 1)] > 0])
        at = np.concatenate(at)
        if not len(at):
            continue
        _, w = painter.look(v, s.P[at], s.N[at], (3,), tol=.006)
        i = at[w > .12]
        px = (v.pixels(s.P[i]) * (z.shape[0] / v.image.shape[0]) - .5).astype(np.float32)
        got[i] = np.maximum(got[i], np.concatenate([cv2.remap(z, a[:, :1], a[:, 1:], cv2.INTER_LINEAR)[:, 0] for a in np.array_split(px, len(i) // 30000 + 1)]) / 255.)
    return got


def outfit(painter, sky, out, n=8192):
    c, s = painter.c, Sheet(painter, 'Outfit', n)
    colour = picture(c.f('tex/Outfit_C.png'), s)
    small = Sheet(painter, 'Outfit', 2048)
    names, kind = worn(painter, small)
    grid = small.full(kind.astype(np.float32), -1.)
    for i, k in enumerate(names):                                      # specks: a cloth is not a dot, a button is
        if not SURFACES[c.spec['materials'][k]][4]:
            m, lab, st, _ = cv2.connectedComponentsWithStats((grid == i).astype(np.uint8))
            grid[np.isin(lab, 1 + np.flatnonzero(st[1:, 4] < 60))] = -2
        elif (c.work / 'body/metal.png').exists():                     # traced finely below: here only the cloth it sits on
            grid[grid == i] = -2
    if (grid == -2).any():
        _, (iy, ix) = ndimage.distance_transform_edt(grid < 0, return_indices=True)
        grid = np.where(grid == -2, grid[iy, ix], grid)
    y, x = np.nonzero(s.ok)
    r = 2048 / n
    kind = grid[(y * r).astype(int), (x * r).astype(int)].astype(int)
    lost = kind < 0
    P, N, L = s.P, s.N, lightness(colour)
    rough, metal, relief = np.full(len(P), .85, np.float32), np.zeros(len(P), np.float32), np.zeros(len(P), np.float32)
    turn, bright = along_sleeves(c, P), dots(painter, s)
    lit = np.flatnonzero(bright)
    for g in c.opt('plain', None) or []:                               # what was a buckle's paint and is cloth now does not shine
        if g.get('whole') and len(lit):
            i, _, _, cos, _ = outline(painter, g, P[lit], N[lit], on_an_arm(c, P[lit]))
            bright[lit[i[cos[i] > 0]]] = 0
    shade = np.zeros(len(P), np.float32)
    for i, k in enumerate(names):
        q = np.flatnonzero(kind == i) if i else np.flatnonzero((kind == i) | lost)
        if not len(q):
            continue
        pattern, pitch, deep, ro, me = SURFACES[c.spec['materials'][k]]
        z = lay(pattern, pitch, P[q], N[q], s.texel[q], turn[q])
        relief[q] = z * deep / 1000
        rough[q], metal[q] = ro + (.5 - z) * .14, me
        shade[q] = (z - z.mean()) * (0 if me else .10)
    for k in names:
        if SURFACES[c.spec['materials'][k]][4] and bright.any():
            _, _, _, ro, me = SURFACES[c.spec['materials'][k]]
            rough, metal = rough * (1 - bright) + ro * bright, metal * (1 - bright) + me * bright
            relief, shade = relief * (1 - bright), shade * (1 - bright)
    flat = np.zeros(len(P), np.float32)
    listed = c.opt('buttons', None)
    if listed:
        import buttons
        r, found, arm = listed.get('mm', 25) / 2000, [], on_an_arm(c, P)
        for name, x, y in listed['at']:
            ahead = outline(painter, {'in': name, 'points': [[x - 4, y - 4], [x + 4, y - 4], [x + 4, y + 4], [x - 4, y + 4]]}, P, N, arm)
            got = buttons.place(P, N, *ahead[:4], (x, y), r)
            if got is None:
                raise SystemExit(f'BUTTONS: no cloth facing the {name} picture at {x}, {y}.')
            found.append(got)
        colour = colour.copy()
        colour[s.ok], on, tall, flat = buttons.press(P, N, colour[s.ok], found, r, listed.get('colour') or buttons.drawn_brass(colour[s.ok], bright), listed.get('high', 2.2))
        L = lightness(colour)
        rough, metal = np.where(flat > 0, rough + (.8 - rough) * flat, rough), metal * (1 - flat)
        rough, metal, shade = rough * (1 - on) + .32 * on, metal * (1 - on) + on, shade * (1 - on)
        relief = relief * (1 - on)
        print(f'buttons: {len(found)}')
    # seams, stitches and creases drawn in the pictures stand up and sink in as well
    fine, wide = s.soft(L, 1.2), s.soft(L, 7)
    band = (fine - wide)[s.ok]
    relief += np.tanh(band / 7) * .00022 * (1 - flat)
    if listed:
        relief += tall
    worn_in = np.tanh((s.soft(L, 12) - s.soft(L, 60))[s.ok] / 12)
    rough = np.clip(rough - worn_in * .05 * (1 - metal) - np.tanh(band / 9) * .05, .2, 1)
    s.save(out + 'Outfit_C.jpg', colour[s.ok] * (1 + shade)[:, None])
    baked = picture(c.f('tex/Outfit_N.png'), s)
    if listed:                                                         # the scan's own lump under a button would bend its shine
        baked[s.ok] += (np.array([.5, .5, 1], np.float32) - baked[s.ok]) * flat[:, None]
    s.save(out + 'Outfit_N.jpg', add_relief(s, baked, np.clip(s.slopes(relief), -1.2, 1.2)))
    ao = sky(s)
    s.save(out + 'Outfit_ORM.jpg', np.stack([ao, rough, metal], 1))


def along_sleeves(c, P):
    """Positions for laying cloth: a sleeve's threads run along the arm, not down the page."""
    Q = P.copy()
    for side, sd in (('l', 1), ('r', -1)):
        sh, el = c.joint(f'{side}_shoulder'), c.joint(f'{side}_wrist')
        a = (el - sh) / np.linalg.norm(el - sh)
        w = np.flatnonzero(P[:, 0] * sd > abs(sh[0]) + .02 * c.k)
        rel = P[w][:, [0, 2]] - sh
        Q[w, 2], Q[w, 0] = rel @ a, rel @ [-a[1], a[0]]
    return Q


def skin(painter, sky, out, n=4096):
    c, s = painter.c, Sheet(painter, 'Skin', n)
    r, hz = c.r, c.hz
    col, P, N = picture(c.f('tex/Skin_C.png'), s)[s.ok], s.P, s.N
    face = s.part == painter.part_names['Skin'].index('face')
    ahead = face & (N[:, 1] < -.15)
    inside = lambda i: ahead & (P[:, 2] > hz(1.40)) & within(c, P, i)  # noqa: E731
    lips, eyes = inside(range(48, 60)), inside(range(36, 42)) | inside(range(42, 48))
    if c.creature:                                                     # a stated mouth is a line, not two lips; and tusks are no skin
        lips = np.array([x.startswith('tusk') for x in painter.part_names['Skin']])[s.part]
    hidden = np.zeros(len(P), bool)
    if 'talk_V' in painter.pieces:                                     # the mouth's dark lining, close behind the lips, is no shade on them
        q = np.flatnonzero(face)
        inside, g = painter.in_the_mouth(P[q])
        hidden[q] = inside | (g < .7)
    col = unlit(P, N, col, face, eyes | lips | hidden | (ahead & in_the_eye(c, P, col)), c.creature)
    L = lightness(col[None])[0]
    low = s.soft(s.full(L), n / 90)[s.ok]
    dark = np.clip((low - L) / 14, 0, 1)                               # brows, lashes, stubble
    rough = np.full(len(P), .54, np.float32)
    ax = np.abs(P[:, 0]) / r
    zz = (P[:, 2] - hz(0)) / r                                         # height on the reference head
    oily = np.exp(-(ax / .016) ** 2) * np.clip((zz - 1.47) / .01, 0, 1) * np.clip((1.60 - zz) / .02, 0, 1) * ahead      # nose and brow
    rough -= .09 * oily
    rough += .06 * np.clip((1.43 - zz) / .02, 0, 1) * face            # the neck is drier
    rough += .16 * dark
    z = lay('pores', .85, P, N, s.texel, threads=48)
    rough += (.5 - z) * .10
    rough[lips], z[lips] = .40 + (rough[lips] - .54) * .4, 1
    fine = np.tanh((s.soft(s.full(L), 1.) - s.soft(s.full(L), 5))[s.ok] / 7)
    if c.creature:                                                     # a tusk is smooth and shines a little
        rough[lips], fine[lips] = .30, 0
    deep = np.where(face, 1., 1.3) * (z * .035 + fine * .045) / 1000
    base = picture(c.f('tex/Skin_N.png'), s)
    if 'lid_room' in painter.pieces:                                   # new lids and the skin round them: the scan's bumps there are of eyes long gone
        k = np.where(np.array([x.startswith('lid') for x in painter.part_names['Skin']])[s.part], 1, painter.eye_edge(P, .010, .022, False))[:, None]
        base[s.ok] = (1 - k) * base[s.ok] + k * [.5, .5, 1]
        eyes[:] = False
    if 'talk_V' in painter.pieces:                                     # and round the mouth of the line drawn there, which is now two lips
        k = np.where(face, painter.by_the_lips(P), 0)[:, None]
        base[s.ok] = (1 - k) * base[s.ok] + k * [.5, .5, 1]
    if eyes.any():                                                     # the ball is wet; the lid's rim and its lashes, which hang lower on a frowning face, are not
        ab = lab_of(col)[:, 1:]
        tone = np.median(ab[face & ~eyes][::50], 0)
        eyes = eyes & (np.abs(N[:, 2]) < .4) & (ab @ tone < .6 * (tone @ tone)) & (within(c, P, range(36, 42), .5) | within(c, P, range(42, 48), .5))
    wet = s.soft(s.full(eyes.astype(np.float32)), 1.5)[s.ok]
    rough = rough * (1 - wet) + .13 * wet
    s.save(out + 'Skin_C.jpg', col)
    s.save(out + 'Skin_N.jpg', add_relief(s, base, np.clip(s.slopes(deep), -.6, .6) * (1 - wet)[:, None]))
    s.save(out + 'Skin_ORM.jpg', np.stack([sky(s), np.clip(rough, .1, 1), np.zeros(len(P))], 1))


def within(c, P, marks, low=1.):
    """Inside a shape of the drawing's face landmarks, seen from the front; `low` under 1 flattens it towards its lower edge."""
    ring = c.metres(c.face[list(marks)]).astype(np.float32)
    ring[:, 1] = ring[:, 1].min() + low * (ring[:, 1] - ring[:, 1].min())
    lo, res = ring.min(0) - .004, 8000.
    size = np.ceil((np.ptp(ring, 0) + .008) * res).astype(int)
    z = np.zeros((size[1], size[0]), np.uint8)
    cv2.fillPoly(z, [np.round((ring - lo) * res).astype(np.int32)], 1)
    q = ((P[:, [0, 2]] - lo) * res).astype(int)
    ok = ((q >= 0) & (q < size)).all(1)
    ok[ok] = z[q[ok, 1], q[ok, 0]] > 0
    return ok


def in_the_eye(c, P, col):
    """What is no colour of skin close by an eye: a blue iris, its white, the lashes. The drawing's landmarks are read on a small
    face and miss some of an eye that a close-up scan has larger."""
    L, near = lab_of(col), np.zeros(len(P), bool)
    for i in (range(36, 42), range(42, 48)):
        e = c.metres(c.face[list(i)])
        mid, half = (e.min(0) + e.max(0)) / 2, np.ptp(e[:, 0]) / 2
        near |= ((P[:, 0] - mid[0]) / (1.5 * half)) ** 2 + ((P[:, 2] - mid[1]) / (.9 * half)) ** 2 < 1
    skin = np.median(L[~near][::50], 0)[1:]
    return near & ((L[:, 1:] @ skin < .6 * (skin @ skin)) | (L[:, 0] < 30))


def lab_of(col):
    return cv2.cvtColor(col[None].astype(np.float32), cv2.COLOR_RGB2LAB)[0]


def unlit(P, N, col, face, leave, many=False):
    """Skin without the light the artist painted on it: glints first, then the broad light and shade round the form."""
    L = cv2.cvtColor(col[None], cv2.COLOR_RGB2LAB)[0]
    rng = np.random.default_rng(0)
    pick = rng.permutation(np.flatnonzero(~leave))[:80000]
    _, j = cKDTree(P[pick]).query(P[pick], k=160, workers=CORES)          # round about: a thumb's width
    around = np.median(L[pick][j], 1)
    around = around[j[:, :60]].mean(1)
    _, j = cKDTree(P[pick]).query(P, k=4, workers=CORES)
    usual = around[j].mean(1)
    # a glint is lighter and paler than the skin it sits on; stubble and brows are darker and are left alone
    up = np.clip(L[:, 0] - usual[:, 0], 0, None)
    calm = np.where(up > 2, 2 + (up - 2) * .25, up)
    k = np.clip(up / 10, 0, 1)[:, None]
    out = L.copy()
    out[:, 0] -= up - calm
    out[:, 1:] = L[:, 1:] * (1 - .7 * k) + np.maximum(np.abs(L[:, 1:]), np.abs(usual[:, 1:])) * np.sign(usual[:, 1:]) * .7 * k
    # broad light and shade: what follows the direction the surface faces is light, not skin
    x, y, z = N.T
    X = np.stack([np.ones_like(x), x, y, z, x * y, y * z, x * z, z * z, x * x - y * y], 1)
    q = pick[face[pick]]
    w = np.ones(len(q))
    for _ in range(12):
        co = np.linalg.lstsq(X[q] * w[:, None], usual[q, 0] * w, rcond=None)[0]
        w = 1 / (1 + ((usual[q, 0] - X[q] @ co) / 6) ** 2)
    light = X @ co
    out[:, 0] -= np.where(face, .5 * np.clip(light - np.median(light[q]), -14, 14), 0)
    # one person, one skin: broad patches of grey or blue (a painted rim, a cool shadow) go back to the skin's own hue
    own = np.median(usual[q][:, 1:], 0)
    along = lambda ab: np.maximum(ab @ own, own @ own * np.minimum(np.linalg.norm(ab, axis=1) / np.linalg.norm(own), 1) if many else -np.inf)  # noqa: E731
    warm = along(usual[:, 1:])                                         # `many`: a pink nose on a green face is no shadow
    grey = np.clip(1 - warm / (own @ own), 0, .8)
    out[:, 1:] += (.75 * grey)[:, None] * own
    warm = along(out[:, 1:])                     # and thin cool lines, unless they are dark: that is stubble
    grey = np.clip(1.0 - warm / (own @ own) - .15, 0, 1) * np.clip((L[:, 0] - usual[:, 0] + 9) / 6, .25, 1)
    out[:, 1:] += (grey * np.clip(L[:, 0] / 30, 0, 1))[:, None] * own     # black stays black
    out = np.where(leave[:, None], L, out)
    out[:, 0] += np.median(L[q, 0]) - np.median(out[q, 0])             # as bright as the artist had it
    print('  skin: glints calmed on %.0f%% of it, broad light evened by up to %.0f steps of lightness' % (100 * (up > 3).mean(), .5 * np.ptp(np.percentile(light[q], [3, 97]))))
    return cv2.cvtColor(out[None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)


def hair(painter, sky, out, n=4096):
    c, s = painter.c, Sheet(painter, 'Hair', n)
    col = picture(c.f('tex/Hair_C.png'), s)
    L = lightness(col)
    if c.opt('hair', 'as drawn') == 'strands':
        import strands
        low, ao = painter.low, sky(s)
        V, T = low['Hair_V'].astype(float), low['Hair_T']
        q = lab_of(col[s.ok])
        light, high, shine = strands.comb(s.P, s.N, V, T, normals(V, T), s.soft(L, 40)[s.ok], ao)
        plain = np.median(q, 0)[1:] + np.clip(q[:, 1:] - np.median(q, 0)[1:], -1.5, 1.5) * .5
        col = cv2.cvtColor(np.c_[light, plain][None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)
        s.save(out + 'Hair_C.jpg', col)
        s.save(out + 'Hair_N.jpg', add_relief(s, picture(c.f('tex/Hair_N.png'), s), np.clip(s.slopes(high * .00022), -.9, .9)))
        s.save(out + 'Hair_ORM.jpg', np.stack([ao, np.clip(.52 - .13 * shine, .3, 1), np.zeros(len(ao))], 1))
        return
    strand = np.tanh((s.soft(L, 1.) - s.soft(L, 6))[s.ok] / 6)
    rough = np.clip(.66 - strand * .10, .4, 1)
    s.save(out + 'Hair_C.jpg', col[s.ok])
    s.save(out + 'Hair_N.jpg', add_relief(s, picture(c.f('tex/Hair_N.png'), s), np.clip(s.slopes(strand * .00012), -.8, .8)))
    s.save(out + 'Hair_ORM.jpg', np.stack([sky(s), rough, np.zeros(len(rough))], 1))


def run(painter, only):
    c = painter.c
    (c.work / 'tex/final').mkdir(exist_ok=True)
    out = c.f('tex/final') + '/'

    def sky(s):                                                        # a coarse sheet is enough for soft shade
        small = Sheet(painter, s.M, 1024)
        z = small.soft(small.full(open_sky(painter.V, painter.T, small.P, small.N)), 1.)
        return enlarged(z, small, s)
    print('materials')
    if 'Skin' in only:
        skin(painter, sky, out)
    if 'Hair' in only:
        hair(painter, sky, out)
    if 'Outfit' in only:
        outfit(painter, sky, out, c.opt('outfit_texture', 8192))
