"""Draw the clothes again over pictures of the finished sculpt, so that every line lies on the shape it belongs to.

  python redraw.py <character.json> [--turns right fr br arm_r]     (build.py runs it with "settings": {"redraw": "on"})
  python redraw.py <character.json> --again                         only the spots the setting `again` names, on the clothes as they are now
  python redraw.py <character.json> --undo                          the clothes as `paint` left them

Side and back pictures are made up before there is a sculpt, and a picture model never puts a seam, a hem or a lace quite
where the sculpt has it. Here it is the other way round: the painted model is turned, a picture is taken from each side with
the arms out of the way, and the picture model draws what is missing in that very picture. All that is known already is held
still, the outline too. Four tries a turn, and each garment is taken from the try that did it best; what all of them left blank
is drawn once more. Each turn sees what the ones before it painted. What changed colour, shines or was never asked for is not
taken. scratch/redraw.jpg shows asked over drawn over used, redraw/report.json what was measured. Needs RAC_COMFY_ROOT, like make_views.py; 20 s a picture with the Lightning helper.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import make_views
import numpy as np
from common import SURFACES, Character, vp
from fill_gaps import Clothes, Filler, Model, bgr, chosen, evened, lab, sample, settled

HERE = Path(__file__).resolve().parent
TRUNK = {'right': -90, 'left': 90, 'fr': -40, 'fl': 40, 'br': -140, 'bl': 140}   # degrees towards the character's left
ROUND = {'out': 90, 'behind': 180, 'in': -90, 'front': 0}                       # round a forearm, `out` away from the body
BIG, SMALL, SEEDS, ROUNDS, OVER = (1152, 1728), 2048, (42, 43, 44, 45), 2, 2
KEEP = (.30, .55)                                             # how squarely the artist's drawing must show a spot to be left alone: no, yes
FACING = {'right': 'in full profile, looking to the right edge of the picture', 'left': 'in full profile, looking to the left edge of the picture',
          'fr': 'at an angle, the front of the clothes facing the right edge of the picture',
          'fl': 'at an angle, the front of the clothes facing the left edge of the picture',
          'br': 'at an angle from behind, the back of the clothes facing the left edge of the picture',
          'bl': 'at an angle from behind, the back of the clothes facing the right edge of the picture',
          'out': 'from its outer side', 'behind': 'from behind', 'in': 'from its inner side', 'front': 'from the front'}
FINISH = {'leather': 'matte dark-lined worn leather without shine, with fine creases', 'suede': 'matte suede without shine', 'metal': 'metal as in picture 2',
          'wood': 'painted wood as in picture 2'}
CLOTHLIKE = 'woven cloth with soft painted folds and thin dark lines along the seams that are modelled there'


def unit(a):
    return a / np.linalg.norm(a)


class Turn(Model):
    """One picture of part of the model from one side: `T` are the triangles shown."""
    def __init__(self, model, name, axes, T, m, uv, mid, high, size):
        self.V, self.N, self.T, self.m, self.uv, self.name, self.size = model.V, model.N, T, m, uv, name, size
        vp.VIEW_AXES[name] = axes
        ax, up, _ = axes
        self.S = size[1] / high
        self.at = np.array(size) / 2 - np.array([mid @ ax, mid @ up]) * self.S
        self.seen = self.rasters(name, OVER)

    def shot(self, sheets, back=217):
        """The picture (BGR), where the figure is, and how the light falls on it: the paint gets rid of that again."""
        _, F, U = self.seen
        on = F >= 0
        f, u = F[on], U[on]
        at, col = np.einsum('nk,nkj->nj', u, self.uv[f]), np.zeros((len(f), 3), np.float32)
        for i, im in enumerate(sheets):
            s = np.flatnonzero(self.m[f] == i)
            if len(s):
                col[s] = sample(im, at[s] * [len(im), -len(im)] + [0, len(im)])
        ax, up, d = vp.VIEW_AXES[self.name]
        n = np.einsum('nk,nkj->nj', u, self.N[self.T[f]])
        n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-9
        L = np.ones(on.shape, np.float32)
        L[on] = .78 + .22 * np.clip(n @ unit(-d * .7 - up * -.6 - ax * .35), 0, 1)
        im = np.full((*on.shape, 3), back, np.float32)
        im[on] = col * L[on][:, None]
        hole = through(on)                                            # where the arm was taken off; seen through, it asks for an arm
        im[hole], on = np.median(im[on], 0) * .55, on | hole
        small = lambda q: cv2.resize(q, self.size, interpolation=cv2.INTER_AREA)  # noqa: E731
        return small(im).clip(0, 255).round().astype(np.uint8), small(on.astype(np.float32)) > .5, small(L)


def through(on, least=.001):
    """The holes one looks through, all but the small ones: a ring stays a ring."""
    count, which, stats, _ = cv2.connectedComponentsWithStats((~on).astype(np.uint8), connectivity=4)
    rim = np.unique(np.r_[which[0], which[-1], which[:, 0], which[:, -1]])
    return np.isin(which, [i for i in range(1, count) if i not in rim and stats[i, cv2.CC_STAT_AREA] > least * on.size])


def finer(model, cut, rounds=4):
    """The model with the triangles `cut` runs through split small, so that what is taken off leaves a clean edge and no rags."""
    V, N, T, m, uv = model.V, model.N, model.T, model.m, model.uv
    for _ in range(rounds):
        q = cut(V)[T]
        q = q.any(1) & ~q.all(1)
        if not q.any():
            break
        t, w = T[q], uv[q]
        n, k = len(V), int(q.sum())
        half = lambda X: (X[t] + X[t[:, [1, 2, 0]]]) / 2  # noqa: E731
        V, N, h = np.r_[V, half(V).reshape(-1, 3)], np.r_[N, half(N).reshape(-1, 3)], (w + w[:, [1, 2, 0]]) / 2
        a, b, c = (n + np.arange(k) * 3 + i for i in range(3))              # the middles of the sides 01, 12, 20
        T = np.r_[T[~q], np.c_[t[:, 0], a, c], np.c_[a, t[:, 1], b], np.c_[c, b, t[:, 2]], np.c_[a, b, c]]
        uv = np.r_[uv[~q], np.stack([w[:, 0], h[:, 0], h[:, 2]], 1), np.stack([h[:, 0], w[:, 1], h[:, 1]], 1), np.stack([h[:, 2], h[:, 1], w[:, 2]], 1), h]
        m = np.r_[m[~q], np.tile(m[q], 4)]
    return SimpleNamespace(V=V, N=N, T=T, m=m, uv=uv)


def turns(c, model, names, kind_of, asked):
    """The pictures to take: round the trunk without its arms, and round each forearm that has something on it."""
    import materials
    z, part = np.load(c.f('body/low.npz')), json.loads((c.work / 'body/low-parts.json').read_text())
    skin, piece = model.m == 0, np.full(len(model.T), -1)
    piece[skin] = z['Skin_part']
    model.m = model.m + 10 * (piece + 1)                                 # the split takes the piece along
    model = finer(model, lambda P: materials.on_an_arm(c, P))
    model.m, piece = model.m % 10, model.m // 10 - 1
    mid = model.V[model.T].mean(1)
    arm, skin = materials.on_an_arm(c, mid), model.m == 0
    n = kind_of.shape[0]
    u, v = np.floor(model.uv.mean(1) * n).astype(int).clip(0, n - 1).T
    worn_there = np.isin(kind_of[n - 1 - v, u], np.flatnonzero(materials.arm_wear(c, names)))      # a bracer, a glove; not a sleeve
    listed = part['Skin'] if isinstance(part, dict) and 'Skin' in part else []
    out, H = {}, c.spec['height_m']
    show = lambda q: (model.T[q], model.m[q], model.uv[q])  # noqa: E731
    top, low = c.joint('l_shoulder')[1] + .085 * H, -.01 * H               # down to the floor: legs that are cut off get finished, much smaller
    cloth = (model.m == 2) & ~arm
    for name, a in {**TRUNK, 'front': 0}.items():
        if name in asked or name == 'front':
            r = np.radians(a)
            axes = np.array([np.cos(r), np.sin(r), 0]), np.array([0, 0, -1.]), np.array([-np.sin(r), np.cos(r), 0])
            q = cloth & (mid[:, 2] < top + .05 * H)
            y = np.median(mid[q, 1])
            out[name] = Turn(model, name, axes, *show(q), np.array([0, y, (top + low) / 2]), (top - low) * 1.04, BIG), False
    for s, sd in (('l', 1), ('r', -1)):
        own = (model.m == 2) & arm & worn_there & (mid[:, 0] * sd > 0)
        if f'arm_{s}' not in asked or own.sum() < 100:
            continue
        P = mid[own]
        k = np.linalg.svd(P - P.mean(0), full_matrices=False)[2][0]
        k = k * np.sign(k[2])                                          # along the forearm, upwards
        front = unit(np.array([0, 1., 0]) - k * k[1])
        across = np.cross(front, k)
        across *= np.sign(across[0])
        long = np.ptp(P @ k) * 1.45
        near = np.abs((mid - P.mean(0)) @ k) < long
        q = own | near & (piece == listed.index(f'arm_{s}') if f'arm_{s}' in listed else skin & (mid[:, 0] * sd > .5 * abs(c.joint(f'{s}_elbow')[0])))
        for name, a in ROUND.items():
            r = np.radians(a * sd)
            axes = np.cos(r) * across + np.sin(r) * front, -k, -np.sin(r) * across + np.cos(r) * front
            out[f'arm_{s}_{name}'] = Turn(model, f'arm_{s}_{name}', axes, *show(q), P.mean(0), long, (832, 1248)), True
    return out


def reference(c, turn, name, folder):
    """The bracer in the artist's front drawing, close up."""
    src = c.work / 'scratch/front4.png'
    im = cv2.imread(str(src if src.exists() else c.work / 'ref/front.png'))
    V = turn.V[turn.T[turn.m == 2]].reshape(-1, 3)
    k = im.shape[0] / c.points['size'][1]
    x, y = V[:, 0] * c.S + c.points['size'][0] / 2, c.floor - V[:, 2] * c.S
    x0, x1, y0, y1 = (int(max(q, 0) * k) for q in (x.min() - 12, x.max() + 12, y.min() - 12, y.max() + 12))
    q = im[y0:y1, x0:x1]
    f = 1248 / max(q.shape[:2])
    out = folder / f'{name}-like.png'
    cv2.imwrite(str(out), cv2.resize(q, None, fx=f, fy=f, interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_CUBIC))
    return out


