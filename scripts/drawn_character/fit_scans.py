"""Both scans into the drawing's frame.

  python fit_scans.py <character.json> --model <dw-ll_ucoco_384_bs5.torchscript.pt>

Head: the face's landmarks on the scan are carried onto the close-up's. Body: joints found on the drawing and on a grey
picture of the scan give the pose, then the scan's outline is pulled onto the drawing's in steps (front plane only; depth
is kept, then matched to the side picture). Look at scratch/fit.jpg: the green line is the scan's outline on the drawing.
"""
import argparse
import json

import cv2
import numpy as np
from common import Character, backdrop_mask, big_pieces, clay, coarse, vp
from PIL import Image
from scipy.interpolate import RBFInterpolator
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree

import detect_body_landmarks_dwpose as dw


def spline(Q, src, dst, smooth):
    r = RBFInterpolator(src, dst - src, kernel='thin_plate_spline', smoothing=smooth)
    return Q + np.concatenate([r(b) for b in np.array_split(Q, 40)])


def scan_view(P, size, margin=1.04):
    lo, hi = P.min(0), P.max(0)
    s = size / (max(hi[0] - lo[0], hi[2] - lo[2]) * margin)
    return vp.View('front', None, s, np.eye(2), np.array([size / 2 - (lo[0] + hi[0]) / 2 * s, size / 2 + (lo[2] + hi[2]) / 2 * s]))


def landmarks(model, img, box=None, pad=.15):
    im = Image.fromarray(img)
    return dw.run(model, im, box or dw.person_box(im), pad)


def fit_head(c, model):
    z = np.load(c.f('head/raw.npz'))
    P, T = big_pieces(z['V'].astype(float), z['T'], 1500)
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
    vv, vt = coarse(P, T[(P[:, 2] > c.hz(1.36))[T].all(1)], .002)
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
    Q = spline(Q, src, dst, 4e-3)
    art = backdrop_mask(rgb).astype(np.uint8)
    S, k = c.S, c.S / 901.6

    def filled(Q):
        m = np.zeros((h, w), np.uint8)
        p = np.round(np.c_[c.cx + Q[:, 0] * S, c.floor - Q[:, 1] * S] * 16).astype(np.int32)
        for t in p[T]:
            cv2.fillConvexPoly(m, t, 1, shift=4)
        return m
    wrist = {q: np.array(c.points['body'][q + '_wrist']) for q in 'lr'}
    elbow = {q: np.array(c.points['body'][q + '_elbow']) for q in 'lr'}

    def counts(p):   # the head and the hands are replaced later: they pull nothing
        ok = p[:, 1] > c.floor - c.hz(1.40) * S
        for q in 'lr':
            ok &= ~(((p - wrist[q]) @ (wrist[q] - elbow[q]) > 0) & (np.linalg.norm(p - wrist[q], axis=1) < 260 * k))
        return ok
    pa, na = outline(art)
    pa, na = pa[counts(pa)], na[counts(pa)]
    yy, xx = np.mgrid[:h, :w]
    judged = counts(np.c_[xx.ravel(), yy.ravel()]).reshape(h, w)
    m, best = filled(Q), (0,)
    for step, (reach, smooth) in enumerate(((60, 6e-3), (50, 3e-3), (40, 1.5e-3), (30, 8e-4), (22, 4e-4), (15, 2e-4), (10, 1e-4), (8, 1e-4))):
        ps, ns = outline(m)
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
        s_ = c.metres(frm[q])
        d_ = s_ + (to[q] - frm[q]) / S * [1, -1]
        Q = spline(Q, s_, d_, smooth)
        m = filled(Q)
        overlap = (m & art & judged).sum() / ((m | art) & judged).sum()
        print(step, 'overlap', overlap.round(4))
        if overlap > best[0]:                          # the last, finest steps can start to chase the wrong edge
            best = overlap, Q, m
    overlap, Q, m = best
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
    arm = np.clip((np.abs(P[:, 0]) - .19 * c.k) / .05, 0, 1) * (P[:, 2] > .42 * c.spec['height_m'])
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
