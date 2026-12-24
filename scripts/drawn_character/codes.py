"""The colour-coded pictures, cleaned and laid exactly over the pictures they were made from.

The picture model gets every garment right but redraws the figure a little larger, smaller or to the side. Here the two
outlines are matched, the drawn lines pulled together, and the borders settled by the picture's own colours. Used by
label.py; look at scratch/materials.jpg.
"""
import cv2
import numpy as np
from common import backdrop_mask
from make_views import FLAT
from scipy import ndimage
from scipy.optimize import minimize

HUE = {'red': 0, 'yellow': 60, 'green': 120, 'cyan': 180, 'blue': 240, 'magenta': 300}


def read(rgb, count):
    """The map's flat colours -> 1.. in the character file's order, 0 for skin, hair and backdrop."""
    v = rgb.astype(np.float32) / 255
    hsv = cv2.cvtColor(v, cv2.COLOR_RGB2HSV)
    d = np.stack([np.abs((hsv[..., 0] - HUE[FLAT[i]] + 180) % 360 - 180) for i in range(count)], -1)
    k = np.where((hsv[..., 1] > .45) & (hsv[..., 2] > .30), d.argmin(-1) + 1, 0).astype(np.uint8)
    figure = ndimage.binary_fill_holes(cv2.morphologyEx((v.max(-1) > .3).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7))) > 0)
    white = (v.min(-1) > .8)
    line = figure & (k == 0) & ~white                               # the outlines it was asked not to draw
    _, (y, x) = ndimage.distance_transform_edt(line | ~figure, return_indices=True)
    return np.where(line, k[y, x], k).astype(np.uint8), figure, (figure & (v.max(-1) < .35))


def lines(gray, mask):
    g = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 1.2)
    e = np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)) * mask
    e = np.clip(e / (np.percentile(e[mask > 0], 95) + 1e-3), 0, 1)
    return cv2.GaussianBlur(e, (0, 0), 2)


def over(picture, coded, names):
    """The coded map -> the picture's own frame. Both are RGB."""
    h, w = picture.shape[:2]
    k, figure, ink = read(cv2.resize(coded, (w, h), interpolation=cv2.INTER_AREA), len(names))
    want = backdrop_mask(picture)
    box = lambda m: np.array([f(np.flatnonzero(m.sum(a) > 3)) for a in (0, 1) for f in (np.min, np.max)], float)  # noqa: E731
    a, b = box(want), box(figure)
    s = 4
    A, B = want[::s, ::s].astype(np.float32), figure.astype(np.float32)

    def warp(p, im, size, step, how):                                # picture pixel -> map pixel
        return cv2.warpAffine(im, np.float32([[p[0] * step, 0, p[1]], [0, p[2] * step, p[3]]]), size, flags=how | cv2.WARP_INVERSE_MAP)

    def miss(p):
        return np.abs(warp(p, B, A.shape[::-1], s, cv2.INTER_LINEAR) - A).sum() / A.sum()
    sx, sy = (b[1] - b[0]) / (a[1] - a[0]), (b[3] - b[2]) / (a[3] - a[2])
    p0 = np.array([sx, b[0] - sx * a[0], sy, b[2] - sy * a[2]])
    r = minimize(miss, p0, method='Nelder-Mead', options={'initial_simplex': p0 + np.vstack([np.zeros(4), np.diag([.03, 12, .03, 12])]), 'maxiter': 400})
    k2, ink2 = warp(r.x, k, (w, h), 1, cv2.INTER_NEAREST), warp(r.x, (ink * 255).astype(np.uint8), (w, h), 1, cv2.INTER_LINEAR)
    # then the drawn lines onto the picture's: a hem, a pocket, a cuff
    edges = lines(np.where(k2 > 0, k2 * 40, 0).astype(np.uint8), np.ones((h, w))) + cv2.GaussianBlur(ink2.astype(np.float32) / 255, (0, 0), 2)
    mine = lines(cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY), cv2.dilate(want.astype(np.uint8), np.ones((5, 5))))
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setFinestScale(2)
    flow = dis.calc((np.clip(mine, 0, 1) * 255).astype(np.uint8), (np.clip(edges, 0, 1) * 255).astype(np.uint8), None)
    flow = np.clip(cv2.GaussianBlur(flow, (0, 0), w / 60), -w / 30, w / 30)
    y, x = np.mgrid[:h, :w].astype(np.float32)
    k3 = cv2.remap(k2, x + flow[..., 0], y + flow[..., 1], cv2.INTER_NEAREST)
    k3[~want] = 0
    return k3, float(r.fun)


