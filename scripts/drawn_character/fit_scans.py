"""Both scans into the drawing's frame.

  python fit_scans.py <character.json> --model <dw-ll_ucoco_384_bs5.torchscript.pt>

Head: the face's landmarks on the scan are carried onto the close-up's. Body: joints found on the drawing and on a grey
picture of the scan give the pose, then the scan's outline is pulled onto the drawing's in steps (front plane only; depth
is kept, then matched to the side picture). A creature's head has no such landmarks:
its outline is laid on, then the scan's own colours show where its eyes, nose and mouth are (scratch/head-features.jpg).
Look at scratch/fit.jpg: the green line is the scan's outline on the drawing.
"""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from common import CORES, Character, backdrop_mask, big_pieces, clay, coarse, vp, zbuf
from joblib import Parallel, delayed
from joblib.externals.loky import get_reusable_executor
from PIL import Image
from scipy.interpolate import RBFInterpolator
from scipy.ndimage import binary_fill_holes, gaussian_filter1d
from scipy.spatial import cKDTree

import detect_body_landmarks_dwpose as dw
from measure import scan_hands


def spline(Q, src, dst, smooth):
    r = RBFInterpolator(src, dst - src, kernel='thin_plate_spline', smoothing=smooth)
    with ThreadPoolExecutor(CORES) as pool:            # the same numbers as on one core, in an eighth of the time
        return Q + np.concatenate(list(pool.map(r, np.array_split(Q, 40))))


def scan_view(P, size, margin=1.04):
    lo, hi = P.min(0), P.max(0)
    s = size / (max(hi[0] - lo[0], hi[2] - lo[2]) * margin)
    return vp.View('front', None, s, np.eye(2), np.array([size / 2 - (lo[0] + hi[0]) / 2 * s, size / 2 + (lo[2] + hi[2]) / 2 * s]))


def landmarks(model, img, box=None, pad=.15):
    im = Image.fromarray(img)
    return dw.run(model, im, box or dw.person_box(im), pad)


def some(p, shape):
    m = np.zeros(shape, np.uint8)
    for t in p:
        cv2.fillConvexPoly(m, t, 1, shift=4)
    return m


def fill(p, T, shape):
    """The outline of a flat mesh, filled; `p` in pixels. Many triangles are shared out over the cores."""
    p = np.round(p * 16).astype(np.int32)[T]
    if len(p) < 20000:
        return some(p, shape)
    return np.bitwise_or.reduce(Parallel(CORES)(delayed(some)(q, shape) for q in np.array_split(p, CORES)))


def follow(G, at):
    """Points at fractional grid places `at` (2, n) -> where the bent grid (nx, nz, 2) takes them."""
    i = np.floor(at).astype(int)
    f = at - i
    return sum((G[i[0] + a, i[1] + b].T * np.abs(1 - a - f[0]) * np.abs(1 - b - f[1])).T for a in (0, 1) for b in (0, 1))


