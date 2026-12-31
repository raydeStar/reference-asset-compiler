"""Where a drawn detail lies on the sculpted one: python pins.py <character.json> <picture>:<x>,<y>,<half width>[,<metres>] ...

Pictures: head-front, head-left, head-right, head-back (1024 pixels across), front, left, right, back (the front drawing's own
pixels). Writes scratch/pins-<n>.jpg for each, three panels under one numbered grid: the drawing as it is, the sculpt, and the sculpt
with the drawing's lines over it as the `pins` setting leaves them. A fourth number hides what lies further than that from the
middle: an arm in front of a hip. Read a detail's place off the first and the second panel, write [x, y, X, Y] into
`settings.pins`, run this again, then build from `label`.
"""
import sys

import cv2
import numpy as np
from common import Character, normals
from common import vp
from paint import Painter

SIDE = 900


def sculpt(v, V, T, N, x0, y0, up):
    """The scan in clay as this picture sees it."""
    px, away = (v.pixels(V) - [x0, y0]) * up, vp.VIEW_AXES[v.name][2]
    T = T[((px > -40) & (px < SIDE + 40)).all(1)[T].all(1)]
    n = N[T].mean(1)
    T, n = T[n @ away < 0], n[n @ away < 0]
    o = np.argsort(-v.depth(V)[T].mean(1))
    light = -.35 * np.array(vp.VIEW_AXES[v.name][0]) - 1.1 * np.array(away) + [0, 0, .45]
    shade = np.clip(n[o] @ light / np.linalg.norm(light), 0, 1) * 235 + 15
    im = np.full((SIDE, SIDE), 190, np.uint8)
    for a, b in zip(np.round(px[T[o]] * 8).astype(int), shade.astype(int)):
        cv2.fillConvexPoly(im, a, int(b), cv2.LINE_8, 3)
    return cv2.cvtColor(im, cv2.COLOR_GRAY2BGR)


def main(path, *windows):
    c = Character(path)
    pins = c.opt('pins', {})
    c.spec['settings'] = {**(c.spec.get('settings') or {}), 'pins': {}}
    p = Painter(c, 1024)
    c.spec['settings']['pins'] = pins
    keys = [q[:-2] for q in p.pieces if q.endswith('_V') and q[:-2] + '_T' in p.pieces]
    off = np.cumsum([0] + [len(p.pieces[q + '_V']) for q in keys])
    V = np.concatenate([p.pieces[q + '_V'] for q in keys]).astype(float)
    T = np.concatenate([p.pieces[q + '_T'] + a for q, a in zip(keys, off)])
    N = normals(V, T)
    for i, w in enumerate(windows):
        name, at = w.split(':')
        im = window(c, p, name, *(float(q) for q in at.split(',')[:3]), V, T, N, *(float(q) for q in at.split(',')[3:]))
        cv2.imwrite(c.f(f'scratch/pins-{i}.jpg'), im, [1, 92])
        print(f'scratch/pins-{i}.jpg', w)


def window(c, p, name, x, y, half, V, T, N, within=9.):
    v = p.head[name[5:]] if name.startswith('head-') else p.body[name]
    k = v.image.shape[1] / (1024 if name.startswith('head-') else cv2.imread(c.f('ref/front.png')).shape[1])
    up = SIDE / (2 * half * k)
    x0, y0 = (x - half) * k, (y - half) * k
    M = np.float32([[up, 0, -x0 * up], [0, up, -y0 * up]])
    see = lambda im: (cv2.warpAffine(im.astype(np.float32), M, (SIDE, SIDE), flags=cv2.INTER_CUBIC).clip(0, 1)[..., ::-1] * 255).astype(np.uint8)  # noqa: E731
    clay = sculpt(v, V, T[(np.abs(V[T][:, :, 0]) < within).all(1)], N, x0, y0, up)
    drawn = v.image
    if (c.work / f'body/{name}-drawn.png').exists():               # label.py keeps the moved one for the paint
        drawn = cv2.resize(cv2.imread(c.f(f'body/{name}-drawn.png')), v.image.shape[1::-1], interpolation=cv2.INTER_CUBIC)[..., ::-1] / 255.
    moved = see(c.pinned(name, np.ascontiguousarray(drawn), v.image.shape[1] / k))
    lines = cv2.Canny(cv2.GaussianBlur(cv2.cvtColor(moved, cv2.COLOR_BGR2GRAY), (0, 0), 2), 25, 60)
    over = clay.copy()
    over[cv2.dilate(lines, np.ones((2, 2))) > 0] = (0, 0, 255)
    panels = [see(drawn), clay, over]
    step = next(q for q in (2, 5, 10, 20, 50, 100) if 2 * half / q <= 14)
    for im in panels:
        for a, ax in ((x, 0), (y, 1)):
            for q in np.arange(np.ceil((a - half) / step) * step, a + half, step):
                t = int((q - a + half) * SIDE / (2 * half))
                cv2.line(im, (t, 0) if ax == 0 else (0, t), (t, SIDE) if ax == 0 else (SIDE, t), (200, 160, 60), 1)
                cv2.putText(im, f'{q:g}', (t + 2, 14) if ax == 0 else (2, t - 3), 0, .45, (160, 0, 160), 1, cv2.LINE_AA)
    return np.hstack(panels)


if __name__ == '__main__':
    sys.exit(main(*sys.argv[1:]))
