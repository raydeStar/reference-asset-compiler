"""The motion-package stage: a request checked against its own interaction receipt before anything is built."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from reference_asset_compiler.stages import STAGES

ROOT = Path(__file__).resolve().parents[1]


def _stage():
    spec = importlib.util.spec_from_file_location('motion_package_stage', ROOT / 'scripts/anim/motion_package_stage.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _stage()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def attempt_on_disk(tmp_path):
    """An interaction attempt as interaction-candidate leaves it, with a receipt naming its files by hash."""
    attempt = tmp_path / 'candidate-interaction-attempt001'
    (attempt / 'candidate-export').mkdir(parents=True)
    (attempt / 'candidate').mkdir()
    for name, data in (('animated.glb', b'glb'), ('animated.blend', b'blend'), ('receipt.json', b'{}')):
        (attempt / 'candidate-export' / name).write_bytes(data)
    (attempt / 'candidate' / 'clips.json').write_text('{}', encoding='utf-8')
    glb, blend = attempt / 'candidate-export/animated.glb', attempt / 'candidate-export/animated.blend'
    receipt = {
        'schema': 'reference-asset-compiler.interaction-receipt.v1', 'request_id': 'framewright-x-interaction',
        'operation': {'op': 'solve_contact', 'interval_s': [0.5, 1.5], 'blend_s': 0.1},
        'clip': 'Interact', 'motion': {'clip': 'Interact', 'source_fps': 30, 'frames': 61, 'retimed': False},
        'effector': {'name': 'left_palm', 'chain': ['DEF-upper_arm.L', 'DEF-forearm.L', 'DEF-hand.L'],
                     'offset_cm': [-0.02, -6.08, 0.26]},
        'anchor': {'id': 'door.handle', 'position_cm': [14.2, 54.3, 127.59]},
        'contact': {'opens': 'grip', 'closes': 'release', 'interval_s': [0.625, 1.375], 'blend_s': 0.1},
        'events': [{'name': 'grip', 'source_s': 0.625}, {'name': 'knock', 'source_s': 0.875},
                   {'name': 'release', 'source_s': 1.375}],
        'exports': {'candidate': {'glb': {'path': str(glb), 'sha256': sha(glb)},
                                  'blend': {'path': str(blend), 'sha256': sha(blend)}}},
        'output': {'path': str(tmp_path / 'candidate.glb'), 'sha256': sha(glb)},
        'skeleton_identity': {'equal': True, 'animated_non_joints': []},
        'attempt_directory': str(attempt), 'contact_passed': True, 'human_approved': False}
    path = tmp_path / 'receipt.json'
    path.write_text(json.dumps(receipt), encoding='utf-8')
    return path, receipt


def request_for(tmp_path, receipt_path, **clip_changes):
    licence = tmp_path / 'License.txt'
    licence.write_text('CC0', encoding='utf-8')
    clip = {'id': 'interact', 'name': 'Interact', 'revision': 1, 'weight_curve': 'LeftHandIKAlpha',
            'events': [{'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 15, 'denominator': 24}},
                       {'name': 'knock', 'kind': 'audio', 'time': {'numerator': 21, 'denominator': 24}},
                       {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 33, 'denominator': 24}}]}
    clip.update(clip_changes)
    return {'schema': stage.REQUEST_SCHEMA, 'request_id': 'framewright-0123456789-motion-package',
            'package_id': 'fw-interact', 'created': '2026-12-18T16:00:00Z', 'skeleton_profile': 'quaternius-ual1-standard',
            'interaction': {'receipt': {'path': str(receipt_path), 'sha256': sha(receipt_path)}},
            'clip': clip, 'license': {'id': 'CC0-1.0', 'evidence': {'path': str(licence), 'sha256': sha(licence)}},
            'provenance': {'producer': 'framewright', 'attempt': 3}}


def test_the_stage_is_listed_with_the_request_version_it_accepts():
    entry = STAGES['motion-package']
    assert entry['accepts'] == ('reference-asset-compiler.motion-package-request.v1',)
    assert entry['produces'] == 'reference-asset-compiler.motion-package-receipt.v1'
    assert (ROOT / entry['script']).is_file()


@pytest.mark.parametrize('change, message', [
    (lambda r: r.update(schema='reference-asset-compiler.motion-package-request.v2'), 'expected a'),
    (lambda r: r.update(extra=1), 'unknown fields'),
    (lambda r: r.update(package_id='Has Spaces'), 'package_id'),
    (lambda r: r.update(created='yesterday'), 'created'),
    (lambda r: r['clip'].update(revision=0), 'clip.revision'),
    (lambda r: r['clip'].update(name='has space'), 'clip.name'),
    (lambda r: r['clip']['events'][1].update(kind='voice'), 'kind must be one of'),
    (lambda r: r['clip']['events'][1].update(time={'numerator': 0.5, 'denominator': 1}), 'fraction'),
    (lambda r: r['clip']['events'].append(dict(r['clip']['events'][0])), 'unique event name'),
    (lambda r: r['license'].update(id='proprietary'), 'admitted id'),
    (lambda r: r['provenance'].update(where='C:\\Users\\someone\\project'), 'local path'),
])
def test_malformed_requests_are_refused_before_anything_is_read(tmp_path, change, message):
    receipt_path, _ = attempt_on_disk(tmp_path)
    request = request_for(tmp_path, receipt_path)
    change(request)
    with pytest.raises(stage.PackageStageRefused, match=message):
        stage.validate_request(request)


def test_the_spec_carries_exact_events_and_the_contact_the_compiler_solved(tmp_path):
    receipt_path, receipt = attempt_on_disk(tmp_path)
    request = stage.validate_request(request_for(tmp_path, receipt_path))
    attempt, export, packet, fps = stage.interaction_parts(receipt, receipt_path)
    spec = stage.build_spec(request, receipt_path, receipt, attempt, export, packet, fps, tmp_path / 'p.json')
    clip = spec['clips'][0]
    assert (clip['action'], clip['fps'], clip['root_motion'], spec['rig_from']) == ('Interact', {'numerator': 30, 'denominator': 1},
                                                                                  'in_place', 'interact')
    # 15/24 s is kept as the exact fraction 5/8, never a rounded float.
    assert [(e['name'], e['kind'], e['time']) for e in clip['events']] == [
        ('grip', 'contact_open', {'numerator': 5, 'denominator': 8}),
        ('knock', 'audio', {'numerator': 7, 'denominator': 8}),
        ('release', 'contact_close', {'numerator': 11, 'denominator': 8})]
    contact = clip['contacts'][0]
    assert contact['chain'] == receipt['effector']['chain'] and contact['anchor_cm'] == [14.2, 54.3, 127.59]
    assert contact['effector_offset_cm'] == [-0.02, -6.08, 0.26] and contact['weight_curve'] == 'LeftHandIKAlpha'
    assert clip['curves'][0]['interval_s'] == [0.5, 1.5] and clip['curves'][0]['blend_s'] == 0.1
    assert clip['export'] == str(attempt / 'candidate-export') and clip['packet'] == str(attempt / 'candidate/clips.json')
    assert spec['receipts'] == [{'name': 'provenance.json', 'path': str(tmp_path / 'p.json')}]
    assert clip['receipts'] == [str(receipt_path)]


@pytest.mark.parametrize('events, message', [
    ([{'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 15, 'denominator': 24}},
      {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 33, 'denominator': 24}}], 'exactly the events'),
    ([{'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 16, 'denominator': 24}},
      {'name': 'knock', 'kind': 'audio', 'time': {'numerator': 21, 'denominator': 24}},
      {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 33, 'denominator': 24}}], 'in the candidate'),
    ([{'name': 'grip', 'kind': 'gameplay', 'time': {'numerator': 15, 'denominator': 24}},
      {'name': 'knock', 'kind': 'audio', 'time': {'numerator': 21, 'denominator': 24}},
      {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 33, 'denominator': 24}}], 'so its kind is contact_open'),
    ([{'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 15, 'denominator': 24}},
      {'name': 'knock', 'kind': 'contact_close', 'time': {'numerator': 21, 'denominator': 24}},
      {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 33, 'denominator': 24}}], 'not an edge of the contact'),
])
def test_events_are_the_compilers_own(tmp_path, events, message):
    receipt_path, receipt = attempt_on_disk(tmp_path)
    request = stage.validate_request(request_for(tmp_path, receipt_path, events=events))
    attempt, export, packet, fps = stage.interaction_parts(receipt, receipt_path)
    with pytest.raises(stage.PackageStageRefused, match=message):
        stage.build_spec(request, receipt_path, receipt, attempt, export, packet, fps, tmp_path / 'p.json')


@pytest.mark.parametrize('change, message', [
    (lambda r, a: r['skeleton_identity'].update(equal=False), 'kept the library skeleton exactly'),
    (lambda r, a: r['skeleton_identity'].update(animated_non_joints=['Rig']), 'kept the library skeleton exactly'),
    (lambda r, a: r.update(human_approved=True), 'claims a human approval'),
    (lambda r, a: (a / 'candidate-export/animated.blend').write_bytes(b'changed'), 'blend no longer matches'),
    (lambda r, a: r['output'].update(sha256='0' * 64), 'different GLB'),
    (lambda r, a: (a / 'candidate/clips.json').unlink(), 'packet is missing'),
    (lambda r, a: r['motion'].update(retimed=True), 'no retiming'),
])
def test_a_receipt_or_attempt_that_no_longer_stands_is_refused(tmp_path, change, message):
    receipt_path, receipt = attempt_on_disk(tmp_path)
    change(receipt, Path(receipt['attempt_directory']))
    with pytest.raises(stage.PackageStageRefused, match=message):
        stage.interaction_parts(receipt, receipt_path)


def test_the_stage_refuses_a_receipt_that_changed_since_the_request_and_writes_nothing(tmp_path, capsys):
    receipt_path, receipt = attempt_on_disk(tmp_path)
    request = request_for(tmp_path, receipt_path)
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request), encoding='utf-8')
    changed = copy.deepcopy(receipt)
    changed['contact_passed'] = False
    receipt_path.write_text(json.dumps(changed), encoding='utf-8')
    code = stage.main([str(source), str(tmp_path / 'package'), str(tmp_path / 'out.json'), '--blender', 'blender.exe'])
    assert code == 1
    assert 'interaction.receipt does not match the sha256' in capsys.readouterr().out
    assert not (tmp_path / 'package').exists() and not (tmp_path / 'out.json').exists()


def test_an_existing_package_folder_is_never_written_into(tmp_path, capsys):
    receipt_path, _ = attempt_on_disk(tmp_path)
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request_for(tmp_path, receipt_path)), encoding='utf-8')
    (tmp_path / 'package').mkdir()
    (tmp_path / 'package' / 'keep.txt').write_text('earlier', encoding='utf-8')
    code = stage.main([str(source), str(tmp_path / 'package'), str(tmp_path / 'out.json'), '--blender', 'blender.exe'])
    assert code == 1 and 'never rewritten' in capsys.readouterr().out
    assert (tmp_path / 'package' / 'keep.txt').read_text(encoding='utf-8') == 'earlier'


def test_the_package_gets_the_callers_provenance_as_a_receipt(tmp_path, monkeypatch):
    receipt_path, _ = attempt_on_disk(tmp_path)
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request_for(tmp_path, receipt_path)), encoding='utf-8')
    seen = {}

    def fake_build(spec, output, blender):
        seen['provenance'] = json.loads(Path(spec['receipts'][0]['path']).read_text(encoding='utf-8'))
        raise stage.builder.BuildRefused('stop here')

    monkeypatch.setattr(stage.builder, 'build_spec', fake_build)
    assert stage.main([str(source), str(tmp_path / 'package'), str(tmp_path / 'out.json'), '--blender', 'b']) == 1
    assert seen['provenance'] == {'producer': 'framewright', 'attempt': 3}