def onto_outline(Q, T, art, counts, to_px, to_m, k, thin=0):
    """A scan's front view (x, z) stretched until its outline lies on the drawing's; `k` is pixels per 1.1 mm.

    What is thinner than `thin` pixels, a lock of hair on end, pulls nothing."""
    h, w = art.shape
    # a rough copy and a fine grid are bent round by round; every point follows the grid at the end
    start, cell = Q, (Q.max(0) - Q.min(0)).max() / 160
    lo = Q.min(0) - 2 * cell
    n = np.ceil((Q.max(0) - lo) / cell).astype(int) + 3
    G = lo + np.stack(np.meshgrid(np.arange(n[0]), np.arange(n[1]), indexing='ij'), -1).reshape(-1, 2) * cell
    v, t = coarse(np.c_[Q[:, 0], np.zeros(len(Q)), Q[:, 1]], T, cell / 8)
    Q, T = v[:, [0, 2]], np.unique(np.sort(t, 1), axis=0)

    filled = lambda Q: fill(to_px(Q), T, (h, w))  # noqa: E731
    solid = lambda m: cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (thin, thin))) if thin else m  # noqa: E731
    pa, na = outline(solid(art))
    pa, na = pa[counts(pa)], na[counts(pa)]
    yy, xx = np.mgrid[:h, :w]
    judged = counts(np.c_[xx.ravel(), yy.ravel()]).reshape(h, w)
    m, best = filled(Q), (0,)
    for step, (reach, smooth) in enumerate(((60, 6e-3), (50, 3e-3), (40, 1.5e-3), (30, 8e-4), (22, 4e-4), (15, 2e-4), (10, 1e-4), (8, 1e-4))):
        ps, ns = outline(solid(m))
        ps, ns = ps[counts(ps)], ns[counts(ps)]
        # both ways: each scan edge to its nearest drawn edge that faces the same way, and each drawn edge to a scan edge,
        # so a hem that is far off is still claimed
        frm, to = [], []
        for x, nx, y, ny, back in ((ps, ns, pa, na, False), (pa, na, ps, ns, True)):
            _, j = cKDTree(np.c_[y, ny * 40]).query(np.c_[x, nx * 40])
            ok = (np.linalg.norm(y[j] - x, axis=1) < reach * k) & ((ny[j] * nx).sum(1) > .8)
            q = np.flatnonzero(ok)[::9]
            frm.append(y[j][q] if back else x[q])
            to.append(x[q] if back else y[j][q])
        frm, to = np.concatenate(frm), np.concatenate(to)
        _, q = np.unique(np.round(frm / 3), axis=0, return_index=True)
        frm, to = frm[q], to[q]
        # only edges pull, so the inside would balloon: points deep inside go along with the edges around them
        inside = np.argwhere(cv2.distanceTransform(m, cv2.DIST_L2, 5)[::40, ::40] > 30 * k)[:, ::-1] * 40.
        near = 1 / (((inside[:, None] - frm[None]) ** 2).sum(2) + 1)
        frm, to = np.r_[frm, inside], np.r_[to, inside + near @ (to - frm) / near.sum(1)[:, None]]
        s_, d_ = to_m(frm), to_m(to)
        Q, G = np.split(spline(np.r_[Q, G], s_, d_, smooth), [len(Q)])
        m = filled(Q)
        overlap = (m & art & judged).sum() / ((m | art) & judged).sum()
        print(step, 'overlap', overlap.round(4))
        if overlap > best[0]:                          # the last, finest steps can start to chase the wrong edge
            best = overlap, G, m
    at = ((start - lo) / cell).T
    return best[0], follow(best[1].reshape(*n, 2), at), best[2]


def by_outline(c, P, T):
    """A head no face detector knows (`face_points`): its scan laid on the close-up by outline alone. The close-up is the drawing."""
    art = np.asarray(Image.open(c.f('ref/head-front.png')).convert('RGB').resize((1024, 1024), Image.LANCZOS))
    cv2.imwrite(c.f('head/front.png'), art[..., ::-1])
    ys = np.flatnonzero(backdrop_mask(art).sum(1) > 3)
    F = c.head_view(None)
    P = P * ((ys[-1] - ys[0]) / F.scale / np.ptp(P[:, 2]))        # near enough in metres; the outlines do the rest
    vv, vt = coarse(P, T, .002 * c.r)
    w, iou = vp.register_by_silhouette('front', vp.load_image(c.f('ref/head-front.png')), vv, vt, F.scale)
    k = w.scale / F.scale
    P = P * k + np.array([(w.translation[0] - F.translation[0]) / F.scale, 0, (F.translation[1] - w.translation[1]) / F.scale])
    size = backdrop_mask(art).astype(np.uint8)
    edge = lambda p: (p[:, 1] < 1000) & (p[:, 0] > 14) & (p[:, 0] < 1010)     # the picture's own border is no outline  # noqa: E731
    _, Q, _ = onto_outline(P[:, [0, 2]], T, size, edge, lambda q: np.c_[F.translation[0] + q[:, 0] * F.scale, F.translation[1] - q[:, 1] * F.scale], c.head_metres, F.scale / 901.6)
    P[:, [0, 2]] = Q
    print('head by its outline: overlap', round(float(iou), 3), '' if iou > .93 else '- LOW: is the scan of this picture? see scratch/head-clay.png')
    grey = clay(P, T, F, (1024, 1024))
    cv2.imwrite(c.f('scratch/head-clay.png'), np.hstack([grey, cv2.addWeighted(grey, .5, art[..., ::-1], .5, 0)]))
    return P