def words(c, names, shown, name, on_arm, also=''):
    """What to ask for. Only what shows in the picture is named, from the character file's own list. `also`: what the setting `again` says."""
    worn = [names[g] for g in shown]
    how = ' '.join(f"{k[:1].upper() + k[1:]}: {FINISH.get(c.spec['materials'][k], CLOTHLIKE)}." for k in worn)
    who, way = c.spec['person'], FACING[name.rsplit('_', 1)[-1]]
    if on_arm:
        first = f"Picture 1 shows a {who}'s forearm with {' and '.join(worn)}, {way}: keep it so."
        last = 'What is laced or wrapped round the arm lies flat and goes on all the way round it. Bare skin stays bare and smooth.'
    else:
        first = f'Picture 1 shows the clothes of a {who} without head and arms, {way}: keep it so. Do not turn it.'
        last = 'Belts, hems and their trim go on all the way round. No neck, no arms, no hands. Add no bag, pouch, pocket, strap or buckle that picture 1 does not show.'
    also += ' ' if also else ''
    return (f'{first} Restore the plain, blurry and smeared areas of picture 1 so that every surface is as sharp and finished as in picture 2, the same clothes. '
            f'{how} {last} {also}Keep the exact camera, outline, size, position, folds and colours of picture 1. Same even flat lighting, plain light grey background, no ground shadow.')


