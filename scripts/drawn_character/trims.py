"""Carry a trim on where no picture shows it: along a hem's hidden edge, or round to the seam behind an arm.

  python trims.py <character.json>      (build.py runs it when the character file has "settings": {"trims": [...]})

A picture model asked to go on with a gold band fills in plain cloth. A trim is a line of one width and one colour, so it is laid
on directly: `points` say where, in the pixels of the picture `in` (pins.py shows them), `wide` is half its width there, `like` a
spot on the same trim to take the colour from, `what` the garment it is sewn to. Begin on the painted trim, and along a hem put
the points on the very edge.
`colour`, [red, green, blue], instead of `like` where nothing clean is painted yet. `dash`, [on, off] in pixels, for stitching.
`face` (0 to 1): only where the cloth is turned that squarely to the picture; without it a line drawn on a rounded edge runs out into a band.
A thin dark line runs along its rim as in the drawing; `"rim": false` leaves that out.
`seam`, two points on a seam, cuts the end off along it; let the points run on a little past. Doing it twice only
makes its soft edge a little harder.
"""
import hashlib
import sys
import warnings
from pathlib import Path

import cv2
import numpy as np

warnings.filterwarnings('ignore', category=RuntimeWarning)


def curve(points, step=.5):
    """A smooth line through the points, one every `step` pixels (Catmull-Rom)."""
    p = np.asarray(points, float)
    q = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for a, b, c, d in zip(q, q[1:], q[2:], q[3:]):
        t = np.linspace(0, 1, max(2, int(np.linalg.norm(c - b) / step)), endpoint=False)[:, None]
        out.append(.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t ** 2 + (3 * b - a - 3 * c + d) * t ** 3))
    return np.vstack([*out, p[-1:]])


def band(px, line, wide, soft=.5, dash=None):
    """(how much of each pixel the trim covers, how much its dark rim) round a line. It comes in gently over the trim it
    starts on, and ends square."""
    from scipy.spatial import cKDTree
    d, j = cKDTree(line).query(px, distance_upper_bound=wide + 2 * soft)
    on = np.isfinite(d)
    cover, rim = np.zeros(len(px)), np.zeros(len(px))
    cover[on] = np.clip((wide - d[on]) / soft + .5, 0, 1)
    run = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    cover[on] *= np.clip(run[j[on]] / (2.5 * wide), 0, 1)
    if dash:
        at = run[j[on]] % sum(dash)
        cover[on] *= np.clip(np.minimum(at, dash[0] - at) / soft + .5, 0, 1)
    past, way = np.flatnonzero(on & (j == len(line) - 1)), line[-1] - line[-2]
    cover[past] *= np.clip(.5 - (px[past] - line[-1]) @ (way / np.linalg.norm(way)) / soft, 0, 1)
    rim[on] = np.clip((d[on] - .78 * wide) / (.12 * wide), 0, 1)
    return cover, rim


def this_side(px, seam, start):
    """Which pixels lie on the same side of a seam, a straight line through two points, as `start`."""
    (a, b), at = np.asarray(seam, float), np.vstack([px, [start]])
    side = (b[0] - a[0]) * (at[:, 1] - a[1]) - (b[1] - a[1]) * (at[:, 0] - a[0])
    return side[:-1] * side[-1] > 0


def lay(colours, px, near, kind, g, names):
    """The colours with one trim on them. `near`: the points this picture could see were nothing before them."""
    m = [i for i, k in enumerate(names) if g['what'] in k]
    if len(m) != 1:
        raise SystemExit(f"TRIM: \"{g['what']}\" fits {len(m)} of the materials, not one.")
    i = np.flatnonzero(near & (kind == m[0]))
    seen = np.flatnonzero(near)                            # a painted trim may count as brass, not as the garment
    if g.get('colour'):
        own, spot = np.array(g['colour'][::-1], float), None
    else:
        spot = seen[np.linalg.norm(px[seen] - g['like'], axis=1) < max(.35 * g['wide'], .8)]
    if spot is not None and len(spot) < 4:
        raise SystemExit(f"TRIM: nothing painted at like {g['like']} in the {g['in']} picture")
    own = own if spot is None else np.median(colours[spot], 0)
    cover, rim = band(px[i], curve(g['points']), g['wide'], dash=g.get('dash'))
    if g.get('seam'):
        cover = cover * this_side(px[i], g['seam'], g['points'][0])
    new = own * (1 - .68 * rim[:, None] * bool(g.get('rim', True)))
    out = colours.copy()
    out[i] += (new - out[i]) * cover[:, None]
    return out, int((cover > .5).sum())


def main():
    import materials
    import paint
    from common import SURFACES, Character
    from fill_gaps import Clothes, settled
    c = Character(sys.argv[1])
    listed = c.opt('trims', None)
    if not listed:
        return
    sheet = Path(c.f('tex/Outfit_C.png'))
    tex = cv2.imread(str(sheet))
    small, big, painter = Clothes(c, 2048), Clothes(c, len(tex)), paint.Painter(c, 2048)
    names, kind = materials.worn(painter, small)
    kind = settled(kind, small.P, small.ok, 900, {i for i, k in enumerate(names) if SURFACES[c.spec['materials'][k]][4]})
    kind = big.take(small.full(kind).astype(np.float32), cv2.INTER_NEAREST).round().astype(int)
    colours, arm = tex[big.ok].astype(np.float32), materials.on_an_arm(c, big.P)
    for n, g in enumerate(listed):
        xy, m = np.array(g['points'], float), 3 * g['wide'] + 2
        box = np.vstack([xy, [g.get('like', xy[0])]])
        (x0, y0), (x1, y1) = box.min(0) - m, box.max(0) + m
        at, px, _, cos, _ = materials.outline(painter, {**g, 'points': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]}, big.P, big.N, arm)
        near = np.zeros(len(px), bool)
        near[at[cos[at] > g.get('face', 0)]] = True
        colours, count = lay(colours, px, near, kind, g, names)
        print(f"trim {n + 1}, {g['in']}: {count} texels")
    mark = Path(c.f('redraw/result.sha256'))               # what redraw.py knows its own result by
    ours = mark.exists() and mark.read_text() == hashlib.sha256(sheet.read_bytes()).hexdigest()
    cv2.imwrite(str(sheet), big.full(colours.round().clip(0, 255).astype(np.uint8)))
    if ours:
        mark.write_text(hashlib.sha256(sheet.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
