"""Does the finished paint make sense? A short list of spots to look at, each with a picture, before anybody else has to find them.

  python sense.py <character.json> [--glb model.glb] [--lines]        (build.py runs it as the step `sense`, and with --lines after `reduce`)

It looks for lines on the clothes that no drawing shows: the outline of a hand left on a coat, a pale thread, a patch of cuff on a hip.
A picture model draws the cloth no artist drew, and what it makes up stands out by its edges. Trims and buttons the character file asks
for are left out. First come the spots in plain sight, then those an arm or a flap hides until the character moves.

It also lays the drawn lines, in red, over the bare sculpt from every side: scratch/sense-lines.jpg. `--lines` does only that; it needs
no paint, so look at it before painting. A belt, an ear or a hem whose red
line runs beside the sculpted edge is painted beside it too: `pins` move it. A line that no edge of the sculpt answers is paint alone.

Writes scratch/sense.jpg (each spot as painted, and beside it what the drawings show there: pink is where they show nothing) and
scratch/sense.json (place in metres, garment, the spot on each picture, and an entry that has `plain` clean it). It only points:
a stitched patch the artist would have liked is a line no drawing shows, too. Look at each.
"""
import argparse
import io
import json
import struct
import warnings

import cv2
import numpy as np

warnings.filterwarnings('ignore', category=RuntimeWarning)
SIZE, REACH, PAPER = 2048, .007, 205
STRONG, SHOWN = 3., .5          # how strong a line must be, in steps of colour a texel; how much of it a drawing must have
ROUND = [(a, 0) for a in range(0, 360, 45)] + [(a, 35) for a in range(0, 360, 90)] + [(a, -30) for a in range(45, 360, 90)]


def inside(glb, name):
    """A picture out of a finished model."""
    b = open(glb, 'rb').read()
    n = struct.unpack('<I', b[12:16])[0]
    j = json.loads(b[20:20 + n])
    v = j['bufferViews'][next(q for q in j['images'] if q['name'] == name)['bufferView']]
    at = 28 + n + v.get('byteOffset', 0)
    return cv2.imdecode(np.frombuffer(io.BytesIO(b[at:at + v['byteLength']]).read(), np.uint8), 1)


def steps(sheet):
    """How fast the colour changes at each texel of a sheet in Lab."""
    q = cv2.GaussianBlur(sheet.astype(np.float32), (0, 0), 1)
    return np.sqrt(sum(cv2.Sobel(q[..., k], cv2.CV_32F, x, 1 - x, scale=.25) ** 2 for k in range(3) for x in (0, 1)))


def made_up(ok, now, drawn, seen, kind):
    """(which texels lie on a line no drawing shows, how strong it is). All are whole sheets: `now` and `drawn` in Lab, `seen` how well
    a drawing shows the texel, `kind` the garment. Where two garments meet, or an island of the sheet ends, a line is no news."""
    fine = steps(now)
    shown = cv2.dilate(np.where(seen > .05, steps(drawn), 0).astype(np.float32), np.ones((11, 11)))
    whole = cv2.erode(ok.astype(np.uint8), np.ones((9, 9))) > 0
    meet = cv2.morphologyEx(kind.astype(np.float32), cv2.MORPH_GRADIENT, np.ones((3, 3))) > 0
    meet = cv2.dilate(meet.astype(np.uint8), np.ones((9, 9))) > 0
    return (fine > STRONG) & (shown < SHOWN * fine) & whole & ~meet, fine


