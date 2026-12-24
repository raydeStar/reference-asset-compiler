"""One picture to judge by: the drawing, the model as it was, and the new model.

  python sheet.py <character.json> <new.glb> <out.jpg> [--before old.glb]

An earlier model at another size is scaled to the drawing's height first.
"""
import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
from common import Character
from PIL import Image, ImageDraw, ImageFont
from rac_env import find_blender

HERE = Path(__file__).resolve().parent


def frames(c):
    H, r, eye = c.spec['height_m'], c.r, c.chin_z + .09 * c.r
    hand = c.metres(np.array(c.points['hands']['l'])).mean(0)
    at = [float(hand[0]), 0, float(hand[1])]
    return {'body': [0, [0, 0, H / 2], H * 1.09, 1500], 'b34': [40, [0, 0, H / 2], H * 1.09, 1500], 'side': [90, [0, 0, H / 2], H * 1.09, 1500],
            'bback': [180, [0, 0, H / 2], H * 1.09, 1500], 'face': [0, [0, 0, eye], .33 * r, 1000], 'f34': [40, [0, 0, eye], .34 * r, 1000],
            'f34r': [-40, [0, 0, eye], .34 * r, 1000], 'fside': [90, [0, 0, eye], .34 * r, 1000], 'back': [180, [0, 0, eye], .34 * r, 1000],
            'hand': [0, at, .24 * c.k, 1000], 'handb': [180, at, .24 * c.k, 1000]}


def render(c, glb, tag):
    out = c.work / 'scratch' / tag
    subprocess.run([str(find_blender()), '-b', '--factory-startup', '--python', str(HERE / 'render_views.py'), '--', str(glb), str(out), str(c.spec['height_m']), json.dumps(frames(c))],
                   check=True, stdout=subprocess.DEVNULL)
    return lambda v: Image.open(f'{out}-{v}.png').convert('RGB')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('glb')
    p.add_argument('out')
    p.add_argument('--before')
    p.add_argument('--words', nargs=2, default=['Before', 'Now'])
    a = p.parse_args()
    c = Character(a.character)
    try:
        font = ImageFont.truetype('segoeuib.ttf', 34)
    except OSError:
        font = ImageFont.load_default(34)
    now, was = render(c, a.glb, 'now'), render(c, a.before, 'before') if a.before else None
    front = Image.open(c.f('scratch/front4.png')).convert('RGB')
    k = front.width / c.points['size'][0]
    fr = frames(c)

    def drawn(view, w, h):
        _, (x, _, z), height, _ = fr[view]
        cx, cy, half = (c.cx + x * c.S) * k, (c.floor - z * c.S) * k, height * c.S * k / 2
        box = [int(cx - half * w / h), int(cy - half), int(cx + half * w / h), int(cy + half)]
        bg = Image.new('RGB', (box[2] - box[0], box[3] - box[1]), front.getpixel((30, 30)))
        bg.paste(front, (-box[0], -box[1]))
        return bg.resize((w, h), Image.LANCZOS)
    rows = []
    for h, views in ((1000, ('body', 'b34', 'bback')), (620, ('face', 'f34', 'fside')), (620, ('hand', 'handb', 'back'))):
        cells = [('Drawing', drawn(views[0], 620, h))]
        for v in views:
            if was:
                cells.append((a.words[0], was(v).resize((620, h), Image.LANCZOS)))
            cells.append((a.words[1], now(v).resize((620, h), Image.LANCZOS)))
        rows.append((h, cells))
    W = max(len(r) for _, r in rows) * 630 + 10
    sheet, y = Image.new('RGB', (W, sum(h + 10 for h, _ in rows) + 10), (24, 24, 28)), 10
    d = ImageDraw.Draw(sheet)
    for h, cells in rows:
        for i, (word, im) in enumerate(cells):
            sheet.paste(im, (10 + i * 630, y))
            tint = {a.words[0]: (255, 200, 90), a.words[1]: (120, 255, 140)}.get(word, (255, 255, 255))
            d.text((26 + i * 630, y + 10), word, font=font, fill=tint, stroke_width=3, stroke_fill=(0, 0, 0))
        y += h + 10
    sheet.save(a.out, quality=92)


if __name__ == '__main__':
    main()