def unknown(on, codes, known):
    """Where the picture model may draw: the clothes nobody has drawn yet, and a little of what lies beside them to join on to."""
    free = ((codes > 0) & (known < .5)).astype(np.uint8)
    free = cv2.morphologyEx(free, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return (cv2.dilate(free, np.ones((17, 17), np.uint8)) > 0) & on


def judged(old, new, on, known):
    """(the new picture or None, what was measured). Its outline must be the sculpt's, though parts may be blank; its colours the old
    ones'; and where the artist's drawing vouches for the paint (`known`) its lines must be the ones that were there."""
    back = np.median(new[:40].reshape(-1, 3), 0)
    fig = np.linalg.norm(cv2.GaussianBlur(new, (0, 0), 1).astype(float) - back, axis=2) > 22
    inner = cv2.erode((on & fig).astype(np.uint8), np.ones((9, 9))) > 0
    lines = lambda q: cv2.Canny(q, 40, 110) > 0  # noqa: E731
    sure = inner & (cv2.erode((known > .5).astype(np.uint8), np.ones((9, 9))) > 0)
    near, drawn = cv2.dilate(lines(old).astype(np.uint8), np.ones((7, 7))) > 0, lines(new) & sure
    say = {'outside': round(float((fig & ~cv2.dilate(on.astype(np.uint8), np.ones((9, 9))).astype(bool)).sum() / on.sum()), 3),
           'blank': round(float((on & ~fig).sum() / on.sum()), 3), 'lines': round(float(near[drawn].mean()), 3) if drawn.sum() > 300 else None,
           'colour': round(float(np.linalg.norm(np.median(lab(old)[inner], 0) - np.median(lab(new)[inner], 0))), 1) if inner.any() else 99.}
    bad = [k for k, no in (('outside', say['outside'] > .02), ('blank', say['blank'] > .3), ('lines', say['lines'] is not None and say['lines'] < .6),
                           ('colour', say['colour'] > 12)) if no]
    if bad:
        say['refused'] = ', '.join(bad)
    return (None if bad else new), say


def invented(old, new, codes, known):
    """Where the new picture shows a thing that was not asked for, a pouch on a bare hip say, and what share of the clothes that is.
    A seam or a trim is narrow, a thing is not. The whole of it goes, with its outline."""
    a, b = (cv2.GaussianBlur(lab(q), (0, 0), 3) for q in (old, new))
    n = max(int(old.shape[0] / 60) | 1, 5)
    off = ((np.linalg.norm(a - b, axis=2) > 30) | (np.linalg.norm((a - b)[..., 1:], axis=2) > 15)) & (codes > 0) & (known < .5)
    off = cv2.morphologyEx(off.astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n)))
    count, which, stats, _ = cv2.connectedComponentsWithStats(off)
    out = np.zeros(off.shape, np.uint8)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] > .004 * (codes > 0).sum():
            cv2.fillConvexPoly(out, cv2.convexHull(np.argwhere(which == i)[:, ::-1].astype(np.int32)), 1)
    out = cv2.dilate(out, np.ones((2 * n + 1, 2 * n + 1), np.uint8)) * (codes > 0)
    return out > 0, float(out.sum() / max((codes > 0).sum(), 1))