def coloured(P, T, C, view, n, near):
    """A picture of a mesh by the colours of its points, and where it is."""
    px, d = view.pixels(P) - .5, view.depth(P)
    Z = zbuf(px, d, T, n, n)
    i = np.round(px).astype(int)
    ok = ((i >= 0) & (i < n)).all(1)
    ok[ok] &= d[ok] < Z[i[ok, 1], i[ok, 0]] + near
    at = i[ok, 1] * n + i[ok, 0]
    s = np.stack([np.bincount(at, x, n * n) for x in (*C[ok].astype(float).T, np.ones(len(at)))], -1).reshape(n, n, 4)
    s = cv2.GaussianBlur(s, (0, 0), .8)
    hit = (Z < 1e8) & (s[..., 3] > 1e-3)
    img = np.full((n, n, 3), 245, np.uint8)
    img[hit] = (s[hit, :3] / s[hit, 3:]).clip(0, 255)
    return img, hit


def where(a, b, at, half, reach):
    """Places `at` in picture `a` -> how far on the same patch lies in `b`, and which of them can be told.

    A patch with nothing in it says nothing, and one along a straight edge fits all along it: of equals the nearest counts."""
    a, b = (cv2.copyMakeBorder(cv2.GaussianBlur(x, (0, 0), 1.5), *(half + reach,) * 4, cv2.BORDER_REPLICATE) for x in (a, b))
    far = np.hypot(*np.mgrid[-reach:reach + 1, -reach:reach + 1]) * .1 / reach

    def one(q):
        x, y = q                                        # the border is as wide as patch and reach together
        t = a[y + reach:y + reach + 2 * half + 1, x + reach:x + reach + 2 * half + 1]
        if t.reshape(-1, 3).std(0).max() < 8:
            return 0, 0, False
        fits = cv2.matchTemplate(b[y:y + 2 * (half + reach) + 1, x:x + 2 * (half + reach) + 1], t, cv2.TM_CCOEFF_NORMED)
        v, u = np.unravel_index((fits - far).argmax(), fits.shape)
        return u - reach, v - reach, fits[v, u] > .7 and max(abs(u - reach), abs(v - reach)) < reach
    with ThreadPoolExecutor(CORES) as pool:
        got = np.array(list(pool.map(one, at)), float).reshape(-1, 3)
    return got[:, :2], got[:, 2] > 0


def by_colour(c, P, T, C, art):
    """Inside the outline, which lies already: what is painted on the scan, eyes, nose, mouth, goes to where it is drawn."""
    F, n = c.head_view(None), len(art)
    drawn = binary_fill_holes(backdrop_mask(art)).astype(np.uint8)      # the white of an eye is no hole in the head
    seen, was = [], None
    for half, reach in ((48, 48), (32, 24), (22, 12), (0, 0)):
        img, hit = coloured(P, T, C, F, n, .016 * c.r)
        both = (drawn > 0) & hit
        off = float(np.abs(cv2.GaussianBlur(img, (0, 0), 3).astype(float) - cv2.GaussianBlur(art, (0, 0), 3))[both].mean())
        seen.append((off, P, img))
        if not half:
            break
        deep = cv2.distanceTransform((both * 255).astype(np.uint8), cv2.DIST_L2, 5)
        y, x = np.mgrid[6:n:12, 6:n:12].reshape(2, -1)
        to = np.c_[x, y][deep[y, x] > 14]
        way, ok = where(art, img, to, half, reach)
        to, way = to[ok].astype(float), way[ok]
        if len(to) < 20:
            break
        was = np.linalg.norm(way, axis=1) if was is None else was
        edge, _ = outline(drawn)
        edge = edge[::9]
        src, dst = np.r_[to + way, edge], np.r_[to, edge]
        _, one = np.unique(np.round(src / 6), axis=0, return_index=True)
        flat = P[:, [0, 2]]
        lo, cell = flat.min(0) - .02 * c.r, .02 * c.r
        size = np.ceil((flat.max(0) - lo) / cell).astype(int) + 2
        G = lo + np.stack(np.meshgrid(*(np.arange(s) for s in size), indexing='ij'), -1).reshape(-1, 2) * cell
        G = spline(G, c.head_metres(src[one]), c.head_metres(dst[one]), 2e-4).reshape(*size, 2)
        P = P.copy()
        P[:, [0, 2]] = follow(G, ((flat - lo) / cell).T)
    best = min(seen, key=lambda s: s[0])
    print('eyes, nose and mouth by the scan\'s own colours: off by px, half and most', np.percentile(was, [50, 95]).round(1) if was is not None else '-',
          '; colours differ by', [round(s[0], 1) for s in seen])
    cv2.imwrite(c.f('scratch/head-features.jpg'), np.hstack([art, seen[0][2], cv2.addWeighted(art, .5, seen[0][2], .5, 0), cv2.addWeighted(art, .5, best[2], .5, 0)])[..., ::-1])
    return best[1]


