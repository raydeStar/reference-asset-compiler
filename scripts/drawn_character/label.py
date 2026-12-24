"""Skin, hair and cloth on both scans, from the pictures.

  python label.py <character.json>

The close-ups are cut into skin, hair and cloth: seeds from the face's landmarks, colours learned from those seeds, so no
colour is assumed. Each picture then votes for the vertices it sees. On the body only the arms are split: where the cuff
crosses the forearm is fitted as a slanted ring. Look at scratch/seg.jpg, scratch/lab-head.jpg and scratch/lab-body.jpg.
"""
import json
import sys

import cv2
import numpy as np
from common import (CLOTH, HAIR, SKIN, Character, averaging, backdrop_mask, big_pieces, coarse, graph, islands, look, normals,
                    settle, vote, vp, zbuf)
from scipy import ndimage
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree
from sklearn.mixture import GaussianMixture

SIZE = 1024


def hull(pts):
    z = np.zeros((SIZE, SIZE), np.uint8)
    cv2.fillPoly(z, [cv2.convexHull(np.asarray(pts, np.float32)).astype(np.int32)], 1)
    return z > 0


def shrink(m, n):
    return cv2.erode(m.astype(np.uint8), np.ones((n, n))) > 0


def cut(im, sil, seeds, rounds=5):
    """Every figure pixel -> the seed class it belongs to: one GrabCut per class against the others, then the surest wins."""
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB)
    out = np.zeros(im.shape[:2], np.uint8)
    for k in (CLOTH, SKIN):
        fg, bg = seeds[k], np.any([s for j, s in seeds.items() if j != k], 0)
        m = np.where(sil, cv2.GC_PR_BGD, cv2.GC_BGD).astype(np.uint8)
        m[bg], m[fg] = cv2.GC_BGD, cv2.GC_FGD
        cv2.grabCut(lab, m, None, np.zeros((1, 65)), np.zeros((1, 65)), rounds, cv2.GC_INIT_WITH_MASK)
        out[((m & 1) == 1) & (out == 0)] = k
    out[sil & (out == 0)] = HAIR
    return out


def learn(im, seg):
    """Colour models of the front close-up's classes."""
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float64)
    models = {}
    for k in (SKIN, HAIR, CLOTH):
        x = lab[shrink(seg == k, 7).ravel()]
        if len(x) < 400:
            x = lab[(seg == k).ravel()]
        x = x[np.random.default_rng(0).permutation(len(x))[:8000]]
        em = GaussianMixture(4, reg_covar=2., random_state=0).fit(x)
        models[k] = em
    return models


def likely(im, models):
    lab = cv2.cvtColor(im, cv2.COLOR_BGR2LAB).reshape(-1, 3).astype(np.float64)
    out = []
    for k in (SKIN, HAIR, CLOTH):
        em = models[k]
        w, mu, cov = em.weights_, em.means_, em.covariances_
        p = np.zeros(len(lab))
        for a, m, s in zip(w, mu, cov):
            s = s + np.diag([30., 6., 6.])          # a redrawn picture's light and tint differ a little
            d = lab - m
            p += a * np.exp(-.5 * np.einsum('ni,ij,nj->n', d, np.linalg.inv(s), d)) / np.sqrt(np.linalg.det(s))
        out.append(p + 1e-9)
    p = np.array(out)
    return (p / p.sum(0)).reshape(3, *im.shape[:2])


def same_rows(d, reach, smooth=6):
    """For every row of the front picture, the row of the other one that shows the same height. d: how unlike each pair is."""
    n = len(d)
    d = np.where(np.abs(np.arange(n)[:, None] - np.arange(n)[None]) > reach * n, 1e3, d)
    cost, came = np.full((n, n), 1e9), np.zeros((n, n), int)
    cost[0] = d[0]
    slopes = ((0, .02), (1, 0.), (2, .02))                # rows of the other picture taken per row of the front one
    for i in range(1, n):
        c = np.stack([np.r_[np.full(k, 1e9), cost[i - 1][:n - k]] + p for k, p in slopes])
        came[i] = c.argmin(0)
        cost[i] = c.min(0) + d[i]
    j = [int(cost[-1].argmin())]
    for i in range(n - 1, 0, -1):
        j.append(j[-1] - slopes[came[i][j[-1]]][0])
    return ndimage.gaussian_filter1d(np.array(j[::-1], float), smooth, mode='nearest')


