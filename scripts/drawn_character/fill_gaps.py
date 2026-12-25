"""Paint what no picture ever saw: the inside of a boot, an inner seam, the lining of an apron.

  python fill_gaps.py <character.json>            (build.py runs it when the character file says "finish": "production")
  python fill_gaps.py <character.json> --undo     the clothes as `paint` left them

The finished model is drawn from six sides and a picture model paints over those drawings, two at a time, so that each pair
sees what the last one did. Its paint is used only where no picture saw the clothes squarely; everything else keeps the
artist's. A picture that is not the same picture any more is refused, and so is a garment that came back shinier or in
another colour. Clothes only, and of those only what gains by it: leather, suede, canvas and denim, flat stuff that is made of
seams and edges (PAINTED). Soft cloth keeps its own paint, it came back blotchier. Skin and hair are left alone. Writes tex/Outfit_C.png and scratch/gaps.jpg, before over after.

Needs RAC_COMFY_ROOT, like make_views.py; with the 4-step Lightning helper in its loras folder a picture takes 20 s, not 2 min.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import cv2
import make_views
import numpy as np
from common import CLOTH, CORES, SURFACES, Character, normals, texels, vp
from numba import njit
from scipy import ndimage
from scipy.spatial import cKDTree

HERE = Path(__file__).resolve().parent
ROUNDS = (('fl', 'fr'), ('left', 'right'), ('bl', 'br'))      # not straight from behind: the picture model puts the front there
BETWEEN = {'fl': 45, 'fr': -45, 'bl': 135, 'br': -135}        # degrees towards the character's left
FACING = {'fl': 'turned a little to one side', 'fr': 'turned a little to one side', 'left': 'in full profile, looking to the left edge of the picture',
          'right': 'in full profile, looking to the right edge of the picture', 'bl': 'from behind at an angle, the face turned away',
          'br': 'from behind at an angle, the face turned away'}
SMALL, SEEDS = 2048, (42, 43, 44)
SEEN = (.2, .4)                                               # how squarely a picture must see a spot to be left alone: no, yes
PAINTED = {'leather', 'suede', 'canvas', 'denim'}             # "settings": {"gaps": ["the boots"]} names the garments instead
STIFF = {'leather', 'suede', 'wood', 'metal'}                 # everything else is cloth

for _n, _a in BETWEEN.items():
    _r = np.radians(_a)
    vp.VIEW_AXES.setdefault(_n, (np.array([np.cos(_r), np.sin(_r), 0]), np.array([0, 0, -1.]), np.array([-np.sin(_r), np.cos(_r), 0])))


@njit(cache=True)
def raster(px, d, T, h, w):
    """Nearest depth, its triangle and where in it, at each pixel's middle."""
    Z, F, U = np.full((h, w), 1e9), np.full((h, w), -1), np.zeros((h, w, 3))
    for t in range(len(T)):
        i, j, k = T[t]
        ax, ay, bx, by, cx, cy = px[i, 0], px[i, 1], px[j, 0], px[j, 1], px[k, 0], px[k, 1]
        q = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(q) < 1e-12:
            continue
        for y in range(max(int(min(ay, by, cy)), 0), min(int(max(ay, by, cy)) + 1, h - 1) + 1):
            for x in range(max(int(min(ax, bx, cx)), 0), min(int(max(ax, bx, cx)) + 1, w - 1) + 1):
                u = ((by - cy) * (x + .5 - cx) + (cx - bx) * (y + .5 - cy)) / q
                v = ((cy - ay) * (x + .5 - cx) + (ax - cx) * (y + .5 - cy)) / q
                if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6:
                    z = u * d[i] + v * d[j] + (1 - u - v) * d[k]
                    if z < Z[y, x]:
                        Z[y, x], F[y, x] = z, t
                        U[y, x, 0], U[y, x, 1], U[y, x, 2] = u, v, 1 - u - v
    return Z, F, U


def lab(bgr8):
    return cv2.cvtColor(bgr8.astype(np.float32) / 255, cv2.COLOR_BGR2LAB)


def bgr(lab_):
    return (cv2.cvtColor(lab_.astype(np.float32), cv2.COLOR_LAB2BGR).clip(0, 1) * 255).round().astype(np.uint8)