def fit_head(c, model):
    z = np.load(c.f('head/raw.npz'))
    P, T = big_pieces(np.c_[z['V'].astype(float), z['C']] if 'C' in z else z['V'].astype(float), z['T'], 1500)
    P, C = P[:, :3], P[:, 3:]
    if c.creature:
        P = by_outline(c, P, T)
        return place_sides(c, by_colour(c, P, T, C, cv2.imread(c.f('head/front.png'))[..., ::-1]) if C.size else P, T)
    crop, art = (np.asarray(Image.open(c.f(f'ref/{n}.png')).convert('RGB').resize((1024, 1024), Image.LANCZOS)) for n in ('head-crop', 'head-front'))
    whole = (0, 0, 1024, 1024)
    want, got = (landmarks(model, a, whole, 0.)[0][23:91] for a in (crop, art))
    # the redrawn close-up may have drifted a little from the drawing: bring it back
    M, _ = cv2.estimateAffinePartial2D(got, want, ransacReprojThreshold=6.)
    bg = np.median(art[:20].reshape(-1, 3), 0)
    art = cv2.warpAffine(art, M, (1024, 1024), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=bg.tolist())
    cv2.imwrite(c.f('head/front.png'), art[..., ::-1])
    print('close-up off the drawing by px', np.linalg.norm(got - want, axis=1).mean().round(1), '->',
          np.linalg.norm((got @ M[:, :2].T + M[:, 2]) - want, axis=1).mean().round(1))
    A = c.head_metres(got @ M[:, :2].T + M[:, 2])
    v = scan_view(P, 1000)
    grey = clay(P, T, v, (1000, 1000))
    cv2.imwrite(c.f('scratch/head-clay.png'), grey)
    B = landmarks(model, grey, (0, 0, 1000, 1000), 0.)[0][23:91]
    B = np.c_[(B[:, 0] - v.translation[0]) / v.scale, (v.translation[1] - B[:, 1]) / v.scale]
    i = [36, 39, 42, 45, 27, 28, 29, 30, 33, 48, 54, 51, 57, 8]
    fx, fz = np.polyfit(B[i, 0], A[i, 0], 1), np.polyfit(B[i, 1], A[i, 1], 1)
    off = np.r_[np.polyval(fx, B[i, 0]) - A[i, 0], np.polyval(fz, B[i, 1]) - A[i, 1]]
    print('face scale', fx[0].round(4), fz[0].round(4), 'off by mm', (np.abs(off).mean() * 1000).round(1))
    if not .85 < fx[0] / fz[0] < 1.18:
        raise SystemExit('the scan\'s face is not the close-up\'s shape; look at scratch/head-clay.png')
    P = np.c_[P[:, 0] * fx[0] + fx[1], P[:, 1] * (fx[0] + fz[0]) / 2, P[:, 2] * fz[0] + fz[1]]
    src = np.c_[np.polyval(fx, B[:, 0]), np.polyval(fz, B[:, 1])]
    use = [q for q in range(68) if q not in (60, 64)]
    d, _ = cKDTree(src[17:]).query(P[:, [0, 2]])
    fade = np.clip(1 - (d / c.r - .02) / .05, 0, 1)
    fade = fade * fade * (3 - 2 * fade)
    near = fade > 0
    q = P[near][:, [0, 2]]
    P[near[:, None] & [True, False, True]] += ((spline(q, src[use], A[use], 2e-6) - q) * fade[near, None]).ravel()
    place_sides(c, P, T)


def stretched(was, now, T):
    """The share of a flat mesh that a bend pulled more than three times as far one way as the other: ridges."""
    edges = lambda Q: np.stack([Q[T[:, 1]] - Q[T[:, 0]], Q[T[:, 2]] - Q[T[:, 0]]], -1)  # noqa: E731
    a = edges(was)
    size = np.abs(np.linalg.det(a))
    ok = size > np.percentile(size, 20)                 # seen edge on, a triangle says nothing
    s = np.linalg.svd(edges(now)[ok] @ np.linalg.inv(a[ok]), compute_uv=False)
    return float(size[ok][s[:, 0] > 3 * s[:, 1]].sum() / size[ok].sum())


