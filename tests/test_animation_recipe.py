import json
import os
import struct
import sys
from pathlib import Path

import pytest

from reference_asset_compiler.animation_recipe import (
    OPERATION, RECEIPT_SCHEMA, REQUEST_SCHEMA, RecipeRefused, armature_count, check_library, declared_events,
    describe_inspected, read_glb_json, validate_request)
from reference_asset_compiler.animation_workflow import SCHEMA, binding, load_recipe
from reference_asset_compiler.stages import STAGES, StageError, describe_stages, run_stage

ROOT = Path(__file__).resolve().parents[1]
BONES = ['root', 'hips', 'upper_arm', 'forearm', 'hand']


def glb(path, animations=('Interact', 'Idle_Loop'), skins=((0, 1, 2, 3, 4),)):
    document = {'asset': {'version': '2.0'}, 'nodes': [{'name': n} for n in BONES],
                'skins': [{'joints': list(j)} for j in skins], 'animations': [{'name': a} for a in animations]}
    data = json.dumps(document).encode()
    data += b' ' * (-len(data) % 4)
    path.write_bytes(struct.pack('<4sII', b'glTF', 2, 20 + len(data)) + struct.pack('<II', len(data), 0x4E4F534A) + data)
    return path


def library(tmp_path, **glb_options):
    folder = tmp_path / 'library'
    folder.mkdir(exist_ok=True)
    licence = folder / 'License.txt'
    licence.write_text('CC0 1.0 Universal: the fixture library is dedicated to the public domain.')
    return glb(folder / 'Library.glb', **glb_options), licence


def request(tmp_path=None, **changes):
    lib, licence = library(tmp_path) if tmp_path else (Path('Library.glb'), Path('License.txt'))
    bound = (lambda p: binding(p)) if tmp_path else (lambda p: {'path': str(p), 'sha256': '0' * 64})
    data = {'schema': REQUEST_SCHEMA, 'request_id': 'hall-010-recipe-attempt-1', 'asset': 'UAL1 fixture character',
            'library': bound(lib), 'license': {'id': 'CC0-1.0', 'evidence': bound(licence)},
            'clips': ['Interact'], 'rate': {'numerator': 10, 'denominator': 1},
            'events': {'Interact': [{'name': 'grip', 'source_s': 0.25}, {'name': 'release', 'source_s': 0.75}]}}
    data.update(changes)
    return data


@pytest.mark.parametrize('change, message', [
    ({'schema': 'reference-asset-compiler.animation-recipe-request.v2'}, 'unsupported request'),
    ({'native_blend': {'path': 'x.blend', 'sha256': '0' * 64}}, 'unknown request fields: native_blend'),
    ({'license': None}, 'needs license evidence'),
    ({'license': {'id': 'CC0-1.0'}}, 'license must give id and evidence'),
    ({'license': {'id': 'CC-BY-NC-4.0', 'evidence': {'path': 'l.txt', 'sha256': '0' * 64}}}, 'not admitted'),
    ({'library': {'path': 'Library.fbx', 'sha256': '0' * 64}}, 'must be a .glb'),
    ({'library': {'path': 'Library.glb', 'sha256': 'ABC'}}, '64 lower-case hexadecimal'),
    ({'library': {'path': 'Library.glb'}}, 'library must be a {path, sha256} binding'),
    ({'clips': []}, 'one or more clip names'),
    ({'clips': ['Interact', 'Interact']}, 'must not repeat'),
    ({'rate': {'numerator': 30000, 'denominator': 1001}}, 'not a whole number of frames per second'),
    ({'rate': {'numerator': 0, 'denominator': 1}}, 'positive integer'),
    ({'events': {'Roll_RM': [{'name': 'land', 'source_s': 0.9}]}}, "events name clip 'Roll_RM'"),
    ({'events': {'Interact': [{'name': 'grip', 'time_s': 0.25}]}}, 'name and source_s only'),
    ({'events': {'Interact': [{'name': 'grip', 'source_s': -1}]}}, 'non-negative source_s'),
    ({'events': {'Interact': [{'name': 'grip', 'source_s': 0.1}, {'name': 'grip', 'source_s': 0.2}]}},
     'unique names'),
    ({'request_id': ' '}, 'request_id'),
    ({'asset': ''}, 'asset must label'),
])
def test_malformed_requests_are_refused_before_anything_is_read(change, message):
    with pytest.raises(RecipeRefused, match=message.replace('(', r'\(').replace('{', r'\{').replace('}', r'\}')):
        validate_request(request(**change))


