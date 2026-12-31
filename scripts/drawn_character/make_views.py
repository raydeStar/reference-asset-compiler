"""Side, back and head pictures of a character who only has a front drawing (local Qwen-Image-Edit on ComfyUI).

  python make_views.py <character.json> [--only left back ...] [--seed 42]

The person, their hair and their clothes come from the character file's `person` and `describe`. The picture server is
started here, under the workstation's GPU reservation, and stopped when the pictures are done. Existing pictures are kept:
name one with --only to draw it again (the old one is renamed, never overwritten). A picture that is right but for one thing
is better corrected than redrawn: --fix left "Remove the bow at the back of his waist."
Needs RAC_COMFY_ROOT (a ComfyUI folder with python_embeded and the Qwen-Image-Edit-2511 weights).
"""
import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
PORT = int(os.environ.get('RAC_VIEWS_PORT', 8199))
BASE = f'http://127.0.0.1:{PORT}'
MODELS = {'unet': 'qwen_image_edit_2511_fp8_e4m3fn.safetensors', 'clip': 'qwen_2.5_vl_7b_fp8_scaled.safetensors',
          'vae': 'qwen_image_vae.safetensors'}
FAST = 'Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors'      # optional: 4 steps in place of 20


FLAT = ('red', 'green', 'blue', 'yellow', 'magenta', 'cyan')      # one flat colour for each thing worn, in the file's order


def material_maps(spec, work):
    """The same pictures again as flat colour codes, so each cloth, leather and metal can be given its own surface."""
    worn = list(spec.get('materials') or {})
    if len(worn) > len(FLAT):
        raise SystemExit(f'materials: name at most {len(FLAT)} things worn, the largest first')
    if not worn:
        return {}
    say = '. '.join(f'Paint {k} completely flat pure {FLAT[i]}' for i, k in enumerate(worn))
    text = (f'Turn this picture into a flat colour-coded map with hard edges. {say}. Paint all skin and hair flat pure white. '
            'No shading, no texture, no outlines, no gradients, only solid flat colours. The background is flat black. '
            'Keep every outline, the pose, the size and the position exactly the same.')
    return {f'map-{v}': (v, (1024, 1536), text) for v in ('front', 'left', 'right', 'back') if v != 'right' or spec['describe'].get('right')}


def head_maps(spec):
    """Skin, hair and clothes of the head pictures as flat colours, for a head whose colours do not tell them apart: a
    creature's pink ears, a bald head, hair the colour of skin. Drawn when the character file has `face_points`."""
    if not spec.get('face_points'):
        return {}
    text = ('Turn this picture into a flat colour-coded map with hard edges. Paint all bare skin, with the whole face, the eyes, the nose, the mouth, '
            'the eyebrows, both ears inside and outside, and the neck, completely flat pure red. Paint all hair on the head completely flat pure blue. '
            'Paint all clothes completely flat pure green. No shading, no texture, no outlines, no gradients, only solid flat colours. '
            'The background is flat black. Keep every outline, the pose, the size and the position exactly the same.')
    return {f'map-head-{v}': (f'head-{v}', (1024, 1024), text) for v in ('front', 'left', 'back')}


def prompts(spec):
    who, d = spec['person'], spec['describe']
    same = (f'Keep the same {who}, same hair, same clothes, same colours, same worn fabric texture and stitching, '
            'same painted realistic style, plain light grey background, even flat lighting, no shadows.')
    side = ('Show this same {w} in exact {s} profile side view, nose pointing to the {s} edge of the picture, full body '
            'from head to boots, standing straight, near arm held slightly away at the side, same size in the frame. {t} {k}')
    head = ("Exact left profile of this same {w}'s head, nose pointing to the left edge of the picture, head and neck and "
            'shirt collar, same scale and head height, {h}. {k}')
    out = {
        'back': ('front', (1024, 1536), f'Show this same {who} from directly behind, back view, full body from head to boots, '
                 'same A-pose with arms out and legs apart, same size and position in the frame. '
                 f'{d["back"]} The face is not visible. {same}'),
        'left': ('front', (1024, 1536), side.format(w=who, s='left', t=d['left'], k=same)),
        'head-front': ('head-crop', (1024, 1024), f'Close-up portrait of this same {who} facing exactly straight at the viewer, '
                       f'head and neck and shirt collar, level head, calm expression, all of the hair visible, {d["head"]}. {same}'),
        'head-left': ('head-crop', (1024, 1024), head.format(w=who, h=d['head'], k=same)),
        'head-back': ('head-crop', (1024, 1024), f"The back of this same {who}'s head seen from directly behind, no face visible, "
                      f'head and neck and shirt collar, same scale and head height, {d["head_back"]}. {same}')}
    if d.get('right'):   # only when the two sides differ: a bow, a satchel, a patch
        out['right'] = ('front', (1024, 1536), side.format(w=who, s='right', t=d['right'], k=same))
    return out


