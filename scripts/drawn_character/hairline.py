"""Comb a hairline: a sideburn or a nape that ends in one hard outline gets strands, and hair painted on a bare cheek goes back to skin.

  python hairline.py <character.json>               (build.py runs it when the file has "settings": {"hairline": [...]})
  python hairline.py <character.json> --look left   the finished head on a grid, scratch/hairline-left.jpg: read the points off it

Each entry is about one close-up: `in` is front, left, right or back, and points are in the grid's numbers. `skin`, an outline,
is what should be skin; the colour comes from the skin round it. `hair`, an outline, is where strands are rooted; they are
combed along `comb` ([0, 1] is straight down), each about `long` pixels, and run out past the outline in points. `hair` goes
over `skin`, so let `skin` take in all of a blob and `hair` only the sideburn that belongs there.
Only paint is changed, never the sculpt. Running it twice is the same as running it once.
"""
import argparse
import hashlib
import shutil
import sys
import warnings
from pathlib import Path

import cv2
import numpy as np

warnings.filterwarnings('ignore', category=RuntimeWarning)
FINE = 6                                                   # canvas pixels to one of the grid's
FILES = [f'{m}_{k}.jpg' for m in ('Skin', 'Hair') for k in ('C', 'ORM')]


def shape(points, at, size):
    """An outline as a mask on the canvas whose first pixel is the grid's `at`."""
    z = np.zeros(size, np.uint8)
    cv2.fillPoly(z, [np.round((np.asarray(points, float) - at) * FINE).astype(np.int32)], 1)
    return z > 0


def filled(im, known):
    """The picture with its unknown part taken smoothly from what is known round it."""
    z, w = im * known[..., None], known.astype(np.float32)
    levels = [(z, w)]
    while min(z.shape[:2]) > 4:
        z, w = cv2.pyrDown(z), cv2.pyrDown(w)
        levels.append((z, w))
    out = None
    for z, w in levels[::-1]:
        own, sure = z / np.maximum(w, 1e-4)[..., None], np.clip(w * 4, 0, 1)[..., None]
        if out is None:
            out = own if w.min() > 1e-3 else np.where(w[..., None] > 1e-3, own, z.sum((0, 1)) / max(w.sum(), 1e-4))
        else:
            out = cv2.resize(out, z.shape[1::-1], interpolation=cv2.INTER_LINEAR)
            out = out * (1 - sure) + own * sure
    return out.astype(np.float32)


