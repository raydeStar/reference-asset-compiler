"""Where everything is on the front drawing: joints, fingers, face, the head close-up's box and the scale.

  python measure.py <character.json> --model <dw-ll_ucoco_384_bs5.torchscript.pt>     (any Python with torch)

Writes points.json, ref/head-crop.png (from scratch/front4.png, the sharpened drawing) and scratch/points.jpg to look at.
Knuckles come from DWPose; it misses fingertips on open hands, so those are read off the hand's own outline.
`hands` in the character file overrides points that are wrong: {"l": {"8": [x, y]}} in the drawing's pixels (OpenPose order).
"""
import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from scipy.ndimage import binary_fill_holes, gaussian_filter1d
from scipy.signal import find_peaks

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import detect_body_landmarks_dwpose as dw  # noqa: E402

THIRDS = (0.36, 0.68)   # where a straight finger bends, knuckle to tip


def figure(im):
    bg = np.median(np.r_[im[:20].reshape(-1, 3), im[:, :10].reshape(-1, 3), im[:, -10:].reshape(-1, 3)], 0)
    m = cv2.medianBlur((np.linalg.norm(im.astype(float) - bg, axis=2) > 24).astype(np.uint8), 5)
    n, lab, st, _ = cv2.connectedComponentsWithStats(m)
    return binary_fill_holes(lab == 1 + st[1:, 4].argmax())