def test_a_missing_field_is_named_and_events_are_optional():
    data = request()
    del data['rate']
    with pytest.raises(RecipeRefused, match='missing request fields: rate'):
        validate_request(data)
    data = request()
    del data['events']
    assert validate_request(data) is data and declared_events(data)['clips'] == {}


def test_declared_events_are_written_in_the_binders_own_form():
    events = declared_events(request())
    assert events['schema'] == 'reference-asset-compiler.declared-events.v1'
    assert events['clips'] == {'Interact': [{'name': 'grip', 'time_s': 0.25}, {'name': 'release', 'time_s': 0.75}]}


def test_the_library_is_checked_for_its_clips_and_one_armature_without_blender(tmp_path):
    document = read_glb_json(glb(tmp_path / 'a.glb'))
    check_library(document, ['Interact'], 'a.glb')
    with pytest.raises(RecipeRefused, match='clip Wave is not in a.glb; it holds: Idle_Loop, Interact'):
        check_library(document, ['Interact', 'Wave'], 'a.glb')
    two = read_glb_json(glb(tmp_path / 'b.glb', skins=((0, 1), (2, 3))))
    assert armature_count(two) == 2
    with pytest.raises(RecipeRefused, match='holds 2 armatures; one is required'):
        check_library(two, ['Interact'], 'b.glb')
    # Two skins over one skeleton (a body and a prop bound to the same rig) are one armature.
    assert armature_count(read_glb_json(glb(tmp_path / 'c.glb', skins=((0, 1, 2), (2, 3, 4))))) == 1
    with pytest.raises(RecipeRefused, match='holds 0 armatures'):
        check_library(read_glb_json(glb(tmp_path / 'd.glb', skins=())), ['Interact'], 'd.glb')
    (tmp_path / 'e.glb').write_bytes(b'not a glTF at all')
    with pytest.raises(RecipeRefused, match='not a binary glTF|not a glTF 2'):
        read_glb_json(tmp_path / 'e.glb')


def test_the_stage_is_listed_with_the_request_version_it_accepts():
    stage = STAGES[OPERATION]
    assert stage['produces'] == RECEIPT_SCHEMA and stage['accepts'] == (REQUEST_SCHEMA,)
    assert stage['needs'] == ('blender',) and stage['runner'] == 'python'
    listed = {s['stage']: s for s in describe_stages(ROOT, blender=None)['stages']}[OPERATION]
    assert listed['accepts'] == [REQUEST_SCHEMA] and listed['produces'] == RECEIPT_SCHEMA
    assert listed['arguments'] == ['source', 'output', 'report'] and listed['output_suffix'] == '.json'
    with pytest.raises(StageError, match='Unknown stage animation-recipe-v2'):
        run_stage('animation-recipe-v2', ROOT / 'pyproject.toml', ROOT / 'x.json', ROOT / 'x.json', repo_root=ROOT)


def _never(tmp_path):
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started: the request is refused before Blender runs')
    return str(blender)


def _write(tmp_path, data):
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(data))
    return source


def _refused(tmp_path, data, blender=None):
    out = tmp_path / 'out'
    out.mkdir(exist_ok=True)
    result = run_stage(OPERATION, _write(tmp_path, data), out / 'recipe.json', out / 'receipt.json', repo_root=ROOT,
                       blender=blender or _never(tmp_path))
    assert result['ok'] is False and result['exit_code'] == 1
    return result, sorted(p.name for p in out.iterdir())