def solid_part(k, i):
    """A garment's main pieces without their rims: not the ring a picture model draws round a patch in the belt's colour."""
    _, cc, st, _ = cv2.connectedComponentsWithStats((k == i).astype(np.uint8))
    m = (np.isin(cc, np.flatnonzero(st[:, 4] >= .3 * st[1:, 4].max(initial=1))) & (cc > 0)).astype(np.uint8)
    for size in (15, 9, 5):
        e = cv2.erode(m, np.ones((size, size)))
        if e.sum() > .2 * m.sum():                               # a thin strap has no middle to speak of
            return e > 0
    return m > 0


def trusted(k, lab, want, solid, known):
    """1 when every garment on this coded picture has, there, a colour nearest its own on the drawing."""
    all_of = [i for i in range(1, len(solid) + 1) if solid[i - 1] and (solid_part(k, i) & want).sum() > 200]
    own = {i: known[i, 1][0] for i in all_of if (i, 1) in known} if known else {i: np.median(lab[solid_part(k, i) & want], 0) for i in all_of}
    share, size = [], []
    for i in own:
        m = solid_part(k, i) & want
        if m.sum() < 200:
            continue
        z = cv2.GaussianBlur(lab, (0, 0), 3)[m][::7]
        d = np.stack([np.linalg.norm((z - own[j]) * [.6, 1, 1], axis=1) for j in own], 1)
        share.append((np.array(list(own))[d.argmin(1)] == i).mean())
        size.append(m.sum())
    if not share:
        return 0
    all_ = float(np.average(share, weights=size))
    print('  coded picture right about the colours of', f'{all_:.0%}', 'of the clothes, least', f'{min(share):.0%}')
    much = np.array(size) > .08 * sum(size)                       # a belt is too little to say
    return int(all_ > .85 and np.array(share)[much].min() > .6)


