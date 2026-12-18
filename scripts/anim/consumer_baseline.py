# SPDX-License-Identifier: MIT
"""One cleared clip through every consumer, compared after reload.

  sandbox --output <dir>
      Writes a content-only Unreal project marked as a RAC sandbox. It has no game
      code and is never a game project.

  run --library L.glb --license License.txt --clips A,B --fps 30 --events events.json
      --blender blender.exe --unreal-cmd UnrealEditor-Cmd.exe --sandbox <project.uproject>
      --output <fresh dir> [--contact grip,release] [--cancel 0.5,0.8]
      [--turn Roll_RM:90:0.4]

The run binds the library character as a native authority, exports the packet
through the existing RAC route (animation_pipeline.py inspect + export, which
reopens GLB and FBX in Blender), traces the reopened files, imports the FBX into
the sandbox and traces it from a second, fresh Unreal process. It then compares
every trace with the native one and replays the reloaded events and root travel
through the labelled dispatch and turn simulations. Every step keeps its log;
nothing is retried. Unreal runs headless with -nullrhi: no rendering, no cook.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from reference_asset_compiler.motion_trace import compare_dispatch, compare_traces, simulate_turn  # noqa: E402

SANDBOX_SCHEMA = 'reference-asset-compiler.ue-sandbox.v1'


def binding(path):
    path = Path(path).resolve()
    return {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}


def sandbox(output):
    out = Path(output).resolve()
    out.mkdir(parents=True, exist_ok=False)
    (out / 'RACTraceSandbox.uproject').write_text(json.dumps({
        'FileVersion': 3, 'Category': '', 'Description': 'Isolated RAC trace sandbox. Content only; no game code.',
        'Plugins': [{'Name': 'PythonScriptPlugin', 'Enabled': True},
                    {'Name': 'EditorScriptingUtilities', 'Enabled': True}]}, indent=2))
    (out / 'rac-sandbox.json').write_text(json.dumps({'schema': SANDBOX_SCHEMA,
                                                       'purpose': 'isolated trace sandbox; never a game project'}))
    return out / 'RACTraceSandbox.uproject'


def step(log, command, env=None, timeout=1800):
    started = time.monotonic()
    with Path(log).open('x', encoding='utf-8') as stream:
        try:
            code = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, cwd=ROOT, env=env,
                                  timeout=timeout, stdin=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            code = -1
            stream.write(f'\nOwned process exceeded {timeout} s.\n')
    record = {'command': [str(c) for c in command], 'exit_code': code,
              'seconds': round(time.monotonic() - started, 3), 'log': str(log)}
    if code:
        raise RuntimeError(f'step failed ({code}); retained {log}; no automatic retry')
    return record


def unreal(args, mode, out, folder, fbx=None, packet=None):
    project = Path(args.sandbox).resolve()
    marker = project.parent / 'rac-sandbox.json'
    if not marker.is_file() or json.loads(marker.read_text()).get('schema') != SANDBOX_SCHEMA:
        raise ValueError('Unreal steps run only in a marked RAC sandbox project')
    env = dict(os.environ, RAC_TRACE_MODE=mode, RAC_TRACE_PACKET=str(packet), RAC_TRACE_FOLDER=folder,
               RAC_TRACE_OUTPUT=str(out))
    if fbx:
        env['RAC_TRACE_FBX'] = str(fbx)
    command = [args.unreal_cmd, str(project), '-run=pythonscript',
               '-script=' + str(ROOT / 'scripts/ue5/trace_reloaded_clips.py'),
               '-unattended', '-nullrhi', '-nosplash', '-nopause', '-nosound', '-stdout', '-FullStdOutLogOutput']
    record = step(Path(out).with_suffix('.log'), command, env)
    if not Path(out).is_file():
        raise RuntimeError(f'Unreal {mode} wrote nothing; see {Path(out).with_suffix(".log")}')
    return record


def run(args):
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=False)
    blender = [args.blender, '-b', '--factory-startup', '--python-exit-code', '1', '--python',
               str(ROOT / 'scripts/blender/library_motion_trace.py'), '--']
    receipt = {'schema': 'reference-asset-compiler.consumer-baseline.v1', 'steps': {}, 'error': None,
               'library': binding(args.library), 'license': binding(args.license), 'clips': args.clips.split(','),
               'events': binding(args.events), 'human_approved': False, 'gameplay_tested': False,
               'cooked': False}
    try:
        receipt['steps']['native'] = step(out / 'native.log', [*blender, 'native', '--library', args.library,
            '--clips', args.clips, '--fps', str(args.fps), '--events', args.events, '--out', out / 'native'])
        recipe = {'schema': 'reference-asset-compiler.animation-recipe.v1', 'asset': args.asset,
                  'packet': binding(out / 'native/clips.json'), 'character': binding(out / 'native/native.blend'),
                  'coordinates': {'units': 'cm', 'up': 'Z', 'rotation': 'xyzw', 'space': 'UE-local'},
                  'pose_intent': 'Baseline only: preserve the library clips exactly as authored; no edit, no artistic claim.',
                  'provider': {'kind': 'licensed-library', 'dependencies_complete': True, 'components': [
                      {'name': 'library', 'role': 'motion', 'license': args.license_id,
                       'artifact': binding(args.library), 'license_evidence': binding(args.license)},
                      {'name': 'library_motion_trace.py', 'role': 'code', 'license': 'MIT',
                       'artifact': binding(ROOT / 'scripts/blender/library_motion_trace.py'),
                       'license_evidence': binding(ROOT / 'LICENSE')}]},
                  'mapping': [], 'skeleton': None, 'operations': [],
                  'benchmark': {name: {'contacts': []} for name in args.clips.split(',')},
                  'review': {'status': 'pending', 'gameplay_tested': False}}
        (out / 'recipe.json').write_text(json.dumps(recipe, indent=1), encoding='utf-8')
        pipeline = [sys.executable, str(ROOT / 'scripts/anim/animation_pipeline.py')]
        receipt['steps']['inspect'] = step(out / 'inspect.out', [*pipeline, 'inspect', out / 'recipe.json',
            '--blender', args.blender, '--output', out / 'inspect'])
        receipt['steps']['export'] = step(out / 'export.out', [*pipeline, 'export', out / 'inspect/recipe.json',
            '--blender', args.blender, '--output', out / 'export', '--clips', args.clips])
        for fmt in ('glb', 'fbx'):
            receipt['steps'][f'trace_{fmt}'] = step(out / f'trace-{fmt}.log', [*blender, 'trace', '--source',
                out / f'export/animated.{fmt}', '--clips', args.clips, '--fps', str(args.fps),
                '--consumer', f'blender-reopened-{fmt}', '--out', out / f'trace-reopened-{fmt}.json'])
        folder = 'Trace_' + ''.join(c if c.isalnum() else '_' for c in out.name)
        packet = out / 'native/clips.json'
        receipt['steps']['unreal_import'] = unreal(args, 'import', out / 'ue-import.json', folder,
                                                   out / 'export/animated.fbx', packet)
        receipt['steps']['unreal_reload_trace'] = unreal(args, 'trace', out / 'trace-unreal-reloaded.json',
                                                         folder, packet=packet)
        native = json.loads((out / 'native/trace-native.json').read_text(encoding='utf-8'))
        others = [json.loads((out / name).read_text(encoding='utf-8')) for name in
                  ('trace-reopened-glb.json', 'trace-reopened-fbx.json', 'trace-unreal-reloaded.json')]
        bones = json.loads(packet.read_text(encoding='utf-8'))['bones']
        comparison = compare_traces(native, others, args.threshold_mm, bones)
        (out / 'comparison.json').write_text(json.dumps(comparison, indent=1), encoding='utf-8')
        engine = others[-1]
        simulations = {'scope': 'simulation', 'dispatch': {}, 'turns': []}
        contact = tuple(args.contact.split(',')) if args.contact else None
        cancels = [float(v) for v in args.cancel.split(',')] if args.cancel else []
        for name, clip in native['clips'].items():
            if clip['events']:
                simulations['dispatch'][name] = compare_dispatch(
                    clip['events'], engine['clips'][name]['events'], clip['duration_s'], contact, (30, 60, 120),
                    cancels if contact and set(contact) <= {e['name'] for e in clip['events']} else ())
        for spec in args.turn or []:
            name, degrees, at = spec.split(':')
            got = engine['clips'][name]
            if 'root_motion_extracted_source' not in got:
                raise ValueError(f'{name} has no root-motion extraction trace')
            consumer = {'samples': got['samples']['source'], 'extracted': got['root_motion_extracted_source']}
            simulations['turns'].append({'clip': name,
                'authored': simulate_turn(native['clips'][name]['samples']['source'], None, float(degrees), float(at)),
                'unreal_reloaded': simulate_turn(native['clips'][name]['samples']['source'], consumer,
                                                 float(degrees), float(at))})
        (out / 'simulations.json').write_text(json.dumps(simulations, indent=1), encoding='utf-8')
        receipt['comparison'] = binding(out / 'comparison.json')
        receipt['simulations'] = binding(out / 'simulations.json')
        receipt['findings'] = {k: v['findings'] for k, v in comparison['consumers'].items()}
    except Exception as error:
        receipt['error'] = str(error)
        raise
    finally:
        (out / 'baseline.json').write_text(json.dumps(receipt, indent=1), encoding='utf-8')
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='operation', required=True)
    s = sub.add_parser('sandbox')
    s.add_argument('--output', type=Path, required=True)
    r = sub.add_parser('run')
    for name in ('library', 'license', 'events', 'output', 'sandbox'):
        r.add_argument('--' + name, type=Path, required=True)
    r.add_argument('--license-id', default='CC0-1.0')
    r.add_argument('--asset', default='Cleared library character')
    r.add_argument('--clips', required=True)
    r.add_argument('--fps', type=int, required=True)
    r.add_argument('--blender', required=True)
    r.add_argument('--unreal-cmd', required=True)
    r.add_argument('--threshold-mm', type=float, default=1.0)
    r.add_argument('--contact', help='opening,closing event names of one contact')
    r.add_argument('--cancel', help='comma-separated cancellation times in seconds')
    r.add_argument('--turn', action='append', help='CLIP:DEGREES:AT_SECONDS for a root-motion clip')
    args = p.parse_args()
    if args.operation == 'sandbox':
        print(sandbox(args.output))
        return
    receipt = run(args)
    print(json.dumps({k: receipt[k] for k in ('error', 'findings')}, indent=1))
    print('CONSUMER_BASELINE_COMPLETE')


if __name__ == '__main__':
    main()
