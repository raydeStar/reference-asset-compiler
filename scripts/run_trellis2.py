"""One picture -> TRELLIS.2 models, without the character build around them.

  python scripts/run_trellis2.py picture.png out --drafts 10      ten quick shapes, out/draft-1 to out/draft-10
  python scripts/run_trellis2.py picture.png out --seed 6         number 6 in full, painted: out/painted-6/painted.glb
  python scripts/run_trellis2.py picture.png out --seed 6 --solid number 6 as one closed solid, unpainted: out/shape-6/shape.npz

The picture is a cut-out (see-through background) or stands on a plain backdrop. docs/TRELLIS2.md says how to set TRELLIS.2 up.
"""
import argparse
import shutil
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / 'src'), str(HERE / 'drawn_character')]
from reference_asset_compiler import trellis2  # noqa: E402


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('picture', type=Path)
    p.add_argument('output', type=Path)
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument('--drafts', type=int, metavar='N')
    what.add_argument('--seed', type=int)
    p.add_argument('--solid', action='store_true')
    p.add_argument('--triangles', type=int, default=1000000, help='of the painted model')
    p.add_argument('--texture', type=int, default=4096, choices=(1024, 2048, 4096), help='its paint sheet; 1024 leaves dark specks')
    a = p.parse_args(argv)
    out = a.output.resolve()
    if a.drafts is not None:
        jobs = [{'kind': 'draft', 'seed': s} for s in range(1, a.drafts + 1)]
    elif a.solid:
        jobs = [{'kind': 'shape', 'seed': a.seed}]
    else:
        jobs = [{'kind': 'painted', 'seed': a.seed, 'triangles': a.triangles, 'texture': a.texture}]
    out.mkdir(parents=True, exist_ok=True)
    cut = out / 'cutout.png'
    with Image.open(a.picture) as im:
        clear = im.mode == 'RGBA' and im.getchannel('A').getextrema()[0] < 250
    if clear:
        shutil.copyfile(a.picture, cut)
    else:
        from drafts import cutout
        cutout(a.picture, cut)
    for j in jobs:
        j.update(picture=str(cut), output=str(out / f"{j['kind']}-{j['seed']}"))
    trellis2.run(jobs, out / 'run')
    print(f'{len(jobs)} made in {out}')


if __name__ == '__main__':
    main()