def purest(m, lab, want, reach):
    """Where near its place a garment's piece covers one colour only: a belt mapped half on the shirt slides onto the belt."""
    s = max(1, m.shape[1] // 256)
    a, z, w = m[::s, ::s], lab[::s, ::s], want[::s, ::s]
    y, x = np.nonzero(a)
    if len(y) > 900:
        q = np.random.default_rng(0).permutation(len(y))[:900]
        y, x = y[q], x[q]
    best, at = None, (0, 0)
    for dy in range(-reach // s, reach // s + 1):
        for dx in range(-reach // s, reach // s + 1, 2):
            v, u = np.clip(y + dy, 0, a.shape[0] - 1), np.clip(x + dx, 0, a.shape[1] - 1)
            c = z[v, u]
            cost = np.minimum(np.linalg.norm(c - np.median(c, 0), axis=1), 25).mean() + 30 * (~w[v, u]).mean() + .15 * s * np.hypot(dx, dy)
            if best is None or cost < best:
                best, at = cost, (dy * s, dx * s)
    return np.roll(m, at, (0, 1)) & want


def rows(k, count):
    """First and last row of each garment on the front map, stray bits ignored; the picture model may lengthen an apron elsewhere."""
    out = {}
    for i in range(1, count + 1):
        n = solid_part(k, i).sum(1).astype(float)
        if n.sum() > 50:
            at = np.cumsum(n) / n.sum()
            out[i] = int(np.searchsorted(at, .002)), int(np.searchsorted(at, .998))
    return out


# how much darkness counts beside hue; the most one odd spot may count; how much the coded picture and the heights lean
WEIGH = {'dark': .4, 'spot': 30., 'coded': .8, 'heights': .1, 'drift': 4., 'loose': 6., 'wide': .25, 'bare': 4., 'grow': 1.3, 'believed': 2.5}


def buttons(out, k, lab, want, solid, most=.002):
    """Buttons and rivets, drawn into `out`: small round things that differ from the cloth under them, near where the coded map has one."""
    h, w = k.shape
    for i in [j + 1 for j in range(len(solid)) if not solid[j]]:
        m, cc, st, cen = cv2.connectedComponentsWithStats((k == i).astype(np.uint8))
        for j in range(1, m):
            if st[j, 4] < 12 or st[j, 4] > most * want.sum():
                continue
            rad = max(3, np.sqrt(st[j, 4] / np.pi))
            cx, cy, q = *cen[j], int(rad * 4)
            x0, y0 = int(cx) - q, int(cy) - q
            if min(x0, y0) < 0 or x0 + 2 * q >= w or y0 + 2 * q >= h:
                continue
            patch = lab[y0:y0 + 2 * q, x0:x0 + 2 * q]
            odd = np.linalg.norm(patch - np.median(patch.reshape(-1, 3), 0), axis=-1)
            yy, xx = np.mgrid[-int(rad * 1.6):int(rad * 1.6) + 1, -int(rad * 1.6):int(rad * 1.6) + 1]
            ring = np.hypot(xx, yy)
            ker = np.where(ring <= rad, 1, 0) / (ring <= rad).sum() - np.where(ring > rad * 1.15, 1, 0) / (ring > rad * 1.15).sum()
            hit = cv2.filter2D(odd.astype(np.float32), -1, ker.astype(np.float32))
            hit -= np.hypot(*np.mgrid[-q:q, -q:q]) / q * 6
            hit[(out == 0)[y0:y0 + 2 * q, x0:x0 + 2 * q]] = -1            # sewn to something
            yy, xx = np.unravel_index(hit.argmax(), hit.shape)
            if hit.max() > 3:
                cv2.circle(out, (x0 + int(xx), y0 + int(yy)), int(round(rad)), i, -1)
    return out


def own_colours(picture, k, solid, margin=.55, least=40):
    """The border between two garments put right by each pixel's own colour. Where teal braces cross an orange shirt the blur
    between them is the belt's brown, and the braces get a rim of belt; a rim is only where the pixel itself says so."""
    want, w = backdrop_mask(picture), picture.shape[1]
    lab = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_RGB2LAB).astype(np.float32) * [WEIGH['dark'], 1.4, 1.4], (0, 0), w / 1000)
    kinds = [i for i in range(1, len(solid) + 1) if solid[i - 1] and ((k == i) & want).sum() > 400]
    if len(kinds) < 2:
        return k
    own = np.stack([np.median(lab[solid_part(k, i) & want], 0) for i in kinds])
    d = np.stack([np.linalg.norm(lab - o, axis=2) for o in own], -1)
    wide = [np.percentile(d[solid_part(k, i) & want][:, n], 50) for n, i in enumerate(kinds)]
    apart = np.array([[np.linalg.norm(a - b) > 1.2 * (p + q) + 8 for b, q in zip(own, wide)] for a, p in zip(own, wide)])   # two browns prove nothing
    out, at = k.copy(), np.array(kinds)
    for turn in range(3):
        now = np.searchsorted(at, out).clip(0, len(at) - 1)
        mine = np.isin(out, kinds) & want
        cost = np.where(mine[..., None], d, 1e3)
        best = cost.argmin(-1)
        off = mine & apart[now, best] & (np.take_along_axis(d, best[..., None], -1)[..., 0] < margin * np.take_along_axis(d, now[..., None], -1)[..., 0])
        for n, j in enumerate(kinds):
            m, cc, st, _ = cv2.connectedComponentsWithStats((off & (best == n)).astype(np.uint8))
            beside = np.unique(cc[cv2.dilate((out == j).astype(np.uint8), np.ones((5, 5))) > 0])       # it grows from the garment itself
            good = np.zeros(m, bool)
            good[beside] = st[beside, 4] >= least
            good[0] = False
            out[good[cc]] = j
    # the dark seam between them goes to whichever is nearer, not to a third garment drawn along it
    for i in kinds:
        if not apart[kinds.index(i)].any():
            continue
        m = (out == i).astype(np.uint8)
        r = max(3, int(w / 130))
        thin = (m > 0) & (cv2.dilate(cv2.erode(m, np.ones((r, r))), np.ones((r + 2, r + 2))) == 0)
        n, cc, st, _ = cv2.connectedComponentsWithStats(thin.astype(np.uint8))
        for j in range(1, n):
            if st[j, 4] > 12:
                a, b, ww, hh = st[j, :4]
                box = np.s_[max(b - 3, 0):b + hh + 3, max(a - 3, 0):a + ww + 3]
                here = cc[box] == j
                ring = (cv2.dilate(here.astype(np.uint8), np.ones((5, 5))) > 0) & ~here
                c = np.bincount(out[box][ring], minlength=256)
                c[[0, 255]] = 0
                if c.argmax() in kinds and apart[kinds.index(i), kinds.index(c.argmax())] and c[i] < .15 * c.sum():
                    out[box][here] = c.argmax()
    return out


def settle(picture, k, solid, bare, front=None, metre=830.):
    """Coded picture -> what each pixel is made of. The picture's own colours decide; the coded picture and the heights lean.

    `bare` is the skin and hair, which wear nothing. The front picture comes first; what it returns as its second result goes
    in as `front` for the others. The picture model may draw an apron longer from the side, take the trousers behind it for
    apron, or tuck them into boots: so the others start from each garment's colour in front, and a garment far from its own
    heights needs a colour that proves it."""
    h, w = picture.shape[:2]
    want = backdrop_mask(picture)
    inside = want.astype(np.float32) + 1e-4
    lab = cv2.cvtColor(picture, cv2.COLOR_RGB2LAB).astype(np.float32) * [WEIGH['dark'], 1.4, 1.4]
    soft = lambda z, s: cv2.GaussianBlur(z.astype(np.float32) * inside[..., None], (0, 0), s) / cv2.GaussianBlur(inside, (0, 0), s)[..., None]  # noqa: E731
    looks = [(soft(lab, w / 700), .25), (soft(lab, w / 200), .4), (soft(lab, w / 70), WEIGH['wide'])]    # the pixel, for the edge; its surroundings, for the kind
    row, n = np.arange(h, dtype=np.float32)[:, None], len(solid) + 1
    lean = np.full((h, w, n), -1e3, np.float32)
    belief = trusted(k, lab, want, solid, front and front[1])               # 0: only a hint; 1: right about every garment
    away = np.zeros((n, h, 1), np.float32)
    span, known = front or (rows(k, len(solid)), {})
    kinds = [i for i in range(n) if (i == 0 or solid[i - 1]) and (((k == i) & want).sum() > 200 or (i, 0) in known)]
    for i in kinds:
        m = ((k == i) & want).astype(np.float32)
        near = .9 * cv2.GaussianBlur(m, (0, 0), w / 130) + .1 * cv2.GaussianBlur(m, (0, 0), w / 20)
        lean[..., i] = (WEIGH['coded'] + belief * WEIGH['believed']) * np.log(near + .02)
        if i in span:
            top, end = span[i]
            away[i] = np.maximum(top - row, row - end) / metre * 100           # centimetres
            lean[..., i] -= np.clip(away[i] - 3, 0, 8) * WEIGH['heights'] + 1e3 * (away[i] > 60)
            lean[..., i] -= np.where(bare, np.where(k == 0, 12, WEIGH['bare']), 0)
        elif not i:
            lean[..., i] -= np.where(bare, 0, 12)
    now = np.where(want, k, 255)
    found, first = {}, {}
    for turn in range(4):
        score = lean.copy()
        for i in kinds:
            m = (now == i) & (bare if i == 0 else ~bare) & ((away[i] < 2) | bool(known))    # learn its colours where it surely is
            m = m if m.sum() > 200 else now == i
            if turn == 0 and (not known or belief) and i and (solid_part(k, i) & want).sum() > 200:
                m = purest(solid_part(k, i) & want, lab, want, int(.045 * metre))
            for q, (z, weight) in enumerate(looks):
                if i in kinds[1:] and (i, q) in known and ((turn == 0 and not belief) or m.sum() < 500):
                    mu, cov = known[i, q][0], known[i, q][1] + np.eye(3) * WEIGH['loose']
                else:
                    core = z[m]
                    mu = np.median(core, 0)
                    near = np.linalg.norm(core - mu, axis=1)
                    core = core[near < 2.5 * np.median(near) + 1]
                    cov = np.cov(core.T) + np.eye(3) * 3
                    if i and (i, q) in known:                                  # two garments must not learn to be one
                        far = WEIGH['drift'] * (1 + 4 * belief)
                        mu = known[i, q][0] + np.clip(mu - known[i, q][0], -far, far)
                    elif i and turn:                                           # nor may one grow until it swallows the next
                        mu = first[i, q][0] + np.clip(mu - first[i, q][0], -WEIGH['drift'], WEIGH['drift'])
                        cov = cov * min(1, WEIGH['grow'] * np.trace(first[i, q][1]) / np.trace(cov))
                    first.setdefault((i, q), (mu, cov))
                    found[i, q] = mu, cov
                d = z - mu
                score[..., i] -= weight * (np.minimum(np.einsum('...i,ij,...j->...', d, np.linalg.inv(cov), d), WEIGH['spot']) + .5 * np.log(np.linalg.det(cov)))
        now = np.where(want, score.argmax(-1), 255)
    out = np.stack([cv2.GaussianBlur(np.maximum(score[..., i], -40), (0, 0), 2) for i in range(n)], -1).argmax(-1).astype(np.uint8)
    for i in kinds[1:]:                                                        # islands join what lies round them: a stain is not a boot
        m, cc, st, _ = cv2.connectedComponentsWithStats((out == i).astype(np.uint8))
        crumb = np.isin(cc, np.flatnonzero(st[:, 4] < .3 * st[1:, 4].max(initial=0))) & (cc > 0)
        drawn = np.bincount(cc.ravel(), ((k == i) & want).ravel()) > .6 * st[:, 4]          # unless the map has it there too: a strap
        out[crumb & ~(drawn[cc] & (belief > 0 or front is None))] = 255
    if belief:                                                                 # then the map says best what a stray bit is
        cloth = np.isin(k, [i for i in kinds if i])
        out = np.where(((out == 255) | ((out == 0) & ~bare)) & cloth, k, out)
    _, (y, x) = ndimage.distance_transform_edt((out == 255) | ~want | ((out == 0) & ~bare), return_indices=True)
    _, (yc, xc) = ndimage.distance_transform_edt((out == 255) | ~want | (out == 0), return_indices=True)
    out = np.where((out == 255) & ~bare, out[yc, xc], out)               # cloth never turns into the hand beside it
    out = cv2.medianBlur(np.where(out == 255, out[y, x], out).astype(np.uint8), 5)
    out[~want] = 0
    if front is None:
        buttons(out, k, lab, want, solid)
    return out, front or (rows(out, len(solid)), found)