def tips(mask, wrist, knuckles):
    """The ends of the four fingers: the outline's peaks away from the wrist, taken in the knuckles' order."""
    k = 4
    x0, y0 = (knuckles.min(0) - 90).astype(int)
    x1, y1 = (knuckles.max(0) + 90).astype(int)
    m = cv2.resize(mask[max(y0, 0):y1, max(x0, 0):x1].astype(np.uint8) * 255, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
    m = (cv2.GaussianBlur(m, (0, 0), 3) > 127).astype(np.uint8)
    c = max(cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=len)[:, 0].astype(float) / k + [max(x0, 0), max(y0, 0)]
    c = np.stack([gaussian_filter1d(c[:, i], 6, mode='wrap') for i in (0, 1)], 1)
    ax = knuckles.mean(0) - wrist
    ax /= np.linalg.norm(ax)
    along = (c - knuckles.mean(0)) @ ax
    start = int(along.argmin())
    c, along = np.roll(c, -start, 0), np.roll(along, -start)
    i, info = find_peaks(along, prominence=1.2)
    i = i[along[i] > 0.35 * along.max()]
    side = knuckles[-1] - knuckles[0]
    side -= ax * (side @ ax)
    side /= np.linalg.norm(side)
    i = i[np.argsort((c[i] - knuckles.mean(0)) @ side)]
    if len(i) > 4:
        prom = dict(zip(find_peaks(along, prominence=1.2)[0], info['prominences']))
        i = np.array(sorted(sorted(i, key=lambda j: -prom[j])[:4], key=lambda j: (c[j] - knuckles.mean(0)) @ side))
    return c[i] - ax * 0, along[i], ax


def spread(mask, wrist, elbow, thumb=None):
    """A whole hand read from its outline alone, for hands no detector was taught (a goblin's, a glove's): 21 points or None.

    From the middle of the palm the outline goes out to five tips and back in to the webs between them. The thumb is the end
    one that leaves the hand nearest the wrist, or the one nearer to `thumb` where that is known."""
    ax = (wrist - elbow) / np.linalg.norm(wrist - elbow)
    n = np.linalg.norm(wrist - elbow)
    yy, xx = np.mgrid[:mask.shape[0], :mask.shape[1]]
    al = (xx - wrist[0]) * ax[0] + (yy - wrist[1]) * ax[1]
    off = np.abs((xx - wrist[0]) * -ax[1] + (yy - wrist[1]) * ax[0])
    m = (mask & (al > -.1 * n) & (al < 1.9 * n) & (off < 1.1 * n)).astype(np.uint8)
    cc = cv2.connectedComponents(m)[1]
    at = cc[int(wrist[1]), int(wrist[0])]
    if not at:
        return None
    m = (cc == at).astype(np.uint8)
    k = 4
    x0, y0, w, h = cv2.boundingRect(m)
    big = (cv2.GaussianBlur(cv2.resize(m[y0:y0 + h, x0:x0 + w] * 255, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC), (0, 0), 3) > 127).astype(np.uint8)
    big = cv2.copyMakeBorder(big, 4, 4, 4, 4, cv2.BORDER_CONSTANT)
    d = cv2.distanceTransform(big, cv2.DIST_L2, 5)
    _, thick, _, palm = cv2.minMaxLoc(d)
    c = max(cv2.findContours(big, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], key=len)[:, 0].astype(float)
    c = np.stack([gaussian_filter1d(c[:, i], 8, mode='wrap') for i in (0, 1)], 1)
    palm = np.array(palm, float)
    rad = np.linalg.norm(c - palm, axis=1)
    start = int(((c - palm) @ ax).argmin())                       # begin at the wrist
    c, rad = np.roll(c, -start, 0), np.roll(rad, -start)
    i, info = find_peaks(rad, prominence=.18 * thick)
    ok = (c[i] - palm) @ ax > -.6 * thick                         # the cut-off forearm's corners are not fingers
    i, prom = i[ok], info['prominences'][ok]
    if len(i) < 5:
        return None
    i = np.sort(i[np.argsort(-prom)[:5]])
    ends = [(c[i[f]] - palm) @ ax if thumb is None else np.linalg.norm((c[i[f]] - 4) / k + [x0, y0] - thumb) for f in (0, 4)]
    if ends[0] > ends[1]:                                         # thumb first
        c, rad, i = c[::-1], rad[::-1], np.sort(len(c) - 1 - i)
    web = [i[q] + rad[i[q]:i[q + 1]].argmin() for q in range(4)]
    tip, web = c[i], c[web]
    wide = np.linalg.norm(web[3] - web[1]) / 2                    # one finger
    side = (web[3] - web[1]) / np.linalg.norm(web[3] - web[1])
    base = [web[0] * .5 + palm * .5, web[1] - side * wide / 2, (web[1] + web[2]) / 2, (web[2] + web[3]) / 2, web[3] + side * wide / 2]
    out = np.zeros((21, 2))
    out[0] = (np.asarray(wrist) - [x0, y0]) * k + 4
    for f in range(5):
        v = tip[f] - base[f]
        root = base[f] - v * (.42 if f else .35)                  # a knuckle lies inside the palm, below the web
        end = tip[f] - v / np.linalg.norm(v) * 6
        for q, t in enumerate((0., *((.36, .68) if f else (.40, .70)), 1.)):
            out[1 + 4 * f + q] = root + (end - root) * t
    n = int(np.linalg.norm(c - web[0], axis=1).argmin()) - i[0]   # the thumb: along itself, then towards the wrist
    mid = (web[0] + c[max(i[0] - n, 0)]) / 2
    end = out[4].copy()
    out[2] = mid + (mid - end) * .12
    out[1] = out[2] * .5 + out[0] * .5
    out[3] = out[2] * .45 + end * .55
    return (out - 4) / k + [x0, y0]


def scan_hands(mask, points):
    """The hands of a scan's front view at the drawing's own size and place, read as the drawing's were: {'l': 21 points or None, 'r': ...}."""
    yx, out = np.argwhere(mask), {}
    for q in 'lr':
        w, e = (np.array(points['body'][f'{q}_{n}'], float) for n in ('wrist', 'elbow'))
        at = yx[((yx - w[::-1]) ** 2).sum(1).argmin()][::-1]       # a scan's wrist lies a little beside the drawn one
        drawn = points['hands'].get(q)
        out[q] = spread(mask, at, e + at - w, None if drawn is None else np.array(drawn[4]) + at - w)
    return out


def stated(face, says):
    """The 68 face points moved so that eyes, mouth and chin lie where the character file says: `face_points`."""
    e = [np.array(says[k], float) for k in ('r_eye', 'l_eye')]   # his right eye is on the picture's left
    mouth, chin = (np.array(says[k], float) for k in ('mouth', 'chin'))
    if e[0][0] > e[1][0]:
        e = e[::-1]
    was = [face[36:42].mean(0), face[42:48].mean(0), face[48:60].mean(0), face[8]]
    x = np.interp(face[:, 0], [was[0][0], was[1][0]], [e[0][0], e[1][0]])
    k = (e[1][0] - e[0][0]) / max(was[1][0] - was[0][0], 1)
    x = np.where(face[:, 0] < was[0][0], e[0][0] + (face[:, 0] - was[0][0]) * k, np.where(face[:, 0] > was[1][0], e[1][0] + (face[:, 0] - was[1][0]) * k, x))
    rows, to = [was[0][1], was[2][1], was[3][1]], [(e[0][1] + e[1][1]) / 2, mouth[1], chin[1]]
    up = (to[1] - to[0]) / max(rows[1] - rows[0], 1)
    y = np.where(face[:, 1] < rows[0], to[0] + (face[:, 1] - rows[0]) * up, np.interp(face[:, 1], rows, to))
    return np.stack([x, y], 1)


def in_a_row(kn):
    """Knuckles sit on one shallow arc, evenly and in order: a middle one that strays goes back between its neighbours."""
    kn, t = kn.copy(), np.array([0, .36, .70, 1.])
    way = kn[3] - kn[0]
    line = kn[0] + np.outer(t, way)
    for q in (1, 2):
        off = kn[q] - line[q]
        if np.linalg.norm(off) > .28 * np.linalg.norm(way) or abs(off @ way) > .13 * (way @ way):
            kn[q] = line[q]
    return kn


def whole_thumb(h, mask):
    """The thumb's end out to its outline, and its middle joint back where a thumb has one when it was found too near the knuckle."""
    knuckle, joint, end = (np.array(h[i], float) for i in (2, 3, 4))
    way = (end - knuckle) / (np.linalg.norm(end - knuckle) + 1e-9)
    for _ in range(int(.6 * np.linalg.norm(end - knuckle))):
        x, y = (end + way * 3).round().astype(int)
        if not (0 <= y < mask.shape[0] and 0 <= x < mask.shape[1] and mask[y, x]):
            break
        end = end + way
    if np.linalg.norm(joint - knuckle) < .6 * np.linalg.norm(end - joint):
        joint = knuckle + (end - knuckle) * .52
    h[3], h[4] = joint, end
    return h


def hand(model, im, mask, wrist, elbow, cols):
    a = wrist - elbow
    length = np.linalg.norm(a)
    a /= length
    runs = []
    for along in (.40, .45, .50):
        for half in (.42, .50, .60):
            c = wrist + a * length * along
            h = half * length
            p, s = dw.run(model, im, (c[0] - h, c[1] - h, c[0] + h, c[1] + h), 0.)
            runs.append(np.c_[p, s][cols:cols + 21])
    runs = np.array(runs)
    h = np.median(runs[..., :2], 0)
    kn = in_a_row(h[[5, 9, 13, 17]])
    ends, straight = np.zeros((0, 2)), np.linalg.norm(kn[3] - kn[0]) > .12 * length and (h[9] - wrist) @ a > .1 * length
    if straight:                                                  # otherwise the detector saw no hand at all
        ends, _, _ = tips(mask, h[0], kn)
    ok = len(ends) == 4
    if not ok:
        s = spread(mask, wrist, elbow)
        if s is not None:
            print('hand read from its outline alone')
            return s, True
    if ok:
        for f in range(4):
            e = ends[f] - (ends[f] - kn[f]) / np.linalg.norm(ends[f] - kn[f]) * 1.5
            h[5 + 4 * f] = kn[f]
            for q, r in enumerate((*THIRDS, 1.)):
                h[6 + 4 * f + q] = kn[f] + (e - kn[f]) * r
    return whole_thumb(h, mask), ok


def back_hands(work, model):
    """Seen from behind, the character's left hand is on the picture's left whatever the detector calls it."""
    out = json.loads((work / 'points.json').read_text())
    im = Image.open(work / 'ref/back.png').convert('RGB').resize(out['size'], Image.LANCZOS)
    mask = figure(np.asarray(im))
    pts, _ = dw.run(model, im, dw.person_box(im), .15)
    arms = sorted(((pts[9], pts[7], 91), (pts[10], pts[8], 112)), key=lambda q: q[0][0])
    out['back_hands'] = {}
    v = np.asarray(im)[..., ::-1].copy()
    for s, (w, e, c) in zip('lr', arms):
        h, ok = hand(model, im, mask, w, e, c)
        if ok:
            out['back_hands'][s] = h.tolist()
        else:
            print(f'{s} hand not read on the back picture; its back is painted from the front instead')
        for f in range(5):
            cv2.polylines(v, [h[[0, *range(1 + 4 * f, 5 + 4 * f)]].astype(np.int32).reshape(-1, 1, 2)], False, (255, 90, 0), 1)
    cv2.imwrite(str(work / 'scratch/points-back.jpg'), v)
    (work / 'points.json').write_text(json.dumps(out, indent=1))
    print('back hands', sorted(out['back_hands']))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--model', required=True)
    p.add_argument('--back', action='store_true', help='only add the back picture\'s fingers to points.json')
    a = p.parse_args()
    import torch
    path = Path(a.character).resolve()
    spec, work = json.loads(path.read_text(encoding='utf-8')), path.parent
    if a.back:
        return back_hands(work, torch.jit.load(a.model, map_location='cpu').eval())
    im = Image.open(work / 'ref/front.png').convert('RGB')
    px = np.asarray(im)
    mask = figure(px)
    ys, xs = np.nonzero(mask)
    box = [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]
    model = torch.jit.load(a.model, map_location='cpu').eval()
    pts, score = dw.run(model, im, box, .15)
    body = dict(zip(dw.NAMES, pts[:23]))
    face = pts[23:91]
    S = (box[3] + 1 - box[1]) / spec['height_m']
    check = []
    if spec.get('face_points'):
        face = stated(face, spec['face_points'])
    else:
        t = (face[36:48, 1].mean() - box[1]) / max(face[8, 1] - box[1], 1)
        if not .33 < t < .66:
            check.append('FACE: the eyes were found %.0f%% of the way from the top of the head to the chin, where nobody has them. Give the drawing\'s '
                         'pixels in the character file: "face_points": {"l_eye": [x, y], "r_eye": [x, y], "mouth": [x, y], "chin": [x, y]}' % (100 * t))
    out = {'schema': 'reference-asset-compiler.drawn-character-points.v1', 'size': list(im.size), 'px_per_m': S,
           'centre_x': (box[0] + box[2]) / 2, 'floor_y': box[3] + 1, 'box': box,
           'body': {k: v.tolist() for k, v in body.items()}, 'face': face.tolist(), 'hands': {}, 'check': check}
    for s, w, e, c in (('l', 'l_wrist', 'l_elbow', 91), ('r', 'r_wrist', 'r_elbow', 112)):
        h, ok = hand(model, im, mask, body[w], body[e], c)
        for i, q in (spec.get('hands') or {}).get(s, {}).items():
            h[int(i)] = q
        out['hands'][s] = h.tolist()
        if not ok:
            out['check'].append(f'{s} hand: the outline did not show four fingertips; give them in "hands"')
    span = face[8][1] - face[36:48, 1].mean()        # eyes to chin
    side = round(3.17 * span)
    x0, y0 = round(out['centre_x'] - side / 2), max(0, round(box[1] - .24 * span))
    x0, y0, side = out['head_box'] = spec.get('head_box') or [x0, y0, side]     # set it when head pictures already exist for another crop
    big = Image.open(work / 'scratch/front4.png').convert('RGB')
    k = big.width / im.width
    big.crop([round(v * k) for v in (x0, y0, x0 + side, y0 + side)]).resize((1024, 1024), Image.LANCZOS).save(work / 'ref/head-crop.png')
    (work / 'points.json').write_text(json.dumps(out, indent=1))
    sheet = []
    for s in 'lr':
        h = np.array(out['hands'][s])
        c = h.mean(0)
        r = 95
        r = max(95, int(np.abs(h - c).max() * 1.25))
        v = cv2.copyMakeBorder(px[..., ::-1], r, r, r, r, cv2.BORDER_REPLICATE)[int(c[1]):int(c[1]) + 2 * r, int(c[0]):int(c[0]) + 2 * r]
        v = cv2.resize(v, (760, 760), interpolation=cv2.INTER_CUBIC)
        q = ((h - c.astype(int) + r) * 380 / r).astype(int)
        for f in range(5):
            cv2.polylines(v, [q[[0, *range(1 + 4 * f, 5 + 4 * f)]].reshape(-1, 1, 2)], False, (255, 90, 0), 2)
        for i, t in enumerate(q):
            cv2.circle(v, tuple(int(z) for z in t), 6, (0, 0, 255) if i % 4 == 0 else (0, 220, 0), -1)
        sheet.append(v)
    b = px[..., ::-1].copy()
    for v in body.values():
        cv2.circle(b, tuple(int(z) for z in v), 7, (0, 220, 0), -1)
    for v in face:
        cv2.circle(b, tuple(int(z) for z in v), 3, (255, 0, 255), -1)
    cv2.rectangle(b, (x0, y0), (x0 + side, y0 + side), (0, 0, 255), 3)
    sheet.append(cv2.resize(b, (507, 760)))
    cv2.imwrite(str(work / 'scratch/points.jpg'), np.hstack(sheet))
    print('scale', round(S, 1), 'head box', out['head_box'], *out['check'], sep='\n  ')


if __name__ == '__main__':
    main()
