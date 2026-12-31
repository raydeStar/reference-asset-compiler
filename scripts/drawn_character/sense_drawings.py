"""Do the drawings show one and the same outfit? Looked at before the scan, when a drawing is cheap to draw again.

  python sense_drawings.py <character.json>        (build.py runs it at the end of `views`)

The picture model draws the side and the back from the front, and each picture for itself. So a hem comes out lower in one than in the
other, a belt is there and then is not, a sleeve changes its colour. The scan then builds one of them and paints with all of them.
Here every garment's upper and lower end, its colour and whether it is there at all are compared between the pictures, all brought to
the same height.

Writes scratch/sense-drawings.jpg (the pictures side by side at one height, each garment's ends marked in its own colour) and
scratch/sense-drawings.json. What it cannot measure stands under the picture as questions: answer them with your own eyes.
"""
import json
import sys

import codes
import cv2
import numpy as np
from common import SURFACES, Character, backdrop_mask

TALL, OFF, HUE = 900, (.03, .12), 14    # the height all are brought to; an end is off by this much of the height (more: another piece of it shows); a colour, in Lab
INKS = [(60, 60, 230), (60, 200, 230), (70, 180, 60), (220, 190, 40), (230, 90, 60), (210, 70, 210)]
ASK = ('Is every strap, trim and seam that goes out of one picture found in the next, and does each begin and end somewhere?',
       'Does each picture have the same things in the same number: pockets, pouches, buckles, buttons, patches, straps on the boots?',
       'Is what is on the left arm, hip or leg on the left in every picture? (On the back picture left stays left.)',
       'Could it be worn: does each strap hold on to something, does each flap hang from something?',
       'Do the arms stand clear of the clothes, so that nothing of the coat or the hip is hidden in all pictures?')


def level(im, k):
    """A drawing and its garments cut to the figure and brought to one height, with what is figure."""
    m = backdrop_mask(im)
    y, x = np.nonzero(m)
    y0, y1, x0, x1 = y.min(), y.max() + 1, x.min(), x.max() + 1
    f = TALL / (y1 - y0)
    size = (round((x1 - x0) * f), TALL)
    cut = lambda q, how: cv2.resize(q[y0:y1, x0:x1], size, interpolation=how)  # noqa: E731
    return cut(im, cv2.INTER_AREA), cut(k, cv2.INTER_NEAREST), cut(m.astype(np.uint8), cv2.INTER_NEAREST) > 0


def garments(im, k, figure, count):
    """{garment: (upper end, lower end, colour in Lab, share of the figure)}; the ends in heights from the crown down."""
    lab, out = cv2.cvtColor(im.astype(np.float32) / 255, cv2.COLOR_RGB2LAB), {}
    for g in range(1, count + 1):
        m = codes.solid_part(k, g) & figure
        if m.sum() < 60:
            continue
        a, b = np.percentile(np.nonzero(m)[0], (1, 99)) / TALL
        out[g] = float(a), float(b), np.median(lab[m], 0), float((k == g).sum() / figure.sum())
    return out


def differences(seen, names, solid=None, small=.004):
    """What does not agree between the pictures: `seen` is {picture: garments()}. The front is the artist's, so it is what counts.
    `solid`: which garments are cloth or leather; buckles and buttons lie here and there and have no upper and lower end."""
    out, front = [], seen['front']
    for v, got in seen.items():
        if v == 'front':
            continue
        for g, name in enumerate(names, 1):
            a, b = front.get(g), got.get(g)
            if a is None and b is None or solid and not solid[g - 1]:
                continue
            if a is None or b is None:
                if (a or b)[3] > small:
                    out.append({'garment': name, 'picture': v, 'what': f"is on the {v if a is None else 'front'} picture only: hidden there, or forgotten?", 'by': 1.})
                continue
            for i, end in enumerate(('upper', 'lower')):
                if OFF[0] < abs(b[i] - a[i]) < OFF[1]:
                    out.append({'garment': name, 'picture': v, 'by': round(b[i] - a[i], 3),
                                'what': f"{end} end {abs(b[i] - a[i]):.0%} of the body height {'lower' if b[i] > a[i] else 'higher'} than on the front picture"})
            far = float(np.linalg.norm((b[2] - a[2]) * [.5, 1, 1]))    # one picture may be lit more than another
            if far > HUE:
                out.append({'garment': name, 'picture': v, 'what': 'has another colour than on the front picture', 'by': round(far, 1)})
    return sorted(out, key=lambda q: -abs(q['by']) if abs(q['by']) <= 1 else -.5)


def sheet(parts, seen):
    """All pictures at one height, with the ends of every garment."""
    tiles = []
    for v, (im, _, _) in parts.items():
        t = cv2.copyMakeBorder(im[..., ::-1], 40, 10, 14, 14, cv2.BORDER_CONSTANT, value=(255, 255, 255)).copy()
        for g, (a, b, _, _) in seen[v].items():
            ink = INKS[(g - 1) % len(INKS)]
            for q in (a, b):
                y = int(40 + q * TALL)
                cv2.line(t, (0, y), (t.shape[1] - 1, y), ink, 1, cv2.LINE_AA)
                cv2.putText(t, str(g), (1 + 12 * ((g - 1) % 6), y - 2), 0, .4, ink, 1, cv2.LINE_AA)
        cv2.putText(t, v, (14, 28), 0, .8, (0, 0, 0), 2, cv2.LINE_AA)
        tiles.append(t)
    return np.hstack(tiles)


def main(path):
    from label import material_codes
    c = Character(path)
    names = list(c.spec.get('materials') or {})
    if not names:
        print('no materials in the character file: nothing to compare')
        return
    parts, seen = {}, {}
    for v in ('front', 'left', 'right', 'back'):
        f = c.work / f'ref/{v}.png'
        k = None
        if f.exists():
            im = cv2.imread(str(f))[..., ::-1]
            k = material_codes(c, v, im)
        if k is not None:
            parts[v] = level(np.ascontiguousarray(im), k)
            seen[v] = garments(*parts[v], len(names))
    if 'front' not in seen or len(seen) < 2:
        print('the coded pictures are not there yet: nothing to compare')
        return
    found = differences(seen, names, [not SURFACES[c.spec['materials'][k]][4] for k in names])
    cv2.imwrite(c.f('scratch/sense-drawings.jpg'), sheet(parts, seen), [1, 92])
    (c.work / 'scratch/sense-drawings.json').write_text(json.dumps({'differences': found, 'questions': ASK}, indent=1))
    print(f'{len(found)} differences between the drawings; look at scratch/sense-drawings.jpg')
    for q in found:
        print(f"  {q['picture']}: {q['garment']} {q['what']}")
    print('and with your own eyes:', *ASK, sep='\n  - ')
    print('A drawing that is wrong is cheapest to draw again now: delete it in ref/ and run `views` once more.')


if __name__ == '__main__':
    main(sys.argv[1])
