# SPDX-License-Identifier: MIT
"""The animation-recipe stage: one licensed library GLB, bound, recipe'd and inspected.

    rac run-stage animation-recipe --source request.json --output recipe.json
        --report receipt.json --blender <blender.exe>

The request (reference-asset-compiler.animation-recipe-request.v1) names a library
GLB and its license evidence by hash, the clips to keep, the whole-frame rate to
sample them at and any declared events. The stage checks the hashes and the file's
clips and armatures before Blender starts, binds the library as the native
authority, writes the animation-recipe.v1 for it and inspects that recipe in
Blender. The inspected recipe is copied to the output path; everything it binds
stays in a fresh attempt directory beside it, and the receipt says what the
skeleton and each clip are.

A refusal prints "[RECIPE] FAILED: <reason>", writes no recipe and exits 1.
"""
from __future__ import annotations

import json
from pathlib import Path
import os
import re
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from reference_asset_compiler.animation_recipe import (  # noqa: E402
    OPERATION, RECEIPT_SCHEMA, RecipeRefused, check_library, declared_events, describe_inspected,
    frames_per_second, library_recipe, native_command, read_glb_json, validate_request)
from reference_asset_compiler.animation_workflow import binding, bound_path, load_recipe, toolchain  # noqa: E402
from reference_asset_compiler.io import read_json, write_retained_json  # noqa: E402

CONTRACT_VERSION = 1
BINDER = ROOT / 'scripts/blender/library_motion_trace.py'


def attempt_beside(output: Path) -> Path:
    for number in range(1, 1000):
        attempt = output.parent / f'{output.stem}-recipe-attempt{number:03d}'
        if not attempt.exists():
            return attempt
    raise RecipeRefused('there are already 999 recipe attempts beside this output')


def resolve(record: dict, base: Path, label: str) -> Path:
    try:
        return bound_path(record, base)
    except FileNotFoundError as error:
        raise RecipeRefused(f'{label} does not exist: {record["path"]}') from error
    except ValueError as error:
        raise RecipeRefused(f'{label}: {error}') from error


def owned(log: Path, command: list[str], what: str, timeout: int = 1800) -> dict:
    """One owned process with its log retained; a failure names the reason the process printed."""
    started = time.monotonic()
    with log.open('x', encoding='utf-8') as stream:
        try:
            code = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, cwd=ROOT, timeout=timeout,
                                  stdin=subprocess.DEVNULL).returncode
        except subprocess.TimeoutExpired:
            code = -1
            stream.write(f'\nOwned process exceeded {timeout} s.\n')
    if code:
        # A refusal is a ValueError; anything else that stopped the process is the next best reason.
        errors = re.findall(r'^\s*(?:\w+\.)*(\w+Error): (.+)$', log.read_text(encoding='utf-8', errors='replace'),
                            re.M)
        reason = ([m for kind, m in errors if kind == 'ValueError'] or [m for _, m in errors] or [None])[-1]
        raise RecipeRefused(f'{what} failed: {reason or f"exit {code}"}; see {log}')
    return {'command': [str(c) for c in command], 'exit_code': code,
            'seconds': round(time.monotonic() - started, 3), 'log': str(log)}


def run(source: Path, output: Path, report: Path, blender: str) -> dict:
    started = time.monotonic()
    request = validate_request(read_json(source))
    library = resolve(request['library'], source.parent, 'library')
    evidence = resolve(request['license']['evidence'], source.parent, 'license evidence')
    check_library(read_glb_json(library), request['clips'], library.name)
    if output.exists() or report.exists():
        raise RecipeRefused('choose a fresh output and report; earlier recipes are immutable')
    attempt = attempt_beside(output)
    attempt.mkdir(parents=True)
    try:
        return finish(source, output, report, blender, request, library, evidence, attempt, started)
    except Exception as error:
        write_retained_json(attempt / 'failure.json', {'schema': RECEIPT_SCHEMA, 'operation': OPERATION,
                                                       'request_id': request['request_id'], 'error': str(error)})
        raise


def finish(source, output, report, blender, request, library, evidence, attempt, started):
    clips, fps = request['clips'], frames_per_second(request)
    events = None
    if declared_events(request)['clips']:
        events = attempt / 'declared-events.json'
        write_retained_json(events, declared_events(request))
    steps = {'native': owned(attempt / 'native.log',
                             native_command(blender, BINDER, library, clips, fps, events, attempt / 'native'),
                             'binding the library as the native authority')}
    recipe = library_recipe(request['asset'], attempt / 'native', library, request['license']['id'], evidence,
                            clips, BINDER, ROOT / 'LICENSE')
    write_retained_json(attempt / 'recipe.json', recipe)
    steps['inspect'] = owned(attempt / 'inspect.out',
                             [sys.executable, str(ROOT / 'scripts/anim/animation_pipeline.py'), 'inspect',
                              str(attempt / 'recipe.json'), '--blender', blender, '--output', str(attempt / 'inspect')],
                             'inspecting the recipe')
    inspected = attempt / 'inspect' / 'recipe.json'
    recipe, packet, skeleton = load_recipe(inspected)
    if skeleton is None:
        raise RecipeRefused('inspection wrote no skeleton')
    absent = [c for c in clips if c not in packet['clips']]
    if absent:
        raise RecipeRefused(f'the native packet lacks {", ".join(absent)}')
    output.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(inspected, output)
    load_recipe(output)  # The copy binds the same files by absolute path, so it reads the same.
    described = describe_inspected(recipe, packet, skeleton, clips)
    receipt = {
        'schema': RECEIPT_SCHEMA, 'operation': OPERATION, 'contract_version': CONTRACT_VERSION,
        'request_id': request['request_id'], 'request': binding(source),
        'inputs': {'library': binding(library), 'license': {'id': request['license']['id'],
                                                            'evidence': binding(evidence)}},
        'recipe': {'path': os.path.relpath(output, report.parent), 'sha256': binding(output)['sha256']},
        'outputs': {'recipe': binding(output), 'inspected_recipe': binding(inspected),
                    'packet': recipe['packet'], 'character': recipe['character'], 'skeleton_file': recipe['skeleton'],
                    **({'declared_events': binding(events)} if events else {})},
        **described,
        'asset': request['asset'], 'steps': steps, 'attempt_directory': str(attempt), 'toolchain': toolchain(),
        'elapsed_seconds': round(time.monotonic() - started, 3),
        'human_approved': False, 'production_ready': False}
    write_retained_json(report, receipt)
    write_retained_json(attempt / 'receipt.json', receipt)
    return receipt


def main(argv=None):
    argv = sys.argv[sys.argv.index('--') + 1:] if argv is None and '--' in sys.argv else (argv or sys.argv[1:])
    if len(argv) < 3:
        print('[RECIPE] FAILED: expected SOURCE OUTPUT REPORT [--blender PATH]')
        return 2
    source, output, report = (Path(a).resolve() for a in argv[:3])
    rest = argv[3:]
    blender = rest[rest.index('--blender') + 1] if '--blender' in rest else None
    try:
        if not blender:
            raise RecipeRefused('this stage needs Blender to bind and inspect the library')
        receipt = run(source, output, report, blender)
    except RecipeRefused as refused:
        print(f'[RECIPE] FAILED: {refused}')
        return 1
    except (ValueError, OSError, KeyError) as error:
        print(f'[RECIPE] FAILED: {error}')
        return 1
    print(json.dumps({'recipe': receipt['recipe'], 'bones': receipt['skeleton']['bone_count'],
                      'clips': list(receipt['clips'])}))
    print('ANIMATION_RECIPE_COMPLETE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