def by_profile(c, P, T):
    """The artist drew the side as well: the scan's depth follows that outline, so nose, quiff and nape are the drawing's."""
    F = c.head_view(None)
    img = vp.load_image(c.f('ref/head-left.png'))
    vv, vt = coarse(P, T, .002 * c.r)
    w, _ = vp.register_by_silhouette('left', img, vv, vt, F.scale)
    v = vp.View('left', img, w.scale, np.eye(2), np.asarray(w.translation, float))
    size = img.shape[0]
    art = backdrop_mask((np.asarray(img)[..., :3] * 255).astype(np.uint8)).astype(np.uint8)
    f = 1024 / size
    art = cv2.resize(art, (1024, 1024), interpolation=cv2.INTER_NEAREST)
    p0 = v.pixels(np.zeros((1, 3)))[0]
    d = (v.pixels(np.array([[0, 1., 0]]))[0] - p0)[0]           # pixels to a metre of depth, with its sign
    to_px = lambda q: np.c_[(p0[0] + q[:, 0] * d) * f, (p0[1] - q[:, 1] * w.scale) * f]  # noqa: E731
    to_m = lambda p: np.c_[(p[:, 0] / f - p0[0]) / d, (p0[1] - p[:, 1] / f) / w.scale]  # noqa: E731
    edge = lambda p: (p[:, 1] < 1000) & (p[:, 0] > 14) & (p[:, 0] < 1010)  # noqa: E731
    was = P[:, [1, 2]]
    k = w.scale * f / 901.6
    _, Q, _ = onto_outline(was, T, art, edge, to_px, to_m, k)
    ridges = lambda Q: stretched(was, np.c_[Q[:, 0], was[:, 1]], T)  # noqa: E731
    if (bad := ridges(Q)) > .0025:           # a drawn tuft the scan has not would pull the whole back of the head out
        _, Q, _ = onto_outline(was, T, art, edge, to_px, to_m, k, int(.028 * c.r * w.scale * f) | 1)
        print(f'side: ridges on {bad:.2%} of the head, laid on again without thin tufts: {ridges(Q):.2%}')
    print('depth from the drawn side: moved mm, half and most', (np.percentile(np.abs(Q[:, 0] - was[:, 0]), [50, 99]) * 1000).round(1))
    P = P.copy()
    P[:, 1] = Q[:, 0]                                           # heights are the front drawing's
    return P


def place_sides(c, P, T):
    """Where the side and back close-ups sit on the placed head."""
    if c.creature and 'left' in (c.spec.get('drawn') or []):
        P = by_profile(c, P, T)
    low = P[:, 2].min() if c.creature else c.hz(1.36)      # a big head's pictures show the chest as well
    vv, vt = coarse(P, T[(P[:, 2] >= low)[T].all(1)], .002)
    views, scale = {}, c.head_view(None).scale
    for n in ('left', 'back'):
        w, iou = vp.register_by_silhouette(n, vp.load_image(c.f(f'ref/head-{n}.png')), vv, vt, scale)
        views[n] = [float(w.scale), *map(float, w.translation), float(iou)]
        print('head', n, 'overlap', round(float(iou), 3))
    json.dump(views, open(c.f('head/views-start.json'), 'w'))
    c.save('head/placed.npz', P=P.astype(np.float32), T=T)


def outline(m):
    cs, _ = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    p = np.concatenate([x[:, 0][::2] for x in cs if len(x) > 150]).astype(float)
    g = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 3)
    i = p.astype(int)
    n = np.c_[cv2.Sobel(g, 5, 1, 0)[i[:, 1], i[:, 0]], cv2.Sobel(g, 5, 0, 1)[i[:, 1], i[:, 0]]]
    return p, n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-9)


