"""Skin, hair and cloth on both scans, from the pictures.

  python label.py <character.json>

The close-ups are cut into skin, hair and cloth: seeds from the face's landmarks, colours learned from those seeds, so no
colour is assumed. Each picture then votes for the vertices it sees. On the body only the arms are split: where the cuff
crosses the forearm is fitted as a slanted ring. Look at scratch/seg.jpg, scratch/lab-head.jpg and scratch/lab-body.jpg.
"""
import json
import sys

import codes as codes_
import cv2
import ears
import numpy as np
from common import (CLOTH, CORES, HAIR, SKIN, Character, at_neckline, averaging, backdrop_mask, big_pieces, coarse, drawn_shape, graph, islands, look, normals, on_the_neck,
                    settle, vote, vp, zbuf)
from scipy import ndimage, sparse
from scipy.sparse import csgraph
from scipy.sparse.csgraph import breadth_first_order, connected_components, maximum_flow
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


def into_front_frame(c, name, im, tx, front, codes=None):
    """A side or back picture at the drawing's scale and floor, each row at the height the drawing shows it: by colour from the
    side (where the hem and the boots begin), by outline from behind. `codes`, its colour-coded map, goes the same way."""
    h, w = im.shape[:2]
    step, tall = 4, lambda m: np.flatnonzero(m.any(1))[[0, -1]].astype(float)
    a, b = tall(backdrop_mask(front)), tall(backdrop_mask(im))
    k = (a[1] - a[0]) / (b[1] - b[0])                       # crown to sole, the one length every picture shares
    at = np.float32([[k, 0, w / 2 - tx * k], [0, k, a[0] - b[0] * k]])
    im = cv2.warpAffine(im, at, (w, h), flags=cv2.INTER_AREA, borderMode=cv2.BORDER_REPLICATE)
    codes = None if codes is None else cv2.warpAffine(codes, at, (w, h), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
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
    return both(im, codes, np.tile(np.arange(w, dtype=np.float32), (h, 1)), np.repeat(y[:, None], w, 1))


def both(im, codes, x, y):
    """One warp for a picture and its colour codes."""
    return (cv2.remap(im, x, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE),
            None if codes is None else cv2.remap(codes, x, y, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE))


def same_foot(c, name, im, P, codes=None):
    """The near foot stretched from toe to heel onto the body's own; a redrawn boot shorter than the drawing's paints a second toe."""
    h, w = im.shape[:2]
    H = c.spec['height_m']
    sole = P[(P[:, 0] * (1 if name == 'left' else -1) > 0) & (P[:, 2] < .02 * H)]
    if len(sole) < 50:
        return im, codes
    x = vp.View(name, im, c.S, np.eye(2), np.array([w / 2, c.floor])).pixels(sole)[:, 0]
    rows = backdrop_mask(im)[int(c.floor - .02 * H * c.S):int(c.floor - .006 * H * c.S)]
    cols = np.flatnonzero(rows.sum(0) > 3)                 # so near the floor only the near foot shows
    (a, b), (p, q) = np.percentile(x, [.5, 99.5]), (cols[0], cols[-1])
    k = (q - p) / (b - a)
    print('body', name, 'foot', round(float(b - a)), 'px long, drawn', int(q - p))
    if not .7 < k < 1.4:
        return im, codes
    up = (c.floor - np.arange(h)) / (H * c.S)
    t = np.clip((.13 - up) / .06, 0, 1)[:, None]            # whole over the foot, gone by the ankle
    X = np.arange(w)[None] * np.ones((h, 1))
    return both(im, codes, ((1 - t) * X + t * (p + (X - a) * k)).astype(np.float32), np.repeat(np.arange(h, dtype=np.float32)[:, None], w, 1))


def same_outline(im, sil, front, coded=None):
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
    y = np.repeat(y[:, None], SIZE, 1)
    if coded is not None:                              # its map goes the same way
        coded = cv2.remap(cv2.warpAffine(coded, at, (SIZE, SIZE), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE), x, y, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
    return cv2.remap(im, x, y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE), coded


def one_shirt(q, highest):
    """A collar may stand as high as the mouth, but it is one piece with the shirt."""
    cloth = ((q == CLOTH) & (np.arange(SIZE)[:, None] > highest)).astype(np.uint8)
    m, lab = cv2.connectedComponents(cv2.dilate(cloth, np.ones((21, 21))))      # across the dark line under a collar
    return np.isin(lab, np.setdiff1d(np.unique(lab[SIZE - 60:]), 0)) & (cloth > 0)


def other_brow(im, seg, brow, face):
    """A lock of hair may touch one eyebrow and hide that it is one: it is where its twin's mirror image is, in its twin's colour."""
    r, l = face[36:42].mean(0), face[42:48].mean(0)  # noqa: E741
    lab = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 2)
    out, eye = seg.copy(), np.linalg.norm(l - r)
    n, cc = cv2.connectedComponents(brow.astype(np.uint8))
    y, x = np.mgrid[:SIZE, :SIZE]
    for i in range(1, n):
        m = cc == i
        at = np.array([x[m].mean(), y[m].mean()])
        near, far = sorted((r, l), key=lambda e: np.linalg.norm(at - e))
        if np.linalg.norm(at - near) > .8 * eye:
            continue
        twin = cv2.warpAffine(m[:, ::-1].astype(np.uint8), np.float32([[1, 0, far[0] - (SIZE - 1 - near[0])], [0, 1, far[1] - near[1]]]), (SIZE, SIZE))
        zone = (cv2.dilate(twin, np.ones((int(.1 * eye) | 1,) * 2)) > 0) & (out == HAIR)
        own, hair, skin = np.median(lab[m], 0), np.median(lab[(out == HAIR) & ~zone], 0), np.median(lab[(out == SKIN) & ~brow], 0)
        off = [np.linalg.norm(lab - q, axis=2) for q in (own, skin, hair)]
        like = zone & (np.minimum(off[0], off[1]) < off[2])
        k, dd, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(like.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7))))
        if k > 1:
            j = 1 + st[1:, 4].argmax()
            if st[j, 4] > .3 * m.sum():
                out[(cv2.dilate((dd == j).astype(np.uint8), np.ones((9, 9))) > 0) & (out == HAIR)] = SKIN
        m, dd, st, _ = cv2.connectedComponentsWithStats((out == HAIR).astype(np.uint8))      # crumbs of it left on the lid
        out[(dd > 0) & (st[dd, 4] < .1 * st[1:, 4].max())] = SKIN
    return out