def groups(P, strength, reach=REACH):
    """Which spot each point belongs to, points closer than `reach` metres being one; the strongest spot first."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    q = cKDTree(P).query_pairs(reach, output_type='ndarray')
    n, which = connected_components(coo_matrix((np.ones(len(q)), q.T), shape=(len(P),) * 2))
    rank = np.empty(n, int)
    rank[np.argsort(-np.bincount(which, strength, n))] = np.arange(n)
    return rank[which]


def in_sight(V, T, P, N, scale=350, tol=.012):
    """Which points can be seen from somewhere around, nothing standing before them."""
    from common import zbuf
    out = np.zeros(len(P), bool)
    for a, up in ROUND:
        a, e = np.radians(a), np.radians(up)
        to = np.array([np.sin(a) * np.cos(e), -np.cos(a) * np.cos(e), np.sin(e)])       # from the body to the eye
        x = np.array([np.cos(a), np.sin(a), 0])
        y = np.cross(x, to)
        q = np.stack([V @ x, V @ y], 1)
        low = q.min(0) - .02
        w, h = np.ceil((q.max(0) + .02 - low) * scale).astype(int)
        Z = zbuf((q - low) * scale, -(V @ to), T, h, w)
        i = np.flatnonzero(~out & (N @ to > .3))
        u, v = np.floor((np.stack([P[i] @ x, P[i] @ y], 1) - low) * scale).astype(int).T
        ok = (u >= 0) & (v >= 0) & (u < w) & (v < h)
        i, u, v = i[ok], u[ok], v[ok]
        out[i[-(P[i] @ to) < Z[v, u] + tol]] = True
    return out


def asked_for(c, painter, P, N):
    """The points of the trims and buttons the character file asks for."""
    import buttons
    import materials
    import trims
    out, arm = np.zeros(len(P), bool), materials.on_an_arm(c, P)
    for g in c.opt('trims', None) or []:
        line, m = trims.curve(g['points']), g['wide'] + 2.5
        (x0, y0), (x1, y1) = line.min(0) - m, line.max(0) + m
        i, px, *_ = materials.outline(painter, {**g, 'face': g.get('face', 0), 'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}, P, N, arm)
        out[i[trims.band(px[i], line, m)[0] > 0]] = True
    b = c.opt('buttons', None)
    for name, x, y in b['at'] if b else ():
        r = b.get('mm', 25) / 2000
        i, px, d, cos, _ = materials.outline(painter, {'in': name, 'points': [[x - 4, y - 4], [x + 4, y - 4], [x + 4, y + 4], [x - 4, y + 4]]}, P, N, arm)
        got = buttons.place(P, N, i, px, d, cos, (x, y), r)
        if got is not None:
            out |= np.linalg.norm(P - got[0], axis=1) < 2 * r
    return out


def seen_from(P, N, colours, mid, out, half=.1, px=300):
    """The clothes round a spot, looked at squarely."""
    out = out / (np.linalg.norm(out) + 1e-9)
    x = np.cross([0, 0, 1.], out)
    x /= np.linalg.norm(x) + 1e-9
    q, y = P - mid, np.cross(out, x)
    i = np.flatnonzero((np.abs(q @ x) < half) & (np.abs(q @ y) < half) & (np.abs(q @ out) < .07) & (N @ out > .1))
    i = i[np.argsort(q[i] @ out)]
    small = px // 2                                                    # a texel is over a millimetre: draw small, then enlarge
    im = np.full((small, small, 3), PAPER, np.uint8)
    u, v = ((q[i] @ x / half + 1) * small / 2).astype(int), ((1 - q[i] @ y / half) * small / 2).astype(int)
    for a in (1, 0):
        for b in (1, 0):
            im[(v + b).clip(0, small - 1), (u + a).clip(0, small - 1)] = colours[i]
    return cv2.resize(cv2.medianBlur(im, 3), (px, px), interpolation=cv2.INTER_NEAREST)


def figure(P, N, colours, mid, out, px=300):
    """Where on the body: the side of the character the spot is on, with a ring round it."""
    a = np.arctan2(out[0], -out[1])
    x, to = np.array([np.cos(a), np.sin(a), 0]), np.array([np.sin(a), -np.cos(a), 0])
    i = np.flatnonzero(N @ to > .1)[::7]
    i = i[np.argsort(P[i] @ to)]
    k, top = (px - 12) / P[:, 2].max(), P[:, 2].max()
    im = np.full((px, px // 2, 3), PAPER, np.uint8)
    at = lambda q: np.round(np.stack([q @ x * k + px / 4, (top - q[..., 2]) * k + 6], -1)).astype(int)  # noqa: E731
    u, v = at(P[i]).T
    im[v.clip(0, px - 1), u.clip(0, px // 2 - 1)] = colours[i]
    cv2.circle(im, tuple(int(q) for q in at(mid[None])[0]), 16, (0, 0, 255), 2, cv2.LINE_AA)
    return im


def entry(body, P, out, garment, wide, arm=False, room=5):
    """A spot as an entry for `plain`: a box round it on the picture that faces it, and one from the side, so that a leg or an arm
    before or behind it is left alone. `wide`: how wide the drawings are in pixels; the painter has some of them larger."""
    from common import vp

    def box(n):
        px = body[n].pixels(P) * wide / body[n].image.shape[1]
        (x0, y0), (x1, y1) = np.floor(np.percentile(px, 2, 0) - room).astype(int).tolist(), np.ceil(np.percentile(px, 98, 0) + room).astype(int).tolist()
        return {'in': n, 'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], **({'behind': True} if (body[n].depth(P) > -.005).any() else {})}
    n = max(body, key=lambda q: out @ -vp.VIEW_AXES[q][2])
    across = [q for q in body if abs(vp.VIEW_AXES[q][2] @ vp.VIEW_AXES[n][2]) < .5]
    return {**box(n), 'what': garment, **({'arm': True} if arm else {}), **({'inside': box(across[0])} if across else {})}


def clay(v, V, N, f):
    """The unpainted sculpt as a picture's camera sees it, at `f` times the picture's size."""
    from common import vp
    x, _, to = (np.array(q, float) for q in vp.VIEW_AXES[v.name])
    h, w = (round(q * f) for q in v.image.shape[:2])
    d, light = v.depth(V), -.35 * x - 1.1 * to + [0, 0, .45]
    i = np.flatnonzero(N @ -to > 0)
    i = i[np.argsort(-d[i])]                                           # the nearest last, so that it stays
    at = np.floor(v.pixels(V[i]) * f).astype(int)
    out = np.full((h, w), 205, np.uint8)
    shade = (np.clip(N[i] @ light / np.linalg.norm(light), 0, 1) * 215 + 25).astype(np.uint8)
    for a in (1, 0):
        for b in (1, 0):
            out[(at[:, 1] + b).clip(0, h - 1), (at[:, 0] + a).clip(0, w - 1)] = shade
    return cv2.medianBlur(out, 3)


def lines_over(c, painter, tall=1800):
    """The drawings' lines, as the pins leave them, on the unpainted sculpt from every side."""
    from common import normals
    keys = [q[:-2] for q in painter.pieces if q.endswith('_V') and q[:-2] + '_T' in painter.pieces]
    V, N = [], []
    for q in keys:
        v, t = painter.pieces[q + '_V'].astype(float), painter.pieces[q + '_T']
        n = normals(v, t)
        V += [v, v[t].mean(1)]                                         # the middles of the triangles close the gaps
        N += [n, n[t].mean(1)]
    V, N, out = np.vstack(V), np.vstack(N), []
    for name, v in painter.body.items():
        f = tall / v.image.shape[0]
        im = cv2.cvtColor(clay(v, V, N, f), cv2.COLOR_GRAY2BGR)
        g = cv2.cvtColor((cv2.resize(v.image, im.shape[1::-1], interpolation=cv2.INTER_AREA).clip(0, 1) * 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
        im[cv2.Canny(cv2.GaussianBlur(g, (0, 0), 1.3), 30, 75) > 0] = (0, 0, 255)
        x = np.flatnonzero(cv2.resize((v.mask > 0).astype(np.uint8), im.shape[1::-1]).any(0))
        im = im[:, max(x.min() - 20, 0):x.max() + 20].copy()
        cv2.putText(im, name, (8, 40), 0, 1.2, (0, 0, 0), 2, cv2.LINE_AA)
        out.append(im)
    cv2.imwrite(c.f('scratch/sense-lines.jpg'), np.hstack(out), [1, 88])


def main():
    import paint
    from common import CLOTH, SURFACES, Character
    from fill_gaps import Clothes, settled
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--glb', help='look at this finished model; without it at the paint in tex/final')
    p.add_argument('--most', type=int, default=16)
    p.add_argument('--out', default='sense')
    p.add_argument('--lines', action='store_true', help='only the drawn lines on the sculpt')
    a = p.parse_args()
    cv2.setNumThreads(4)
    c = Character(a.character)
    painter = paint.Painter(c, SIZE)
    lines_over(c, painter)
    if a.lines:
        print('look at scratch/sense-lines.jpg before painting: a red line beside the edge it belongs to is painted beside it; `pins` move it')
        return
    s, wide = Clothes(c, SIZE), cv2.imread(c.f('ref/front.png')).shape[1]
    names, kind = paint.materials.worn(painter, s)
    kind = settled(kind, s.P, s.ok, 900, {i for i, k in enumerate(names) if SURFACES[c.spec['materials'][k]][4]})
    looks = [painter.look(v, s.P, s.N, (CLOTH,), tol=.006) for v in painter.body.values()]
    seen = np.max([w for _, w in looks], 0).astype(np.float32)
    best = np.argmax([w for _, w in looks], 0)
    drawn = np.stack([q for q, _ in looks])[best, np.arange(len(best))].astype(np.float32)
    sheet = inside(a.glb, 'Outfit_C') if a.glb else cv2.imread(c.f('tex/final/Outfit_C.jpg'))
    now = (cv2.resize(sheet, (SIZE, SIZE), interpolation=cv2.INTER_AREA)[..., ::-1] / 255.).astype(np.float32)
    lab = lambda q: cv2.cvtColor(q, cv2.COLOR_RGB2LAB)  # noqa: E731
    odd, strong = made_up(s.ok, lab(now), lab(s.full(drawn)), s.full(seen), s.full(kind.astype(np.float32)))
    i = np.flatnonzero(odd[s.ok] & ~asked_for(c, painter, s.P, s.N))
    st = strong[s.ok][i]
    open_ = in_sight(painter.V, painter.T, s.P[i], s.N[i])
    now, found, rows = now[s.ok], [], []
    to8 = lambda q: (q[:, ::-1] * 255).clip(0, 255).astype(np.uint8)  # noqa: E731
    was = to8(drawn)
    was[seen < .05] = (255, 0, 255)
    for hidden in (False, True):
        q = np.flatnonzero(open_ != hidden)
        if not len(q):
            continue
        which = groups(s.P[i[q]], st[q])
        for g in range(min(which.max() + 1, a.most if not hidden else a.most // 2)):
            k = i[q[which == g]]
            if len(k) < 40:
                continue
            mid, out = np.median(s.P[k], 0), s.N[k].mean(0)
            on = {n: np.round(v.pixels(mid[None])[0] * wide / v.image.shape[1]).astype(int).tolist()
                  for n, v in painter.body.items() if out @ -paint.vp.VIEW_AXES[n][2] > .25 * np.linalg.norm(out)}
            found.append({'number': len(found) + 1, 'garment': names[np.bincount(kind[k].clip(0)).argmax()], 'hidden': hidden, 'metres': mid.round(3).tolist(),
                          'strength': round(float(st[q[which == g]].sum())), 'on the pictures': on,
                          'plain': entry(painter.body, s.P[k], out, names[np.bincount(kind[k].clip(0)).argmax()], wide, bool(paint.materials.on_an_arm(c, s.P[k]).mean() > .5))})
            two = [seen_from(s.P, s.N, z, mid, out) for z in (to8(now), was)]
            lift = 1.8 if np.median(two[0]) < 90 else 1.                # dark cloth is lifted, or its faults hide in it
            two = [np.where(((z == (255, 0, 255)) | (z == PAPER)).all(2)[..., None], z, np.clip(z * lift, 0, 255)).astype(np.uint8) for z in two]
            row = np.hstack([figure(s.P, s.N, to8(now), mid, out), *two])
            cv2.putText(row, f"{len(found)}{'  hidden' if hidden else ''}", (8, 26), 0, .8, (0, 0, 255), 2, cv2.LINE_AA)
            rows.append(row)
    (c.work / f'scratch/{a.out}.json').write_text(json.dumps(found, indent=1))
    if rows:
        rows += [np.full_like(rows[0], 255)] * (-len(rows) % 3)
        cv2.imwrite(c.f(f'scratch/{a.out}.jpg'), np.vstack([np.hstack(rows[k:k + 3]) for k in range(0, len(rows), 3)]), [1, 90])
    print(f"{sum(not f['hidden'] for f in found)} spots in plain sight and {sum(f['hidden'] for f in found)} hidden ones to look at: scratch/{a.out}.jpg; the drawn lines on the sculpt: scratch/sense-lines.jpg")
    for f in found:
        print(f"  {f['number']}{' hidden' if f['hidden'] else ''}: {f['garment']}, {f['on the pictures']}")


if __name__ == '__main__':
    main()
