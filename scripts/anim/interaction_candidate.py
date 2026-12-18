# SPDX-License-Identifier: MIT
"""The interaction-candidate stage: one held contact, exported, reopened and receipted.

    rac run-stage interaction-candidate --source request.json --output candidate.glb
        --report receipt.json --blender <blender.exe>

The request (reference-asset-compiler.interaction-request.v1) binds an inspected
animation recipe by hash and names one clip, one effector chain and contact point,
an anchor with its calibration, the events that open and close the contact and the
clip's place in the shot. The stage writes the baseline clip and the candidate
through the existing RAC export route (GLB and FBX, each reopened and compared with
the packet at every source frame), compares the two exported models so the mesh and
bind data are shown unchanged, hands the caller the candidate GLB and writes the
receipt. Everything else stays in a fresh attempt directory beside the output.

A refusal prints "[INTERACTION] FAILED: <reason>", writes no candidate and exits 1.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from reference_asset_compiler.animation_interaction import (  # noqa: E402
    OPERATION, RECEIPT_SCHEMA, InteractionRefused, contact_report, derive_interaction, validate_request)
from reference_asset_compiler.animation_workflow import (  # noqa: E402
    binding, bound_path, compare_models, load_recipe, skeleton_source, toolchain)
from reference_asset_compiler.glb_rest_pose import skeleton_identity  # noqa: E402
from reference_asset_compiler.io import read_json, write_retained_json  # noqa: E402

CONTRACT_VERSION = 1


def attempt_beside(output: Path) -> Path:
    for number in range(1, 1000):
        attempt = output.parent / f'{output.stem}-interaction-attempt{number:03d}'
        if not attempt.exists():
            return attempt
    raise InteractionRefused('there are already 999 interaction attempts beside this output')


def export(recipe: Path, packet: Path, clip: str, blender: str, destination: Path) -> dict:
    command = [sys.executable, str(ROOT / 'scripts/anim/animation_pipeline.py'), 'export', str(recipe),
               '--packet', str(packet), '--blender', blender, '--output', str(destination), '--clips', clip]
    result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=1800,
                            stdin=subprocess.DEVNULL, cwd=ROOT)
    receipt_path = destination / 'receipt.json'
    receipt = read_json(receipt_path) if receipt_path.is_file() else {}
    if result.returncode or not receipt.get('technical_passed'):
        raise InteractionRefused(f'the {destination.name} export did not reopen within tolerance: '
                                 f"{receipt.get('error') or (result.stderr or '').strip()[-300:]}")
    return receipt


def reopened_contact(path: Path, request: dict, record: dict, fps: int, blender: str, out: Path) -> dict:
    """Reopen an exported file in Blender, follow the contact point, and measure it against the anchor."""
    effector = request['effector']
    point = 'contact={0}:{1}'.format(effector['chain'][-1], ','.join(repr(float(v)) for v in effector['offset_cm']))
    command = [blender, '-b', '--factory-startup', '--python-exit-code', '1', '--python',
               str(ROOT / 'scripts/blender/library_motion_trace.py'), '--', 'trace', '--source', str(path),
               '--clips', request['clip'], '--fps', str(fps), '--consumer', 'reopened-' + path.suffix[1:],
               '--out', str(out), '--point', point]
    with out.with_suffix('.log').open('x', encoding='utf-8') as log:
        code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=900,
                              stdin=subprocess.DEVNULL, cwd=ROOT).returncode
    if code or not out.is_file():
        raise InteractionRefused(f'reopening {path.name} to measure the contact failed; see {out.with_suffix(".log")}')
    trace = read_json(out)
    anchor = record['anchor']['position_cm']
    measured = {}
    for rate in ('source', '60', '120'):
        samples = trace['clips'][request['clip']]['samples'][rate]
        measured[rate] = contact_report(samples['times_s'], samples['points_cm']['contact'], request, anchor,
                                        record['contact']['interval_s'])
    worst = max(measured.values(), key=lambda m: (m['tangential_drift_mm'], m['penetration_mm']))
    return {'trace': binding(out), 'by_rate': measured, 'tangential_drift_mm': worst['tangential_drift_mm'],
            'penetration_mm': max(m['penetration_mm'] for m in measured.values()),
            'passed': all(m['passed'] for m in measured.values()),
            'scope': 'contact point followed in the reopened file by Blender at source, 60 and 120 Hz'}


def kept_skeleton(exported: dict[str, Path], source: Path) -> dict:
    """Each exported GLB must carry the source GLB's skeleton exactly and animate only its joints.

    A consumer binds a clip to an object by its bones and identifies the skeleton
    exactly; a clip that keys the armature node or drifts in its rest pose is refused
    there, so it is refused here first.
    """
    checked = {}
    for label, path in exported.items():
        identity = skeleton_identity(path, source)
        if not identity['equal']:
            raise InteractionRefused(f'the {label} GLB does not keep the source skeleton: '
                                     + '; '.join(identity['problems']))
        checked[label] = identity
    return checked


def contact_passed(record: dict, reopened: dict) -> bool:
    """The candidate holds only if the packet and every reopened file hold the contact."""
    return bool(record['candidate_contact']['passed'] and reopened
                and all(r['passed'] for r in reopened.values()))


def run(source: Path, output: Path, report: Path, blender: str) -> dict:
    started = time.monotonic()
    request = validate_request(read_json(source))
    recipe_path = bound_path(request['recipe'], source.parent)
    recipe, packet, skeleton = load_recipe(recipe_path)
    if skeleton is None:
        raise InteractionRefused('the recipe has no inspected skeleton; run animation_pipeline.py inspect first')
    baseline, candidate, record = derive_interaction(packet, skeleton, request)
    if skeleton_source(recipe, packet, recipe_path.parent) is None:
        raise InteractionRefused('the recipe does not bind the GLB its skeleton was imported from, '
                                 'so the candidate could not show it keeps that skeleton')
    if output.exists() or report.exists():
        raise InteractionRefused('choose a fresh output and report; earlier candidates are immutable')
    attempt = attempt_beside(output)
    attempt.mkdir(parents=True)
    try:
        return finish(source, output, report, blender, request, recipe_path, recipe, packet,
                      baseline, candidate, record, attempt, started)
    except Exception as error:
        # A failed attempt keeps what it wrote and says why, beside the output.
        write_retained_json(attempt / 'failure.json', {'schema': RECEIPT_SCHEMA, 'operation': OPERATION,
                                                       'request_id': request['request_id'], 'error': str(error)})
        raise


def finish(source, output, report, blender, request, recipe_path, recipe, packet, baseline, candidate, record,
           attempt, started):
    clip = request['clip']
    for label, value in (('baseline', baseline), ('candidate', candidate)):
        (attempt / label).mkdir()
        value['provenance']['interaction'] = {'request': binding(source), 'operation': OPERATION,
                                              'contract_version': CONTRACT_VERSION, 'role': label,
                                              'human_approved': False}
        write_retained_json(attempt / label / 'clips.json', value)
    exports = {label: export(recipe_path, attempt / label / 'clips.json', clip, blender, attempt / f'{label}-export')
               for label in ('baseline', 'candidate')}
    source_glb = skeleton_source(recipe, packet, recipe_path.parent)
    skeletons = kept_skeleton({label: attempt / f'{label}-export/animated.glb' for label in ('baseline', 'candidate')},
                              source_glb)
    fps = packet['clips'][clip]['fps']
    reopened = {fmt: reopened_contact(attempt / f'candidate-export/animated.{fmt}', request, record, fps, blender,
                                      attempt / f'candidate-reopened-{fmt}.trace.json') for fmt in ('glb', 'fbx')}
    models = compare_models(attempt / 'baseline-export/animated.glb', attempt / 'candidate-export/animated.glb',
                            attempt / 'model-comparison.json')
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(attempt / 'candidate-export/animated.glb', output)
    receipt = {
        'schema': RECEIPT_SCHEMA, 'operation': OPERATION, 'contract_version': CONTRACT_VERSION,
        'request_id': request['request_id'], 'request': binding(source), 'recipe': binding(recipe_path),
        'packet': recipe['packet'], 'character': recipe['character'], 'skeleton': recipe['skeleton'],
        'skeleton_bones': len(packet['bones']),
        'units': {'packet': 'UE-local centimetres, Z up, quaternions xyzw',
                  'glb': 'glTF: metres, +Y up; converted once by the export route',
                  'fbx': 'Blender FBX export, -Z forward, Y up, scale applied'},
        'motion': {'clip': clip, 'source_fps': fps, 'frames': packet['clips'][clip]['frames'],
                   'root_policy': 'in place: the actor is stationary in version 1', 'retimed': False,
                   'interpolation': 'linear translation and spherical rotation between source frames'},
        **record,
        'exports': {label: {'glb': binding(attempt / f'{label}-export/animated.glb'),
                            'fbx': binding(attempt / f'{label}-export/animated.fbx'),
                            'blend': binding(attempt / f'{label}-export/animated.blend'),
                            'glb_roundtrip': exports[label]['glb_roundtrip'][clip],
                            'fbx_roundtrip': exports[label]['fbx_roundtrip'][clip],
                            'native_fingerprint_unchanged': exports[label]['native_fingerprint_before']
                            == exports[label]['native_fingerprint_after']}
                    for label in ('baseline', 'candidate')},
        'reopened_contact': reopened,
        'skeleton_identity': {'source': binding(source_glb),
                              'fingerprint': skeletons['candidate']['source_fingerprint'],
                              'equal': all(s['equal'] for s in skeletons.values()),
                              'animated_non_joints': sorted({n for s in skeletons.values()
                                                             for n in s['animated_non_joints']}),
                              'rest_restored': {label: exports[label].get('glb_rest_pose') for label in skeletons},
                              'scope': skeletons['candidate']['scope']},
        'model_comparison': {'model_preserved': models['model_preserved'],
                             'baseline_model_fingerprint': models['baseline_model_fingerprint'],
                             'candidate_model_fingerprint': models['candidate_model_fingerprint'],
                             'scope': models['scope']},
        'output': binding(output), 'attempt_directory': str(attempt), 'toolchain': toolchain(),
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'contact_passed': contact_passed(record, reopened),
        'human_approved': False, 'production_ready': False, 'gameplay_tested': False}
    write_retained_json(report, receipt)
    write_retained_json(attempt / 'receipt.json', receipt)
    return receipt


def main(argv=None):
    argv = sys.argv[sys.argv.index('--') + 1:] if argv is None and '--' in sys.argv else (argv or sys.argv[1:])
    if len(argv) < 3:
        print('[INTERACTION] FAILED: expected SOURCE OUTPUT REPORT [--blender PATH]')
        return 2
    source, output, report = (Path(a).resolve() for a in argv[:3])
    rest = argv[3:]
    blender = rest[rest.index('--blender') + 1] if '--blender' in rest else None
    try:
        if not blender:
            raise InteractionRefused('this stage needs Blender to export and reopen the candidate')
        receipt = run(source, output, report, blender)
    except InteractionRefused as refused:
        print(f'[INTERACTION] FAILED: {refused}')
        return 1
    except (ValueError, OSError, KeyError) as error:
        print(f'[INTERACTION] FAILED: {error}')
        return 1
    print(json.dumps({'contact_passed': receipt['contact_passed'],
                      'model_preserved': receipt['model_comparison']['model_preserved']}))
    print('INTERACTION_CANDIDATE_COMPLETE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