def hair_by_colour(im, seg, brow):
    """A coded picture leaves out the dark hair inside a curl, and a lock beside an eyebrow passes for one. What has the hair's
    colour and touches the hair is hair; the eyebrows' colour only counts as theirs below their upper edge."""
    lab = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2LAB).astype(np.float32), (0, 0), 1.5)

    def tones(m, k):
        q = lab[cv2.erode(m.astype(np.uint8), np.ones((7, 7))) > 0]
        if len(q) < 50 * k:
            return np.zeros((0, 3), np.float32)
        cv2.setRNGSeed(1)
        q = q[np.random.default_rng(0).permutation(len(q))[:20000]]
        return cv2.kmeans(q, k, None, (3, 30, .5), 3, cv2.KMEANS_PP_CENTERS)[2]
    y = np.mgrid[:len(seg), :seg.shape[1]][0]
    low = y > (np.flatnonzero(brow.any(1)).min() if brow.any() else len(seg))
    hair, skin, brows = tones(seg == HAIR, 5), tones((seg == SKIN) & ~brow & (cv2.dilate(brow.astype(np.uint8), np.ones((25, 25))) == 0), 6), tones(brow, 3)
    if not len(hair) or not len(skin):
        return seg
    skin = skin[np.linalg.norm(skin[:, None] - hair, axis=2).min(1) > 18]          # skin tones that are not themselves missed hair
    to = lambda q: np.min([np.linalg.norm(lab - t, axis=2) for t in q], 0) if len(q) else np.full(seg.shape, 1e9)  # noqa: E731
    like = (to(hair) < to(skin)) & (~low | (to(hair) < to(brows))) & ((seg == HAIR) | (seg == SKIN))
    like = cv2.morphologyEx(like.astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5)))
    _, cc = cv2.connectedComponents(np.where(seg == HAIR, 1, like).astype(np.uint8))
    _, big, st, _ = cv2.connectedComponentsWithStats((seg == HAIR).astype(np.uint8))
    main = big == 1 + st[1:, 4].argmax()
    out = seg.copy()
    out[(like > 0) & np.isin(cc, np.setdiff1d(np.unique(cc[main]), 0))] = HAIR
    bare = (seg == HAIR) & (to(skin) < .9 * to(hair)) & (to(skin) < 35)            # and what has the skin's colour and touches the skin is skin
    bare = cv2.morphologyEx(bare.astype(np.uint8), cv2.MORPH_OPEN, np.ones((7, 7)))
    _, cc = cv2.connectedComponents(np.where(seg == SKIN, 1, bare).astype(np.uint8))
    _, big, st, _ = cv2.connectedComponentsWithStats((seg == SKIN).astype(np.uint8))
    out[(bare > 0) & np.isin(cc, np.setdiff1d(np.unique(cc[big == 1 + st[1:, 4].argmax()]), 0))] = SKIN
    # crumbs left between the two
    for k, other in ((HAIR, SKIN), (SKIN, HAIR)):
        _, cc, st, _ = cv2.connectedComponentsWithStats((out == k).astype(np.uint8))
        out[(cc > 0) & (st[cc, 4] < .003 * (seg == HAIR).sum())] = other
    print(f'  corrected by its colours: {int(((out == HAIR) & (seg != HAIR)).sum())} px more hair, {int(((out == SKIN) & (seg != SKIN)).sum())} px more skin')
    return out


def segment(c):
    face = (c.face * 1. - c.head_box[:2]) * SIZE / c.head_box[2]
    brow, chin = face[17:27, 1].min(), face[8]
    unit = chin[1] - face[36:48, 1].mean()             # about 323 px on a 1024 close-up
    y, x = np.mgrid[:SIZE, :SIZE]
    ims = {n: cv2.imread(c.f(p)) for n, p in (('front', 'head/front.png'), ('left', 'ref/head-left.png'), ('back', 'ref/head-back.png'))}
    ims = {n: cv2.resize(i, (SIZE, SIZE), interpolation=cv2.INTER_AREA) for n, i in ims.items()}
    sils = {n: backdrop_mask(i[..., ::-1]) for n, i in ims.items()}
    exact = {n: cv2.imread(c.f(f'ref/map-head-{n}.png')) for n in ('left', 'back')} if c.opt('maps', 'redrawn') == 'exact' else {}
    exact = {n: cv2.resize(i, (SIZE, SIZE), interpolation=cv2.INTER_NEAREST) for n, i in exact.items() if i is not None}
    if c.opt('maps', 'redrawn') == 'exact' and (c.work / 'head/front-moved.npy').exists() and (c.work / 'ref/map-head-front.png').exists():
        at = cv2.resize(cv2.imread(c.f('ref/map-head-front.png')), (SIZE, SIZE), interpolation=cv2.INTER_NEAREST)
        exact['front'] = cv2.warpAffine(at, np.load(c.f('head/front-moved.npy')), (SIZE, SIZE), flags=cv2.INTER_NEAREST)
    ims['back'], exact['back'] = same_outline(ims['back'], sils['back'], sils['front'], exact.get('back'))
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
    for n in ims:                                       # a coded picture of the head knows better than its colours
        coded = cv2.imread(c.f(f'ref/map-head-{n}.png'))
        if coded is None:
            continue
        if exact.get(n) is not None:
            k, off = codes_.read(np.ascontiguousarray(exact[n][..., ::-1]), 3)[0], 0.
        else:
            k, off = codes_.over(np.ascontiguousarray(ims[n][..., ::-1]), coded[..., ::-1], ['skin', 'hair', 'cloth'])
        print('head map', n, 'outline off by', f'{off:.1%}', '' if off < .08 else '- LOOK at scratch/seg.jpg; draw it again if the outlines differ')
        q = np.array([0, SKIN, CLOTH, HAIR], np.uint8)[k]            # painted red, green, blue
        _, (yy, xx) = ndimage.distance_transform_edt(q == 0, return_indices=True)
        segs[n] = np.where(sils[n], q[yy, xx], 0).astype(np.uint8)
        # eyebrows are painted on the face, not modelled as hair: a patch of hair with skin all round it is skin
        m, lab, st, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx((segs[n] == HAIR).astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9))))
        alone = np.zeros((SIZE, SIZE), bool)
        for i in range(1, m):
            ring = (cv2.dilate((lab == i).astype(np.uint8), np.ones((25, 25))) > 0) & (lab != i)
            if st[i, 4] < .3 * st[1:, 4].max() and (segs[n][ring] == SKIN).mean() > .7:
                segs[n][cv2.dilate((lab == i).astype(np.uint8), np.ones((15, 15))) > 0] = SKIN
                alone |= lab == i
        if n == 'front' and alone.any():
            segs[n] = other_brow(ims[n], segs[n], alone, face)
        if n == 'front' and c.creature:
            segs[n] = hair_by_colour(ims[n], segs[n], alone)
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


def whole_ears(c, segs, P, T, view):
    """Where the side picture shows an ear, the scan's is flattened and the template's is laid over the drawn one.

    Returns the head without its own ears and, for each vertex, 1 under a new ear and between 0 and 1 just round it."""
    r, hz, none = c.r, c.hz, np.zeros(len(P))
    im = cv2.resize(cv2.imread(c.f('ref/head-left.png')), (SIZE, SIZE), interpolation=cv2.INTER_AREA)
    cv2.imwrite(c.f('head/left.png'), im)
    for f in ('head/ears.npz',):
        if (c.work / f).exists():
            (c.work / f).unlink()
    nose = P[(np.abs(P[:, 0]) < .01 * r) & (P[:, 2] > hz(1.45)) & (P[:, 2] < hz(1.52)), 1].min()
    at, tall = view.pixels(np.array([[0, nose + .1545 * r, hz(1.51)]]))[0], .062 * r * view.scale
    zone = segs['left'][int(at[1] - .5 * tall):int(at[1] + .5 * tall), int(at[0] - .5 * tall):int(at[0] + .5 * tall)]
    if c.opt('ears', 'scan' if c.creature else 'template') != 'template' or (zone == SKIN).mean() < .35:
        print('ears: hidden by hair or switched off; the scan keeps its own')
        return P, none
    tpl = ears.template()
    M, score, fit = ears.fit(im, segs['left'], at, tall, tpl)
    seen = ears.drawn(c, segs['front'])
    q = np.c_[tpl[0][tpl[2] > .5][:, 1:], np.ones((tpl[2] > .5).sum())] @ M.T
    lobe = (view.translation[1] - q[:, 1].max()) / view.scale
    rise = float(np.clip(seen[0] - lobe, -.02, .02)) if seen else 0.
    print(f'ears: match {score:.2f}, {np.ptp(q[:, 1]) / view.scale * 100:.1f} cm tall, moved {rise * 1000:+.0f} mm to the front picture\'s height,',
          f'standing out to {seen[1] * 100:.1f} cm' if seen else 'hidden from the front')
    # the picture's ear goes where the head's ear is, for the labels and the paint alike
    im = ears.shifted(im, fit[:2], fit[2], rise * view.scale)
    segs['left'] = ears.shifted(segs['left'], fit[:2], fit[2], rise * view.scale, True)
    cv2.imwrite(c.f('head/left.png'), im)
    cv2.imwrite(c.f('head/seg-left.png'), segs['left'])
    out, foot = {}, none.copy()
    y, z = (q[:, 0] - view.translation[0]) / view.scale, (view.translation[1] - q[:, 1]) / view.scale + rise
    ring = cv2.convexHull(np.stack([y, z], 1).astype(np.float32))
    near = np.flatnonzero((np.abs(P[:, 0]) > .045 * r) & (np.abs(P[:, 1] - y.mean()) < .06 * r) & (np.abs(P[:, 2] - z.mean()) < .06 * r))
    d = np.array([cv2.pointPolygonTest(ring, (float(a), float(b)), True) for a, b in P[near][:, 1:]])
    foot[near] = np.clip(1 + d / .006, 0, 1)
    P = ears.flatten(P, T, foot > 0)
    for s, sg in (('l', 1), ('r', -1)):
        out[s + '_V'], out[s + '_T'], out[s + '_e'] = ears.place(P, T, M, view, rise, seen[1] if seen else None, sg, tpl)
    c.save('head/ears.npz', **out)
    return P, foot