def flaws(old, new, codes, left):
    """{garment: how far a try is from what was wanted}, 0 for clean: blank or crossed by something, in another tone, or shining."""
    a, b = (cv2.GaussianBlur(lab(q), (0, 0), 1.5) for q in (old, new))
    out = {}
    for g in np.unique(codes[left & (codes > 0)]):
        q = left & (codes == g)
        off = b[q] - a[q]
        lights = np.percentile(b[q][:, 0], 98) - np.percentile(a[codes == g][:, 0], 98)
        out[int(g)] = round(float(3 * (np.linalg.norm(off, axis=1) > 25).mean() + np.linalg.norm(np.median(off, 0)) / 10 + max(lights - 2, 0) / 10), 3)
    return out


def best(old, tries, codes, left, most=1.):
    """One picture out of several tries {seed: picture}: each garment from the try that did it best, for none does them all well.
    A garment that no try did well stays as it was. Returns the picture, {garment: (seed, its flaws)} and where nothing is to be taken."""
    all_, out, took, no = {k: flaws(old, q, codes, left) for k, q in tries.items()}, old.copy(), {}, np.zeros(codes.shape, bool)
    for g in np.unique(codes[left & (codes > 0)]):
        seed = min(all_, key=lambda k: all_[k][int(g)])
        took[int(g)] = seed, all_[seed][int(g)]
        if all_[seed][int(g)] > most:
            no |= codes == g
        else:
            out[codes == g] = tries[seed][codes == g]
    return out, took, no