def fingers(c, Q, T, shape, to_px):
    """Each finger of the scan onto the same finger of the drawing. By outline alone, one a little off would lie on its neighbour."""
    v, t = coarse(np.c_[Q[:, 0], np.zeros(len(Q)), Q[:, 1]], T, (Q.max(0) - Q.min(0)).max() / 1200)
    out = Q.copy()
    for q, p in scan_hands(fill(to_px(v[:, [0, 2]]), t, shape), c.points).items():
        drawn = c.points['hands'].get(q)
        if p is None or not drawn:
            print(f'fingers {q}: not read on the scan, laid on by outline')
            continue
        src, dst = c.metres(p)[1:], c.metres(drawn)[1:]
        print(f'fingers {q}: off by cm', (np.linalg.norm(src - dst, axis=1)[3::4] * 100).round(1).tolist())
        w, e = c.joint(q + '_wrist'), c.joint(q + '_elbow')
        n = np.linalg.norm(w - e)
        arm = (Q - e) @ (w - e) / n ** 2                 # 0 at the elbow, 1 at the wrist: nothing moves before the lower forearm
        d, _ = cKDTree(np.r_[src, w + np.outer(np.linspace(-.6, .4, 11), w - e)]).query(Q, distance_upper_bound=.55 * n)
        near = np.flatnonzero((arm > .5) & (d < .55 * n))  # the hand, and not the thigh beside it
        fade = np.clip(np.minimum((arm[near] - .5) / .5, (.55 - d[near] / n) / .1), 0, 1)[:, None]
        out[near] += (spline(Q[near], np.r_[src, [w, e]], np.r_[dst, [w, e]], 1e-6) - Q[near]) * fade * fade * (3 - 2 * fade)
    return out


def trusted(Q, T, src, dst, art, to_px, near):
    """Which joints found on the scan may pose it: all, only those `near` the drawn ones, or none, as brings its outline closest.

    The finder was trained on people. On a creature it can miss a whole arm, and the pose then folds that arm into the leg."""
    v, t = coarse(np.c_[Q[:, 0], np.zeros(len(Q)), Q[:, 1]], T, (Q.max(0) - Q.min(0)).max() / 600)
    v, best = v[:, [0, 2]], None
    for name, ok in (('all', np.ones(len(src), bool)), ('near', np.linalg.norm(src - dst, axis=1) < near), ('none', np.zeros(len(src), bool))):
        s = np.where(ok[:, None], src, dst)            # a joint not trusted stays where it is
        m = fill(to_px(spline(v, s, dst, 4e-3)), t, art.shape)
        fits = (m & art).sum() / (m | art).sum()
        print('posed by', name, 'joints: overlap', fits.round(3))
        if best is None or fits > best[0] + .02:       # all, unless another is clearly better
            best = fits, s, name
    if best[2] != 'all':
        print('joints found wrong on the scan were left out:', best[2], 'used')
    return best[1]


