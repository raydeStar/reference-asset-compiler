"""A talking face for a character that is finished and approved, with everything else left as it is.

  python scripts/drawn_character/add_face.py <finished folder> <new folder>

The finished folder is only read. In the new one the face in front gives way to one that moves, with eyeballs, teeth and a tongue;
the skin's finished paint is laid back onto it; hair and clothes keep their sheets and lose a few triangles to make room.
About eight minutes. Writes character.glb, face/rig/character-face.glb, scratch/faces.jpg and game-review.json.
"""
import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import build

NEEDED = ('ref', 'head', 'body', 'tex/final')


def copy(old, new):
    """What the steps from the face on read, and the character file with the face asked for."""
    missing = [x for x in (*NEEDED, 'points.json', 'character.json', 'body/build.blend', 'body/pieces.npz', 'scratch/front4.png') if not (old / x).exists()]
    if missing:
        raise SystemExit(f'{old} is not a finished drawn character: no {", ".join(missing)}')
    if old == new or old in new.parents or new in old.parents:
        raise SystemExit('the new folder has to lie outside the finished one')
    spec = json.loads((old / 'character.json').read_text(encoding='utf-8'))
    if spec.get('face') == 'talking':
        raise SystemExit(f'{old} has a talking face already')
    new.mkdir(parents=True, exist_ok=True)
    for d in NEEDED:
        shutil.copytree(old / d, new / d, dirs_exist_ok=True)
    shutil.copy2(old / 'points.json', new / 'points.json')
    (new / 'scratch').mkdir(exist_ok=True)
    shutil.copy2(old / 'scratch/front4.png', new / 'scratch/front4.png')
    to = new / 'character.json'
    if not to.exists():                                          # an edited one is yours
        to.write_text(json.dumps({**spec, 'face': 'talking'}, indent=1, ensure_ascii=False), encoding='utf-8')
    return to


def steps(path, old):
    work, blend, py = path.parent, build.blender, lambda s, *a: [sys.executable, '-W', 'ignore', str(build.HERE / s), str(path), *a]
    return [('face', [py('face.py')]),
            ('reduce', [blend('reduce.py', str(work), '--keep', str(old))]),
            ('paint', [py('paint.py', '--only', 'Skin', '--carry', str(old)), *build.model_files(path, blend)]),
            ('sheet', [py('faces.py')])]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('finished')
    p.add_argument('new')
    p.add_argument('--from', dest='first', choices=['face', 'reduce', 'paint', 'sheet'], default='face')
    a = p.parse_args()
    old, new = Path(a.finished).resolve(), Path(a.new).resolve()
    path = copy(old, new) if a.first == 'face' else new / 'character.json'
    env, todo = {**os.environ, 'CUDA_VISIBLE_DEVICES': ''}, steps(path, old)
    for name, commands in todo[[s for s, _ in todo].index(a.first):]:
        start, log = time.time(), new / f'scratch/{name}.log'
        log.write_text('')
        for c in commands:
            if build.run([c], env, log):
                print(log.read_text(encoding='utf-8', errors='replace')[-2500:])
                raise SystemExit(f'stopped at {name}; the whole log is {log}')
        print(f'{name} {time.time() - start:.0f} s', flush=True)
    to = new / 'game-review.json'
    if not to.exists():
        to.write_text(json.dumps(build.recipe(path), indent=1), encoding='utf-8')
        print(f'wrote {to}: the recipe for scripts/run_game_review.ps1')


if __name__ == '__main__':
    main()
