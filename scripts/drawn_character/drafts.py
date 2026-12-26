"""Ten quick TRELLIS.2 drafts of the body and of the head, side by side, to pick the scan from.

  python drafts.py <character.json> [--part head|body]

Only for a character file that says "generator": "trellis2". A draft and the finished scan of the same number
begin with the same steps, so the pick is what you get, finer. Each draft is laid on the front, side and back pictures;
the one that covers them best is taken unless the file names another: "pick": {"body": 3, "head": 7}. For a creature, whose
own hands are kept, a draft with a finger missing comes after all those with none missing.
Look at scratch/drafts-body.jpg and scratch/drafts-head.jpg. Every draft stays in scan/<part>/drafts/<number>.
"""
import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import cv2
import numpy as np
from common import CORES, backdrop_mask, clay, vp
from joblib import Parallel, delayed
from joblib.externals.loky import get_reusable_executor
from measure import scan_hands
from PIL import Image
from reference_asset_compiler import trellis2
from scan import PICTURES

DRAFTS = 10


def seeds(spec, part):
    """The numbers to draft: 1 to `drafts`, and the picked one if it is another."""
    n = spec.get('drafts', DRAFTS)
    if not isinstance(n, int) or not 1 <= n <= 40:
        raise SystemExit(f'drafts: {n} is not a number from 1 to 40')
    pick = (spec.get('pick') or {}).get(part)
    if pick is not None and (not isinstance(pick, int) or isinstance(pick, bool)):
        raise SystemExit(f'pick, {part}: {pick!r} is not the number of a draft')
    return sorted({*range(1, n + 1), *([] if pick is None else [pick])})


def cutout(src, to):
    """The figure alone. Its edge is taken a pixel inside, so no backdrop comes along."""
    rgb = np.asarray(Image.open(src).convert('RGB'))
    m = cv2.erode(backdrop_mask(rgb).astype(np.uint8), np.ones((3, 3), np.uint8), borderValue=1)
    a = cv2.GaussianBlur(m.astype(np.float32), (0, 0), .8) * m
    Image.fromarray(np.dstack([rgb, np.round(a * 255).astype(np.uint8)])).save(to)
    return hashlib.sha256(Path(to).read_bytes()).hexdigest()


def covers(m, pic, tall=300):
    """How much of two outlines is shared, laid top to top at the same height, give or take a little size and a step sideways.

    Not register_by_silhouette: that looks only inside the model's own box, so a wrong shape could zoom in until it fitted."""
    def at(m, k):
        ys, xs = np.flatnonzero(m.any(1)), np.flatnonzero(m.any(0))
        m = m[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1].astype(np.uint8)
        f = tall * k / m.shape[0]
        m = cv2.resize(m, (max(1, round(m.shape[1] * f)), round(tall * k)), interpolation=cv2.INTER_AREA if f < 1 else cv2.INTER_NEAREST) > 0
        out = np.zeros((round(tall * 1.1), tall * 4), bool)
        w = min(m.shape[1], out.shape[1] - 80)
        x = (out.shape[1] - w) // 2
        out[:m.shape[0], x:x + w] = m[:, :w]
        return out
    a, best = at(pic, 1), 0
    for k in np.linspace(.93, 1.07, 8):
        b = at(m, k)
        for d in range(-30, 31, 3):
            c = np.roll(b, d, 1)
            best = max(best, (a & c).sum() / (a | c).sum())
    return float(best)


def whole_hands(V, T, points):
    """How many hands of a draft, one high with its feet on 0, have four fingers and a thumb like the drawn ones."""
    x0, y0, x1, y1 = points['box']
    w, h = points['size']
    v = vp.View('front', None, y1 - y0, np.eye(2), np.array([points['centre_x'], points['floor_y']]))
    m = (clay(V, T, v, (h, w)) != 190).any(2)
    return sum(p is not None for p in scan_hands(m, points).values())


def judge(folder, pictures, seed, points=None, size=420):
    """How well a draft covers each picture, what it looks like from there, and how many of its hands are whole."""
    z = np.load(Path(folder) / str(seed) / 'draft.npz')
    V, T = z['V'].astype(float), z['T']
    V = (V - [*(V[:, :2].min(0) + V[:, :2].max(0)) / 2, V[:, 2].min()]) * (1 / np.ptp(V[:, 2]))
    fits, looks = [], []
    for name, p in pictures.items():
        ax, ay, _ = vp.VIEW_AXES[name]
        x, y = V @ ax, V @ ay
        s = size * .94 / max(np.ptp(x), np.ptp(y))
        w = vp.View(name, None, s, np.eye(2), np.array([size / 2 - (x.min() + x.max()) / 2 * s, size / 2 - (y.min() + y.max()) / 2 * s]))
        looks.append(clay(V, T, w, (size, size)))
        fits.append(covers((looks[-1] != 190).any(2), backdrop_mask(np.asarray(Image.open(p).convert('RGB')))))
    return fits, np.hstack(looks), 2 if points is None else whole_hands(V, T, points)


