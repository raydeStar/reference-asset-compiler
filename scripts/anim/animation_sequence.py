# SPDX-License-Identifier: MIT
"""The animation-sequence stage: one continuous clip from an ordered plan of spans.

    rac run-stage animation-sequence --source request.json --output recipe.json
        --report receipt.json --blender <blender.exe>

The request (reference-asset-compiler.animation-sequence-request.v1) binds an
inspected animation recipe by hash and lists the spans of the plan: clip, source
frames, start on the output timeline and blend. The stage checks the plan against
the recipe, assembles the clip, measures every transition and refuses one beyond
its tolerances, all before Blender starts. It then writes the assembled packet and a
new inspected animation-recipe.v1 that binds it (so interaction-candidate can hold a
contact on the assembled clip with clip_start_frame 0), exports the clip through the
existing export route (GLB and FBX, each reopened and compared with the packet at
every frame), checks that the exported GLB keeps the library skeleton exactly, copies
the recipe to the output path and writes the receipt. Everything else stays in a
fresh attempt directory beside the output.

A refusal prints "[SEQUENCE] FAILED: <reason>", writes no recipe and exits 1.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from reference_asset_compiler.animation_sequence import (  # noqa: E402
    OPERATION, RECEIPT_SCHEMA, SequenceRefused, assemble, refuse_failed, validate_request)
from reference_asset_compiler.animation_workflow import (  # noqa: E402
    binding, bound_path, load_recipe, skeleton_source, toolchain)
from reference_asset_compiler.glb_rest_pose import skeleton_identity  # noqa: E402
from reference_asset_compiler.io import read_json, write_retained_json  # noqa: E402

CONTRACT_VERSION = 1
ASSEMBLER = ROOT / 'src/reference_asset_compiler/animation_sequence.py'


def attempt_beside(output: Path) -> Path:
    for number in range(1, 1000):
        attempt = output.parent / f'{output.stem}-sequence-attempt{number:03d}'
        if not attempt.exists():
            return attempt
    raise SequenceRefused('there are already 999 sequence attempts beside this output')


def load(request: dict, base: Path):
    """The inspected recipe the request binds, every hash checked, and the library GLB its skeleton came from."""
    try:
        recipe_path = bound_path(request['recipe'], base)
    except FileNotFoundError as error:
        raise SequenceRefused(f"recipe does not exist: {request['recipe']['path']}") from error
    recipe, packet, skeleton = load_recipe(recipe_path)
    if skeleton is None:
        raise SequenceRefused('the recipe has no inspected skeleton; ask animation-recipe for an inspected one')
    source_glb = skeleton_source(recipe, packet, recipe_path.parent)
    if source_glb is None:
        raise SequenceRefused('the recipe does not bind the GLB its skeleton was imported from, so the assembled '
                              'clip could not show it keeps that skeleton')
    return recipe_path, recipe, packet, skeleton, source_glb


def sequence_recipe(recipe: dict, recipe_path: Path, packet_path: Path, request: dict, source: Path,
                    record: dict) -> dict:
    """An inspected animation-recipe.v1 binding the assembled packet, on the same character and skeleton."""
    base = recipe_path.parent
    result = copy.deepcopy(recipe)
    result.pop('configuration', None)
    result['packet'] = binding(packet_path)
    result['character'] = binding(bound_path(recipe['character'], base))
    result['skeleton'] = binding(bound_path(recipe['skeleton'], base))
    result['mapping'] = [binding(bound_path(r, base)) for r in recipe.get('mapping', [])]
    for component in result['provider']['components']:
        for key in ('artifact', 'license_evidence'):
            component[key] = binding(bound_path(component[key], base))
    result['provider']['components'].append(
        {'name': ASSEMBLER.name, 'role': 'code', 'license': 'MIT', 'artifact': binding(ASSEMBLER),
         'license_evidence': binding(ROOT / 'LICENSE')})
    spans = ', '.join(f"{s['action']} ({s['clip']} {s['start_frame']}-{s['end_frame']})" for s in record['spans'])
    result['pose_intent'] = (f"Assembled from {len(record['spans'])} spans of the bound library, as planned: {spans}. "
                             'Outside its blends each span plays its source frames exactly; no artistic claim.')
    result['operations'] = []
    result['benchmark'] = {request['clip']: {'contacts': []}}
    result['parent_recipe'] = binding(recipe_path)
    result['sequence'] = {'operation': OPERATION, 'contract_version': CONTRACT_VERSION,
                          'request_id': request['request_id'], 'request_sha256': binding(source)['sha256']}
    result['review'] = {'status': 'pending', 'gameplay_tested': False}
    return result


def export(recipe: Path, clip: str, blender: str, destination: Path) -> dict:
    command = [sys.executable, str(ROOT / 'scripts/anim/animation_pipeline.py'), 'export', str(recipe),
               '--blender', blender, '--output', str(destination), '--clips', clip]
    result = subprocess.run(command, capture_output=True, text=True, errors='replace', timeout=1800,
                            stdin=subprocess.DEVNULL, cwd=ROOT)
    receipt_path = destination / 'receipt.json'
    receipt = read_json(receipt_path) if receipt_path.is_file() else {}
    if result.returncode or not receipt.get('technical_passed'):
        raise SequenceRefused('the assembled clip did not export and reopen within tolerance: '
                              f"{receipt.get('error') or (result.stderr or '').strip()[-300:]}")
    return receipt


def run(source: Path, output: Path, report: Path, blender: str) -> dict:
    started = time.monotonic()
    request = validate_request(read_json(source))
    recipe_path, recipe, packet, skeleton, source_glb = load(request, source.parent)
    assembled, record = assemble(packet, skeleton, request)
    refuse_failed(record, request['spans'])
    if output.exists() or report.exists():
        raise SequenceRefused('choose a fresh output and report; earlier sequences are immutable')
    attempt = attempt_beside(output)
    attempt.mkdir(parents=True)
    try:
        return finish(source, output, report, blender, request, recipe_path, recipe, source_glb, assembled, record,
                      attempt, started)
    except Exception as error:
        write_retained_json(attempt / 'failure.json', {'schema': RECEIPT_SCHEMA, 'operation': OPERATION,
                                                       'request_id': request['request_id'], 'error': str(error)})
        raise


def finish(source, output, report, blender, request, recipe_path, recipe, source_glb, assembled, record, attempt,
           started):
    clip = request['clip']
    packet_path = attempt / 'assembled' / 'clips.json'
    write_retained_json(packet_path, assembled)
    new_recipe = attempt / 'recipe.json'
    write_retained_json(new_recipe, sequence_recipe(recipe, recipe_path, packet_path, request, source, record))
    load_recipe(new_recipe)
    exported = export(new_recipe, clip, blender, attempt / 'export')
    identity = skeleton_identity(attempt / 'export/animated.glb', source_glb)
    if not identity['equal']:
        raise SequenceRefused('the assembled GLB does not keep the source skeleton: ' + '; '.join(identity['problems']))
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(new_recipe, output)
    load_recipe(output)  # The copy binds the same files by absolute path, so it reads the same.
    receipt = {
        'schema': RECEIPT_SCHEMA, 'operation': OPERATION, 'contract_version': CONTRACT_VERSION,
        'request_id': request['request_id'], 'request': binding(source),
        'inputs': {'recipe': binding(recipe_path), 'packet': recipe['packet'], 'skeleton': recipe['skeleton'],
                   'character': recipe['character'], 'library': binding(source_glb)},
        'recipe': {'path': os.path.relpath(output, report.parent), 'sha256': binding(output)['sha256']},
        'outputs': {'recipe': binding(output), 'packet': binding(packet_path),
                    'glb': binding(attempt / 'export/animated.glb'), 'fbx': binding(attempt / 'export/animated.fbx'),
                    'blend': binding(attempt / 'export/animated.blend')},
        'units': {'packet': 'UE-local centimetres, Z up, quaternions xyzw',
                  'glb': 'glTF: metres, +Y up; converted once by the export route',
                  'fbx': 'Blender FBX export, -Z forward, Y up, scale applied'},
        **record,
        'export': {'glb_roundtrip': exported['glb_roundtrip'][clip], 'fbx_roundtrip': exported['fbx_roundtrip'][clip],
                   'native_fingerprint_unchanged': exported['native_fingerprint_before']
                   == exported['native_fingerprint_after'],
                   'armature_object_keyed': exported.get('armature_object_keyed'),
                   'rest_restored': exported.get('glb_rest_pose')},
        'skeleton_identity': {'source': binding(source_glb), 'fingerprint': identity['source_fingerprint'],
                              'equal': identity['equal'], 'joints': identity['joints'],
                              'animated_non_joints': identity['animated_non_joints'], 'scope': identity['scope']},
        'attempt_directory': str(attempt), 'toolchain': toolchain(),
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'human_approved': False, 'production_ready': False, 'gameplay_tested': False}
    write_retained_json(report, receipt)
    write_retained_json(attempt / 'receipt.json', receipt)
    return receipt


def main(argv=None):
    argv = sys.argv[sys.argv.index('--') + 1:] if argv is None and '--' in sys.argv else (argv or sys.argv[1:])
    if len(argv) < 3:
        print('[SEQUENCE] FAILED: expected SOURCE OUTPUT REPORT [--blender PATH]')
        return 2
    source, output, report = (Path(a).resolve() for a in argv[:3])
    rest = argv[3:]
    blender = rest[rest.index('--blender') + 1] if '--blender' in rest else None
    try:
        if not blender:
            raise SequenceRefused('this stage needs Blender to export and reopen the assembled clip')
        receipt = run(source, output, report, blender)
    except SequenceRefused as refused:
        print(f'[SEQUENCE] FAILED: {refused}')
        return 1
    except (ValueError, OSError, KeyError) as error:
        print(f'[SEQUENCE] FAILED: {error}')
        return 1
    print(json.dumps({'recipe': receipt['recipe'], 'frames': receipt['total_frames'],
                      'transitions': [t['passed'] for t in receipt['transitions']]}))
    print('ANIMATION_SEQUENCE_COMPLETE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