def test_a_library_whose_bytes_changed_is_refused_and_nothing_is_written(tmp_path):
    data = request(tmp_path)
    Path(data['library']['path']).write_bytes(Path(data['library']['path']).read_bytes() + b'    ')
    result, left = _refused(tmp_path, data)
    assert result['error'].startswith('library: hash mismatch') and 'Library.glb' in result['error']
    assert left == []


def test_license_evidence_that_changed_or_is_missing_is_refused(tmp_path):
    data = request(tmp_path)
    Path(data['license']['evidence']['path']).write_text('All rights reserved.')
    result, left = _refused(tmp_path, data)
    assert result['error'].startswith('license evidence: hash mismatch') and left == []
    data = request(tmp_path)
    data['license']['evidence']['path'] = str(tmp_path / 'library' / 'NoSuchLicense.txt')
    result, left = _refused(tmp_path, data)
    assert result['error'].startswith('license evidence does not exist') and left == []
    data = request(tmp_path)
    del data['license']
    result, left = _refused(tmp_path, data)
    assert 'needs license evidence' in result['error'] and left == []


def test_a_clip_the_library_lacks_is_refused_before_blender_starts(tmp_path):
    result, left = _refused(tmp_path, request(tmp_path, clips=['Interact', 'Wave'], events={}))
    assert result['error'].startswith('clip Wave is not in Library.glb') and left == []


def test_a_library_with_two_armatures_is_refused(tmp_path):
    data = request(tmp_path)
    glb(Path(data['library']['path']), skins=((0, 1), (2, 3)))
    data['library'] = binding(data['library']['path'])
    result, left = _refused(tmp_path, data)
    assert result['error'] == 'Library.glb holds 2 armatures; one is required' and left == []


def test_an_existing_output_or_report_is_never_replaced(tmp_path):
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'receipt.json').write_text('an earlier receipt')
    result = run_stage(OPERATION, _write(tmp_path, request(tmp_path)), out / 'recipe.json', out / 'receipt.json',
                       repo_root=ROOT, blender=_never(tmp_path))
    assert result['ok'] is False and 'choose a fresh output and report' in result['error']
    assert sorted(p.name for p in out.iterdir()) == ['receipt.json']
    assert (out / 'receipt.json').read_text() == 'an earlier receipt'


def test_the_stage_without_blender_says_so():
    with pytest.raises(StageError, match='This stage needs Blender'):
        run_stage(OPERATION, ROOT / 'pyproject.toml', ROOT / 'x.json', ROOT / 'y.json', repo_root=ROOT,
                  blender=str(ROOT / 'no-such-blender.exe'))


# A stand-in for Blender: the native binder writes a .blend, a packet and a trace, and
# the inspector writes a skeleton, exactly where the real scripts write them.
FAKE_BLENDER = r'''
import hashlib, json, os, sys
from pathlib import Path
args = sys.argv[sys.argv.index('--') + 1:]
value = lambda flag: args[args.index(flag) + 1]
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
bones = ['root', 'hips', 'upper_arm', 'forearm', 'hand']
if os.environ.get('FAKE_BLENDER_REFUSES'):
    kind = {'ValueError': ValueError, 'RuntimeError': RuntimeError}[os.environ.get('FAKE_BLENDER_ERROR', 'ValueError')]
    raise kind(os.environ['FAKE_BLENDER_REFUSES'])
if args[0] == 'native':
    out = Path(value('--out')); out.mkdir(parents=True)
    (out / 'native.blend').write_bytes(b'native authority ' + Path(value('--library')).read_bytes())
    fps = int(value('--fps'))
    events = json.loads(Path(value('--events')).read_text())['clips'] if '--events' in args else {}
    clips = {}
    for name in value('--clips').split(','):
        frames = 2 * fps + 1
        travel = 'RM' in name
        tracks = {b: [[(f if travel and b == 'root' else 0), 0, 10 * i, 0, 0, 0, 1] for f in range(frames)]
                  for i, b in enumerate(bones)}
        clips[name] = {'fps': fps, 'frames': frames, 'length': (frames - 1) / fps, 'loop': name.endswith('_Loop'),
                       'root_motion': travel, 'tracks': tracks, **({'events': events[name]} if name in events else {})}
    packet = {'bones': bones, 'clips': clips, 'provenance': {'character_blend_sha256': sha(out / 'native.blend'),
              'library': {'path': value('--library'), 'sha256': sha(value('--library'))}}}
    (out / 'clips.json').write_text(json.dumps(packet))
    (out / 'trace-native.json').write_text('{}')
else:
    out = Path(value('--out')); out.mkdir(parents=True)
    skeleton = {'schema': 'reference-asset-compiler.animation-skeleton.v1', 'bones': bones, 'parents': [-1, 0, 1, 2, 3],
                'units': 'cm', 'rotation': 'xyzw', 'up_axis': 'Z', 'source_sha256': sha(value('--source'))}
    (out / 'skeleton.json').write_text(json.dumps(skeleton))
    (out / 'receipt.json').write_text(json.dumps({'mode': value('--mode'), 'error': None}))
'''