def cut_heads(spec, work):
    """The head pictures of every side the artist drew (`drawn`) come from that drawing: a picture model given the chance
    changes the expression and the hair. The head stands in the middle, at the front close-up's scale and height."""
    x0, y0, side = json.loads((work / 'points.json').read_text())['head_box']
    for v in spec.get('drawn', []):
        out = work / 'ref' / f'head-{v}.png'
        if out.exists():
            continue
        small, sharp = Image.open(work / 'ref' / f'{v}.png').convert('RGB'), work / 'scratch' / f'{v}4.png'
        big = Image.open(sharp).convert('RGB') if sharp.exists() else small
        k = big.width / small.width
        if v != 'front':
            a = np.asarray(small).astype(float)[y0:y0 + round(.62 * side)]
            cols = np.flatnonzero((np.linalg.norm(a - a[:4].reshape(-1, 3).mean(0), axis=2) > 25).sum(0) > 4)
            x0 = round((cols[0] + cols[-1] - side) / 2)
        big.crop([round(q * k) for q in (x0, y0, x0 + side, y0 + side)]).resize((1024, 1024), Image.LANCZOS).save(out)
        print(out.name, 'cut from the drawing')


def node(kind, **inputs):
    return {'class_type': kind, 'inputs': inputs}


def fast_name():
    """The 4-step helper as ComfyUI lists it (a path below its loras folder), or None where it is not installed."""
    found = json.load(urllib.request.urlopen(BASE + '/object_info/LoraLoaderModelOnly'))['LoraLoaderModelOnly']['input']['required']['lora_name'][0]
    return next((n for n in found if n.replace('\\', '/').rsplit('/', 1)[-1] == FAST), None)


def draw(root, src, out, text, size, seed, steps, fast=None, free=None):
    """One picture from one or more others (`src`, a path or a list of them: "picture 1", "picture 2" in the text). `fast`: fast_name().

    `free`: a picture as large as picture 1, white where it may be drawn anew. All else stays as picture 1 has it, so nothing can turn or
    move. `size` is then picture 1's."""
    g = {'u': node('UNETLoader', unet_name=MODELS['unet'], weight_dtype='default'),
         'c': node('CLIPLoader', clip_name=MODELS['clip'], type='qwen_image'), 'v': node('VAELoader', vae_name=MODELS['vae']),
         's': node('ModelSamplingAuraFlow', model=['f' if fast else 'u', 0], shift=3.1),
         'n': node('CFGNorm', model=['s', 0], strength=1.0), 'e': node('EmptySD3LatentImage', width=size[0], height=size[1], batch_size=1)}
    if fast:
        g['f'] = node('LoraLoaderModelOnly', model=['u', 0], lora_name=fast, strength_model=1.0)
    images = {}
    for i, one in enumerate(src if isinstance(src, (list, tuple)) else [src]):
        name = uuid.uuid4().hex[:8] + '.png'
        Image.open(one).convert('RGB').save(root / 'in' / name)
        g[f'i{i}'] = node('LoadImage', image=name)
        images[f'image{i + 1}'] = [f'i{i}', 0]
    for k, t in (('p', text), ('q', '')):
        g[k] = node('TextEncodeQwenImageEditPlus', clip=['c', 0], vae=['v', 0], prompt=t, **images)
        g[k + 'r'] = node('FluxKontextMultiReferenceLatentMethod', conditioning=[k, 0], reference_latents_method='index_timestep_zero')
    if free:
        name = uuid.uuid4().hex[:8] + '.png'
        Image.open(free).convert('RGB').save(root / 'in' / name)
        g['m'] = node('LoadImageMask', image=name, channel='red')
        g['b'] = node('VAEEncode', pixels=['i0', 0], vae=['v', 0])
        g['e'] = node('SetLatentNoiseMask', samples=['b', 0], mask=['m', 0])
    g['k'] = node('KSampler', model=['n', 0], positive=['pr', 0], negative=['qr', 0], latent_image=['e', 0], seed=seed, steps=4 if fast else steps,
                  cfg=1.0 if fast else 4.0, sampler_name='euler', scheduler='simple', denoise=1.0)
    g['d'] = node('VAEDecode', samples=['k', 0], vae=['v', 0])
    g['o'] = node('SaveImage', images=['d', 0], filename_prefix='v')
    req = urllib.request.Request(BASE + '/prompt', json.dumps({'prompt': g}).encode(), {'Content-Type': 'application/json'})
    try:
        pid = json.load(urllib.request.urlopen(req))['prompt_id']
    except urllib.error.HTTPError as e:
        raise SystemExit(e.read().decode()[:2000])
    start = time.time()
    while time.time() - start < 1200:
        h = json.load(urllib.request.urlopen(f'{BASE}/history/{pid}')).get(pid)
        if h:
            if h['status']['status_str'] != 'success':
                raise SystemExit(json.dumps(h['status'])[-1500:])
            Image.open(root / 'out' / h['outputs']['o']['images'][0]['filename']).convert('RGB').save(out)
            print(out.name, round(time.time() - start), 's', flush=True)
            return
        time.sleep(1)
    raise SystemExit(f'{out.name}: no picture after 20 minutes')