def off_the_ears(c, P, T, lab):
    """Locks of hair that hang over an ear and are grown to it in the scan: hair to their very tips, though the pictures show an ear there.

    A tip is round whichever way one goes across it, an ear's rim only one way. From the tips and the hair above, the cut that
    costs least parts hair from ear; along the crease where a lock lies on the ear it costs next to nothing."""
    g, lab = graph(T, len(P)).tocsr(), lab.copy()
    M, S = averaging(g), P.copy()
    for _ in range(6):
        S = M @ S
    N, h = normals(S, T), g.tocoo()
    i, j, way = h.row, h.col, S[h.col] - S[h.row]
    size = np.linalg.norm(way, axis=1) + 1e-9
    bend = ((N[j] - N[i]) * way).sum(1) / size ** 2                    # 1 / m: below 0 in a crease
    mean, least = np.bincount(i, bend, len(P)) / np.maximum(np.bincount(i, minlength=len(P)), 1), np.full(len(P), 1e9)
    np.minimum.at(least, i, bend)
    for _ in range(2):
        mean, least = M @ mean, M @ least
    cost, found = (100 * np.exp(np.minimum(bend, 0) / 60) + 1).astype(np.int32), 0
    side_of, r, hz = P[:, 0] / c.r, c.r, c.hz
    for s in (1, -1):
        beside = (side_of * s > .07) & (P[:, 2] > hz(1.48)) & (P[:, 2] < hz(1.53))
        if not beside.any():
            continue
        y = np.median(P[beside, 1])
        near = (side_of * s > .045) & (P[:, 2] > hz(1.46)) & (P[:, 2] < hz(1.57)) & (np.abs(P[:, 1] - y) < .05 * r)
        ear = near & (lab == SKIN) & (side_of * s > .066) & (np.abs(P[:, 1] - y) < .035 * r)
        if ear.sum() < 200:
            continue
        top, low = P[ear, 2].max(), np.percentile(P[ear, 2], 35)
        near &= (P[:, 2] > low - .004) & (P[:, 2] < top + .012)
        tip = np.flatnonzero(near & ((mean > 12) | (least > 150)))
        first = np.flatnonzero(least[tip] > 150)
        lock = np.zeros(len(P), bool)
        if len(first):                                                 # the tip and 12 mm of the lock behind it
            far = csgraph.dijkstra(sparse.csr_matrix((size, (i, j)), (len(P),) * 2)[tip][:, tip], indices=first, min_only=True, limit=.012)
            lock[tip[np.isfinite(far)]] = True
        a, b = lock | (near & (lab == HAIR) & (P[:, 2] > top - .002)), near & (lab == SKIN) & (P[:, 2] < low) & ~lock
        k = np.flatnonzero(near)
        n, at = len(k), np.full(len(P), -1)
        at[k] = np.arange(n)
        q, a, b = (at[i] >= 0) & (at[j] >= 0), at[k[a[k]]], at[k[b[k]]]
        if not len(a) or not len(b):
            continue
        C = sparse.csr_matrix((np.r_[cost[q], np.full(len(a) + len(b), 10 ** 6, np.int32)], (np.r_[at[i[q]], np.full(len(a), n), b], np.r_[at[j[q]], a, np.full(len(b), n + 1)])), (n + 2, n + 2))
        left = C - maximum_flow(C, n, n + 1).flow
        left.data = np.maximum(left.data, 0)
        left.eliminate_zeros()
        mine = breadth_first_order(left, n, return_predecessors=False)
        mine = k[mine[mine < n]]
        mine = mine[lab[mine] == SKIN]
        found += len(mine)
        lab[mine] = HAIR
    if found:
        print(f'locks over the ears: {found} points are hair, not ear')
    return lab


