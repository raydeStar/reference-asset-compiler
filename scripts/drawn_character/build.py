"""A front drawing -> a painted, game-ready character. One command.

  python build.py <character.json> [--from STEP] [--until STEP] [--before old.glb]

Steps: measure, views, drafts, scan, fit, label, pieces, reduce, paint, gaps, mend, sense, sheet. `drafts` does something only for a
character whose file says "generator": "trellis2": ten quick tries to pick the scan from. `gaps` does something only
for one that says "finish": "production": it paints what no picture ever saw. Places to stop and look with your own eyes: after
`views` (is it the same person, with the same clothes, from every side?), with TRELLIS.2 after `drafts` (is the green one the best,
with all its fingers?), after `reduce` (scratch/sense-lines.jpg: do the drawn lines lie on the sculpt?), and at the end
(scratch/sense.jpg: what in the paint makes no sense; scratch/compare.jpg).
docs/DRAWN_CHARACTER.md has the character file, the settings and what each step's picture should show.

Environment: RAC_COMFY_ROOT (views), RAC_LEGACY_ROOT (scan, sharpening), RAC_DWPOSE_MODEL (dw-ll_ucoco_384_bs5.torchscript.pt),
RAC_HUMAN_TEMPLATE (the hm08 template .npz the hands and ears come from).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / 'src')]
from rac_env import find_blender  # noqa: E402

from reference_asset_compiler import trellis2  # noqa: E402

STEPS = ('measure', 'views', 'drafts', 'scan', 'fit', 'label', 'pieces', 'reduce', 'paint', 'gaps', 'mend', 'sense', 'sheet')


def need(name):
    v = os.environ.get(name)
    if not v or not Path(v).exists():
        raise SystemExit(f'{name} is not set, or points at nothing; see docs/DRAWN_CHARACTER.md')
    return v


def run(together, env, log):
    """Commands that do not depend on each other, side by side; their output goes to the log one after another."""
    at = [open(f'{log}.{i}', 'w+', encoding='utf-8', errors='replace') for i in range(len(together))]
    jobs = [subprocess.Popen(c, env=env, stdout=f, stderr=subprocess.STDOUT) for c, f in zip(together, at)]
    bad = any([j.wait() for j in jobs])
    with open(log, 'a', encoding='utf-8') as out:
        for f in at:
            f.seek(0)
            out.write(f.read())
            f.close()
            for _ in range(20):                        # a helper process of the command can hold its log a moment longer
                try:
                    os.remove(f.name)
                    break
                except PermissionError:
                    time.sleep(.25)
    return bad


def blender(script, *a):
    return [str(find_blender()), '-b', '--factory-startup', '--python-exit-code', '1', '--python', str(HERE / script), '--', *a]


def model_files(path, blend):
    """The finished textures onto the model, and for a talking face its expressions."""
    work, spec = path.parent, json.loads(path.read_text(encoding='utf-8'))
    out = [blend('export_glb.py', str(work), str(work / 'character.glb'))]
    if spec.get('face') == 'talking':                  # GNM's 68 expressions onto the finished model
        to = work / 'face/rig'
        parts = [x for p in ('skin=Skin', 'eyes=Eyes', 'upper_teeth=Teeth_upper', 'lower_teeth=Teeth_lower', 'tongue=Tongue') for x in ('--node', p)]
        out.append([sys.executable, '-c', 'import shutil, sys; sys.path.insert(0, sys.argv.pop(1)); shutil.rmtree(sys.argv[3], ignore_errors=True); '
                    'from reference_asset_compiler.cli import main; sys.exit(main())',
                    str(HERE.parents[1] / 'src'), 'face-rig', str(work / 'character.glb'), str(to), '--shapes', str(work / 'face/fitted.npz'), '--placement',
                    str(work / 'face/placement.json'), '--teeth-back-mm', '0', '--teeth-scale', '1', '--crown-mm', '12.5' if spec.get('teeth') == 'pointed' else '8.5', '--no-lid-paint', '--sewn', *([] if spec.get('face_points') else ['--whole-jaw']), *parts])
    return out


def production(path):
    """Whether the character file asks for the finish that has the gaps painted too."""
    finish = json.loads(path.read_text(encoding='utf-8')).get('finish', 'standard')
    if finish not in ('standard', 'production'):
        raise SystemExit(f'{path.name}, finish: "{finish}" is not standard or production')
    return finish == 'production'


def redrawn(path):
    """Whether the clothes are drawn again over pictures of the finished sculpt. That fills the gaps too."""
    how = (json.loads(path.read_text(encoding='utf-8')).get('settings') or {}).get('redraw', 'off')
    if how not in ('on', 'off'):
        raise SystemExit(f'{path.name}, settings, redraw: "{how}" is not on or off')
    return how == 'on'


def setting(path, name):
    return (json.loads(path.read_text(encoding='utf-8')).get('settings') or {}).get(name)


def trellis(path):
    """Whether TRELLIS.2 makes this character's shape, or Hunyuan3D."""
    return trellis2.generator(json.loads(path.read_text(encoding='utf-8'))) == 'trellis2'