def sheet(part, pictures, found, best, to, size=420):
    """Two drafts to a row, the pictures they should look like on top."""
    tiles = []

    def tile(img, words, mark=False):
        head = np.full((44, img.shape[1], 3), (90, 170, 60) if mark else 235, np.uint8)
        cv2.putText(head, words, (12, 31), cv2.FONT_HERSHEY_SIMPLEX, .9, (255,) * 3 if mark else (30,) * 3, 2, cv2.LINE_AA)
        return cv2.copyMakeBorder(np.vstack([head, img]), 0, 12, 0, 12, cv2.BORDER_CONSTANT, value=(255,) * 3)
    ref = []
    for p in pictures.values():
        im = Image.open(p).convert('RGB')
        im.thumbnail((size, size), Image.LANCZOS)
        c = np.full((size, size, 3), np.asarray(im)[2, 2], np.uint8)
        y, x = (size - im.height) // 2, (size - im.width) // 2
        c[y:y + im.height, x:x + im.width] = np.asarray(im)
        ref.append(c[..., ::-1])
    tiles.append(tile(np.hstack(ref), f'the pictures ({part})'))
    for s, (fits, img, hands) in sorted(found.items()):
        tiles.append(tile(img, f'{s}   covers {np.mean(fits):.0%}   ({", ".join(f"{n} {f:.0%}" for n, f in zip(pictures, fits))})' + ('' if hands == 2 else '  FINGERS MISSING OR UNCLEAR'), s == best))
    if len(tiles) % 2:
        tiles.append(np.full_like(tiles[0], 255))
    cv2.imwrite(str(to), np.vstack([np.hstack(tiles[i:i + 2]) for i in range(0, len(tiles), 2)]), [cv2.IMWRITE_JPEG_QUALITY, 88])


def ranking(spec, work, part):
    """The drafts to make a scan of, best first; a hand-picked one is the only one."""
    pick = (spec.get('pick') or {}).get(part)
    if pick is not None:
        return [pick]
    p = work / f'scan/{part}/drafts/ranking.json'
    if not p.exists():
        raise SystemExit('no drafts yet: run the build from "drafts"')
    return json.loads(p.read_text(encoding='utf-8'))['order']


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--part', choices=PICTURES)
    a = p.parse_args()
    path = Path(a.character).resolve()
    spec, work = json.loads(path.read_text(encoding='utf-8')), path.parent
    if trellis2.generator(spec) != 'trellis2':
        return
    parts, jobs = [a.part] if a.part else list(PICTURES), []
    for part in parts:
        at = work / f'scan/{part}/drafts'
        at.mkdir(parents=True, exist_ok=True)
        new = cutout(work / f'ref/{PICTURES[part]["front"]}.png', at / 'cutout-new.png')
        old = hashlib.sha256((at / 'cutout.png').read_bytes()).hexdigest() if (at / 'cutout.png').exists() else new
        if old != new:                                  # the drawing changed: drafts of the old one move aside
            n = 1
            while (work / f'scan/{part}/drafts-old{n}').exists():
                n += 1
            (work / f'scan/{part}/drafts-old{n}').mkdir()
            for f in list(at.iterdir()):
                if f.name != 'cutout-new.png':
                    f.rename(work / f'scan/{part}/drafts-old{n}/{f.name}')
        (at / 'cutout-new.png').replace(at / 'cutout.png')
        for s in seeds(spec, part):
            if (at / str(s) / 'draft.npz').exists():
                continue
            if (at / str(s)).exists():                  # stopped half way
                shutil.rmtree(at / str(s))
            jobs.append({'picture': str(at / 'cutout.png'), 'seed': s, 'kind': 'draft', 'output': str(at / str(s))})
    if jobs:
        trellis2.run(jobs, work / 'scan/drafts-run')
    todo = [(part, s) for part in parts for s in seeds(spec, part)]
    pictures = {part: {v: str(work / f'ref/{n}.png') for v, n in PICTURES[part].items()} for part in parts}
    # a person gets modelled hands later; a creature keeps the scan's, and no later step can grow a finger
    points = json.loads((work / 'points.json').read_text(encoding='utf-8')) if (work / 'points.json').exists() else {}
    keeps = (spec.get('settings') or {}).get('hands', 'scan' if spec.get('face_points') else 'template') == 'scan'
    hands = points if keeps and len(points.get('hands') or {}) == 2 else None
    out = Parallel(CORES)(delayed(judge)(work / f'scan/{part}/drafts', pictures[part], s, hands if part == 'body' else None) for part, s in todo)
    get_reusable_executor().shutdown(wait=True)
    for part in parts:
        found = {s: o for (q, s), o in zip(todo, out) if q == part}
        order = sorted(found, key=lambda s: (-found[s][2], -np.mean(found[s][0])))
        best = (spec.get('pick') or {}).get(part, order[0])
        (work / f'scan/{part}/drafts/ranking.json').write_text(json.dumps(
            {'order': order, 'covers': {s: dict(zip(PICTURES[part], np.round(found[s][0], 4).tolist())) for s in order},
             'whole_hands': {s: found[s][2] for s in order}}, indent=1), encoding='utf-8')
        sheet(part, pictures[part], found, best, work / f'scratch/drafts-{part}.jpg')
        print(f'{part}: draft {best}', 'as the file says' if best != order[0] or part in (spec.get('pick') or {}) else
              f'covers the pictures best ({np.mean(found[best][0]):.0%}); to take another, "pick": {{"{part}": NUMBER}}', f'- see scratch/drafts-{part}.jpg', flush=True)


if __name__ == '__main__':
    sys.exit(main())