def fit_body(c, model):
    z = np.load(c.f('body/raw.npz'))
    V, T = big_pieces(z['V'].astype(float), z['T'], 1000)
    rgb = np.asarray(Image.open(c.f('ref/front.png')).convert('RGB'))
    h, w = rgb.shape[:2]
    v = scan_view(V, 1536)
    grey = clay(V, T, v, (1536, 1536))
    cv2.imwrite(c.f('scratch/body-clay.png'), grey)
    got, score = landmarks(model, grey)
    names = ['l_shoulder', 'r_shoulder', 'l_elbow', 'r_elbow', 'l_wrist', 'r_wrist', 'l_hip', 'r_hip', 'l_knee', 'r_knee', 'l_ankle', 'r_ankle']
    i = [dw.NAMES.index(n) for n in names]
    src = np.c_[(got[i, 0] - v.translation[0]) / v.scale, (v.translation[1] - got[i, 1]) / v.scale]
    dst = np.array([c.joint(n) for n in names])
    # one scale for the whole body, from its height; the joints then set the pose
    top, low = V[:, 2].max(), V[:, 2].min()
    sc = c.spec['height_m'] / (top - low)
    o = np.array([-(V[:, 0].max() + V[:, 0].min()) / 2 * sc, -low * sc])
    src, Q = src * sc + o, V[:, [0, 2]] * sc + o
    print('joints off by cm before', (np.linalg.norm(src - dst, axis=1) * 100).round(1).tolist())
    art = backdrop_mask(rgb).astype(np.uint8)
    S, k = c.S, c.S / 901.6
    to_px = lambda q: np.c_[c.cx + q[:, 0] * S, c.floor - q[:, 1] * S]  # noqa: E731
    Q = spline(Q, trusted(Q, T, src, dst, art, to_px, .06 * c.spec['height_m']), dst, 4e-3)
    own_hands = c.opt('hands', 'scan' if c.creature else 'template') == 'scan'
    if own_hands and c.points.get('hands'):
        Q = fingers(c, Q, T, art.shape, to_px)

    wrist = {q: np.array(c.points['body'][q + '_wrist']) for q in 'lr'}
    elbow = {q: np.array(c.points['body'][q + '_elbow']) for q in 'lr'}

    def counts(p):   # the head and the hands are replaced later: they pull nothing
        ok = p[:, 1] > c.floor - c.hz(1.40) * S
        for q in '' if own_hands else 'lr':
            ok &= ~(((p - wrist[q]) @ (wrist[q] - elbow[q]) > 0) & (np.linalg.norm(p - wrist[q], axis=1) < 260 * k))
        return ok
    overlap, Q, m = onto_outline(Q, T, art, counts, to_px, c.metres, k)
    P = np.c_[Q[:, 0], V[:, 1] * sc, Q[:, 1]]
    P[:, 2] -= np.percentile(P[:, 2], .05)
    # depth: the side picture's front and back edges, height by height
    left = np.asarray(Image.open(c.f('ref/left.png')).convert('RGB'))
    al = backdrop_mask(left)
    ys = np.flatnonzero(al.any(1))
    f_, s2 = ys.max() + 1, (ys.max() + 1 - ys.min()) / c.spec['height_m']
    hz = np.arange(.06, c.hz(1.36), .01)
    pr = np.array([np.flatnonzero(al[int(f_ - q * s2)])[[0, -1]] for q in hz], float) / s2
    hand_z = c.joint('l_wrist')[1] + .12 * c.k
    half = np.percentile(np.abs(P[np.abs(P[:, 2] - c.joint('l_hip')[1]) < .02, 0]), 60)
    tr = (np.abs(P[:, 0]) < .24 * c.k) & ~((np.abs(P[:, 0]) > .2 * c.k) & (P[:, 2] > hand_z))
    ms = np.array([np.percentile(P[tr & (np.abs(P[:, 2] - q) < .006), 1], [.3, 99.7]) for q in hz])
    pr += np.median((ms.mean(1) - pr.mean(1))[hz > .3 * c.spec['height_m']])
    dl = np.clip(gaussian_filter1d(pr - ms, 2.5, axis=0), -.04, .04)
    print('side fit cm, front/back every 10 cm', (dl[::10] * 100).round(1).tolist(), 'half hip', half.round(3))
    at = lambda a: np.interp(P[:, 2], hz, a)  # noqa: E731
    t = np.clip((P[:, 1] - at(ms[:, 0])) / (at(ms[:, 1]) - at(ms[:, 0])), 0, 1)
    mv = (at(dl[:, 0]) * (1 - t) + at(dl[:, 1]) * t) * np.clip((c.hz(1.36) - P[:, 2]) / .08, 0, 1)
    # not the feet: a side picture shows the far one higher up, and its edge would pinch the toes
    mv *= np.clip((P[:, 2] / c.spec['height_m'] - .11) / .07, 0, 1)
    # below the hips the legs reach further out than the waist does, and a creature's hands hang down beside them
    out = np.where(P[:, 2] > .42 * c.spec['height_m'], .19 * c.k, max(.19 * c.k, .75 * min(abs(c.joint(q + '_wrist')[0]) for q in 'lr')))
    arm = np.clip((np.abs(P[:, 0]) - out) / .05, 0, 1)
    P[:, 1] += mv * (1 - arm)
    c.save('body/fit.npz', V=P.astype(np.float32), T=T)
    im = rgb[..., ::-1].copy()
    im[cv2.morphologyEx(m * 255, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 100] = (0, 255, 0)
    v = c.front_view(None)
    cv2.imwrite(c.f('scratch/fit.jpg'), np.hstack([im, clay(P, T, v, (h, w)), rgb[..., ::-1]]))
    if overlap < .93:
        raise SystemExit('the body does not follow the drawing\'s outline; look at scratch/fit.jpg')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--model', required=True)
    p.add_argument('--part', choices=('head', 'body'))
    a = p.parse_args()
    import torch
    c = Character(a.character)
    net = torch.jit.load(a.model, map_location='cpu').eval()
    for part, run in (('head', fit_head), ('body', fit_body)):
        if a.part in (None, part):
            run(c, net)
    get_reusable_executor().shutdown(wait=True)        # its helpers would hold the log open
