"""Real surfaces for the painted character: what is linen, canvas, denim, leather or metal, and skin that is not plastic.

Run by paint.py after the colours. The character file's `materials` says what each thing worn is made of; the colour-coded
pictures (body/map-*.png) say where it is. Each surface gets its own weave or grain in the normal map and its own sheen in the
roughness map. Skin loses the highlights painted into it, so the only shine is the light's own, and gains pores, softer lips,
drier cheeks and wet eyes. Writes tex/final/<Skin|Hair|Outfit>_{C,N,ORM}.jpg; ORM is glTF's: occlusion, roughness, metal.
"""
import copy

import cv2
import numpy as np
from common import CORES, SURFACES, normals, texels, zbuf
from numba import njit, prange
from scipy import ndimage
from scipy.spatial import cKDTree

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
    got = votes.max(1) > .02
    kind = np.where(got, votes.argmax(1), -1)
    if got.any() and not got.all():
        rng = np.random.default_rng(0)
        s = rng.permutation(np.flatnonzero(got))[:300000]
        solid = np.array([not SURFACES[c.spec['materials'][k]][4] for k in names])
        s = s[solid[kind[s]]]                                          # an unseen patch is never a button
        _, j = cKDTree(np.c_[sheet.P[s], sheet.N[s] * .01]).query(np.c_[sheet.P[~got], sheet.N[~got] * .01], workers=CORES)
        kind[~got] = kind[s[j]]
    return names, kind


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
            z = (np.clip(cv2.GaussianBlur(cv2.resize((own > 0).astype(np.float32), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC), (0, 0), 4) * 4 - 1.5, 0, 1) * 255).astype(np.uint8)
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
    # seams, stitches and creases drawn in the pictures stand up and sink in as well
    fine, wide = s.soft(L, 1.2), s.soft(L, 7)
    band = (fine - wide)[s.ok]
    relief += np.tanh(band / 7) * .00022
    worn_in = np.tanh((s.soft(L, 12) - s.soft(L, 60))[s.ok] / 12)
    rough = np.clip(rough - worn_in * .05 * (1 - metal) - np.tanh(band / 9) * .05, .2, 1)
    s.save(out + 'Outfit_C.jpg', colour[s.ok] * (1 + shade)[:, None])
    s.save(out + 'Outfit_N.jpg', add_relief(s, picture(c.f('tex/Outfit_N.png'), s), np.clip(s.slopes(relief), -1.2, 1.2)))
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
    col = unlit(P, N, col, face, eyes | lips | hidden, c.creature)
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
    wet = s.soft(s.full(eyes.astype(np.float32)), 2)[s.ok]
    rough = rough * (1 - wet) + .13 * wet
    s.save(out + 'Skin_C.jpg', col)
    s.save(out + 'Skin_N.jpg', add_relief(s, base, np.clip(s.slopes(deep), -.6, .6) * (1 - wet)[:, None]))
    s.save(out + 'Skin_ORM.jpg', np.stack([sky(s), np.clip(rough, .1, 1), np.zeros(len(P))], 1))


def within(c, P, marks):
    """Inside a shape of the drawing's face landmarks, seen from the front."""
    ring = c.metres(c.face[list(marks)]).astype(np.float32)
    lo, res = ring.min(0) - .004, 8000.
    size = np.ceil((np.ptp(ring, 0) + .008) * res).astype(int)
    z = np.zeros((size[1], size[0]), np.uint8)
    cv2.fillPoly(z, [np.round((ring - lo) * res).astype(np.int32)], 1)
    q = ((P[:, [0, 2]] - lo) * res).astype(int)
    ok = ((q >= 0) & (q < size)).all(1)
    ok[ok] = z[q[ok, 1], q[ok, 0]] > 0
    return ok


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
    out[:, 1:] += grey[:, None] * own
    out = np.where(leave[:, None], L, out)
    out[:, 0] += np.median(L[q, 0]) - np.median(out[q, 0])             # as bright as the artist had it
    print('  skin: glints calmed on %.0f%% of it, broad light evened by up to %.0f steps of lightness' % (100 * (up > 3).mean(), .5 * np.ptp(np.percentile(light[q], [3, 97]))))
    return cv2.cvtColor(out[None].astype(np.float32), cv2.COLOR_LAB2RGB)[0].clip(0, 1)


def hair(painter, sky, out, n=4096):
    c, s = painter.c, Sheet(painter, 'Hair', n)
    col = picture(c.f('tex/Hair_C.png'), s)
    L = lightness(col)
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