def near_half(front, name):
    """The front view, but only the side of the body that a turn shows. Else a pouch on the left hip is drawn on the right one as well."""
    out, half = front.copy(), front.shape[1] // 2                         # the character's right is the picture's left
    out[:, slice(half, None) if name in ('right', 'fr', 'br') else slice(0, half)] = np.median(front[:40].reshape(-1, 3), 0)
    return out


class Layer(Filler):
    """The paint at one texture size. `have`: how much of each texel is the artist's own."""
    def __init__(self, c, names, kind, own, n):
        import materials
        self.c, self.s, self.names = c, Clothes(c, n), names
        self.kind = self.s.take(kind.astype(np.float32), cv2.INTER_NEAREST).round().astype(int)
        self.have = np.clip((self.s.soft(self.s.take(own, cv2.INTER_LINEAR), 10) - KEEP[0]) / (KEEP[1] - KEEP[0]), 0, 1)
        self.rng, self.arm = np.random.default_rng(1), materials.on_an_arm(c, self.s.P)

    def matched(self, c, col, q, w, g):
        """As in fill_gaps, but learnt from cloth against cloth only: a gold trim that lies a little elsewhere in the new picture
        is no difference in tone, and once spread over the shirt beside it turns that blue."""
        good = np.flatnonzero((self.have[q] > .9) & (w[q] > .15))
        if len(good) * (4096 / self.s.n) ** 2 < 2000:
            return c
        off = col[q[good]] - c[good]
        mid = np.median(off, 0)
        odd = good[np.linalg.norm(off - mid, axis=1) > 10]
        kept, self.have[q[odd]] = self.have[q[odd]].copy(), 0
        try:
            return c + mid if len(odd) > .9 * len(good) else super().matched(c, col, q, w, g)
        finally:
            self.have[q[odd]] = kept

    def add(self, col, got, turn, picture, codes, trust, light, on_arm):
        """One picture onto the clothes: `col` (Lab) and `got`, how well each texel has been drawn so far, are changed in place."""
        s, self.m = self.s, turn
        at, w = self.places(turn.name, codes)
        w = w * sample(trust, at) * (self.arm == on_arm)
        im = lab((picture / np.maximum(light, .5)[..., None]).clip(0, 255))
        for g in np.unique(self.kind):
            q = np.flatnonzero((w > .02) & (self.kind == g))
            if not len(q):
                continue
            new = self.matched(sample(im, at[q], cv2.INTER_CUBIC), col, q, w, g)
            a = np.clip(w[q] / .15, 0, 1) * (1 - self.have[q]) * np.where(got[q] <= .02, 1, np.clip(.5 + (w[q] - got[q]) / .25, 0, 1))
            col[q] += (new - col[q]) * a[:, None]
            got[q] = np.maximum(got[q], w[q])
        return s


def in_a_sleeve(c, P):
    """Points round an upper arm, seen from the front: the arms stand clear of the body there."""
    out = np.zeros(len(P), bool)
    for s in 'lr':
        sh, el = c.joint(f'{s}_shoulder'), c.joint(f'{s}_elbow')
        t = (P[:, [0, 2]] - sh) @ (el - sh) / ((el - sh) @ (el - sh))
        out |= (t > .25) & (np.linalg.norm(P[:, [0, 2]] - sh - np.clip(t, 0, 1.2)[:, None] * (el - sh), axis=1) < .35 * np.linalg.norm(el - sh))
    return out


def spared(own, seen, kind, names, gains, on_the_arm, arm):
    """How well each texel is known already, 1 for what stays as it is.

    Leather, canvas and denim gain by being drawn again wherever the artist's drawings do not show them. A soft shirt comes back
    blotchy: there any picture will do, and only what none of them saw is drawn. A sleeve stays, for no turn shows it whole."""
    soft = np.isin(kind, [i for i, k in enumerate(names) if k not in gains])
    out = np.where(soft, np.maximum(own, seen), own)
    return np.where(arm & ~np.isin(kind, np.flatnonzero(on_the_arm)), 1, out).astype(np.float32)


