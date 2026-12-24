"""Two Hunyuan3D multiview scans of the character: the whole body, and the head from its close-ups.

  python scan.py <character.json> [--part head|body]

Writes the hash-bound request beside the pictures it used and runs scripts/run_hy3d_geometry.ps1 (needs RAC_LEGACY_ROOT, and
about 10 GB on the card, taken through the workstation's GPU reservation). Each run is a new candidates/<part>-attemptNNN;
an earlier one is never touched. The newest finished one is read into <part>/raw.npz.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))
from rac_env import find_blender  # noqa: E402

PICTURES = {'body': {'front': 'front', 'left': 'left', 'back': 'back'},
            'head': {'front': 'head-front', 'left': 'head-left', 'back': 'head-back'}}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def dump(p, d):
    p.write_text(json.dumps(d, indent=1), encoding='utf-8')
    return {'path': str(p), 'sha256': sha(p)}


def asset(spec):
    return f"{spec['id']}-{spec['name']}".lower().replace('.', '-').replace(' ', '-')


def checkout(work):
    """The compiler checkout whose work/ folder holds this character: the launcher refuses any other place."""
    for d in work.parents:
        if d.name == 'work' and (d.parent / 'scripts/run_hy3d_geometry.ps1').exists():
            return d.parent
    raise SystemExit(f"put the character's folder inside {REPO / 'work'}; the scan launcher works only there")


def intake(spec, work):
    front = work / 'ref/front.png'
    d = {'schema_version': 1, 'asset_id': asset(spec), 'asset_slug': asset(spec), 'asset_kind': 'humanoid', 'articulation': 'required',
         'skeleton_profile': 'ue5_manny',
         'source': {'primary_view': 'front', 'path': 'ref/front.png', 'sha256': sha(front), 'original_filename': front.name},
         'budgets': {'maximum_vertices': 45000, 'maximum_triangles': 80000}}
    dump(work / 'intake.json', d)


def request(spec, work, part):
    n = 1
    while (work / f'candidates/{part}-attempt{n:03d}').exists():
        n += 1
    folder = work / f'scan/{part}/{n:03d}'
    folder.mkdir(parents=True, exist_ok=True)
    views = []
    for view, name in PICTURES[part].items():
        shutil.copyfile(work / f'ref/{name}.png', folder / f'{view}.png')
        views.append({'view': view, 'path': str(folder / f'{view}.png'), 'sha256': sha(folder / f'{view}.png')})
    front = work / 'ref/front.png'
    report = dump(folder / 'derivation-report.json', {
        'source': str(front), 'source_sha256': sha(front), 'generator': 'Qwen-Image-Edit-2511 fp8, scripts/drawn_character/make_views.py',
        'views': [{'view': v['view'], 'output': v['path'], 'sha256': v['sha256']} for v in views], 'human_visual_review': False})
    dump(folder / 'request.json', {
        'schema': 'reference-asset-compiler.hy3d-geometry-request.v1', 'mode': 'multiview', 'asset_id': asset(spec), 'workspace': str(work),
        'source_authority': {'path': str(front), 'sha256': sha(front)}, 'derivation_report': report, 'inputs': views,
        'parameters': {'seed': spec.get('scan_seed', 42), 'steps': 40, 'octree_resolution': 512, 'chunks': 20000},
        'output_directory': str(work / f'candidates/{part}-attempt{n:03d}')})
    return folder, work / f'candidates/{part}-attempt{n:03d}'


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('character')
    p.add_argument('--part', choices=PICTURES)
    a = p.parse_args()
    path = Path(a.character).resolve()
    spec, work = json.loads(path.read_text(encoding='utf-8')), path.parent
    if not os.environ.get('RAC_LEGACY_ROOT'):
        raise SystemExit('set RAC_LEGACY_ROOT to the studio tree with the Hunyuan3D environment')
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    env.pop('CUDA_VISIBLE_DEVICES', None)
    repo = checkout(work)
    intake(spec, work)
    (work / 'candidates').mkdir(exist_ok=True)
    for part in [a.part] if a.part else PICTURES:
        folder, out = request(spec, work, part)
        with open(folder / 'run.log', 'w', encoding='utf-8') as log:
            code = subprocess.call([sys.executable, str(REPO / 'src/reference_asset_compiler/gpu_reservation.py'), '10000',
                                    shutil.which('pwsh') or 'powershell', '-NoProfile', '-File', str(repo / 'scripts/run_hy3d_geometry.ps1'),
                                    '-Request', str(folder / 'request.json')], cwd=repo, env=env, stdout=log, stderr=subprocess.STDOUT)
        if code or not (out / 'candidate.glb').exists():
            raise SystemExit(f'the {part} scan did not finish (exit {code}); see {folder / "run.log"}')
        (work / part).mkdir(exist_ok=True)
        subprocess.run([str(find_blender()), '-b', '--factory-startup', '--python', str(HERE / 'export_scan.py'), '--', str(out / 'candidate.glb'),
                        str(work / part / 'raw.npz')], check=True, stdout=subprocess.DEVNULL)
        print(part, 'scanned:', out.name, flush=True)


if __name__ == '__main__':
    main()