def sample(im, at, how=cv2.INTER_LINEAR):
    """A picture's values at pixel positions (n, 2), 0.5 the middle of the first pixel."""
    q = (at - .5).astype(np.float32)
    return np.concatenate([cv2.remap(im, a[:, :1], a[:, 1:], how)[:, 0] for a in np.array_split(q, len(q) // 30000 + 1)])


def by_distance(far, reach):
    e = np.exp(-(far / reach) ** 2)[..., None] + 1e-6
    return e / e.sum(1, keepdims=True)


class Model:
    """The low model in the drawing's frame, for flat pictures of its paint from any side."""
    def __init__(self, c):
        z = np.load(c.f('body/low.npz'))
        V, T, N, uv, m, off = [], [], [], [], [], 0
        for i, k in enumerate(('Skin', 'Hair', 'Outfit')):
            v, t = z[k + '_V'].astype(float), z[k + '_T']
            V.append(v)
            T.append(t.astype(np.int64) + off)
            N.append(normals(v, t))
            uv.append(z[k + '_uv'].reshape(-1, 3, 2))
            m.append(np.full(len(t), i))
            off += len(v)
        self.V, self.T, self.N, self.uv, self.m = (np.concatenate(a) for a in (V, T, N, uv, m))
        w, h = c.points['size']
        self.S, self.at, self.size = c.S, np.array([w / 2, c.floor]), (w, h)

    def rasters(self, view, over=1):
        ax, up, d = vp.VIEW_AXES[view]
        return raster((np.stack([self.V @ ax, self.V @ up], 1) * self.S + self.at) * over, self.V @ d, self.T, self.size[1] * over, self.size[0] * over)

    def shot(self, view, paint, back=214):
        """BGR picture of three textures, softly lit, and where the figure is."""
        _, F, U = self.rasters(view, 2)
        on = F >= 0
        f, u = F[on], U[on]
        at, col = np.einsum('nk,nkj->nj', u, self.uv[f]), np.zeros((len(f), 3), np.float32)
        for i, im in enumerate(paint):
            s = np.flatnonzero(self.m[f] == i)
            if len(s):
                col[s] = sample(im, at[s] * [len(im), -len(im)] + [0, len(im)])
        ax, _, d = vp.VIEW_AXES[view]
        n = np.einsum('nk,nkj->nj', u, self.N[self.T[f]])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
        key = -d * .8 + np.array([0, 0, .5]) - ax * .3
        light = .65 + .35 * (.72 + .38 * np.clip(n @ key / np.linalg.norm(key), 0, 1)) / .9
        im = np.full((*on.shape, 3), back, np.float32)
        im[on] = col * light[:, None]
        return cv2.resize(im, self.size, interpolation=cv2.INTER_AREA).clip(0, 255).round().astype(np.uint8), \
            cv2.resize(on.astype(np.float32), self.size, interpolation=cv2.INTER_AREA) > .5

    def codes(self, view, values):
        """A flat picture of one number per outfit texel (0 for all else)."""
        _, F, U = self.rasters(view)
        out, f = np.zeros(F.shape, values.dtype), F.ravel()
        s = np.flatnonzero(f >= 0)
        s = s[self.m[f[s]] == 2]
        q = np.einsum('nk,nkj->nj', U.reshape(-1, 3)[s], self.uv[f[s]])
        n = len(values)
        g = np.floor(q * [n, -n] + [0, n]).astype(int).clip(0, n - 1)
        out.ravel()[s] = values[g[:, 1], g[:, 0]]
        return out


class Clothes:
    """The outfit's texels at one texture size."""
    def __init__(self, c, n):
        z = np.load(c.f('body/low.npz'))
        V, T = z['Outfit_V'].astype(np.float32), z['Outfit_T']
        q = z['Outfit_uv'].reshape(-1, 2) * [n, -n] + [0, n] - .5
        tri, bc = texels(q, np.arange(len(q), dtype=np.int32).reshape(-1, 3), n)
        self.n, self.ok = n, tri >= 0
        t, w, NV = tri[self.ok], bc[self.ok], normals(V.astype(float), T).astype(np.float32)
        self.P, self.N = np.empty((len(t), 3), np.float32), np.empty((len(t), 3), np.float32)
        for s in np.array_split(np.arange(len(t)), len(t) // 300000 + 1):
            self.P[s], self.N[s] = np.einsum('nk,nkj->nj', w[s], V[T[t[s]]]), np.einsum('nk,nkj->nj', w[s], NV[T[t[s]]])
        self.N /= np.linalg.norm(self.N, axis=1, keepdims=True) + 1e-9
        self.near = ndimage.distance_transform_edt(~self.ok, return_distances=False, return_indices=True)

    def full(self, v):
        """Texel values -> the whole sheet, run out into the gaps between its islands."""
        z = np.zeros((self.n, self.n) + v.shape[1:], v.dtype)
        z[self.ok] = v
        return z[self.near[0], self.near[1]]

    def soft(self, v, px):
        """Smoothed within the islands; `px` is for a 4096 sheet."""
        s, m = px * self.n / 4096, self.ok.astype(np.float32)
        z = np.zeros(m.shape, np.float32)
        z[self.ok] = v
        return (cv2.GaussianBlur(z, (0, 0), s) / np.maximum(cv2.GaussianBlur(m, (0, 0), s), 1e-3))[self.ok]

    def tidy(self, v, px):
        """No small islands either way."""
        k = max(3, int(px * self.n / 4096) // 2 | 1)
        z = cv2.resize(self.full(v.astype(np.float32)), (self.n // 2,) * 2, interpolation=cv2.INTER_AREA)
        e = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        z = cv2.morphologyEx(cv2.morphologyEx(z, cv2.MORPH_CLOSE, e), cv2.MORPH_OPEN, e)
        return cv2.resize(z, (self.n, self.n), interpolation=cv2.INTER_LINEAR)[self.ok]

    def take(self, sheet, how):
        """The values of a sheet of another size."""
        return cv2.resize(sheet, (self.n, self.n), interpolation=how)[self.ok]


def settled(kind, P, ok, small, dots):
    """Garment labels without specks: a patch of less than `small` texels, a button (`dots`) or an unknown one takes the
    garment nearest to it on the body. Not the nearest on the sheet: there a knee may lie beside an apron."""
    grid, kind = np.full(ok.shape, -1), kind.copy()
    grid[ok] = kind
    for g in np.unique(kind[kind >= 0]):
        _, lb, st, _ = cv2.connectedComponentsWithStats((grid == g).astype(np.uint8))
        grid[np.isin(lb, 1 + np.flatnonzero((st[1:, 4] < small) | (g in dots)))] = -2
    got = grid[ok]
    sure, lost = np.flatnonzero(got >= 0), np.flatnonzero(got < 0)
    if not len(sure):
        return np.zeros_like(kind)
    if len(lost):
        got[lost] = got[sure][cKDTree(P[sure]).query(P[lost], workers=CORES)[1]]
    return got


def survey(c, s):
    """Which garment each texel is, and how squarely the pictures saw it."""
    import materials
    import paint
    painter = paint.Painter(c, s.n)
    names, kind = materials.worn(painter, s)
    dots = {i for i, k in enumerate(names) if SURFACES[c.spec['materials'][k]][4]}
    kind = settled(kind, s.P, s.ok, 900, dots)
    seen = np.max([painter.look(v, s.P, s.N, (CLOTH,), tol=.006)[1] for v in painter.body.values()], 0)
    return names, kind, seen.astype(np.float32)


def chosen(spec):
    """The garments to paint: the ones the character file names in settings, gaps, or else those of a material that gains by it."""
    worn, asked = spec.get('materials') or {}, (spec.get('settings') or {}).get('gaps')
    if asked is None:
        return [k for k, v in worn.items() if v in PAINTED]
    if set(asked) - set(worn):
        raise SystemExit(f'settings, gaps: {sorted(set(asked) - set(worn))} is not in materials')
    return [k for k in worn if k in asked]


def words(spec, view):
    """What to ask for, from the character file's list of clothes. Without the way the figure faces, a side view comes back from the front."""
    worn = {k: v for k, v in (spec.get('materials') or {}).items() if k in chosen(spec)}
    who = f"the same {spec['person']} in the same clothes"
    hard = [k for k, v in worn.items() if v in STIFF]
    soft = [k for k, v in worn.items() if v not in STIFF]
    join = lambda x: x[0] if len(x) == 1 else ', '.join(x[:-1]) + ' and ' + x[-1]  # noqa: E731
    text = [f'Picture 1 shows the {spec["person"]} {FACING[view]}: keep it so. Restore the blurry and smeared areas of picture 1 so that every surface is as sharp and finished as in picture 2, {who}. Plain flat unpainted patches on '
            f'{join(list(worn)) if worn else "the clothes"} are painted in with folds, threads or leather like the parts beside them.']
    if hard:
        text.append(f'{join(hard).capitalize()}: matte, dry and worn, without any shine or highlights, their seams going on all the way round.')
    if soft:
        text.append(f'{join(soft).capitalize()}: the same worn, faded woven cloth as in picture 2, with straight seams and hems.')
    text.append('Keep the exact pose, camera, outline, size, position, folds and colours of picture 1. Same even flat lighting, plain light grey background, no ground shadow.')
    return ' '.join(text)


def lined_up(old, new, on):
    """The picture model moves the figure a few pixels: put it back as a whole, then by at most three pixels here and there."""
    grey = lambda q: cv2.GaussianBlur(cv2.cvtColor(q, cv2.COLOR_BGR2GRAY), (0, 0), 1.5).astype(np.float32) / 255  # noqa: E731
    a, b, h, w = grey(old), grey(new), *old.shape[:2]
    try:
        _, M = cv2.findTransformECC(a, b, np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE, (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 200, 1e-6), None, 5)
    except cv2.error:                                                  # nothing alike to hold on to
        return new, None
    new = cv2.warpAffine(new, M, (w, h), flags=cv2.INTER_CUBIC | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REPLICATE)
    b = grey(new)
    even = lambda q: np.clip(128 + 400 * (q - cv2.GaussianBlur(q, (0, 0), 12)), 0, 255).astype(np.uint8)  # noqa: E731
    flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM).calc(even(a), even(b), None)
    m = cv2.GaussianBlur(on.astype(np.float32), (0, 0), 14) + 1e-3
    flow = np.dstack([cv2.GaussianBlur(np.clip(flow[..., i], -5, 5) * on, (0, 0), 14) / m for i in (0, 1)]).clip(-3, 3).astype(np.float32)
    y, x = np.mgrid[:h, :w].astype(np.float32)
    return cv2.remap(new, x + flow[..., 0], y + flow[..., 1], cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE), M


def same_picture(old, new, on):
    """(the new picture put back in place, None) or (None, why not): its outline, its lines and its colours must be the old one's."""
    new, M = lined_up(old, new, on)
    if M is None:
        return None, 'nothing in it lines up'
    back = np.median(new[:40].reshape(-1, 3), 0)
    fig = np.linalg.norm(cv2.GaussianBlur(new, (0, 0), 1).astype(float) - back, axis=2) > 22
    outline = (fig & on).sum() / (fig | on).sum()
    inner = cv2.erode(on.astype(np.uint8), np.ones((9, 9))) > 0
    lines = lambda q: cv2.Canny(q, 40, 110) > 0  # noqa: E731
    near, drawn = cv2.dilate(lines(old).astype(np.uint8), np.ones((7, 7))) > 0, lines(new) & inner
    kept = near[drawn].mean() if drawn.any() else 1.
    off = np.linalg.norm(lab(old) - lab(new), axis=2)[inner].mean()
    say = f'outline {outline:.0%} the same, {kept:.0%} of its lines known, colours off by {off:.0f}'
    return (None, say) if outline < .96 or kept < .7 or off > 12 else (new, say)


def agreeing(a, b, known, reach=22):
    """How far the detail of two pictures (Lab) is the same around each pixel, 0..1, judged only where a drawing vouches for the first
    one. An apron drawn longer than it is shows here: it lies over trousers that are known. 1 where nothing near is known."""
    fine = lambda q: cv2.GaussianBlur(q[..., 0], (0, 0), 1.5) - cv2.GaussianBlur(q[..., 0], (0, 0), 10)  # noqa: E731
    k, x, y = cv2.erode(known.astype(np.float32), np.ones((5, 5))), fine(a), fine(b)
    xy, xx, yy, w = (cv2.GaussianBlur(q * k, (0, 0), reach) for q in (x * y, x * x, y * y, np.ones_like(x)))
    return np.where(w > .03, xy / np.sqrt((xx + .5 * w) * (yy + .5 * w) + 1e-9), 1).clip(0, 1)


def evened(old, new, codes, seen):
    """The new picture with each garment (codes, 0 for none) brought back to the colour it had where a drawing vouches for it, and
    how far to trust each pixel: not where it shows something else than was asked, the background or a finger, not where it
    disagrees with what is known close by, not a mark darker than the garment ever is, and not a garment in another colour altogether."""
    a, b = lab(old), lab(new)
    empty = (np.linalg.norm(b - np.median(b[:40].reshape(-1, 3), 0), axis=2) < 14) & (np.linalg.norm(a - b, axis=2) > 14)
    agree, no = agreeing(a, b, (seen > .5) & (codes > 0)), np.zeros(codes.shape, bool)
    smooth = lambda q: cv2.GaussianBlur(q, (0, 0), 1.5)  # noqa: E731
    for g in np.unique(codes[codes > 0]):
        mine = codes == g
        sure = mine & (seen > .5)
        sure = sure if sure.sum() > 800 else mine
        off = np.median(a[sure], 0) - np.median(b[sure], 0)
        b[mine] += np.clip(off, -14, 14)
        dark = smooth(b[..., 0]) < np.percentile(smooth(a[..., 0])[sure], .5) - 1
        no |= mine & (np.linalg.norm(off) > 20 or dark & (cv2.GaussianBlur(b[..., 0], (0, 0), 12) - smooth(b[..., 0]) > 3))
    apart = cv2.GaussianBlur(a, (0, 0), 3) - cv2.GaussianBlur(b, (0, 0), 3)
    wrong = (np.linalg.norm(apart, axis=2) > 30) | (np.linalg.norm(apart[..., 1:], axis=2) > 15)  # skin on a green apron is no darker than it
    other = cv2.dilate((wrong | empty | no | (codes == 0)).astype(np.uint8), np.ones((7, 7)))
    return bgr(b), cv2.GaussianBlur(1 - other.astype(np.float32), (0, 0), 2) * (other == 0) * np.clip((agree - .45) / .25, 0, 1).astype(np.float32)


def shine(old, new):
    """How much further the lights stand out in the new paint than in the old; 1 is the same."""
    span = lambda x: np.subtract(*np.percentile(x, (97, 50)))  # noqa: E731
    return span(new) / max(span(old), 1.)


class Filler:
    """Lays accepted pictures on the clothes at one texture size."""
    def __init__(self, c, model, names, kind, seen, n):
        self.c, self.m, self.s, self.names = c, model, Clothes(c, n), names
        self.kind = self.s.take(kind.astype(np.float32), cv2.INTER_NEAREST).round().astype(int)
        lo, hi = SEEN
        self.have = self.s.soft(self.s.tidy(np.clip((self.s.take(seen, cv2.INTER_LINEAR) - lo) / (hi - lo), 0, 1), 31), 7)
        self.rng = np.random.default_rng(1)

    def pick(self, q, most):
        return q if len(q) <= most else self.rng.choice(q, most, replace=False)

    def cloth(self, g):
        return not self.names or self.c.spec['materials'][self.names[g]] not in STIFF

    def linings(self, col, leave=()):
        """The inside of a hanging cloth belongs to that cloth, not to what shows beside it. Its other face is a finger's
        width behind it and looks the other way. Colours them in `col`, returns which they are."""
        s, out = self.s, np.zeros(len(col), bool)
        hidden = np.flatnonzero(self.have < .5)
        if not len(hidden):
            return out
        tree = cKDTree(s.P[hidden])
        for g in np.unique(self.kind):
            face = self.pick(np.flatnonzero((self.kind == g) & (self.have > .8)), 60000)
            if g in leave or not self.cloth(g) or len(face) < 200:
                continue
            some = self.pick(face, 8000)
            d, j = tree.query(s.P[some], 24, workers=CORES, distance_upper_bound=.03)
            i = hidden[np.where(np.isfinite(d), j, 0)]
            behind = ((s.P[i] - s.P[some][:, None]) * s.N[some][:, None]).sum(2) < -.4 * np.where(np.isfinite(d), d, 9)
            if (np.isfinite(d) & behind & ((s.N[i] * s.N[some][:, None]).sum(2) < -.4)).any(1).mean() < .15:
                continue                                                # filled with a body, not hanging
            back = hidden[self.kind[hidden] != g]
            back = back[s.P[back, 2] > np.percentile(s.P[face, 2], .2)]
            if not len(back):
                continue
            d, j = cKDTree(s.P[face]).query(s.P[back], 12, workers=CORES, distance_upper_bound=.05)
            hit = np.isfinite(d)
            f = face[np.where(hit, j, 0)]
            opp = hit & ((s.N[f] * s.N[back][:, None]).sum(2) < -.4) & (((s.P[f] - s.P[back][:, None]) * s.N[back][:, None]).sum(2) < -.4 * np.where(hit, d, 9))
            q = opp.sum(1) >= 3
            e = (opp / np.maximum(np.where(hit, d, 9), 1e-3))[q]
            b = back[q]
            out[b] = True
            col[b] = .5 * np.median(col[face], 0) + .5 * (col[f[q]] * e[..., None]).sum(1) / e.sum(1)[:, None]
            col[b, 0] *= .8
            print(f'  the lining of {self.names[g] if self.names else "the clothes"}: {q.sum() / len(col):.1%} of the clothes')
        return out

    def places(self, view, codes):
        """Where each texel is in a view's picture, and how well it shows there."""
        s, (w_, h_) = self.s, self.m.size
        ax, up, d = vp.VIEW_AXES[view]
        Z, _, _ = self.m.rasters(view)
        kd = cv2.medianBlur(codes, 13)
        rim = np.zeros(kd.shape, np.float32)                            # how far in from the edge of its own garment
        for g in np.unique(kd[kd > 0]):
            rim = np.maximum(rim, cv2.distanceTransform((kd == g).astype(np.uint8), cv2.DIST_L2, 5))
        at = (np.stack([s.P @ ax, s.P @ up], 1) * self.m.S + self.m.at).astype(np.float32)
        x, y = np.floor(at).astype(int).clip(0, [w_ - 1, h_ - 1]).T
        w = np.clip((s.N @ -d - .25) / .75, 0, 1) ** 2 * (s.P @ d < Z[y, x] + .006) * np.clip((rim[y, x] - 2) / 5, 0, 1) * (kd[y, x] == self.kind + 1)
        return at, s.soft(s.tidy(w, 15), 4) * (w > 0)

    def matched(self, c, col, q, w, g):
        """A garment's new paint in the tone of the good paint nearest to it, and no shinier."""
        s = self.s
        good = np.flatnonzero((self.have[q] > .9) & (w[q] > .15))
        if len(good) * (4096 / s.n) ** 2 < 2000:
            return c
        good = self.pick(good, 60000)
        gloss = shine(col[q[good], 0], c[good, 0])
        mid = np.median(c[:, 0])
        c[:, 0] = np.where(c[:, 0] > mid, mid + (c[:, 0] - mid) * min(1., 1 / gloss), c[:, 0])
        off = col[q[good]] - c[good]
        spots = s.P[q[np.unique((s.P[q] / .012).astype(int), axis=0, return_index=True)[1]]]
        far, j = cKDTree(s.P[q[good]]).query(spots, 96, workers=CORES)
        tone = (off[j] * by_distance(far, np.maximum(.012, far[:, :1] * 1.3))).sum(1)
        far, j = cKDTree(spots).query(s.P[q], min(6, len(spots)), workers=CORES)
        return c + (tone[j.reshape(len(q), -1)] * by_distance(far.reshape(len(q), -1), .012)).sum(1).clip(-22, 22)

    def run_on(self, layer, col, got, g):
        """Between the sides the pictures saw, a garment's tone runs over smoothly from one to the other."""
        s, mine = self.s, self.kind == g
        good, q = self.pick(np.flatnonzero(mine & (self.have > .9)), 40000), np.flatnonzero(mine & (self.have < .95) & (got > 0))
        if len(good) < 500 or len(q) < 500:
            return
        inv = np.unique((s.P[q] / .01).astype(int), axis=0, return_inverse=True)[1].ravel()
        num = np.bincount(inv)[:, None]
        mean = lambda a: np.stack([np.bincount(inv, a[:, i]) for i in range(3)], 1) / num  # noqa: E731
        at, low, face = mean(s.P[q]), mean(layer[q]), mean(s.N[q])
        d, j = cKDTree(np.c_[s.P[good], s.N[good] * .02]).query(np.c_[at, face * .02], 400, workers=CORES)
        e = 1 / np.maximum(d, .004)[..., None] ** 2
        goal = (col[good][j] * e).sum(1) / e.sum(1)
        tree = cKDTree(at)
        d, j = tree.query(at, min(60, len(at)), workers=CORES)
        e = num[j] * np.exp(-(d / .025) ** 2)[..., None]
        step = ((goal - low)[j] * e).sum(1) / e.sum(1)
        d, j = tree.query(s.P[q], 6, workers=CORES)
        layer[q] += (step[j] * by_distance(d, .01)).sum(1)

    def lay(self, before, pictures, leave=()):
        """`before` (a BGR sheet) with the pictures {view: (picture, codes, trust)} in its gaps, and the share of the clothes they fill."""
        s = self.s
        col = lab(before)[s.ok]
        lining = self.linings(col, leave)
        layer, got = np.zeros_like(col), np.zeros(len(col), np.float32)
        for view, (picture, codes, trust) in pictures.items():
            at, w = self.places(view, codes)
            w *= sample(trust, at)
            im = lab(picture)
            for g in np.unique(self.kind):
                q = np.flatnonzero((w > .01) & (self.kind == g))
                if not len(q) or g in leave:
                    continue
                c = self.matched(sample(im, at[q], cv2.INTER_CUBIC), col, q, w, g)
                a = np.where(got[q] <= .01, 1, np.clip(.5 + (w[q] - got[q]) / .3, 0, 1))[:, None]
                layer[q] += (c - layer[q]) * a
                got[q] = np.maximum(got[q], w[q])
        for g in np.unique(self.kind):
            self.run_on(layer, col, got * ~lining, g)
        mix = (1 - self.have) * np.clip(got / .12, 0, 1) * ~lining
        col += (layer - col) * mix[:, None]
        return bgr(s.full(col)), float((mix > .5).mean())


def wiped(s, sheet, kind, seen):
    """The paint to begin with: a smear no picture vouches for becomes plain cloth, or the picture model copies the smear."""
    out = sheet.astype(np.float32)
    c, bad = out[s.ok], s.soft(np.clip((.17 - seen) / .1, 0, 1), 6)[:, None]
    for g in np.unique(kind):
        q = kind == g
        good = q & (seen > .6)
        c[q] = c[q] * (1 - bad[q]) + np.median(c[good if good.sum() > 500 else q], 0) * bad[q]
    return s.full(c).astype(np.uint8)


def leave_alone(c, names):
    """The numbers of the garments that keep their paint."""
    return {i for i, k in enumerate(names) if k not in chosen(c.spec)}


def beginning(c):
    """The clothes as `paint` left them. Kept beside our own result, so a second run never starts from the first one's."""
    now, kept, mark = c.work / 'tex/Outfit_C.png', c.work / 'gaps/painted.png', c.work / 'gaps/result.sha256'
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    kept.parent.mkdir(exist_ok=True)
    if not (kept.exists() and mark.exists() and mark.read_text() == sha(now)):
        shutil.copy2(now, kept)
        mark.unlink(missing_ok=True)
    return kept, now, mark, sha


def reference(c, view, folder):
    """The drawing to copy the finish from: for a side view the drawing of that side, or the other side's turned round."""
    if view not in ('left', 'right'):
        return c.work / 'ref/front.png'
    other = c.work / 'ref' / f"{'right' if view == 'left' else 'left'}.png"
    if (c.work / 'ref' / f'{view}.png').exists():
        return c.work / 'ref' / f'{view}.png'
    if not other.exists():
        return c.work / 'ref/front.png'
    cv2.imwrite(str(folder / f'{view}-like.png'), cv2.imread(str(other))[:, ::-1])
    return folder / f'{view}-like.png'


def pictures(c, model, filler, names, kind, seen, before, folder):
    """Every view painted over, checked and saved; what is already there from the same start is kept."""
    s = filler.s
    others = [cv2.resize(cv2.imread(c.f(f'tex/{k}_C.png')), (SMALL, SMALL), interpolation=cv2.INTER_AREA) for k in ('Skin', 'Hair')]
    small = cv2.resize(before, (SMALL, SMALL), interpolation=cv2.INTER_AREA)
    start, done, leave = wiped(s, small, kind, seen), {}, leave_alone(c, names)
    codes, vouched = s.full((kind + 1).astype(np.uint8)), s.full(seen)
    with make_views.server(c.work) as root:
        fast = make_views.fast_name()
        now = start
        for pair in ROUNDS:
            for view in pair:
                old, on = model.shot(view, [*others, now])
                cv2.imwrite(str(folder / f'{view}-asked.png'), old)
                like, text = reference(c, view, folder), words(c.spec, view)
                for seed in SEEDS:
                    out = folder / f'{view}-{seed}.png'
                    if not out.exists():
                        make_views.draw(root, [folder / f'{view}-asked.png', like], out, text, model.size, seed, 20, fast)
                    new, why = same_picture(old, cv2.imread(str(out)), on)
                    print(f'{view}, seed {seed}: {why}{"" if new is not None else "; refused"}', flush=True)
                    if new is not None:
                        worn = model.codes(view, codes)
                        new, trust = evened(old, new, worn, model.codes(view, vouched))
                        done[view] = new, worn, trust
                        cv2.imwrite(str(folder / f'{view}.png'), new)
                        break
            if pair != ROUNDS[-1] and done:
                now, _ = filler.lay(start, done, leave)
    return done


def compare(c, model, before, after):
    """scratch/gaps.jpg: the clothes from between the sides, as they were over as they are."""
    others = [cv2.imread(c.f(f'tex/{k}_C.png')) for k in ('Skin', 'Hair')]
    rows = [np.hstack([model.shot(v, [*others, im])[0][:, model.size[0] // 6:-model.size[0] // 6] for v in BETWEEN]) for im in (before, after)]
    for im, t in zip(rows, ('Before', 'Gaps filled')):
        cv2.putText(im, t, (20, 50), 0, 1.4, (30, 30, 30), 3)
    cv2.imwrite(c.f('scratch/gaps.jpg'), np.vstack(rows))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--undo', action='store_true')
    p.add_argument('--again', action='store_true', help='paint the pictures again; without it the ones from the same start are kept')
    p.add_argument('--holding-gpu', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    c = Character(a.character)
    if c.spec.get('materials') and not chosen(c.spec) and not a.undo:
        print('nothing worn here gains by it; the clothes are unchanged')
        return
    kept, now, mark, sha = beginning(c)
    if a.undo:
        shutil.copy2(kept, now)
        mark.unlink(missing_ok=True)
        print('the clothes are as paint left them; run paint.py --only Outfit --surfaces-only, then export_glb.py')
        return
    folder, before, model = kept.parent, cv2.imread(str(kept)), Model(c)
    if not a.holding_gpu:                                               # what needs no card first, then queue for it
        s = Clothes(c, SMALL)
        names, kind, seen = survey(c, s)
        start = hashlib.sha256((sha(kept) + ''.join(words(c.spec, v) for v in FACING) + json.dumps([ROUNDS, SEEDS])).encode()).hexdigest()
        if a.again or not (folder / 'start.sha256').exists() or (folder / 'start.sha256').read_text() != start:
            for f in folder.glob('*-4[0-9].png'):
                f.unlink()
        (folder / 'start.sha256').write_text(start)
        np.savez(folder / 'survey.npz', names=np.array(names, dtype=str), kind=s.full(kind).astype(np.int16), seen=s.full(seen))
        sys.exit(subprocess.call([sys.executable, str(HERE.parents[1] / 'src/reference_asset_compiler/gpu_reservation.py'), '18000',
                                  sys.executable, *sys.argv, '--holding-gpu']))
    z = np.load(folder / 'survey.npz')
    names, kind, seen = [str(k) for k in z['names']], z['kind'], z['seen']
    small = Filler(c, model, names, kind, seen, SMALL)
    done = pictures(c, model, small, names, small.kind, seen[small.s.ok], before, folder)
    print(f'{len(done)} of {sum(map(len, ROUNDS))} pictures used')
    if not done:
        shutil.copy2(kept, now)                                         # no failure: the build goes on with the clothes as paint left them
        mark.unlink(missing_ok=True)
        print('every picture was refused; the clothes are as paint left them')
        return
    after, share = Filler(c, model, names, kind, seen, len(before)).lay(before, done, leave_alone(c, names))
    print(f'{share:.0%} of the clothes filled; look at scratch/gaps.jpg')
    cv2.imwrite(str(now), after)
    mark.write_text(sha(now))
    compare(c, model, before, after)


if __name__ == '__main__':
    main()