def landmarks(f, b, guess, top, sole, k=3):
    """The rows where the drawing changes colour for good (waist, hem, boot tops) and the rows the other picture does so.

    Between them the picture is stretched evenly: matching every row by colour repeats rows inside one plain garment, which
    smears it."""
    def step_at(q, i):
        return q[i + 1:i + 1 + k].mean(0) - q[i - k:i].mean(0)
    lo, hi = int(top) + k + 6, int(sole) - k - 6
    size = np.array([np.linalg.norm(step_at(f, i)) if lo <= i < hi else 0. for i in range(len(f))])
    at, to = [top], [top]
    picked = []
    for i in np.argsort(-size):
        if size[i] < .35:
            break
        if all(abs(i - j) > 14 for j in picked):
            picked.append(int(i))
    for i in sorted(picked):
        near = [j for j in range(int(guess[i]) - 10, int(guess[i]) + 11) if k <= j < len(b) - k - 1]
        off = [np.linalg.norm(step_at(b, j) - step_at(f, i)) + .01 * abs(j - guess[i]) for j in near]
        j = near[int(np.argmin(off))]
        if min(off) < .6 * size[i] and .6 < (j - to[-1]) / (i - at[-1]) < 1.6 and .5 < (sole - j) / (sole - i) < 1.6:
            at.append(i)
            to.append(j)
    return np.array(at + [sole], float), np.array(to + [sole], float)