def commands(step, path, before):
    """What to run, in order. A list of commands in place of one means side by side."""
    work, py = path.parent, lambda s, *a: [sys.executable, '-W', 'ignore', str(HERE / s), str(path), *a]
    blend = blender
    if step == 'measure':
        out = []
        drawn = json.loads(path.read_text(encoding='utf-8')).get('drawn', [])
        for v in dict.fromkeys(['front', *drawn]):
            if not (work / f'scratch/{v}4.png').exists():
                studio = Path(need('RAC_LEGACY_ROOT'))
                out.append([sys.executable, str(HERE.parents[1] / 'src/reference_asset_compiler/gpu_reservation.py'), '5000',
                            str(studio / '.venv-hy3d21/Scripts/python.exe'), str(HERE / 'sharpen.py'),
                            str(studio / 'upstream/Hunyuan3D-2.1/hy3dpaint/ckpt/RealESRGAN_x4plus.pth'), str(work / f'ref/{v}.png'),
                            str(work / f'scratch/{v}4.png')])
        return [*out, py('measure.py', '--model', need('RAC_DWPOSE_MODEL'))]
    if step == 'drafts':
        return [py('drafts.py')] if trellis(path) else []
    if step == 'fit':
        return [py('measure.py', '--model', need('RAC_DWPOSE_MODEL'), '--back'),
                [py('fit_scans.py', '--model', need('RAC_DWPOSE_MODEL'), '--part', part) for part in ('head', 'body')]]
    if step == 'label':
        need('RAC_HUMAN_TEMPLATE')
    if step == 'pieces':
        need('RAC_HUMAN_TEMPLATE')
        return [py('pieces.py', '--prepare'), blend('fuse.py', str(work), str((json.loads(path.read_text(encoding='utf-8')).get('settings') or {}).get('voxel_mm', 1.3))), py('pieces.py'), py('face.py')]
    if step == 'reduce':
        return [blend('reduce.py', str(work)), py('sense.py', '--lines')]
    if step == 'paint':
        mend = [py(k + '.py') for k in ('plain', 'trims') if setting(path, k)]
        return [[py('paint.py', '--only', m) for m in ('Skin', 'Hair', 'Outfit')], *([py('hairline.py')] if setting(path, 'hairline') else []),
                *mend, *([py('paint.py', '--only', 'Outfit', '--surfaces-only')] if mend else []), *model_files(path, blend)]
    if step == 'gaps':
        again = redrawn(path)
        if not (again or production(path)):
            return []
        need('RAC_COMFY_ROOT')
        if again:                                      # half an hour of pictures; what is done to them afterwards is `mend`, minutes
            return [py('redraw.py')]
        return [py('fill_gaps.py'), *(py(k + '.py') for k in ('plain', 'trims') if setting(path, k)), py('paint.py', '--only', 'Outfit', '--surfaces-only'), *model_files(path, blend)]
    if step == 'mend':
        if not redrawn(path):
            return []
        if setting(path, 'again'):
            need('RAC_COMFY_ROOT')
        return [py('redraw.py', '--drawn'), *([py('plain.py')] if setting(path, 'plain') else []), *([py('redraw.py', '--again')] if setting(path, 'again') else []),
                *([py('trims.py')] if setting(path, 'trims') else []), py('redraw.py', '--mended'), py('paint.py', '--only', 'Outfit', '--surfaces-only'), *model_files(path, blend)]
    if step == 'views':
        return [py('make_views.py'), py('sense_drawings.py')]
    if step == 'sense':
        return [py('sense.py')] if json.loads(path.read_text(encoding='utf-8')).get('materials') else []
    if step == 'sheet':
        out = py('sheet.py', str(work / 'character.glb'), str(work / 'scratch/compare.jpg'), *(['--before', before] if before else []))
        return [[out, py('faces.py')]] if json.loads(path.read_text(encoding='utf-8')).get('face') == 'talking' else [out]
    return [py(step + '.py')]