def strands(root, comb, long, own, seed=0, wide=1.6):
    """(colour, cover) of strands rooted in a mask, in the hair colour `own` has there. Each tapers to a point, so the outline ends in tips and not in an edge."""
    rng, size = np.random.default_rng(seed), root.shape
    # solid at the roots, thinner towards the outline, or skin would show through all of it
    deep = cv2.distanceTransform(np.pad(root, 1).astype(np.uint8), cv2.DIST_L2, 5)[1:-1, 1:-1]
    colour, cover = own * .9, np.clip(deep / (.3 * long * FINE) - .15, 0, 1).astype(np.float32)
    y, x = np.nonzero(root)
    if not len(y):
        return colour, cover
    way = np.asarray(comb, float) / np.linalg.norm(comb)
    count = int(6 * len(y) / (long * FINE * wide * FINE))
    pick = rng.integers(0, len(y), count)
    pick = pick[np.argsort(-(np.c_[x, y][pick] @ way))]      # the upper ones lie over the lower ones, like tiles
    t = np.linspace(0, 1, 9)
    for i in pick:
        turn, bend = rng.normal(0, .16), rng.normal(0, .25)
        step = long * FINE * rng.uniform(.6, 1.3) / (len(t) - 1)
        a = np.arctan2(way[1], way[0]) + turn + bend * t
        line = np.array([x[i], y[i]]) + np.vstack([[0, 0], np.cumsum(np.c_[np.cos(a), np.sin(a)][:-1] * step, 0)])
        half = wide * FINE / 2 * rng.uniform(.6, 1.4) * np.sqrt(np.clip(1 - t, 0, 1)) * np.clip(.5 + 2 * t, 0, 1)
        off = np.c_[-np.sin(a), np.cos(a)] * half[:, None]
        ring = np.round(np.vstack([line + off, (line - off)[::-1]]) * 16).astype(np.int32)
        (x0, y0), (x1, y1) = np.maximum(ring.min(0) // 16 - 2, 0), np.minimum(ring.max(0) // 16 + 3, size[::-1])
        if x1 <= x0 or y1 <= y0:
            continue
        one = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillPoly(one, [ring - [x0 * 16, y0 * 16]], 255, cv2.LINE_AA, 4)
        one = one.astype(np.float32) / 255
        box = np.s_[y0:y1, x0:x1]
        colour[box] += (own[y[i], x[i]] * rng.uniform(.72, 1.35) - colour[box]) * one[..., None]
        cover[box] = np.maximum(cover[box], one)
    return colour, cover


class Head:
    """The finished skin and hair, texel by texel, and the pictures of the head they are looked at through."""
    def __init__(self, c, n=4096):
        import materials
        import paint
        quick = type('Heads', (paint.Painter,), {'body_views': lambda _: {}})      # the pictures of the body take most of the time
        self.c, self.painter = c, quick(c, 2048)
        self.sheets = {m: materials.Sheet(self.painter, m, n) for m in ('Skin', 'Hair')}
        self.col, self.orm = ({m: materials.picture(c.f(f'tex/final/{m}_{k}.jpg'), s)[s.ok] for m, s in self.sheets.items()} for k in ('C', 'ORM'))

    def seen(self, view, m, deep=.004):
        """The texels of one material this picture sees, and where."""
        v, s = self.painter.head[view], self.sheets[m]
        import paint
        at = v.pixels(s.P)
        x, y = np.floor(at).astype(int).T
        h, w = v.image.shape[:2]
        ok = (x >= 0) & (x < w) & (y >= 0) & (y < h) & (s.N @ -paint.vp.VIEW_AXES[v.name][2] > .08)
        i = np.flatnonzero(ok)
        i = i[v.depth(s.P[i]) - v.Z[y[i], x[i]] < deep]
        return i, at[i] / 2

    def picture(self, view, at, size, only=('Skin', 'Hair')):
        """What the picture sees between the grid's `at` and as far as `size` canvas pixels go; and where it sees anything."""
        z, n = np.zeros((*size, 3), np.float32), np.zeros(size, np.float32)
        for m in only:
            i, px = self.seen(view, m)
            q = np.floor((px - at) * FINE).astype(int)
            ok = ((q >= 0) & (q < size[::-1])).all(1)
            np.add.at(z, (q[ok, 1], q[ok, 0]), self.col[m][i[ok]])
            np.add.at(n, (q[ok, 1], q[ok, 0]), 1)
        z, n = cv2.GaussianBlur(z, (0, 0), FINE / 5), cv2.GaussianBlur(n, (0, 0), FINE / 5)
        return z / np.maximum(n, 1e-6)[..., None], n > .02

    def comb(self, g, seed=0):
        """One entry of the setting."""
        long = g.get('long', 22)
        box = np.vstack([np.asarray(g[k], float) for k in ('skin', 'hair') if g.get(k)])
        at = np.floor(box.min(0) - 2 * long)
        size = tuple(((np.ceil(box.max(0) + 2 * long) - at) * FINE).astype(int)[::-1])
        bare = shape(g['skin'], at, size) if g.get('skin') else np.zeros(size, bool)
        base, share = np.zeros((*size, 3), np.float32), np.zeros(size, np.float32)
        if bare.any():
            im, known = self.picture(g['in'], at, size, ('Skin',))
            L = cv2.cvtColor(im, cv2.COLOR_RGB2LAB)
            known &= ~cv2.dilate(bare.astype(np.uint8), np.ones((FINE + 1, FINE + 1))).astype(bool)
            if g.get('hair'):
                known &= ~shape(g['hair'], at, size)
            if known.sum() < 50 * FINE ** 2:
                raise SystemExit(f"HAIRLINE: hardly any skin round the outline in the {g['in']} picture to take the colour from.")
            usual = np.median(L[known], 0)
            known &= np.linalg.norm(L - usual, axis=2) < 22      # no lash, no strand, no shade in the ear
            base, share = filled(im, known), cv2.GaussianBlur(bare.astype(np.float32), (0, 0), .8 * FINE)
        hair, cover = base, np.zeros(size, np.float32)
        if g.get('hair'):
            im, known = self.picture(g['in'], at, size, ('Hair',))
            known = known if known.sum() > 50 * FINE ** 2 else np.ones(size, bool)
            own = cv2.GaussianBlur(filled(im, known), (0, 0), 6 * FINE)
            hair, cover = strands(shape(g['hair'], at, size), g.get('comb', [0, 1]), long, own, seed, g.get('wide', 1.6))
        count = 0
        for m, s in self.sheets.items():
            i, px = self.seen(g['in'], m)
            ok = ((px > at) & (px < at + np.array(size[::-1]) / FINE - 1)).all(1)
            i, q = i[ok], ((px[ok] - at) * FINE - .5).astype(np.float32)
            if not len(i):
                continue
            # a texel is read as large as it is, or thin strands would come out as dots
            blur = max(.3, float(np.median(s.texel[i])) * self.painter.head[g['in']].scale / 2 * FINE / 2.5)
            read = lambda z: cv2.remap(cv2.GaussianBlur(z, (0, 0), blur), q[None, :, 0], q[None, :, 1], cv2.INTER_LINEAR)[0] if len(q) < 32000 else np.concatenate(  # noqa: E731, B023
                [cv2.remap(cv2.GaussianBlur(z, (0, 0), blur), r[None, :, 0], r[None, :, 1], cv2.INTER_LINEAR)[0] for r in np.array_split(q, len(q) // 32000 + 1)])  # noqa: B023
            a, b = read(share)[:, None], read(cover)[:, None]
            rgb = self.col[m][i] * (1 - a) + read(base) * a
            self.col[m][i] = rgb * (1 - b) + read(hair) * b
            rough = self.orm[m][i, 1:2] * (1 - a) + .54 * a
            self.orm[m][i, 1:2] = rough * (1 - b) + .64 * b
            count += int(((a + b) > .5).sum())
        return count

    def save(self):
        for m, s in self.sheets.items():
            s.save(self.c.f(f'tex/final/{m}_C.jpg'), self.col[m])
            s.save(self.c.f(f'tex/final/{m}_ORM.jpg'), self.orm[m])


def begin(c):
    """The skin and hair as paint.py left them, however often this has run."""
    final, keep, mark = Path(c.f('tex/final')), Path(c.f('tex/uncombed')), Path(c.f('tex/uncombed/result.sha256'))
    if mark.exists() and mark.read_text() == digest(final):
        for f in FILES:
            shutil.copy2(keep / f, final / f)
    else:
        keep.mkdir(exist_ok=True)
        for f in FILES:
            shutil.copy2(final / f, keep / f)
    return mark, final


def digest(folder):
    h = hashlib.sha256()
    for f in FILES:
        h.update((folder / f).read_bytes())
    return h.hexdigest()


def look(head, view, around=None):
    x, y, half = around or (512, 512, 512)
    global FINE
    was, FINE = FINE, max(1, round(700 / half))
    at, size = np.array([x - half, y - half], float), (int(2 * half * FINE),) * 2
    im, on = head.picture(view, at, size)
    im = np.where(on[..., None], im, .78)
    im = (im[..., ::-1] * 255).clip(0, 255).astype(np.uint8).copy()
    step = 100 if half > 300 else 50 if half > 120 else 20
    for k in range(2):
        for g in range(int(np.ceil(at[k] / step) * step), int(at[k] + 2 * half), step):
            p = int((g - at[k]) * FINE)
            cv2.line(im, (p, 0) if k == 0 else (0, p), (p, size[0]) if k == 0 else (size[0], p), (200, 160, 60), 1)
            cv2.putText(im, str(g), (p + 2, 14) if k == 0 else (2, p - 3), 0, .5, (160, 0, 160), 1)
    FINE = was
    to = head.c.f(f'scratch/hairline-{view}.jpg')
    cv2.imwrite(to, im)
    print(to)


def main():
    from common import Character
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--look', nargs='+', choices=['front', 'left', 'right', 'back'], default=[])
    p.add_argument('--around', nargs=3, type=float, metavar=('X', 'Y', 'HALF'), help='closer: the middle and half the width of the --look')
    a = p.parse_args()
    c = Character(a.character)
    if a.look:
        head = Head(c)
        for v in a.look:
            look(head, v, a.around)
        return
    listed = c.opt('hairline', None)
    if not listed:
        return
    mark, final = begin(c)
    head = Head(c)
    for n, g in enumerate(listed):
        if not (g.get('skin') or g.get('hair')) or g.get('in') not in head.painter.head:
            raise SystemExit(f'HAIRLINE {n + 1}: needs "in" (front, left, right or back) and "skin" or "hair", an outline.')
        print(f"hairline {n + 1}, {g['in']}: {head.comb(g, n)} texels")
    head.save()
    mark.write_text(digest(final))


if __name__ == '__main__':
    sys.exit(main())