def spots(c, painter, P, N, arm, listed=None):
    """Which of the places that are to be drawn again each texel lies in, from 1; 0 for all that stays as it is.

    A place is outlined on one of the pictures, like `worn`, but takes the clothes behind a hanging arm too: that is where a trim stops."""
    from paint import materials
    out = np.zeros(len(P), np.int16)
    for i, g in enumerate(c.opt('again', None) or [] if listed is None else listed):
        out[materials.outlined(painter, g, P, N, arm)] = i + 1
    return out


def where_best(shown, least=400):
    """The pictures to take for some places, {picture: {place: how many pixels show it}}: each place from the one that shows most of it."""
    out = []
    for i in sorted({k for q in shown.values() for k in q}):
        n = max(shown, key=lambda v: shown[v].get(i, 0))
        if shown[n].get(i, 0) >= least and n not in out:
            out.append(n)
    return out


def survey(c, again=False):
    """Which garment each texel is, how squarely the artist's own drawings show it, and any picture at all. `again`: only the places
    the character file lists count as not known."""
    import paint
    from common import CLOTH
    s, painter = Clothes(c, SMALL), paint.Painter(c, SMALL)
    names, kind = paint.materials.worn(painter, s)
    kind = settled(kind, s.P, s.ok, 900, {i for i, k in enumerate(names) if SURFACES[c.spec['materials'][k]][4]})
    w = {n: painter.look(v, s.P, s.N, (CLOTH,), tol=.006)[1] for n, v in painter.body.items()}
    if again:
        at = spots(c, painter, s.P, s.N, paint.materials.on_an_arm(c, s.P))
        for i, g in enumerate(c.opt('again', None)):
            print(f"again {i + 1}, {g['in']}: {(at == i + 1).sum()} texels")
        own = (at == 0).astype(np.float32)
        return names, s.full(kind).astype(np.int16), s.full(own), s.full(own), s.full(at)
    own = np.max([w[n] for n in w if n == 'front' or n in c.spec.get('drawn', [])], 0)
    seen = np.max(list(w.values()), 0)
    own = spared(own, seen, kind, names, chosen(c.spec), paint.materials.arm_wear(c, names), paint.materials.on_an_arm(c, s.P) | in_a_sleeve(c, s.P))
    return names, s.full(kind).astype(np.int16), s.full(own.astype(np.float32)), s.full(seen.astype(np.float32)), s.full(np.zeros(len(s.P), np.int16))


def plain(s, sheet, kind, seen):
    """Smears no picture vouches for become plain cloth first, or the picture model copies the smear."""
    out = sheet.astype(np.float32)
    c, bad = out[s.ok], s.soft(np.clip((.12 - seen) / .1, 0, 1), 6)[:, None]
    for g in np.unique(kind):
        q = kind == g
        good = q & (seen > .5)
        c[q] = c[q] * (1 - bad[q]) + np.median(c[good if good.sum() > 500 else q], 0) * bad[q]
    return s.full(c).astype(np.uint8)


def closed(s, colours, kind, hole):
    """The colours with the cloth beside a hole run on across it, each garment by itself: for the bit of a named spot no picture reached."""
    out, todo = colours.copy(), hole.copy()
    for px in (4, 12, 36, 108):
        for g in np.unique(kind[todo]):
            have = ((kind == g) & ~hole).astype(np.float32)
            share, i = s.soft(have, px), np.flatnonzero(todo & (kind == g))
            i = i[share[i] > .05]
            for k in range(3):
                out[i, k] = s.soft(have * colours[:, k], px)[i] / share[i]
            todo[i] = False
    return out