def not_drawn(spec):
    """The sides of the character nobody drew, in words, or ''. A picture model makes those up."""
    drawn = {'front', *spec.get('drawn', [])}
    if 'right' in drawn and 'left' not in drawn:
        drawn.add('left')                               # one side stands for both
    return ' and '.join({'left': 'side', 'back': 'back'}[v] for v in ('left', 'back') if v not in drawn)


def recipe(path):
    """The game review recipe for this character (docs/GAME_REVIEW.md), with what only this build knows filled in."""
    spec, work = json.loads(path.read_text(encoding='utf-8')), path.parent
    height, talking = spec['height_m'] * 100, spec.get('face') == 'talking'
    hold = round(9 * height / 175)                      # cloth is held close to the arm in proportion to the wearer
    name = ''.join(w[:1].upper() + w[1:] for w in re.split(r'[^A-Za-z0-9]+', spec.get('name') or work.name) if w)
    out = {'schema': 'reference-asset-compiler.game-review-recipe.v1', 'name': name if name[:1].isalpha() else 'C' + name, 'version': 'V1',
           'source': 'face/rig/character-face.glb' if talking else 'character.glb', 'height_cm': [round(height * .9), round(height * 1.1)],
           'character_tier': spec.get('tier', 'hero'), 'skin_materials': ['Skin'], 'hair_materials': ['Hair'],
           'bind': {'sleeve_hold_cm': hold, 'upperarm_reach_cm': hold, **({'leg_split_cm': round(7 * height / 175)} if spec.get('apron') else {})},
           'hair_look': {'shading': 'default', 'specular': .12, 'roughness': .8, 'albedo': .65}}
    if not_drawn(spec):
        out['notes'] = f'No drawing of the {not_drawn(spec)}: made up by a picture model.'
    if talking:
        out['face_bones'] = True
        out['teeth_look'] = {'roughness': .7, 'specular': .15, 'albedo': 1.5}     # wetter ones show the sky's blue, darker ones are lost under the lip
    if spec.get('face_points'):                         # no grown person: joints from the drawing, and no human body to check them with
        out.update(drawn_points='points.json', body_fit=False)
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--from', dest='first', choices=STEPS, default=STEPS[0])
    p.add_argument('--until', choices=STEPS, default=STEPS[-1])
    p.add_argument('--before', help='an earlier model of the same character, for the sheet')
    a = p.parse_args()
    path = Path(a.character).resolve()
    redrawn(path), production(path)                    # a misspelt setting stops here, not an hour later
    if trellis(path) and STEPS.index(a.first) <= STEPS.index('scan') <= STEPS.index(a.until) and not trellis2.ready():
        raise SystemExit(trellis2.NOT_HERE)            # said now, not after the pictures are drawn
    for d in ('scratch', 'head', 'body', 'tex'):
        (path.parent / d).mkdir(exist_ok=True)
    made_up = not_drawn(json.loads(path.read_text(encoding='utf-8')))
    if made_up and STEPS.index(a.first) <= STEPS.index('views'):
        print(f'NO DRAWING of the {made_up}. It will be made up, and it is the part most often sent back. If the artist can draw it, stop here, '
              'save it as ref/back.png or ref/left.png and add its name to "drawn" (docs/DRAWN_CHARACTER.md, What to ask the artist for).', flush=True)
    for step in STEPS[STEPS.index(a.first):STEPS.index(a.until) + 1]:
        start = time.time()
        env = dict(os.environ)
        if step not in ('views', 'drafts', 'scan', 'measure', 'gaps', 'mend'):
            env['CUDA_VISIBLE_DEVICES'] = ''           # these never need the card, so they never queue for it
        log = path.parent / f'scratch/{step}.log'
        log.write_text('')
        for c in commands(step, path, a.before):
            if run(c if isinstance(c[0], list) else [c], env, log):
                print(log.read_text(encoding='utf-8', errors='replace')[-2500:])
                raise SystemExit(f'stopped at {step}; the whole log is {log}')
        print(f'{step} {time.time() - start:.0f} s', flush=True)
    to = path.parent / 'game-review.json'
    if a.until == STEPS[-1] and not to.exists():        # an edited one is yours
        to.write_text(json.dumps(recipe(path), indent=1), encoding='utf-8')
        print(f'wrote {to}: the recipe for scripts/run_game_review.ps1')
    if made_up and a.until == STEPS[-1]:
        print(f'The {made_up} of this character was made up, not drawn: say so when you show it.')


if __name__ == '__main__':
    main()