def _fake_blender(tmp_path):
    script = tmp_path / 'fake_blender.py'
    script.write_text(FAKE_BLENDER)
    if os.name == 'nt':
        launcher = tmp_path / 'blender.bat'
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = tmp_path / 'blender'
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return str(launcher)


def test_the_stage_binds_inspects_and_describes_the_recipe(tmp_path):
    data = request(tmp_path, clips=['Interact', 'Roll_RM'],
                   events={'Interact': [{'name': 'grip', 'source_s': 0.25}, {'name': 'release', 'source_s': 0.75}]})
    glb(Path(data['library']['path']), animations=('Interact', 'Roll_RM', 'Idle_Loop'))
    data['library'] = binding(data['library']['path'])
    out = tmp_path / 'out'
    result = run_stage(OPERATION, _write(tmp_path, data), out / 'recipe.json', out / 'receipt.json', repo_root=ROOT,
                       blender=_fake_blender(tmp_path))
    assert result['ok'] is True, result
    receipt = result['receipt']
    assert receipt['schema'] == RECEIPT_SCHEMA and receipt['contract_version'] == 1
    assert receipt['request_id'] == 'hall-010-recipe-attempt-1'
    assert receipt['human_approved'] is False and receipt['production_ready'] is False
    # The recipe is named relative to the receipt, and its hash is the file's.
    assert receipt['recipe'] == {'path': 'recipe.json', 'sha256': binding(out / 'recipe.json')['sha256']}
    assert receipt['inputs']['library'] == data['library']
    assert receipt['inputs']['license'] == {'id': 'CC0-1.0', 'evidence': data['license']['evidence']}
    for key in ('recipe', 'inspected_recipe', 'packet', 'character', 'skeleton_file', 'declared_events'):
        record = receipt['outputs'][key]
        assert binding(record['path'])['sha256'] == record['sha256'], key
    assert receipt['skeleton'] == {'bone_count': 5, 'bones': BONES, 'parents': [-1, 0, 1, 2, 3], 'units': 'cm',
                                   'up_axis': 'Z', 'rotation': 'xyzw',
                                   'coordinates': {'units': 'cm', 'up': 'Z', 'rotation': 'xyzw', 'space': 'UE-local'}}
    interact, roll = receipt['clips']['Interact'], receipt['clips']['Roll_RM']
    assert interact == {'duration_s': 2.0, 'frame_count': 21, 'rate': {'numerator': 10, 'denominator': 1},
                        'root_motion': False, 'in_place': True, 'loop': False,
                        'events': [{'name': 'grip', 'source_s': 0.25}, {'name': 'release', 'source_s': 0.75}]}
    assert roll['root_motion'] is True and roll['in_place'] is False and roll['events'] == []
    # The delivered recipe is an inspected animation-recipe.v1 that interaction-candidate can load.
    recipe, packet, skeleton = load_recipe(out / 'recipe.json')
    assert recipe['schema'] == SCHEMA and skeleton['bones'] == BONES and set(packet['clips']) == {'Interact', 'Roll_RM'}
    library_component = recipe['provider']['components'][0]
    assert library_component['license'] == 'CC0-1.0' and library_component['artifact'] == data['library']
    assert library_component['license_evidence'] == data['license']['evidence']
    assert recipe['review'] == {'status': 'pending', 'gameplay_tested': False}
    assert sorted(p.name for p in out.iterdir()) == ['receipt.json', 'recipe-recipe-attempt001', 'recipe.json']