def by_marks(c, view, P):
    """The side close-up laid on by the setting `side_face`: the heights of its pupil and of the underside of its chin, and where its
    nose ends, in pixels of a picture 1024 across. For a face whose drawn profile is not the sculpted one."""
    eye, chin, nose = c.opt('side_face', None)
    z = (c.floor - c.face[36:48, 1].mean()) / c.S
    s = (chin - eye) / (z - c.chin_z)
    face = P[(np.abs(P[:, 0]) < .01 * c.r) & (P[:, 2] > c.chin_z) & (P[:, 2] < z)]
    x = vp.VIEW_AXES['left'][0] @ face[face[:, 1].argmin()]
    print(f'side close-up by its marks: {s / view.scale:.2f} times the size its outline gave')
    return vp.View('left', view.image, s, np.eye(2), np.array([nose - s * x, chin + s * c.chin_z]), mask=view.mask)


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
    if c.opt('side_face', None):
        V['left'] = by_marks(c, V['left'], P)
    elif err > 12:
        print('LOOK: the side close-up does not fit the sculpted face; ear, jaw and hair will be painted in the wrong place. Set "side_face"')
    P, foot = whole_ears(c, segs, P, T, V['left'])
    N = normals(P, T)
    json.dump({'front': [F.scale, *F.translation], **{n: [v.scale, *map(float, v.translation)] for n, v in V.items()}}, open(c.f('head/views.json'), 'w'))
    put = {'front': segs['front'], 'left': segs['left'], 'right': segs['left'][:, ::-1], 'back': segs['back']}
    put = {n: c.pinned('head-' + n, np.ascontiguousarray(q), SIZE, True) for n, q in put.items()}
    A = vote(P, N, T, [(F, put['front'], 2.), (V['left'], put['left'], 1.), (vp.mirrored(V['left']), put['right'], 1.), (V['back'], put['back'], 1.)], 4, .004)
    if c.creature:                       # big ears hide the hair behind them, and never quite where the picture has them
        A = behind_ears(c, segs, P, N, T, A, (F, V))
    seen = A.sum(1)
    if c.creature:                       # no human's proportions to go by: the coded pictures say it all
        lab = settle(A, g, 60)
        lab[locks(c, segs, P, N, F, g, lab)] = HAIR
        lab = islands(lab, g, (6000, max(3000, int(.03 * (lab == SKIN).sum())), 1500, 6000))
        lab[off_the_neck(P, lab, c.chin_z)] = CLOTH
        return head_done(c, P, T, N, lab, seen)
    M, Q = averaging(g), P.copy()
    for _ in range(60):
        Q = M @ Q
    rough = np.linalg.norm(Q - P, axis=1)
    tree, n3, thin = cKDTree(P[::3]), N[::3], np.zeros(len(P), bool)
    for dep in (.0025, .004, .0055, .007):              # strands: the far side is a few millimetres behind
        d, j = tree.query(P - N * dep, workers=CORES)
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
    hd, _ = cKDTree(P[l0 == HAIR][::20]).query(P, workers=CORES)
    ear = (ax > .062 * r) & (ax < .10 * r) & (P[:, 2] > hz(1.475)) & (P[:, 2] < hz(1.545)) & (Y > -.03 * r) & (Y < .045 * r)
    ear |= foot > 0
    A[foot > .5] = [0, 3., 0, 0]
    A[(foot > 0) & (foot <= .5), CLOTH] = 0
    up = (P[:, 2] > hz(1.40)) & (l0 != CLOTH)
    strands = up & ~ear & (thin > .5)
    # loose hair beside the jaw, only where the picture has some
    x0, y0 = F.pixels(np.array([[.066 * r, 0, hz(1.478)]]))[0]
    y1 = F.pixels(np.array([[0, 0, hz(1.425)]]))[0, 1]
    side = segs['front'][int(y0):int(y1)]
    if (side[:, int(x0):] == HAIR).sum() + (side[:, :int(2 * F.translation[0] - x0)] == HAIR).sum() > 1500:
        strands |= ~smooth & (ax > .066 * r) & (P[:, 2] > hz(1.425)) & (P[:, 2] < hz(1.478))
    dc, _ = cKDTree(P[l0 == CLOTH][::20]).query(P, workers=CORES)
    collar = (dc < .010) & (P[:, 2] < max(tops) + .003)     # a collar is thin and two-sided like a strand
    A[strands & ~collar] = [0, 0, 3., 0]
    A[collar, HAIR] = 0
    ridge = up & ~ear & (hd < .02) & (rough > .0006) & ((P[:, 2] > hz(1.52)) | (Y > 0)) & (ax > .035 * r)
    A[ridge, HAIR] += .8
    lab = settle(A, g, 60)
    no = lab == 0
    _, j = cKDTree(P[~no]).query(P[no], workers=CORES)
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
    lab, whole = whole_parts(c, P, N, g, lab)
    if c.opt('strands', 'as scanned') == 'smooth':
        lab = bare_cheeks(c, P, N, lab)
    if not foot.any():                                  # the scan's own ears, with whatever hung over them
        lab = off_the_ears(c, P, T, lab)
    seen = np.maximum(seen, whole)
    return head_done(c, P, T, N, lab, seen)


def bare_cheeks(c, P, N, lab, thick=.026):
    """Loose strands hang clear of a face; the cheek and jaw behind them are skin, though the pictures show hair there."""
    k = (lab == HAIR) & (P[:, 2] < c.hz(1.515)) & (P[:, 2] > c.hz(1.42)) & (P[:, 1] < np.median(P[lab == SKIN, 1]) + .03 * c.r)
    q = np.flatnonzero(k)
    if not len(q):
        return lab
    tree, strand = cKDTree(P), np.zeros(len(q), bool)
    for dep in np.arange(.002, thick, .002):
        d, j = tree.query(P[q] - N[q] * dep, workers=CORES)
        strand |= (d < .0016) & ((N[j] * N[q]).sum(1) < -.4)
    lab = lab.copy()
    lab[q[~strand]] = SKIN
    return lab


def thin_parts(P, N, g, least=200):
    """The connected pieces of what has its far side a few millimetres behind it: loose strands, a collar, laces, ears, an eyelid's edge."""
    tree, thin = cKDTree(P), np.zeros(len(P), bool)
    for dep in (.002, .0035, .005, .0065, .008):
        d, j = tree.query(P - N * dep, workers=CORES)
        thin |= (d < .0016) & ((N[j] * N).sum(1) < -.4)
    i = np.flatnonzero(thin)
    _, cc = connected_components(g[i][:, i], directed=False)
    order = np.argsort(cc, kind='stable')
    return [q for q in np.split(i[order], np.flatnonzero(np.diff(cc[order])) + 1) if len(q) >= least]


def whole_parts(c, P, N, g, lab):
    """A strand is hair to its tip and a collar cloth on both its sides, whatever a picture shows a little to the side of them."""
    lab, sure, eyes = lab.copy(), np.zeros(len(P), bool), c.metres(c.face[36:48])
    lo, hi = eyes.min(0) - .015, eyes.max(0) + .015
    for q in thin_parts(P, N, g):
        n, mid = np.bincount(lab[q], minlength=4), np.median(P[q], 0)
        k = n[1:].argmax() + 1
        if lo[0] < mid[0] < hi[0] and lo[1] < mid[2] < hi[1] and np.ptp(P[q, 2]) < .03:
            k = SKIN                                                  # an eyelid
        elif k == SKIN and mid[2] < c.chin_z - .02:                   # no neck is that thin: a lace, a button band
            k = CLOTH
        if n[k] < .35 * len(q) and k != CLOTH:
            continue
        lab[q], sure[q] = k, True
    return lab, sure


def off_the_neck(P, lab, chin):
    """Skin that stands off the neck at its back and sides is the collar's rim: a drawn collar is rarely as high as the scan's."""
    out, skin = np.zeros(len(P), bool), lab == SKIN
    if not (lab == CLOTH).any():
        return out
    top = np.percentile(P[lab == CLOTH, 2], 99.5)
    at = lambda z: skin & (np.abs(P[:, 2] - z) < .003)  # noqa: E731
    levels = [(round(float(np.ptp(P[m, 0])), 3), -z) for z in np.linspace(top - .005, max(chin, top + .03), 15) if (m := at(z)).sum() > 100]
    if not levels:
        return out
    z = -min(levels)[1]                                      # the neck where it is thinnest, clear of the collar
    ring = P[at(z)]
    mid = (ring.min(0) + ring.max(0)) / 2
    way = lambda Q: np.arctan2(Q[:, 0] - mid[0], Q[:, 1] - mid[1])  # noqa: E731
    far = lambda Q: np.hypot(Q[:, 0] - mid[0], Q[:, 1] - mid[1])  # noqa: E731
    bins = np.linspace(-np.pi, np.pi, 37)
    b = np.digitize(way(ring), bins) - 1
    size = np.array([np.percentile(far(ring)[b == i], 20) if (b == i).sum() > 3 else np.nan for i in range(36)])
    size = np.where(np.isfinite(size), size, np.nanmedian(size))
    q = np.flatnonzero(skin & (P[:, 2] < z) & (P[:, 2] > top - .06) & (P[:, 1] > mid[1] - .3 * np.nanmedian(size)))
    neck = size[(np.digitize(way(P[q]), bins) - 1).clip(0, 35)]
    out[q] = far(P[q]) > neck + .005 + .3 * np.minimum(z - P[q, 2], .02)
    print('collar rim taken for neck:', int(out.sum()), 'points')
    return out