@contextlib.contextmanager
def server(work):
    """The picture server, for as long as the `with` lasts; gives the folder draw() works in. Hold the GPU reservation first."""
    comfy = Path(os.environ['RAC_COMFY_ROOT'])
    root = Path(work) / 'views-server'
    for n in ('in', 'out', 'temp', 'user'):
        (root / n).mkdir(parents=True, exist_ok=True)
    with open(root / 'server.log', 'w') as log:
        proc = subprocess.Popen(
            [str(comfy / 'python_embeded/python.exe'), '-s', str(comfy / 'ComfyUI/main.py'), '--port', str(PORT), '--listen', '127.0.0.1',
             '--disable-all-custom-nodes', '--disable-auto-launch', '--preview-method', 'none', '--reserve-vram', '2',
             '--input-directory', str(root / 'in'), '--output-directory', str(root / 'out'), '--temp-directory', str(root / 'temp'),
             '--user-directory', str(root / 'user')], cwd=comfy, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(180):
                if proc.poll() is not None:
                    raise SystemExit(f'the picture server stopped; see {root / "server.log"}')
                try:
                    urllib.request.urlopen(BASE + '/system_stats', timeout=2)
                    break
                except OSError:
                    time.sleep(1)
            else:
                raise SystemExit('the picture server did not start in 3 minutes')
            yield root
        finally:
            proc.terminate()
            proc.wait(30)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--only', nargs='+')
    p.add_argument('--fix', nargs=2, metavar=('PICTURE', 'CHANGE'), help='change one thing in a finished picture')
    p.add_argument('--seed', type=int, default=42)
    p.add_argument('--steps', type=int, default=20)
    p.add_argument('--quick', action='store_true', help='4 steps, 11 s a picture, with the Lightning helper: to try out words, not to build from')
    p.add_argument('--holding-gpu', action='store_true', help=argparse.SUPPRESS)
    a = p.parse_args()
    path = Path(a.character).resolve()
    spec, work = json.loads(path.read_text(encoding='utf-8')), path.parent
    if spec.get('drawn') and (work / 'points.json').exists():
        cut_heads(spec, work)
    todo = {k: v for k, v in {**prompts(spec), **material_maps(spec, work), **head_maps(spec)}.items() if (k in a.only if a.only else not (work / 'ref' / f'{k}.png').exists())}
    if a.fix:
        name, change = a.fix
        src = work / 'ref' / f'{name}.png'
        todo = {name: (name, Image.open(src).size, f'{change} Keep everything else in the picture exactly the same: the same '
                       f"{spec['person']}, pose, position, size, colours and plain grey background.")}
    if a.only and set(a.only) - set(todo):
        raise SystemExit(f'no such picture: {sorted(set(a.only) - set(todo))} (right needs describe.right)')
    if not todo:
        print('every picture is already there')
        return
    if not a.holding_gpu:   # queue for the card first, so nothing else is squeezed out
        sys.exit(subprocess.call([sys.executable, str(HERE.parents[1] / 'src/reference_asset_compiler/gpu_reservation.py'), '18000',
                                  sys.executable, *sys.argv, '--holding-gpu']))
    with server(work) as root:
        fast = fast_name() if a.quick else None
        if a.quick and not fast:
            raise SystemExit(f'--quick needs {FAST} in the loras folder of ComfyUI')
        for k, (src, size, text) in todo.items():
            out = start = work / 'ref' / f'{k}.png'
            if out.exists():
                n = 1
                while out.with_name(f'{k}-old{n}.png').exists():
                    n += 1
                start = out.rename(out.with_name(f'{k}-old{n}.png'))
            draw(root, start if src == k else work / 'ref' / f'{src}.png', out, text, size, a.seed, a.steps, fast)


if __name__ == '__main__':
    main()
