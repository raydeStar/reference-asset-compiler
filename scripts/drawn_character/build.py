"""A front drawing -> a painted, game-ready character. One command.

  python build.py <character.json> [--from STEP] [--until STEP] [--before old.glb]

Steps: measure, views, scan, fit, label, pieces, reduce, paint, sheet. Two places to stop and look with your own eyes:
after `views` (is it the same person, with the same clothes, from every side?) and at the end (scratch/compare.jpg).
docs/DRAWN_CHARACTER.md has the character file, the settings and what each step's picture should show.

Environment: RAC_COMFY_ROOT (views), RAC_LEGACY_ROOT (scan, sharpening), RAC_DWPOSE_MODEL (dw-ll_ucoco_384_bs5.torchscript.pt),
RAC_HUMAN_TEMPLATE (the hm08 template .npz the hands come from).
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rac_env import find_blender  # noqa: E402

STEPS = ('measure', 'views', 'scan', 'fit', 'label', 'pieces', 'reduce', 'paint', 'sheet')


def need(name):
    v = os.environ.get(name)
    if not v or not Path(v).exists():
        raise SystemExit(f'{name} is not set, or points at nothing; see docs/DRAWN_CHARACTER.md')
    return v


def commands(step, path, before):
    work, py = path.parent, lambda s, *a: [sys.executable, '-W', 'ignore', str(HERE / s), str(path), *a]
    blend = lambda s, *a: [str(find_blender()), '-b', '--factory-startup', '--python-exit-code', '1', '--python', str(HERE / s), '--', *a]  # noqa: E731
    if step == 'measure':
        out = []
        if not (work / 'scratch/front4.png').exists():
            studio = Path(need('RAC_LEGACY_ROOT'))
            out.append([str(studio / '.venv-hy3d21/Scripts/python.exe'), str(HERE / 'sharpen.py'),
                        str(studio / 'upstream/Hunyuan3D-2.1/hy3dpaint/ckpt/RealESRGAN_x4plus.pth'), str(work / 'ref/front.png'),
                        str(work / 'scratch/front4.png')])
        return [*out, py('measure.py', '--model', need('RAC_DWPOSE_MODEL'))]
    if step == 'fit':
        return [py('measure.py', '--model', need('RAC_DWPOSE_MODEL'), '--back'), py('fit_scans.py', '--model', need('RAC_DWPOSE_MODEL'))]
    if step == 'pieces':
        need('RAC_HUMAN_TEMPLATE')
    if step == 'reduce':
        return [blend('reduce.py', str(work))]
    if step == 'paint':
        return [py('paint.py'), blend('export_glb.py', str(work), str(work / 'character.glb'))]
    if step == 'sheet':
        return [py('sheet.py', str(work / 'character.glb'), str(work / 'scratch/compare.jpg'), *(['--before', before] if before else []))]
    return [py({'views': 'make_views.py'}.get(step, step + '.py'))]


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--from', dest='first', choices=STEPS, default=STEPS[0])
    p.add_argument('--until', choices=STEPS, default=STEPS[-1])
    p.add_argument('--before', help='an earlier model of the same character, for the sheet')
    a = p.parse_args()
    path = Path(a.character).resolve()
    for d in ('scratch', 'head', 'body', 'tex'):
        (path.parent / d).mkdir(exist_ok=True)
    for step in STEPS[STEPS.index(a.first):STEPS.index(a.until) + 1]:
        start = time.time()
        env = dict(os.environ)
        if step not in ('views', 'scan', 'measure'):
            env['CUDA_VISIBLE_DEVICES'] = ''           # these never need the card, so they never queue for it
        log = path.parent / f'scratch/{step}.log'
        with open(log, 'w', encoding='utf-8') as f:
            for c in commands(step, path, a.before):
                if subprocess.call(c, env=env, stdout=f, stderr=subprocess.STDOUT):
                    f.flush()
                    print(log.read_text(encoding='utf-8', errors='replace')[-2500:])
                    raise SystemExit(f'stopped at {step}; the whole log is {log}')
        print(f'{step} {time.time() - start:.0f} s', flush=True)


if __name__ == '__main__':
    main()
