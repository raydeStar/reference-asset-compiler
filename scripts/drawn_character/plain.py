"""Take marks off plain cloth: a brown smudge on a white cuff, orange flecks on a sleeve, a button painted where none is.

  python plain.py <character.json>      (build.py runs it when the character file has "settings": {"plain": [...]})

Each entry outlines a place on one picture: `points` in the pixels of the picture `in` (pins.py shows them), `what` the garment
that is plain there. Marks go to the garment's own colour; its folds stay, as light and dark but never more than `folds` steps
of lightness from it. The colour is the one most of the outline has, or with `like` the one at that spot: [x, y] on the same picture, or
["front", x, y] on another.
`arm`: a forearm's sleeve or cuff too, which are left alone without it. `whole`: all inside is that garment, also what was taken for another.
`face`: only what is turned that squarely to the picture (0 to 1), to spare a lapel's front when its side is cleaned.
`inside`, a second outline {in, points} on another picture: only what lies in both.
`out` and `to`, metres from the middle, as in `worn`: an outline goes right through, so give a sleeve `out` to spare the coat behind.
"""
import hashlib
import sys
import warnings
from pathlib import Path

import cv2
import numpy as np

warnings.filterwarnings('ignore', category=RuntimeWarning)


def cleaned(L, own, folds=7.):
    """Lab colours of cloth that is meant to be plain: the garment's own hue, and its folds within bounds."""
    out = np.empty_like(L)
    out[:, 0] = own[0] + folds * np.tanh((L[:, 0] - own[0]) / folds)
    out[:, 1:] = own[1:] + np.clip(L[:, 1:] - own[1:], -1.5, 1.5)
    return out


def main():
    import materials
    import paint
    from common import SURFACES, Character
    from fill_gaps import Clothes, settled
    c = Character(sys.argv[1])
    listed = c.opt('plain', None)
    if not listed:
        return
    sheet = Path(c.f('tex/Outfit_C.png'))
    tex = cv2.imread(str(sheet))
    small, big, painter = Clothes(c, 2048), Clothes(c, len(tex)), paint.Painter(c, 2048)
    names, kind = materials.worn(painter, small)
    kind = settled(kind, small.P, small.ok, 900, {i for i, k in enumerate(names) if SURFACES[c.spec['materials'][k]][4]})
    kind = big.take(small.full(kind).astype(np.float32), cv2.INTER_NEAREST).round().astype(int)
    L = cv2.cvtColor(tex[big.ok][None].astype(np.float32) / 255, cv2.COLOR_BGR2LAB)[0]
    arm = materials.on_an_arm(c, big.P)
    for n, g in enumerate(listed):
        m = [i for i, k in enumerate(names) if g['what'] in k]
        if len(m) != 1:
            raise SystemExit(f"PLAIN: \"{g['what']}\" fits {len(m)} of the materials, not one.")
        i, px, _, cos, _ = materials.outline(painter, g, big.P, big.N, arm)
        i = i[(cos[i] > 0) & (bool(g.get('whole')) | (kind[i] == m[0]))]      # said to be all that garment: `settled` rubs a small place out again
        if len(i) < 50:
            raise SystemExit(f"PLAIN {n + 1}: no {g['what']} inside the outline on the {g['in']} picture.")
        spot = i
        if g.get('like'):
            spot_at, seen = g['like'], g['in']
            if isinstance(spot_at[0], str):                    # a spot on another picture
                seen, spot_at = spot_at[0], spot_at[1:]
                _, px, _, cos, _ = materials.outline(painter, {**g, 'in': seen}, big.P, big.N, arm)
            near = np.flatnonzero((kind == m[0]) & (cos > .5) & (np.linalg.norm(px - spot_at, axis=1) < 4) & (~arm | bool(g.get('arm'))))
            spot = near if len(near) >= 20 else i
        own = np.median(L[spot], 0)
        if not g.get('like'):                                      # a place that is smudged all over is not the cloth's colour
            all_ = np.median(L[(kind == m[0]) & (arm == bool(np.median(arm[i])))][::50], 0)
            if np.linalg.norm(own[1:] - all_[1:]) > 3:
                print(f"plain {n + 1}: mostly another colour than the rest of {names[m[0]]}, which it takes")
                own = all_
        inside = np.zeros(len(big.P), np.float32)
        inside[i] = 1
        soft = np.minimum(big.soft(inside, 4), inside)[i][:, None]
        L[i] += (cleaned(L[i], own, g.get('folds', 7.)) - L[i]) * np.clip(2 * soft - .6, 0, 1)
        print(f"plain {n + 1}, {g['in']}: {len(i)} texels of {names[m[0]]}")
    mark = Path(c.f('redraw/result.sha256'))               # what redraw.py knows its own result by
    ours = mark.exists() and mark.read_text() == hashlib.sha256(sheet.read_bytes()).hexdigest()
    out = cv2.cvtColor(L[None], cv2.COLOR_LAB2BGR)[0] * 255
    cv2.imwrite(str(sheet), big.full(out.round().clip(0, 255).astype(np.uint8)))
    if ours:
        mark.write_text(hashlib.sha256(sheet.read_bytes()).hexdigest())


if __name__ == '__main__':
    main()