def draw_all(c, folder, asked, seeds, before, names, kind, own, seen, at=None):
    """`at`: the numbered places `spots` found, when only they are to be drawn."""
    small, model = Layer(c, names, kind, own, SMALL), Model(c)
    s, skins = small.s, [cv2.resize(cv2.imread(c.f(f'tex/{k}_C.png')), (SMALL, SMALL), interpolation=cv2.INTER_AREA) for k in ('Skin', 'Hair')]
    now = plain(s, cv2.resize(before, (SMALL, SMALL), interpolation=cv2.INTER_AREA), small.kind, seen[s.ok])
    sheet, vouched = s.full((small.kind + 1).astype(np.uint8)), s.full(small.have.astype(np.float32))
    col, got, done, report, rows = lab(now)[s.ok], np.zeros(len(s.P), np.float32), [], {}, []
    views = turns(c, model, names, kind, asked)
    # What to copy the finish from: our own front, which the artist's drawing painted, cut like the picture asked for. The drawing
    # itself has a head and arms, and a picture model that sees them puts them back.
    front = views.pop('front')[0].shot([cv2.imread(c.f(f'tex/{k}_C.png')) for k in ('Skin', 'Hair')] + [before])[0]
    if at is not None:
        place = s.full(s.take(at.astype(np.float32), cv2.INTER_NEAREST).round().astype(np.uint8))
        shown = {n: turn.codes(n, place) for n, (turn, on_arm) in views.items() if not on_arm}
        shown = {n: dict(zip(*(q.tolist() for q in np.unique(v[v > 0].round().astype(int), return_counts=True)))) for n, v in shown.items()}
        views, here = {n: views[n] for n in where_best(shown)}, shown
    with make_views.server(c.work) as root:
        fast = make_views.fast_name()
        for name, (turn, on_arm) in views.items():
            codes, known = turn.codes(name, sheet), turn.codes(name, vouched)
            shown = [g for g in range(len(names)) if (codes == g + 1).sum() > .01 * (codes > 0).sum()]
            copy, text = folder / f'{name}-front.png', words(c, names, shown, name, on_arm, ' '.join(dict.fromkeys(g['say'] for i, g in enumerate(c.opt('again', None)) if g.get('say') and here.get(name, {}).get(i + 1, 0) >= 400)) if at is not None else '')
            if on_arm:
                copy = reference(c, turn, name, folder)
            else:
                cv2.imwrite(str(copy), near_half(front, name))
            _, on, light = turn.shot([*skins, bgr(s.full(col))])
            sofar = np.maximum(small.have, np.clip(got / .4, 0, 1)).astype(np.float32)
            left = unknown(on, codes, turn.codes(name, s.full(sofar)))
            first = left.sum()
            for go in range(ROUNDS):                                    # the second draws only what the first left out
                if left.sum() < (.02 * (codes > 0).sum() if at is None else 400) or go and left.sum() < .1 * first:
                    break
                old, tries = turn.shot([*skins, bgr(s.full(col))])[0], {}
                asked, free = (folder / f'{name}-{go}-{k}.png' for k in ('asked', 'free'))
                cv2.imwrite(str(asked), old)
                cv2.imwrite(str(free), left.astype(np.uint8) * 255)
                for seed in (q + go * len(seeds) for q in seeds):
                    out = folder / f'{name}-{go}-{seed}.png'
                    make_views.draw(root, [asked, copy], out, text, turn.size, seed, 20, fast, free)
                    new, say = judged(old, cv2.imread(str(out)), on, known)
                    if new is not None:
                        tries[seed] = new
                    report.setdefault(name, []).append({'round': go, 'seed': seed, **say})
                if not tries:
                    break
                raw, took, no = best(old, tries, codes, left)
                new, trust = evened(old, raw, codes, known)
                thing, share = invented(old, new, codes, known)
                trust = trust * ~thing * ~no * cv2.GaussianBlur(left.astype(np.float32), (0, 0), 3)
                small.add(col, got, turn, new, codes, trust, light, on_arm)
                done.append((turn, new, codes, trust, light, on_arm))
                rows.append(np.vstack([old, raw, (new * trust[..., None] + np.array([255, 0, 255]) * (1 - trust[..., None]) * on[..., None]).clip(0, 255).astype(np.uint8)]))
                left &= cv2.dilate((trust > .5).astype(np.uint8), np.ones((9, 9))) == 0
                left = cv2.morphologyEx(left.astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9))) > 0
                say = {'round': go, 'took': {names[g - 1]: k for g, k in took.items()}, 'invented': round(share, 3), 'left': round(float(left.sum() / first), 3)}
                report[name].append(say)
                print(name, 'round', go, say, flush=True)
    (folder / 'report.json').write_text(json.dumps({'seeds': list(seeds), 'keep': KEEP, 'fast': bool(fast), 'turns': report}, indent=1))
    if rows:
        cv2.imwrite(c.f('scratch/redraw.jpg'), np.hstack([cv2.resize(r, (round(r.shape[1] * 2100 / r.shape[0]), 2100), interpolation=cv2.INTER_AREA) for r in rows]))
    return done


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--turns', nargs='+', default=[*TRUNK, 'arm_l', 'arm_r'], choices=[*TRUNK, 'arm_l', 'arm_r'])
    p.add_argument('--undo', action='store_true')
    p.add_argument('--again', action='store_true')
    p.add_argument('--drawn', action='store_true', help='back to the clothes as they were drawn, before plain, again and trims')
    p.add_argument('--mended', action='store_true', help='after those: remember that these clothes are not what paint made')
    p.add_argument('--holding-gpu', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    c, sha = Character(a.character), lambda q: hashlib.sha256(q.read_bytes()).hexdigest()
    folder, now = c.work / 'redraw', c.work / 'tex/Outfit_C.png'
    kept, mark, drawn = folder / 'painted.png', folder / 'result.sha256', folder / 'drawn.png'
    if a.drawn:
        if not drawn.exists():
            raise SystemExit('REDRAW: the drawn clothes were not kept; build from `gaps` once')
        shutil.copy2(drawn, now)
    if a.drawn or a.mended:
        mark.write_text(sha(now))
        return
    if a.again and not c.opt('again', None):
        raise SystemExit('REDRAW: the character file has no setting `again` to say where')
    folder.mkdir(exist_ok=True)
    if a.undo:
        if kept.exists() and mark.exists() and mark.read_text() == sha(now):
            shutil.copy2(kept, now)
            mark.unlink()
        print('the clothes are as paint left them; run paint.py --only Outfit --surfaces-only, then export_glb.py')
        return
    base = folder / 'before-again.png' if a.again else kept
    if not a.holding_gpu:                                               # what needs no card first, then queue for it
        if not (kept.exists() and mark.exists() and mark.read_text() == sha(now)):
            shutil.copy2(now, kept)                                     # a second run starts from the paint, never from the first one's result
        if a.again:
            shutil.copy2(now, base)                                     # but a spot is mended in what is there
        names, kind, own, seen, at = survey(c, a.again)
        np.savez(folder / 'survey.npz', names=np.array(names, dtype=str), kind=kind, own=own, seen=seen, at=at)
        sys.exit(subprocess.call([sys.executable, str(HERE.parents[1] / 'src/reference_asset_compiler/gpu_reservation.py'), '18000',
                                  sys.executable, *sys.argv, '--holding-gpu']))
    z = np.load(folder / 'survey.npz')
    names, before = [str(k) for k in z['names']], cv2.imread(str(base))
    done = draw_all(c, folder, a.turns, SEEDS, before, names, z['kind'], z['own'], z['seen'], z['at'] if a.again else None)
    if a.again and not done:
        print('every picture was refused; the clothes are as they were')
        return
    if not done:
        shutil.copy2(kept, now)
        shutil.copy2(kept, drawn)
        mark.unlink(missing_ok=True)
        print('every picture was refused; the clothes are as paint left them')
        return
    full = Layer(c, names, z['kind'], z['own'], len(before))
    col, got = lab(before)[full.s.ok], np.zeros(len(full.s.P), np.float32)
    for one in done:
        full.add(col, got, *one)
    if a.again:
        missed = (full.s.take(z['at'].astype(np.float32), cv2.INTER_NEAREST) > 0) & (got < .2)
        col = closed(full.s, col, full.kind, missed)
        print(f'{missed.sum()} texels of the spots no picture reached: the cloth beside them runs on')
    cv2.imwrite(str(now), bgr(full.s.full(col)))
    mark.write_text(sha(now))
    if not a.again:
        shutil.copy2(now, drawn)
    print(f'{len(done)} pictures used, {float(((got > .1) & (full.have < .5)).mean()):.0%} of the clothes drawn again; look at scratch/redraw.jpg')


if __name__ == '__main__':
    main()