@pytest.mark.parametrize('kind, reason', [('ValueError', 'one armature required, found 2'),
                                          ('RuntimeError', 'the library importer stopped')])
def test_a_refusal_inside_blender_is_named_and_leaves_no_recipe(tmp_path, monkeypatch, kind, reason):
    monkeypatch.setenv('FAKE_BLENDER_REFUSES', reason)
    monkeypatch.setenv('FAKE_BLENDER_ERROR', kind)
    out = tmp_path / 'out'
    result = run_stage(OPERATION, _write(tmp_path, request(tmp_path)), out / 'recipe.json', out / 'receipt.json',
                       repo_root=ROOT, blender=_fake_blender(tmp_path))
    assert result['ok'] is False
    assert result['error'].startswith(f'binding the library as the native authority failed: {reason}; see ')
    assert result['error'].endswith('native.log')
    assert not (out / 'recipe.json').exists() and not (out / 'receipt.json').exists()
    failure = json.loads((out / 'recipe-recipe-attempt001' / 'failure.json').read_text())
    assert failure['request_id'] == 'hall-010-recipe-attempt-1' and reason in failure['error']


def test_the_inspected_facts_come_from_the_packet_and_skeleton():
    packet = {'clips': {'Walk_Loop': {'fps': 30, 'frames': 31, 'root_motion': False, 'loop': True,
                                      'events': [{'name': 'plant', 'time_s': 0.5}]}}}
    skeleton = {'bones': ['a', 'b'], 'parents': [-1, 0], 'units': 'cm', 'up_axis': 'Z', 'rotation': 'xyzw'}
    recipe = {'coordinates': {'units': 'cm', 'up': 'Z', 'rotation': 'xyzw', 'space': 'UE-local'}}
    described = describe_inspected(recipe, packet, skeleton, ['Walk_Loop'])
    assert described['clips']['Walk_Loop'] == {
        'duration_s': 1.0, 'frame_count': 31, 'rate': {'numerator': 30, 'denominator': 1}, 'root_motion': False,
        'in_place': True, 'loop': True, 'events': [{'name': 'plant', 'source_s': 0.5}]}
    assert described['skeleton']['bone_count'] == 2 and described['skeleton']['bones'] == ['a', 'b']


def test_the_baseline_driver_builds_its_recipe_with_the_shared_builder():
    import importlib.util
    spec = importlib.util.spec_from_file_location('consumer_baseline', ROOT / 'scripts/anim/consumer_baseline.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from reference_asset_compiler import animation_recipe
    assert module.library_recipe is animation_recipe.library_recipe
    assert module.native_command is animation_recipe.native_command


def test_the_published_schema_describes_the_request_the_stage_accepts():
    jsonschema = pytest.importorskip('jsonschema')
    from reference_asset_compiler.animation_recipe import FIELDS
    schema = json.loads((ROOT / 'schemas/animation-recipe-request.schema.json').read_text(encoding='utf-8'))
    assert set(schema['properties']) == FIELDS and schema['additionalProperties'] is False
    assert schema['properties']['schema']['const'] == REQUEST_SCHEMA
    assert set(schema['required']) == FIELDS - {'events'}
    jsonschema.validate(request(), schema)
    for change in ({'native_blend': {'path': 'x.blend', 'sha256': '0' * 64}}, {'license': {'id': 'CC0-1.0'}},
                   {'library': {'path': 'Library.fbx', 'sha256': '0' * 64}}, {'clips': []}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(request(**change), schema)