def into_front_frame(c, name, im, tx, front):
    """A side or back picture at the drawing's scale and floor, each row at the height the drawing shows it: by colour from the
    side (where the hem and the boots begin), by outline from behind."""
    h, w = im.shape[:2]
    step, tall = 4, lambda m: np.flatnonzero(m.any(1))[[0, -1]].astype(float)
    a, b = tall(backdrop_mask(front)), tall(backdrop_mask(im))
    k = (a[1] - a[0]) / (b[1] - b[0])                       # crown to sole, the one length every picture shares
    at = np.float32([[k, 0, w / 2 - tx * k], [0, k, a[0] - b[0] * k]])
    im = cv2.warpAffine(im, at, (w, h), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    sil, fsil = backdrop_mask(im), backdrop_mask(front)
    x = np.arange(w)
    if name == 'back':
        f, b = ((m & (np.abs(x - q) < .5 * c.spec['height_m'] * c.S)).sum(1)[::step] / w for m, q in ((fsil, c.cx), (sil, w / 2)))
        d = np.abs(f[:, None] - b[None]) + 3 * np.abs(np.gradient(f)[:, None] - np.gradient(b)[None])
    else:
        hip = abs(c.points['body']['l_hip'][0] - c.cx)
        side = 1 if name == 'left' else -1
        near = fsil & (((x - c.cx) * side) > .2 * hip) & (((x - c.cx) * side) < 1.3 * hip)
        models = arm_models(c, front)
        cloth = (skin_picture(c, im, c.S, c.floor, c.cx, models) == 1) & sil
        L = [cv2.cvtColor(i[..., ::-1].copy(), cv2.COLOR_BGR2LAB).astype(np.float32) for i in (front, im)]

        def rows(lab, m):
            out = np.array([np.median(lab[y][m[y]], 0) if m[y].sum() > 8 else np.zeros(3) for y in range(0, h, step)])
            return out * [.4, 1, 1] / 40
        f, b = rows(L[0], near), rows(L[1], cloth)
        d = np.abs(f[:, None] - b[None]).sum(2)
    rows_at = same_rows(d, .05, 6 if name == 'back' else 2) * step
    if name != 'back':                                       # the head and shoulders are left where the outline put them
        at, to = landmarks(f, b, rows_at / step, (c.floor - c.hz(1.30) * c.S) / step, a[1] / step)
        print('body', name, 'landmarks at', (at[1:-1] * step).astype(int).tolist(), 'were at', (to[1:-1] * step).astype(int).tolist())
        rows_at = np.interp(np.arange(len(f)), np.r_[0, at, len(f)], np.r_[0, to, len(f)]) * step
    y = np.interp(np.arange(h), np.arange(len(f)) * step, rows_at).astype(np.float32)
    print('body', name, 'rows moved by px, at most', round(float(np.abs(y - np.arange(h)).max()), 1))
    return cv2.remap(im, np.tile(np.arange(w, dtype=np.float32), (h, 1)), np.repeat(y[:, None], w, 1), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def same_foot(c, name, im, P):
    """The near foot stretched from toe to heel onto the body's own; a redrawn boot shorter than the drawing's paints a second toe."""
    h, w = im.shape[:2]
    H = c.spec['height_m']
    sole = P[(P[:, 0] * (1 if name == 'left' else -1) > 0) & (P[:, 2] < .02 * H)]
    if len(sole) < 50:
        return im
    x = vp.View(name, im, c.S, np.eye(2), np.array([w / 2, c.floor])).pixels(sole)[:, 0]
    rows = backdrop_mask(im)[int(c.floor - .02 * H * c.S):int(c.floor - .006 * H * c.S)]
    cols = np.flatnonzero(rows.sum(0) > 3)                 # so near the floor only the near foot shows
    (a, b), (p, q) = np.percentile(x, [.5, 99.5]), (cols[0], cols[-1])
    k = (q - p) / (b - a)
    print('body', name, 'foot', round(float(b - a)), 'px long, drawn', int(q - p))
    if not .7 < k < 1.4:
        return im
    up = (c.floor - np.arange(h)) / (H * c.S)
    t = np.clip((.13 - up) / .06, 0, 1)[:, None]            # whole over the foot, gone by the ankle
    X = np.arange(w)[None] * np.ones((h, 1))
    return cv2.remap(im, ((1 - t) * X + t * (p + (X - a) * k)).astype(np.float32), np.repeat(np.arange(h, dtype=np.float32)[:, None], w, 1),
                     cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def same_outline(im, sil, front):
    """The back picture stretched, row by row, until its outline has the front one's widths at the front one's heights.

    A person's outline is the same from behind, but a redrawn picture is a few percent shorter or longer in places, which
    puts the nape's hair and the collar on the wrong part of the neck."""
    step = 4
    top = lambda m: np.flatnonzero(m.any(1)).min()  # noqa: E731
    at = np.float32([[1, 0, 0], [0, 1, top(front) - top(sil)]])
    im = cv2.warpAffine(im, at, (SIZE, SIZE), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    sil = cv2.warpAffine(sil.astype(np.uint8), at, (SIZE, SIZE), flags=cv2.INTER_NEAREST)
    wide = lambda m: cv2.GaussianBlur(m.sum(1).astype(np.float32).reshape(-1, 1), (1, 1), 0).ravel()[::step] / SIZE  # noqa: E731
    f, b = wide(front.astype(np.uint8)), wide(sil)
    d = np.abs(f[:, None] - b[None]) + 3 * np.abs(np.gradient(f)[:, None] - np.gradient(b)[None])
    rows, n = same_rows(d, .09) * step, len(f)
    y = np.interp(np.arange(SIZE), np.arange(n) * step, rows).astype(np.float32)
    x = np.tile(np.arange(SIZE, dtype=np.float32), (SIZE, 1))
    print('back picture moved by px, at most', round(float(np.abs(y - np.arange(SIZE)).max()), 1))
    return cv2.remap(im, x, np.repeat(y[:, None], SIZE, 1), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def one_shirt(q, highest):
    """A collar may stand as high as the mouth, but it is one piece with the shirt."""
    cloth = ((q == CLOTH) & (np.arange(SIZE)[:, None] > highest)).astype(np.uint8)
    m, lab = cv2.connectedComponents(cv2.dilate(cloth, np.ones((21, 21))))      # across the dark line under a collar
    return np.isin(lab, np.setdiff1d(np.unique(lab[SIZE - 60:]), 0)) & (cloth > 0)


def segment(c):
    face = (c.face * 1. - c.head_box[:2]) * SIZE / c.head_box[2]
    brow, chin = face[17:27, 1].min(), face[8]
    unit = chin[1] - face[36:48, 1].mean()             # about 323 px on a 1024 close-up
    y, x = np.mgrid[:SIZE, :SIZE]
    ims = {n: cv2.imread(c.f(p)) for n, p in (('front', 'head/front.png'), ('left', 'ref/head-left.png'), ('back', 'ref/head-back.png'))}
    ims = {n: cv2.resize(i, (SIZE, SIZE), interpolation=cv2.INTER_AREA) for n, i in ims.items()}
    sils = {n: backdrop_mask(i[..., ::-1]) for n, i in ims.items()}
    ims['back'] = same_outline(ims['back'], sils['back'], sils['front'])
    cv2.imwrite(c.f('head/back.png'), ims['back'])
    sils['back'] = backdrop_mask(ims['back'][..., ::-1])
    low = y > chin[1] + .52 * unit                      # cloth for certain, away from an open collar
    im, sil = ims['front'], sils['front']
    top = np.flatnonzero(sil.any(1)).min()
    seeds = {SKIN: shrink(hull(face[list(range(3, 14)) + [17, 26]]), 25) | (np.hypot(x - chin[0], y - chin[1] - .19 * unit) < .06 * unit),
             HAIR: sil & (y < top + .45 * (brow - top)) & (np.abs(x - chin[0]) < .5 * unit), CLOTH: sil & low & (np.abs(x - chin[0]) > .62 * unit)}
    segs = {'front': cut(im, sil, seeds)}
    segs['front'][hull(face[17:]) & sil] = SKIN
    models = learn(im, segs['front'])
    for n in ('left', 'back'):
        im, sil = ims[n], sils[n]
        p = likely(im, models)
        top = np.flatnonzero(sil.any(1)).min()
        head = y < top + 1.55 * unit                    # crown to about the mouth
        sure = lambda k, t: shrink(cv2.GaussianBlur(p[k - 1], (0, 0), 3) > t, 5) & sil  # noqa: E731
        s = {SKIN: sure(SKIN, .8) & (y > top + .45 * unit) & ~low, HAIR: (sure(HAIR, .8) & head) | (sil & (y < top + .3 * unit)),
             CLOTH: (sure(CLOTH, .8) & (y > chin[1] + .15 * unit)) | (sil & low & (y > chin[1] + .65 * unit))}
        if n == 'back':
            s[SKIN] &= y > top + .8 * unit
        q = cut(im, sil, s)
        # the region cut knows where the collar is; the colours alone know hair from skin, ears and all
        hairy = cv2.GaussianBlur(p[HAIR - 1], (0, 0), 2.5) > .5
        q[cv2.GaussianBlur(p[CLOTH - 1], (0, 0), 3) > .6] = CLOTH
        q[(q == CLOTH) & ~one_shirt(q, chin[1] - .45 * unit)] = 0
        q = np.where(q == CLOTH, CLOTH, np.where(hairy | (y < top + .3 * unit), HAIR, SKIN)).astype(np.uint8)
        q[~sil] = 0
        # flecks: a class needs an area of its own
        for k, other in ((SKIN, HAIR), (HAIR, SKIN)):
            m, lab, st, _ = cv2.connectedComponentsWithStats((q == k).astype(np.uint8))
            for i in range(1, m):
                if st[i, cv2.CC_STAT_AREA] < .012 * unit * unit:
                    q[lab == i] = other
        if n == 'left':                                 # brows, eyes and nostrils sit inside the face; hair reaches its outline
            cs, _ = cv2.findContours((q == SKIN).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
            f = np.zeros_like(q)
            cv2.drawContours(f, [max(cs, key=cv2.contourArea)], -1, 1, -1)
            q[(f > 0) & (q != CLOTH)] = SKIN
        m, lab, st, _ = cv2.connectedComponentsWithStats((q == HAIR).astype(np.uint8))
        for i in range(1, m):                           # a shadow under the chin is not a beard: hair hangs from the head
            if st[i, 1] > top + 1.1 * unit:
                q[lab == i] = SKIN
        segs[n] = q
    tint = np.array([[0, 0, 0], [150, 190, 255], [0, 160, 0], [40, 40, 220]], np.uint8)
    sheet = []
    for n in segs:
        q = segs[n]
        if n == 'front':
            q[(q == CLOTH) & ~one_shirt(q, chin[1] - .45 * unit)] = HAIR
        q = cv2.medianBlur(q, 9)
        q[~sils[n]] = 0
        segs[n] = q
        cv2.imwrite(c.f(f'head/seg-{n}.png'), q)
        sheet.append(np.vstack([ims[n], cv2.addWeighted(ims[n], .45, tint[q], .55, 0)]))
    cv2.imwrite(c.f('scratch/seg.jpg'), np.hstack(sheet))
    return segs


def big_part(m, g):
    i = np.flatnonzero(m)
    _, lab = connected_components(g[i][:, i], directed=False)
    n = np.bincount(lab)
    out = np.zeros(len(m), bool)
    out[i[n[lab] > .05 * len(i)]] = True
    return out


def label_head(c, segs):
    z = np.load(c.f('head/placed.npz'))
    P, T = z['P'].astype(float), z['T']
    N, g, r, hz = normals(P, T), graph(T, len(P)), c.r, c.hz
    start = json.load(open(c.f('head/views-start.json')))
    blank = np.zeros((SIZE, SIZE, 3))
    F = c.head_view(blank)
    V = {'left': vp.View('left', blank, start['left'][0], np.eye(2), np.array(start['left'][1:3])),
         'back': vp.View('back', blank, F.scale, np.eye(2), np.array([SIZE - F.translation[0], F.translation[1]]))}
    V['left'].image, V['left'].mask = vp.load_image(c.f('ref/head-left.png')), segs['left'] > 0
    vv, vt = coarse(P, T, .002)
    V['left'], err = vp.register_profile(V['left'], vv, vt, hz(1.52), hz(1.42))
    print('profile off by px', round(err, 2))
    json.dump({'front': [F.scale, *F.translation], **{n: [v.scale, *map(float, v.translation)] for n, v in V.items()}}, open(c.f('head/views.json'), 'w'))
    A = vote(P, N, T, [(F, segs['front'], 2.), (V['left'], segs['left'], 1.), (vp.mirrored(V['left']), segs['left'][:, ::-1], 1.),
                       (V['back'], segs['back'], 1.)], 4, .004)
    M, Q = averaging(g), P.copy()
    for _ in range(60):
        Q = M @ Q
    rough = np.linalg.norm(Q - P, axis=1)
    tree, n3, thin = cKDTree(P[::3]), N[::3], np.zeros(len(P), bool)
    for dep in (.0025, .004, .0055, .007):              # strands: the far side is a few millimetres behind
        d, j = tree.query(P - N * dep, workers=-1)
        thin |= (d < .0012) & ((n3[j] * N).sum(1) < -.6)
    thin = thin.astype(float)
    for _ in range(25):
        rough, thin = M @ rough, M @ thin
    ax = np.abs(P[:, 0])
    # the parts of a head, front to back, are measured from the nose
    Y = P[:, 1] - (P[(ax < .01 * r) & (P[:, 2] > hz(1.45)) & (P[:, 2] < hz(1.52)), 1].min() + .1445 * r)
    tops = [(v.translation[1] - np.flatnonzero((segs[n] == CLOTH).sum(1) > 20).min()) / v.scale for n, v in V.items()]
    A[P[:, 2] > np.clip(max(tops) + .003, hz(1.4225), hz(1.475)), CLOTH] = 0
    smooth = (thin < .3) & (rough < .0006)              # a curl drawn across the cheek or neck is not the cheek
    crown = P[:, 2] > hz(1.55)
    A[crown, SKIN] *= ax[crown] < .075 * r
    row = np.flatnonzero((segs['front'][:, int(F.translation[0]) - 40:int(F.translation[0]) + 40] == HAIR).mean(1) > .8)
    if len(row):                                        # nothing above the drawn hairline is skin
        above = P[:, 2] > (F.translation[1] - row.max()) / F.scale + .008 * r
        A[above, SKIN] = 0
        A[above, HAIR] += .2
    cheek = smooth & (P[:, 2] < hz(1.50)) & (P[:, 2] > hz(1.43)) & (Y < .03 * r) & (N[:, 1] < .3)
    A[cheek, HAIR] = 0
    A[cheek, SKIN] += .3
    A[(thin < .3) & (P[:, 2] < hz(1.43)), HAIR] = 0
    l0 = settle(A, g, 60)
    hd, _ = cKDTree(P[l0 == HAIR][::20]).query(P, workers=-1)
    ear = (ax > .062 * r) & (ax < .10 * r) & (P[:, 2] > hz(1.475)) & (P[:, 2] < hz(1.545)) & (Y > -.03 * r) & (Y < .045 * r)
    up = (P[:, 2] > hz(1.40)) & (l0 != CLOTH)
    strands = up & ~ear & (thin > .5)
    # loose hair beside the jaw, only where the picture has some
    x0, y0 = F.pixels(np.array([[.066 * r, 0, hz(1.478)]]))[0]
    y1 = F.pixels(np.array([[0, 0, hz(1.425)]]))[0, 1]
    side = segs['front'][int(y0):int(y1)]
    if (side[:, int(x0):] == HAIR).sum() + (side[:, :int(2 * F.translation[0] - x0)] == HAIR).sum() > 1500:
        strands |= ~smooth & (ax > .066 * r) & (P[:, 2] > hz(1.425)) & (P[:, 2] < hz(1.478))
    dc, _ = cKDTree(P[l0 == CLOTH][::20]).query(P, workers=-1)
    collar = (dc < .010) & (P[:, 2] < max(tops) + .003)     # a collar is thin and two-sided like a strand
    A[strands & ~collar] = [0, 0, 3., 0]
    A[collar, HAIR] = 0
    ridge = up & ~ear & (hd < .02) & (rough > .0006) & ((P[:, 2] > hz(1.52)) | (Y > 0)) & (ax > .035 * r)
    A[ridge, HAIR] += .8
    lab = settle(A, g, 60)
    no = lab == 0
    _, j = cKDTree(P[~no]).query(P[no], workers=-1)
    lab[no] = lab[~no][j]
    o = np.eye(4)[lab]
    for _ in range(45):                                 # one clean hairline at the temples
        o = M @ o
    t = (ax > .045 * r) & (P[:, 2] > hz(1.475)) & (P[:, 2] < hz(1.60)) & ~ear & (lab != CLOTH)
    lab = islands(np.where(t, np.where(o[:, HAIR] > .42, HAIR, SKIN), lab), g, (6000, 6000, 400, 6000))
    core = lab == SKIN                                  # thin streaks of skin on a collar are the collar's
    for _ in range(4):
        core &= ~((g @ (~core).astype(np.float32)) > 0)
    ok = big_part(core, g)
    for _ in range(6):
        ok |= (g @ ok.astype(np.float32)) > 0
    lab[(lab == SKIN) & ~ok & (P[:, 2] < max(tops) + .003) & (Y > -.12 * r)] = CLOTH
    c.save('head/labelled.npz', P=P.astype(np.float32), T=T, l=lab)
    print('head skin/hair/cloth', np.bincount(lab, minlength=4)[1:])
    look(P, N, np.array([(0, 0, 0), (255, 205, 170), (60, 170, 60), (200, 60, 50)])[lab], c.f('scratch/lab-head.jpg'),
         (-.18 * r, .18 * r, hz(1.33), hz(1.69)))
    return P, lab


def hairy(c, rgb, models):
    """The hair in a body picture, down to the shoulders."""
    m = cv2.GaussianBlur(likely(rgb[..., ::-1], models)[HAIR - 1], (0, 0), 1.5) > .5
    m[int((c.floor - c.hz(1.33) * c.S) * len(rgb) / c.points['size'][1]):] = False
    return m & backdrop_mask(rgb)


def skin_picture(c, rgb, S, floor, cx, models):
    """1 cloth, 2 skin, 0 neither, for a body picture; skin's colours come from the drawing's own forearm and face."""
    im = rgb[..., ::-1]
    p = likely(im, models)
    s = np.where(cv2.medianBlur((cv2.GaussianBlur(p[0], (0, 0), 1.5) > .5).astype(np.uint8), 9) > 0, 2, 1).astype(np.uint8)
    s[~backdrop_mask(rgb)] = 0
    if not c.opt('bare_legs', False):                   # brown boots are not feet
        tip = max(q[1] for h in c.points['hands'].values() for q in h) + .10 * c.k * c.S
        s[int(tip * len(rgb) / c.points['size'][1]):][s[int(tip * len(rgb) / c.points['size'][1]):] == 2] = 1
    m, lab, st, _ = cv2.connectedComponentsWithStats((s == 2).astype(np.uint8))
    for i in range(1, m):                               # shade on a pale shirt: a face or an arm is bigger than that
        if st[i, cv2.CC_STAT_AREA] < .008 * (s > 0).sum() and st[i, 1] > (c.floor - c.hz(1.36) * c.S) * len(rgb) / c.points['size'][1]:
            s[lab == i] = 1
    return s


def arm_models(c, rgb):
    """Skin against cloth, from the drawing: hands, forearms and face against the shirt's whole front, the sleeves, the legs."""
    im = rgb[..., ::-1]
    h, w = im.shape[:2]
    sil = backdrop_mask(rgb)
    seg, lab = np.zeros((h, w), np.uint8), cv2.cvtColor(im, cv2.COLOR_BGR2LAB).astype(float)
    y = np.mgrid[:h, :w][0]
    J = {k: np.array(v, float) for k, v in c.points['body'].items()}
    poly = lambda pts: cv2.fillPoly(np.zeros((h, w), np.uint8), [np.round(pts).astype(np.int32)], 1) > 0  # noqa: E731

    def limb(a, b, t0, t1, wide):
        z = np.zeros((h, w), np.uint8)
        cv2.line(z, *(tuple(np.round(a + (b - a) * t).astype(int).tolist()) for t in (t0, t1)), 1, max(3, int(wide * c.k * c.S)))
        return (z > 0) & sil
    trunk = poly([J['l_shoulder'], J['r_shoulder'], J['r_hip'], J['l_hip']])
    seg[trunk & (y > c.floor - c.hz(1.30) * c.S) & sil] = CLOTH
    seg[(y > max(J['l_hip'][1], J['r_hip'][1])) & (np.abs(np.arange(w) - c.cx) < 1.6 * abs(J['l_hip'][0] - c.cx)) & sil] = CLOTH
    skin = np.zeros((h, w), bool)
    for s in 'lr':
        hand = np.array(c.points['hands'][s])
        skin |= poly(cv2.convexHull(hand[[0, 5, 9, 13, 17]].astype(np.float32))[:, 0]) & sil
        el, wr = J[f'{s}_elbow'], J[f'{s}_wrist']
        fore = limb(el, wr, .85, 1., .035)                # next to the hand: skin unless the sleeve is long
        if np.linalg.norm(np.median(lab[fore], 0) - np.median(lab[skin], 0)) < np.linalg.norm(np.median(lab[fore], 0) - np.median(lab[trunk & sil], 0)):
            skin |= limb(el, wr, .6, 1., .035)
        else:
            seg[limb(el, wr, .2, .8, .035)] = CLOTH
        up = limb(J[f'{s}_shoulder'], el, .15, .7, .06)
        if np.linalg.norm(np.median(lab[up], 0) - np.median(lab[skin], 0)) > np.linalg.norm(np.median(lab[up], 0) - np.median(lab[trunk & sil], 0)):
            seg[up] = CLOTH
    seg[skin] = SKIN
    f = np.zeros((h, w), np.uint8)
    cv2.fillPoly(f, [cv2.convexHull(c.face[[2, 14, 29, 31, 35, 4, 12]].astype(np.float32)).astype(np.int32)], 1)
    seg[f > 0] = SKIN
    # an apron the colour of skin still differs from it in the pair: learn() needs the third class, so hair is the drawing's own
    seg[(y < c.points['box'][1] + .25 * (c.face[19:25, 1].min() - c.points['box'][1])) & sil] = HAIR
    return learn(im, seg)


def label_body(c, segs, hP, hl):
    r, hz, k = c.r, c.hz, c.k
    z = np.load(c.f('body/fit.npz'))
    P, T = big_pieces(z['V'].astype(float), z['T'], 1000)
    N, g = normals(P, T), graph(T, len(P))

    def slab(X, sign):                                   # the front or back face of the chest, as depths on a grid
        a = np.full((40, 40), np.nan)
        q = ((X[:, [0, 2]] - [-.14 * r, hz(1.36)]) / .007).astype(int)
        ok = ((X[:, [0, 2]] >= [-.14 * r, hz(1.36)]) & (q < 40)).all(1)
        o = np.argsort(-sign * X[ok, 1])
        a[q[ok][o, 1], q[ok][o, 0]] = X[ok][o, 1]
        return a
    sides = [*range(0, 12), *range(28, 40)]
    shift = np.nanmedian(np.r_[(slab(P, -1) - slab(hP, -1))[:14][:, sides].ravel(), (slab(P, 1) - slab(hP, 1))[:14].ravel()])
    np.save(c.f('head/shift.npy'), shift)
    hP = hP + [0, shift, 0]
    front = np.asarray(cv2.imread(c.f('ref/front.png'))[..., ::-1])
    vv, vt = coarse(P, T, .004)
    views, cams = {}, [c.front_view(front / 255.)]
    pics = [front]
    for n in ('left', 'right', 'back'):
        if n == 'right' and not (c.work / 'ref/right.png').exists():
            continue
        im = cv2.resize(cv2.imread(c.f(f'ref/{n}.png')), front.shape[1::-1], interpolation=cv2.INTER_AREA)[..., ::-1]
        v, q = vp.register_by_silhouette(n, im / 255., vv, vt, c.S)
        im = into_front_frame(c, n, np.ascontiguousarray(im), float(v.translation[0]), front)
        if n != 'back':
            im = same_foot(c, n, im, P)
        cv2.imwrite(c.f(f'body/{n}.png'), im[..., ::-1])
        v = vp.View(n, im / 255., c.S, np.eye(2), np.array([im.shape[1] / 2, c.floor]))
        views[n] = [c.S, im.shape[1] / 2, c.floor, float(q)]
        cams.append(v)
        pics.append(im)
        print('body', n, 'overlap', round(float(q), 3))
    json.dump(views, open(c.f('body/views.json'), 'w'))
    models = arm_models(c, front)
    pic = [skin_picture(c, i, c.S, c.floor, c.cx, models) for i in pics]
    tint = np.array([[0, 0, 0], [40, 40, 200], [150, 190, 255]], np.uint8)
    cv2.imwrite(c.f('scratch/seg-body.jpg'), np.hstack([cv2.addWeighted(i[..., ::-1].astype(np.uint8), .5, tint[s], .5, 0) for i, s in zip(pics, pic)]))
    A = vote(P, N, T, [(v, s, 1.5 if v.name == 'front' else 1.) for v, s in zip(cams, pic)], 3, .006)
    zz = P[:, 2]
    lab, fr = np.zeros(len(P), int), np.full(len(P), -1.)
    cuffs = {}
    for s, sd in (('l', 1), ('r', -1)):
        el, wr = c.joint(f'{s}_elbow'), c.joint(f'{s}_wrist')
        el, wr = np.array([el[0], 0, el[1]]), np.array([wr[0], 0, wr[1]])
        ln = np.linalg.norm(wr - el)
        a = (wr - el) / ln
        rel = P - el
        al = rel @ a
        q = (P[:, 0] * sd > .55 * abs(el[0])) & (al > -.4 * ln) & (np.abs(rel[:, 2] * a[0] - rel[:, 0] * a[2]) < .5 * ln)
        near = q & (al > -.05) & (al < ln * 1.02)
        cy = np.median(P[near & (al > .3 * ln), 1])
        rel[:, 1] -= cy
        e2 = np.cross(a, [0, 1., 0])
        th, rad = np.arctan2(rel @ e2, rel[:, 1]), np.linalg.norm(np.cross(rel, a), axis=1)
        seen = near & (A.sum(1) > .5) & (rad < .13 * k)
        ts = np.linspace(-.04, ln, 121)
        B = []
        for b in np.linspace(-np.pi, np.pi, 49)[:-1] + .065:
            m = seen & (np.abs(th - b) < .065)
            if m.sum() < 40:
                continue
            o, skin = al[m], A[m, 2] > A[m, 1]
            er = np.array([((o > t) != skin).mean() for t in ts])
            if er.min() < .15:
                B.append((b, ts[er.argmin()]))
        B = np.array(B)
        X = lambda t: np.c_[np.ones_like(t), np.cos(t), np.sin(t)]  # noqa: E731
        w = np.ones(len(B))
        for _ in range(15):                               # a cuff is a slanted ring: height, tilt
            co = np.linalg.lstsq(np.r_[X(B[:, 0]) * w[:, None], np.diag([0, .6, .6])], np.r_[B[:, 1] * w, 0, 0, 0], rcond=None)[0]
            e = np.abs(X(B[:, 0]) @ co - B[:, 1])
            w = 1 / (1 + (e / .004) ** 2)
        print(f'{s} cuff {co[0] / ln:.2f} of the way from elbow to wrist, tilt cm {np.hypot(*co[1:]) * 100:.1f}, rays {len(B)}, off by mm {np.median(e) * 1000:.1f}')
        lim = X(th) @ co
        q &= (rad < np.where(al > .85 * ln, .15, .08) * k) | (al > .9 * ln)
        lab[q], fr[q] = (al > lim)[q], (al - lim)[q]
        cuffs[s] = co.tolist()
    # round the neck the close-up decides
    _, j = cKDTree(hP[::2]).query(P[zz > hz(1.30)], workers=-1)
    hi = np.flatnonzero(zz > hz(1.30))
    h2 = hl[::2][j]
    q = np.where(h2 == SKIN, 1, np.where(h2 == HAIR, 2, 0))
    q[(P[hi, 2] > hz(1.41)) & (h2 != CLOTH)] = 2
    q[P[hi, 2] > hz(1.475)] = 2
    q[np.abs(P[hi, 0]) > .13 * r] = 0
    lab[hi] = q
    lab = islands(lab, g, 3000)
    F = cams[0]
    H = c.head_view(None).pixels(P)
    mid = np.median(P[(np.abs(zz - hz(1.38)) < .02) & (np.abs(P[:, 0]) < .1 * r), 1])
    m = np.flatnonzero((zz > hz(1.30)) & (np.abs(P[:, 0]) < .10 * r) & (H >= 0).all(1) & (H < SIZE).all(1) & (P[:, 1] < mid))
    seg = segs['front'][H[m, 1].astype(int), H[m, 0].astype(int)]
    px = F.pixels(P)
    Z = zbuf(px - .5, F.depth(P), T, *front.shape[:2])
    vis = P[m, 1] < Z[px[m, 1].astype(int), px[m, 0].astype(int)] + .006
    s_ = m[(seg == SKIN) & vis]
    lab[s_] = np.where(zz[s_] > hz(1.41), 2, 1)
    lab[m[(seg == CLOTH) & vis & (lab[m] == 2) & (zz[m] < hz(1.45))]] = 0
    lab = islands(lab, g, 150)
    c.save('body/labelled.npz', P=P.astype(np.float32), T=T, l=lab, fr=fr.astype(np.float32))
    print('body cloth/skin/head', np.bincount(lab, minlength=3))
    look(P, N, np.array([(170, 80, 60), (255, 205, 170), (60, 170, 60)])[lab], c.f('scratch/lab-body.jpg'),
         (-.32 * c.spec['height_m'], .32 * c.spec['height_m'], 0, c.spec['height_m']))


if __name__ == '__main__':
    c = Character(sys.argv[1])
    segs = segment(c)
    label_body(c, segs, *label_head(c, segs))
