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
    kn = h[[5, 9, 13, 17]].copy()
    # knuckles sit on one shallow arc in order; a jumbled middle one goes back between its neighbours
    t = np.array([0, .36, .70, 1.])
    line = kn[0] + np.outer(t, kn[3] - kn[0])
    for q in (1, 2):
        if np.linalg.norm(kn[q] - line[q]) > .28 * np.linalg.norm(kn[3] - kn[0]):
            kn[q] = line[q]
    ends, _, ax = tips(mask, h[0], kn)
    ok = len(ends) == 4
    if ok:
        for f in range(4):
            e = ends[f] - (ends[f] - kn[f]) / np.linalg.norm(ends[f] - kn[f]) * 1.5
            h[5 + 4 * f] = kn[f]
            for q, r in enumerate((*THIRDS, 1.)):
                h[6 + 4 * f + q] = kn[f] + (e - kn[f]) * r
    return h, ok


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
    out = {'schema': 'reference-asset-compiler.drawn-character-points.v1', 'size': list(im.size), 'px_per_m': S,
           'centre_x': (box[0] + box[2]) / 2, 'floor_y': box[3] + 1, 'box': box,
           'body': {k: v.tolist() for k, v in body.items()}, 'face': face.tolist(), 'hands': {}, 'check': []}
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
        v = cv2.resize(px[int(c[1] - r):int(c[1] + r), int(c[0] - r):int(c[0] + r), ::-1], (760, 760), interpolation=cv2.INTER_CUBIC)
        q = ((h - c.astype(int) + r) * 4).astype(int)
        for f in range(5):
            cv2.polylines(v, [q[[0, *range(1 + 4 * f, 5 + 4 * f)]].reshape(-1, 1, 2)], False, (255, 90, 0), 2)
        for i, t in enumerate(q):
            cv2.circle(v, tuple(int(z) for z in t), 6, (0, 0, 255) if i % 4 == 0 else (0, 220, 0), -1)
        sheet.append(v)
    b = px[..., ::-1].copy()
    for v in body.values():
        cv2.circle(b, tuple(int(z) for z in v), 7, (0, 220, 0), -1)
    cv2.rectangle(b, (x0, y0), (x0 + side, y0 + side), (0, 0, 255), 3)
    sheet.append(cv2.resize(b, (507, 760)))
    cv2.imwrite(str(work / 'scratch/points.jpg'), np.hstack(sheet))
    print('scale', round(S, 1), 'head box', out['head_box'], *out['check'], sep='\n  ')


if __name__ == '__main__':
    main()