def locks(c, segs, P, N, F, g=None, lab=None, lift=.011, least=800):
    """Points of a lock that hangs clear of the brow. A scan's lock is never quite as long as the drawn one, and its tip and
    underside would pass for skin; but skin has no second forehead behind it."""
    k = 3                                                # pixels to a cell: a scan's points are not that close together
    px = F.pixels(P)
    i = np.flatnonzero(((px >= 0) & (px < SIZE)).all(1))
    x, y = px[i].astype(int).T
    w = SIZE // k + 1
    cell = (y // k) * w + x // k
    behind = np.full(w * w, -np.inf)
    faces = N[i, 1] < -.3
    np.maximum.at(behind, cell[faces], P[i][faces, 1])
    behind = ndimage.minimum_filter(ndimage.maximum_filter(behind.reshape(w, w), 3), 3)
    hair = segs['front'] == HAIR
    away = cv2.distanceTransform((~hair).astype(np.uint8), cv2.DIST_L2, 5) / F.scale          # metres to the drawn hair
    eyes = c.face[36:48, 1].min()                        # above the eyes only: a nose does stand out
    near = (y < eyes) & (away[y, x] < .03) & (np.abs(x - c.face[27, 0]) < .9 * np.ptp(c.face[36:48, 0]))
    out = np.zeros(len(P), bool)
    out[i] = near & (P[i, 1] < behind[y // k, x // k] - lift)
    if g is not None and lab is not None:                # a few points that touch the hair are a ledge along its edge, no lock
        out &= lab != HAIR
        i = np.flatnonzero(out)
        n, cc = connected_components(g[i][:, i], directed=False)
        out[i[np.bincount(cc)[cc] < least]] = False
    print('a lock hangs over the brow:', int(out.sum()), 'points')
    return out


def behind_ears(c, segs, P, N, T, A, views):
    """Votes again without the side picture's word on whatever its ears cover: that is the head beside and behind them."""
    F, V = views
    row = slice(*(int(F.pixels(np.array([[0, 0, c.metres(c.face[i])[1]]]))[0, 1]) for i in (39, 51)))     # eyes to mouth
    skin, mid = segs['front'][row] == SKIN, int(F.translation[0])
    run = [(~skin[:, mid:]).argmax(1), (~skin[:, :mid][:, ::-1]).argmax(1)]
    wide = np.median(np.concatenate(run)) / F.scale                                   # half the face
    ear = (np.abs(P[:, 0]) > 1.25 * wide) & (A[:, SKIN] > A[:, HAIR]) & (P[:, 2] > c.chin_z)
    if ear.sum() < 500:
        return A
    y0, z0, z1 = np.percentile(P[ear, 1], 3), *np.percentile(P[ear, 2], [2, 98])
    hid = (np.abs(P[:, 0]) < 1.15 * wide) & (P[:, 1] > y0 - .01) & (P[:, 2] > z0 + .1 * (z1 - z0)) & (P[:, 2] < z1 + .15 * (z1 - z0))
    B = vote(P, N, T, [(F, segs['front'], 2.), (V['back'], segs['back'], 1.)], 4, .004)
    print('head behind the ears:', int(hid.sum()), 'points left to the front and back pictures; face', round(wide * 200, 1), 'cm wide')
    A = A.copy()
    A[hid] = B[hid]
    return A


def head_done(c, P, T, N, lab, seen):
    r, hz = c.r, c.hz
    c.save('head/labelled.npz', P=P.astype(np.float32), T=T, l=lab, sure=np.minimum(seen, 1).astype(np.float32))
    print('head skin/hair/cloth', np.bincount(lab, minlength=4)[1:])
    look(P, N, np.array([(0, 0, 0), (255, 205, 170), (60, 170, 60), (200, 60, 50)])[lab], c.f('scratch/lab-head.jpg'),
         (-.18 * r, .18 * r, hz(1.33), hz(1.69)))
    return P, lab


def hairy(c, rgb, models):
    """The hair in a body picture, down to the shoulders."""
    m = cv2.GaussianBlur(likely(rgb[..., ::-1], models)[HAIR - 1], (0, 0), 1.5) > .5
    low = c.chin_z - .01 if c.creature else c.hz(1.33)
    m[int((c.floor - low * c.S) * len(rgb) / c.points['size'][1]):] = False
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


def material_codes(c, name, im):
    """What each pixel of a body picture is made of: 1.. in the order of the character file's `materials`, 0 for skin and hair."""
    made, coded = c.spec.get('materials') or {}, cv2.imread(c.f(f'ref/map-{name}.png'))
    if not made or coded is None:
        return None
    if c.opt('maps', 'redrawn') == 'exact':                # made on the picture itself, pixel for pixel
        k = codes_.read(cv2.resize(coded, im.shape[1::-1], interpolation=cv2.INTER_NEAREST)[..., ::-1], len(made))[0]
        return np.where(backdrop_mask(im), k, 0).astype(np.uint8)
    k, off = codes_.over(np.ascontiguousarray(im), coded[..., ::-1], list(made))
    print('materials', name, 'outline off by', f'{off:.1%}', '' if off < .08 else '- LOOK at scratch/materials.jpg: the coded picture is of another pose; draw it again')
    return k


def trace_metal(c, code, solid):
    """Buttons and buckles outlined on the sharpened drawing: the coded picture only says about where they are."""
    big = cv2.imread(c.f('scratch/front4.png'))
    if code is None or all(solid) or big is None:
        return
    big = c.pinned('front', big, code.shape[1])
    k = big.shape[0] / code.shape[0]
    out = np.zeros(big.shape[:2], np.uint8)
    n, cc, st, mid = cv2.connectedComponentsWithStats(np.isin(code, 1 + np.flatnonzero(~np.array(solid))).astype(np.uint8))
    for i in range(1, n):
        if st[i, 4] < 12:
            continue
        r = max(st[i, 2:4]) * .6 + 3
        x0, y0 = (max(int(q), 0) for q in ((mid[i, 0] - 1.6 * r) * k, (mid[i, 1] - 1.6 * r) * k))
        x1, y1 = int((mid[i, 0] + 1.6 * r) * k), int((mid[i, 1] + 1.6 * r) * k)
        im = big[y0:y1, x0:x1].copy()
        rough = cv2.warpAffine((cc == i).astype(np.uint8), np.float32([[k, 0, -x0], [0, k, -y0]]), im.shape[1::-1], flags=cv2.INTER_NEAREST)
        inn, far = cv2.distanceTransform(rough, cv2.DIST_L2, 5), cv2.distanceTransform(1 - rough, cv2.DIST_L2, 5)
        m = np.full(rough.shape, cv2.GC_PR_FGD, np.uint8)
        m[far > 0], m[far > 2.5 * k], m[inn > .55 * inn.max()] = cv2.GC_PR_BGD, cv2.GC_BGD, cv2.GC_FGD
        cv2.grabCut(im, m, None, np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_MASK)
        got = ndimage.binary_fill_holes(cv2.morphologyEx(np.isin(m, (1, 3)).astype(np.uint8), cv2.MORPH_OPEN, np.ones((5, 5)))).astype(np.uint8)
        if not .35 < got.sum() / rough.sum() < 1.7:             # the drawing does not part them: keep the middle of the coded dot
            got = (inn > .15 * inn.max()).astype(np.uint8)
        soft = cv2.GaussianBlur(got.astype(np.float32), (0, 0), 1.2 * k) > .5
        out[y0:y1, x0:x1] |= soft.astype(np.uint8) * 255
    for g in c.opt('level', None) or []:                        # what is raised there is the metal, and a ring has a middle
        if g.get('raised') and g.get('in', 'front') == 'front':
            here = np.zeros_like(out)
            cv2.fillPoly(here, [np.round(np.array(g['points'], float) * k).astype(np.int32)], 1)
            _, cc = cv2.connectedComponents((out > 0).astype(np.uint8))
            size, cut = np.bincount(cc.ravel()), np.bincount(cc[here > 0], minlength=cc.max() + 1)
            out[(here > 0) | ((cut > .4 * size) & (np.arange(len(size)) > 0))[cc]] = 0
            for r in g['raised']:
                out |= drawn_shape(r, out.shape, lambda q: q * k, k) * 255
    cv2.imwrite(c.f('body/metal.png'), cv2.GaussianBlur(out, (0, 0), 1.5))
    print('metal: outlined', n - 1, 'buttons and buckles')


def neckline(c, front, code=None):
    """Where an open shirt parts, from the drawing's own edge: metres from it, above 0 on skin, and how much to trust it.

    Only the low, flat part of the opening is used. Higher up the collar stands off the neck and the shape says it better."""
    S, up = c.S, 4
    x0, x1 = int(c.cx - .11 * c.r * S), int(c.cx + .11 * c.r * S)
    y0, y1 = int(c.floor - c.hz(1.43) * S), int(c.floor - c.hz(1.15) * S)
    im = cv2.resize(np.ascontiguousarray(front[y0:y1, x0:x1]), None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    h, w = im.shape[:2]
    lab = cv2.GaussianBlur(cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_RGB2LAB), (0, 0), 1.5)
    throat = lab[:int(.012 * c.r * S * up), int(w / 2 - .02 * S * up):int(w / 2 + .02 * S * up)].reshape(-1, 3)
    own = np.median(throat, 0)
    like = np.hypot(*((lab - own)[..., 1:] * [1, 1]).transpose(2, 0, 1)) + .25 * np.abs(lab[..., 0] - own[0])
    m = np.full((h, w), cv2.GC_PR_BGD, np.uint8)
    m[like < 12] = cv2.GC_PR_FGD
    if code is not None:
        k = cv2.resize(code[y0:y1, x0:x1], (w, h), interpolation=cv2.INTER_NEAREST)
        m[cv2.erode((k > 0).astype(np.uint8), np.ones((25, 25))) > 0] = cv2.GC_BGD
    if code is None:
        m[like > np.clip(np.percentile(like[like > 12], 40) if (like > 12).any() else 99, 16, 30)] = cv2.GC_BGD
    m[like < 6] = cv2.GC_FGD
    m[int(.10 * c.r * S * up):][like[int(.10 * c.r * S * up):] < 6] = cv2.GC_PR_FGD      # far down it could be a tan shirt
    if not (m == cv2.GC_FGD).any() or not np.isin(m, (cv2.GC_BGD, cv2.GC_PR_BGD)).any():
        return None
    cv2.grabCut(im[..., ::-1].copy(), m, None, np.zeros((1, 65)), np.zeros((1, 65)), 6, cv2.GC_INIT_WITH_MASK)
    skin = np.isin(m, (1, 3)).astype(np.uint8)
    skin = cv2.morphologyEx(skin, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15)))
    _, cc = cv2.connectedComponents(skin)
    top = cc[4, w // 3:-w // 3]
    if not top.any():
        return None
    skin = ndimage.binary_fill_holes(cc == np.bincount(top[top > 0]).argmax())
    tip = np.flatnonzero(skin.any(1)).max()
    far = cv2.distanceTransform(skin.astype(np.uint8), cv2.DIST_L2, 5) - cv2.distanceTransform((~skin).astype(np.uint8), cv2.DIST_L2, 5)
    far = cv2.GaussianBlur(far, (0, 0), 3) / up / S
    trust = np.clip((.07 * c.r - (tip - np.arange(h)) / up / S) / (.025 * c.r), 0, 1)[:, None] * np.ones(w)
    if c.opt('collar', 'close-up') == 'body':                # no close-up tells there: the drawing does, all the way up
        trust[:] = np.clip(np.arange(h) / up / S / (.03 * c.r), 0, 1)[:, None]      # fading out: a hard edge there tears the skin
    if tip > h - 4 or tip < 8:                               # no collar at all, or a bare chest: nothing to find here
        trust[:] = 0
    z_tip = (c.floor - y0 - tip / up) / S
    print('open neck: skin down to', round(z_tip, 3), 'm, by the drawing')
    see = im[..., ::-1].copy()
    see[np.abs(far) < .4 / S] = (0, 255, 0)
    cv2.imwrite(c.f('scratch/neckline.jpg'), see)
    np.savez(c.f('body/neckline.npz'), far=far.astype(np.float32), trust=trust.astype(np.float32), at=np.array([x0, y0, up], float))
    if code is not None:                                     # and the coded picture follows it
        s = cv2.resize(far, (x1 - x0, y1 - y0), interpolation=cv2.INTER_AREA)
        sub = code[y0:y1, x0:x1]
        sub[s > 0] = 0
        _, (yy, xx) = ndimage.distance_transform_edt(sub == 0, return_indices=True)
        near = s > (-.006 if c.opt('maps', 'redrawn') == 'exact' else -np.inf)      # a strand left out of the shirt on purpose stays out
        fill = (s <= 0) & near & (sub == 0) & backdrop_mask(front)[y0:y1, x0:x1].astype(bool)
        sub[fill] = sub[yy, xx][fill]
    return far


def bare_arm(c, pic, s):
    """Whether the drawing shows this upper arm as skin nearly from the shoulder down: no sleeve, whose cuff could be looked for."""
    a, b = (np.array(c.points['body'][f'{s}_{q}'], float) for q in ('shoulder', 'elbow'))
    at = (a + np.linspace(.3, .95, 40)[:, None] * (b - a)).astype(int)
    return bool((pic[at[:, 1], at[:, 0]] == 2).mean() > .8)


def round_the_crease(P, N, g, skin, band=.034):
    """The edge of what is worn on a limb, moved to the crease that runs all the way round nearest to where the pictures have it.

    Two pictures see a limb's outer side only aslant and put the edge there centimetres off. Within `band` of their edge the
    shortest cut is sought that parts skin from leather, a step along a crease costing next to nothing."""
    skin = skin.copy()
    e = (g @ skin.astype(np.float32) > 0) & ~skin
    if not e.any():
        return skin
    d = cKDTree(P[e]).query(P, workers=CORES)[0]
    k = np.flatnonzero(d < band + .006)
    h = g[k][:, k].tocoo()
    i, j = h.row, h.col
    way = P[k[j]] - P[k[i]]
    size = np.linalg.norm(way, axis=1) + 1e-9
    fold = np.einsum('ij,ij->i', N[k[i]] - N[k[j]], way) / size                # above 0 in a crease: how far the surface turns in one step
    cost = (1000 * (.03 + np.exp(-np.clip(fold, 0, None) / .12)) * (1 + (d[k[i]] / band) ** 2 * .5)).astype(np.int32)
    n, far = len(k), d[k] > band
    a, b = np.flatnonzero(far & skin[k]), np.flatnonzero(far & ~skin[k])
    if not len(a) or not len(b):
        return skin
    big = np.int32(10 ** 6)
    C = sparse.csr_matrix((np.r_[cost, np.full(len(a) + len(b), big)], (np.r_[i, np.full(len(a), n), b], np.r_[j, a, np.full(len(b), n + 1)])), (n + 2, n + 2))
    left = C - maximum_flow(C, n, n + 1).flow
    left.data = np.maximum(left.data, 0)
    left.eliminate_zeros()
    mine = breadth_first_order(left, n, return_predecessors=False)
    side = np.zeros(n + 2, bool)
    side[mine] = True
    skin[k] = side[:n]
    return skin


def beside_the_arm(P, N, sd, sh, el):
    """The trunk's side under a hanging arm, which no picture sees. It faces outwards like the arm's outer side, but lies on the
    body's side of the bone; an arm's own points face away from their bone."""
    way = (el - sh) / np.linalg.norm(el - sh)
    out = np.array([-way[1], way[0]]) * sd                                  # across the bone, away from the body
    out = out if out[0] * sd > 0 else -out
    at = P[:, [0, 2]] - sh
    return (at @ out < -.012) & (N[:, [0, 2]] @ out > .35) & (at @ way > 0) & (at @ way < np.linalg.norm(el - sh))


def by_picture(c, s, P, N, T, g, cams, pic):
    """A bare arm, with whatever is worn on it (a bracer, a band): skin where the front and back pictures show skin.

    Returns the points this holds for, which of them are skin, and how sure that is: not at all where neither picture sees the
    surface, nor right at an edge, so that the cut settles into the crease there."""
    sd, sh = (1, -1)[s == 'r'], c.joint(f'{s}_shoulder')
    el, wr = c.joint(f'{s}_elbow'), c.joint(f'{s}_wrist')
    x, at = P[:, 0] * sd, P[:, [0, 2]]

    def off(a, b):                                           # how far a point lies from this bone, seen from the front
        t = np.clip((at - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
        return np.linalg.norm(at - a - t[:, None] * (b - a), axis=1)
    reach = np.linalg.norm(wr - el)
    q = (np.minimum(off(sh, el), off(el, wr + (wr - el) * .9)) < .45 * reach) & (x > .72 * abs(sh[0])) & (P[:, 2] < sh[1] + .5 * reach)
    two = [(v, m, 1.) for v, m in zip(cams, pic) if v.name in ('front', 'back')]
    A = vote(P, N, T, two, 3, .006)[:, 1:]
    seen = (A.sum(1) > .5) & (np.abs(P[:, 0]) < .72 * abs(sh[0])) & (P[:, 2] < sh[1]) & (P[:, 2] > el[1])
    if seen.any() and (A[seen, 0] > A[seen, 1]).mean() > .7:                    # a shirt, not a bare chest: it goes on round the side
        A[beside_the_arm(P, N, sd, sh, el) & q & (A.sum(1) < .5)] = [1, 0]
    skin = settle(A, g, 200) == 1
    low = np.flatnonzero(q & ((at - sh) @ (el - sh) / ((el - sh) @ (el - sh)) > .6))      # from above the elbow down; an armhole has its own drawn line
    own = round_the_crease(P[low], N[low], g[low][:, low], skin[low])
    skin[low] = own
    hand = np.flatnonzero(q & ((at - el) @ (wr - el) / reach ** 2 > 1.3))
    bare = len(hand) > 0 and skin[hand].mean() > .8                            # no glove: the dark line between two fingers is no cloth
    if bare:
        skin[hand] = True
    edge = np.flatnonzero((np.asarray(g @ skin.astype(np.float32)).ravel() > 0) & ~skin & q)
    snug = np.zeros(len(P), bool)                                              # cut along a crease: sure of itself right up to it
    if len(edge) and len(low):
        snug[low] = np.isin(edge, low)[cKDTree(P[edge]).query(P[low], workers=CORES)[1]]
    edge = P[edge]
    far = cKDTree(edge).query(P[q], workers=CORES)[0] if len(edge) else np.full(q.sum(), 1.)
    # a picture sees a limb's edge a centimetre off where it turns away: there the crease decides
    sure = np.clip((A[q].sum(1) - .3) / .4, 0, 1) * np.clip((far - .007) / .010, 0, 1)
    sure = np.where(snug[q], np.clip((far - .002) / .004, 0, 1), sure)
    if bare:
        sure[np.isin(np.flatnonzero(q), hand)] = 1
    return q, skin[q], sure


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
    front = c.pinned('front', np.ascontiguousarray(front), front.shape[1])
    vv, vt = coarse(P, T, .004)
    views, cams, maps = {}, [c.front_view(front / 255.)], {'front': material_codes(c, 'front', front)}
    if maps['front'] is not None:
        maps['front'] = c.pinned('front', maps['front'], front.shape[1], True)
    pics = [front]
    for n in ('left', 'right', 'back'):
        if n == 'right' and not (c.work / 'ref/right.png').exists():
            continue
        im = cv2.resize(cv2.imread(c.f(f'ref/{n}.png')), front.shape[1::-1], interpolation=cv2.INTER_AREA)[..., ::-1]
        v, q = vp.register_by_silhouette(n, im / 255., vv, vt, c.S)
        codes = material_codes(c, n, im)
        im, codes = into_front_frame(c, n, np.ascontiguousarray(im), float(v.translation[0]), front, codes)
        if n != 'back':
            im, codes = same_foot(c, n, im, P, codes)
        cv2.imwrite(c.f(f'body/{n}-drawn.png'), im[..., ::-1])            # for pins.py
        im = c.pinned(n, np.ascontiguousarray(im), im.shape[1])
        if codes is not None:
            maps[n] = c.pinned(n, np.ascontiguousarray(codes), im.shape[1], True)
        cv2.imwrite(c.f(f'body/{n}.png'), im[..., ::-1])
        v = vp.View(n, im / 255., c.S, np.eye(2), np.array([im.shape[1] / 2, c.floor]))
        views[n] = [c.S, im.shape[1] / 2, c.floor, float(q)]
        cams.append(v)
        pics.append(im)
        print('body', n, 'overlap', round(float(q), 3))
    json.dump(views, open(c.f('body/views.json'), 'w'))
    models = arm_models(c, front)
    pic = [skin_picture(c, i, c.S, c.floor, c.cx, models) for i in pics]
    maps = {n: m for n, m in maps.items() if m is not None}
    solid, from_front = [m != 'metal' for m in (c.spec.get('materials') or {}).values()], None
    for n, im, s_ in zip(['front', *views], pics, pic):
        if n in maps:
            im = np.ascontiguousarray(im)
            bare = (s_ == 2) | hairy(c, im, models)
            chin = int(c.floor - c.hz(1.42) * c.S)
            bare[:chin] |= maps[n][:chin] == 0                       # above the collar the coded picture knows best
            raw = maps[n]
            if c.opt('maps', 'redrawn') != 'exact':
                maps[n], from_front = codes_.settle(im, raw, solid, bare, from_front, c.S)
                maps[n] = codes_.own_colours(im, maps[n], solid)
            low, r_ = int(c.floor - .1 * c.spec['height_m'] * c.S), int(.008 * c.S) | 1      # what lies round the soles is their shadow
            maps[n][low:][cv2.dilate((raw[low:] > 0).astype(np.uint8), np.ones((r_, r_))) == 0] = 0
            dots = cv2.dilate(np.isin(raw, [i + 1 for i, q in enumerate(solid) if not q]).astype(np.uint8), np.ones((5, 5))) > 0
            if dots.any():                                           # a brass button on a green goblin is not a hole with his skin in it
                _, (y_, x_) = ndimage.distance_transform_edt(maps[n] == 0, return_indices=True)
                maps[n] = np.where(dots & (maps[n] == 0), maps[n][y_, x_], maps[n]).astype(np.uint8)
            if n != 'front':                                         # its buttons apart, for paint.one_button
                look_ = cv2.GaussianBlur(cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_RGB2LAB), (0, 0), 1.)
                got = codes_.buttons(maps[n].copy(), raw, look_, maps[n] > 0, solid, .01)
                cv2.imwrite(c.f(f'body/metal-{n}.png'), np.where(np.isin(got, [i + 1 for i, q in enumerate(solid) if not q]), got, 0))
    neckline(c, front, maps.get('front'))
    trace_metal(c, maps.get('front'), solid)
    pal = np.array([[60, 60, 60], [60, 60, 255], [60, 220, 60], [255, 90, 70], [0, 255, 255], [255, 0, 255], [255, 255, 0]], np.uint8)
    for n, m in maps.items():
        cv2.imwrite(c.f(f'body/map-{n}.png'), m)
    if maps:
        see = dict(zip(['front', *views], pics))
        cv2.imwrite(c.f('scratch/materials.jpg'), np.hstack([cv2.addWeighted(np.ascontiguousarray(see[n][..., ::-1]).astype(np.uint8), .5, pal[m], .5, 0) for n, m in maps.items()]))
    tint = np.array([[0, 0, 0], [40, 40, 200], [150, 190, 255]], np.uint8)
    cv2.imwrite(c.f('scratch/seg-body.jpg'), np.hstack([cv2.addWeighted(i[..., ::-1].astype(np.uint8), .5, tint[s], .5, 0) for i, s in zip(pics, pic)]))
    A = vote(P, N, T, [(v, s, 1.5 if v.name == 'front' else 1.) for v, s in zip(cams, pic)], 3, .006)
    zz = P[:, 2]
    lab, fr = np.zeros(len(P), int), np.full(len(P), -1.)
    cuffs, bare_arms = {}, [s for s in 'lr' if bare_arm(c, pic[0], s)]
    for s, sd in (('l', 1), ('r', -1)):
        if s in bare_arms:
            continue
        el, wr = c.joint(f'{s}_elbow'), c.joint(f'{s}_wrist')
        el, wr = np.array([el[0], 0, el[1]]), np.array([wr[0], 0, wr[1]])
        ln = np.linalg.norm(wr - el)
        a = (wr - el) / ln
        rel = P - el
        al = rel @ a
        # short sleeves: the drawing shows skin above the elbow, so the hem is looked for up there as well
        sh = c.joint(f'{s}_shoulder')
        line = c.points['body'][f'{s}_shoulder'] + np.linspace(.65, .95, 30)[:, None] * (np.array(c.points['body'][f'{s}_elbow']) - c.points['body'][f'{s}_shoulder'])
        short = (pic[0][line[:, 1].astype(int), line[:, 0].astype(int)] == 2).mean() > .3
        top = -.75 * np.linalg.norm(el[[0, 2]] - sh) if short else -.04
        q = (P[:, 0] * sd > (.3 if short else .55) * abs(el[0])) & (al > min(-.4 * ln, top * 1.1)) & (np.abs(rel[:, 2] * a[0] - rel[:, 0] * a[2]) < .5 * ln)
        if c.creature and s in (c.points.get('hands') or {}):  # its hand may hang down out of that band
            fingers = cKDTree(c.metres(c.points['hands'][s]))
            q |= (al > .9 * ln) & (fingers.query(P[:, [0, 2]], workers=CORES, distance_upper_bound=.3 * ln)[0] < .3 * ln)
        near = q & (al > top - .01) & (al < ln * 1.02)
        cy = np.median(P[near & (al > .3 * ln), 1])
        rel[:, 1] -= cy
        e2 = np.cross(a, [0, 1., 0])
        th, rad = np.arctan2(rel @ e2, rel[:, 1]), np.linalg.norm(np.cross(rel, a), axis=1)
        seen = near & (A.sum(1) > .5) & (rad < .13 * k)
        ts = np.linspace(top, ln, 121 if not short else 181)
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
    low = max(hz(1.30), c.joint('l_shoulder')[1]) if c.creature else hz(1.30)      # a big head's scale would reach his elbows
    if c.opt('collar', 'close-up') == 'body':                                      # the shirt's opening and its collar are the body's own
        low = max(low, c.chin_z - .035 * r)
    hi = np.flatnonzero(zz > low)
    _, j = cKDTree(hP[::2]).query(P[hi], workers=CORES)
    h2 = hl[::2][j]
    q = np.where(h2 == SKIN, 1, np.where(h2 == HAIR, 2, 0))
    q[(P[hi, 2] > hz(1.41)) & (h2 != CLOTH)] = 2
    q[(P[hi, 2] > hz(1.475)) & ((h2 != CLOTH) | (c.opt('collar', 'close-up') != 'body'))] = 2
    q[(np.abs(P[hi, 0]) > .13 * r) & (P[hi, 2] < (c.chin_z if c.creature else np.inf))] = 0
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
    # an open neck runs on below the close-up: there the drawing itself says where the shirt parts
    if (c.work / 'body/neckline.npz').exists():
        far, trust = at_neckline(c, P)
        q = (trust > .5) & (P[:, 1] < mid) & (P[:, 1] < Z[np.clip(px[:, 1].astype(int), 0, len(Z) - 1), np.clip(px[:, 0].astype(int), 0, Z.shape[1] - 1)] + .006)
        lab[q] = far[q] > 0
        if c.opt('collar', 'close-up') == 'body':                                  # the inside of the collar shows in the opening as well
            lab[q] = (far[q] > 0) & (on_the_neck(P[q], N[q], hP[hl == SKIN], c.chin_z, r) > .5)
    sure = np.clip((np.abs(fr) - .012) / .015, 0, 1)     # a cuff's line is only known to a centimetre
    for s in bare_arms:
        q, skin, known = by_picture(c, s, P, N, T, g, cams, pic)
        q[q] = own = lab[q] != 2                              # the head keeps its own
        lab[q], sure[q] = skin[own], known[own]
        el, wr = c.joint(f'{s}_elbow'), c.joint(f'{s}_wrist')
        fr[q] = np.maximum(((P[q][:, [0, 2]] - el) @ (wr - el)) / np.linalg.norm(wr - el) - np.linalg.norm(wr - el), -1)
        print(f'{s} arm is bare: {100 * skin.mean():.0f}% of it skin, the rest worn on it; {100 * (known > .2).mean():.0f}% seen')
    if not c.creature:                                       # strands whose ends hang below the close-up
        tree = cKDTree(hP)
        for q in thin_parts(P, N, g):
            top = q[P[q, 2] > hP[:, 2].min() + .005]
            if len(top) > 100 and P[q, 2].min() < hP[:, 2].min() + .03 and (hl[tree.query(P[top], workers=CORES)[1]] == HAIR).mean() > .5:
                lab[q[lab[q] != 2]] = 3
    lab = islands(lab, g, 150)
    c.save('body/labelled.npz', P=P.astype(np.float32), T=T, l=lab, fr=fr.astype(np.float32), sure=sure.astype(np.float32),
           bare=np.array(bare_arms, dtype='U1'))
    print('body cloth/skin/head', np.bincount(lab, minlength=3))
    look(P, N, np.array([(170, 80, 60), (255, 205, 170), (60, 170, 60), (240, 220, 40)])[lab], c.f('scratch/lab-body.jpg'),
         (-.32 * c.spec['height_m'], .32 * c.spec['height_m'], 0, c.spec['height_m']))


if __name__ == '__main__':
    c = Character(sys.argv[1])
    segs = segment(c)
    label_body(c, segs, *label_head(c, segs))
