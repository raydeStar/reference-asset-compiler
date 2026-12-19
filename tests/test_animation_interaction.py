import copy
import json
from pathlib import Path

import numpy as np
import pytest

from animation_fixtures import packet_fixture, write_recipe
from reference_asset_compiler.animation_interaction import (
    OPERATION, RECEIPT_SCHEMA, REQUEST_SCHEMA, InteractionRefused, derive_interaction, effector_points,
    validate_request)
from reference_asset_compiler.animation_workflow import binding
from reference_asset_compiler.stages import STAGES, StageError, describe_stages, run_stage

ROOT = Path(__file__).resolve().parents[1]


def request(recipe=None, **changes):
    # The fixture leg stands still for 1 s at 10 fps; its foot rests at the origin.
    data = {'schema': REQUEST_SCHEMA, 'request_id': 'hall-010-r1-attempt-1',
            'recipe': recipe or {'path': 'recipe.json', 'sha256': '0' * 64}, 'clip': 'idle',
            'effector': {'name': 'left_palm', 'chain': ['thigh', 'calf', 'foot'], 'offset_cm': [0, 0, 0]},
            'anchor': {'id': 'door.handle', 'surface_normal': [0, 0, 1],
                       'calibration': {'method': 'explicit', 'position_cm': [0, 0.8, 0.6]}},
            'contact': {'opens': 'grip', 'closes': 'release', 'blend_s': 0.1},
            'events': [{'name': 'grip', 'source_s': 0.25}, {'name': 'knock', 'source_s': 0.5},
                       {'name': 'release', 'source_s': 0.75}, {'name': 'rearFootPlant', 'source_s': 1.25}],
            'placement': {'rate': {'numerator': 24, 'denominator': 1}, 'clip_start_frame': 27},
            'tolerances': {'drift_mm': 10, 'penetration_mm': 5}}
    for key, value in changes.items():
        data[key] = value
    return data


def test_the_contact_is_held_on_the_anchor_and_the_baseline_is_measured_against_it():
    packet, skeleton = packet_fixture()
    before = copy.deepcopy(packet)
    baseline, candidate, record = derive_interaction(packet, skeleton, request())
    assert packet == before, 'the source packet is never edited'
    # The baseline foot sits 6 mm under the handle's surface and 8 mm beside it.
    assert record['baseline_contact']['penetration_mm'] == pytest.approx(6.0)
    assert record['baseline_contact']['tangential_drift_mm'] == pytest.approx(8.0)
    assert record['baseline_contact']['passed'] is False
    held = record['candidate_contact']
    assert held['passed'] is True and held['tangential_drift_mm'] < 1e-6 and held['penetration_mm'] < 1e-6
    assert held['interval_s'] == [0.25, 0.75] and held['samples'] == 11
    assert record['contact']['held_frames_s'] == [0.2, 0.8]
    assert record['contact']['solved_interval_s'] == pytest.approx([0.1, 0.9])
    assert record['anchor']['calibration'] == {'method': 'explicit', 'position_cm': [0, 0.8, 0.6],
                                               'frame': 'actor space, UE-local centimetres, Z up'}
    clip = candidate['clips']['idle']
    points = effector_points(clip, skeleton, 'foot', [0, 0, 0], np.linspace(0.25, 0.75, 9))
    assert np.abs(points - [0, 0.8, 0.6]).max() < 1e-6
    assert clip['frames'] == baseline['clips']['idle']['frames'] == 11 and record['retimed'] is False
    assert record['untouched_bones'] == {'only_chain_changed': True, 'other_bones_changed': []}
    assert list(candidate['clips']) == ['idle'] and list(baseline['clips']) == ['idle']


def test_every_event_has_its_source_and_shot_time_and_events_beyond_the_clip_are_not_covered():
    packet, skeleton = packet_fixture()
    _, candidate, record = derive_interaction(packet, skeleton, request())
    assert [(e['name'], e['source_s'], e['output_frame'], e['on_frame']) for e in record['events']] == [
        ('grip', 0.25, 33.0, True), ('knock', 0.5, 39.0, True), ('release', 0.75, 45.0, True)]
    assert record['events'][0]['output_s'] == pytest.approx(33 / 24)
    assert record['events_not_covered'] == [{'name': 'rearFootPlant', 'source_s': 1.25, 'output_frame': 57.0,
                                             'reason': 'after the 1.0000 s clip ends; another candidate covers it'}]
    assert candidate['clips']['idle']['events'] == [{'name': 'grip', 'time_s': 0.25},
                                                    {'name': 'knock', 'time_s': 0.5},
                                                    {'name': 'release', 'time_s': 0.75}]
    off = request(events=[{'name': 'grip', 'source_s': 0.25}, {'name': 'release', 'source_s': 0.76}])
    _, _, record = derive_interaction(packet, skeleton, off)
    assert record['events'][1]['output_frame'] == pytest.approx(45.24) and record['events'][1]['on_frame'] is False


def test_an_unreachable_anchor_is_refused_with_its_distance_and_nothing_is_derived():
    packet, skeleton = packet_fixture()
    far = request(anchor={'id': 'door.handle', 'surface_normal': [0, 0, 1],
                          'calibration': {'method': 'explicit', 'position_cm': [0, 4, 0]}})
    before = copy.deepcopy(packet)
    with pytest.raises(InteractionRefused) as refused:
        derive_interaction(packet, skeleton, far)
    message = str(refused.value)
    assert 'anchor door.handle is out of reach of left_palm' in message
    assert 'unreachable contact at 0.2000s' in message
    assert '4.5-4.5 cm from the anchor' in message and 'the limb reaches 2.8 cm' in message
    assert packet == before


def test_the_anchor_can_be_calibrated_from_the_effector_itself():
    packet, skeleton = packet_fixture()
    calibrated = request(anchor={'id': 'door.handle', 'surface_normal': [0, 0, 1],
                                 'calibration': {'method': 'effector_at', 'source_s': 0.25,
                                                 'adjust_cm': [0, 0.5, 0]}})
    _, _, record = derive_interaction(packet, skeleton, calibrated)
    calibration = record['anchor']['calibration']
    assert calibration['method'] == 'effector_at' and calibration['effector_point_cm'] == [0, 0, 0]
    assert record['anchor']['position_cm'] == [0, 0.5, 0]
    assert record['baseline_contact']['tangential_drift_mm'] == pytest.approx(5.0)
    assert record['candidate_contact']['passed'] is True
    late = copy.deepcopy(calibrated)
    late['anchor']['calibration']['source_s'] = 3.0
    with pytest.raises(InteractionRefused, match='outside the 1.0000 s clip'):
        derive_interaction(packet, skeleton, late)


@pytest.mark.parametrize('change, message', [
    ({'schema': 'reference-asset-compiler.interaction-request.v2'},
     'unsupported request .*v2.*accepts reference-asset-compiler.interaction-request.v1'),
    ({'surprise': 1}, 'unknown request fields: surprise'),
    ({'effector': {'name': 'left_palm', 'chain': ['thigh', 'foot'], 'offset_cm': [0, 0, 0]}}, 'three consecutive'),
    ({'contact': {'opens': 'grip', 'closes': 'slam'}}, 'must name declared events'),
    ({'contact': {'opens': 'grip', 'closes': 'release', 'actor_velocity_cm_s': [10, 0, 0]}}, 'stationary actor'),
    ({'placement': {'rate': {'numerator': 24, 'denominator': 0}, 'clip_start_frame': 27}}, 'positive integer'),
    ({'anchor': {'id': 'door.handle', 'surface_normal': [0, 0, 0],
                 'calibration': {'method': 'explicit', 'position_cm': [0, 0, 0]}}}, 'must not be zero'),
    ({'anchor': {'id': 'door.handle', 'surface_normal': [0, 0, 1], 'calibration': {'method': 'guess'}}},
     'explicit or effector_at'),
    ({'events': [{'name': 'grip', 'source_s': 0.2}, {'name': 'grip', 'source_s': 0.4}]}, 'unique name'),
    ({'tolerances': {'drift_mm': 10, 'feel': 1}}, 'drift_mm and penetration_mm only'),
])
def test_malformed_requests_are_refused_before_anything_is_read(change, message):
    with pytest.raises(InteractionRefused, match=message):
        validate_request(request(**change))


def test_the_compiler_refuses_what_version_one_cannot_hold():
    packet, skeleton = packet_fixture()
    moving = copy.deepcopy(packet)
    moving['clips']['idle']['root_motion'] = True
    with pytest.raises(InteractionRefused, match='root motion'):
        derive_interaction(moving, skeleton, request())
    with pytest.raises(InteractionRefused, match='clip walk is not in the packet'):
        derive_interaction(packet, skeleton, request(clip='walk'))
    late = request(events=[{'name': 'grip', 'source_s': 0.25}, {'name': 'release', 'source_s': 1.2}])
    with pytest.raises(InteractionRefused, match='release at 1.2 s is outside the 1.0000 s clip'):
        derive_interaction(packet, skeleton, late)
    backwards = request(contact={'opens': 'release', 'closes': 'grip'})
    with pytest.raises(InteractionRefused, match='open before it closes'):
        derive_interaction(packet, skeleton, backwards)
    tight = request(events=[{'name': 'grip', 'source_s': 0.05}, {'name': 'release', 'source_s': 0.5}])
    with pytest.raises(InteractionRefused, match='no room to ease'):
        derive_interaction(packet, skeleton, tight)
    absent = request(effector={'name': 'left_palm', 'chain': ['thigh', 'shin', 'foot'], 'offset_cm': [0, 0, 0]})
    with pytest.raises(InteractionRefused, match='absent from the skeleton: shin'):
        derive_interaction(packet, skeleton, absent)


def test_the_stage_is_listed_with_the_request_version_it_accepts():
    stage = STAGES[OPERATION]
    assert stage['produces'] == RECEIPT_SCHEMA and stage['accepts'] == (REQUEST_SCHEMA,)
    listed = {s['stage']: s for s in describe_stages(ROOT, blender=None)['stages']}[OPERATION]
    assert listed['accepts'] == [REQUEST_SCHEMA] and listed['produces'] == RECEIPT_SCHEMA
    assert listed['arguments'] == ['source', 'output', 'report'] and listed['output_suffix'] == '.glb'
    with pytest.raises(StageError, match='Unknown stage interaction-candidate-v2'):
        run_stage('interaction-candidate-v2', ROOT / 'pyproject.toml', ROOT / 'x.glb', ROOT / 'x.json',
                  repo_root=ROOT)


def test_an_unreachable_anchor_through_the_stage_writes_nothing(tmp_path):
    recipe = write_recipe(tmp_path)
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request(binding(recipe), anchor={
        'id': 'door.handle', 'surface_normal': [0, 0, 1],
        'calibration': {'method': 'explicit', 'position_cm': [0, 4, 0]}})))
    out = tmp_path / 'out'
    out.mkdir()
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started: the request is refused before any export')
    result = run_stage(OPERATION, source, out / 'candidate.glb', out / 'receipt.json', repo_root=ROOT,
                       blender=str(blender))
    assert result['ok'] is False and result['exit_code'] == 1
    assert result['error'].startswith('anchor door.handle is out of reach of left_palm')
    assert sorted(p.name for p in out.iterdir()) == []


def test_a_request_bound_to_another_recipe_is_refused(tmp_path):
    recipe = write_recipe(tmp_path)
    stale = binding(recipe)
    stale['sha256'] = 'f' * 64
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request(stale)))
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started')
    result = run_stage(OPERATION, source, tmp_path / 'candidate.glb', tmp_path / 'receipt.json', repo_root=ROOT,
                       blender=str(blender))
    assert result['ok'] is False and result['error'].startswith('hash mismatch') and 'recipe.json' in result['error']
    assert not (tmp_path / 'candidate.glb').exists() and not (tmp_path / 'receipt.json').exists()


def _stage_script():
    import importlib.util
    spec = importlib.util.spec_from_file_location('interaction_candidate', ROOT / 'scripts/anim/interaction_candidate.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


FAKE_BLENDER = '''
import json, os, sys
args = sys.argv[sys.argv.index('--') + 1:]
value = lambda flag: args[args.index(flag) + 1]
name, _, rest = value('--point').partition('=')
assert name == 'contact' and rest.startswith('foot:'), rest
fps, clip = int(value('--fps')), value('--clips')
shift = float(os.environ.get('FAKE_DRIFT_CM', '0'))
def samples(hz):
    times = [i / hz for i in range(hz + 1)]
    inside = lambda t: 0.25 <= t <= 0.75
    return {'times_s': times, 'points_cm': {'contact': [[0, 0.8 + (shift if inside(t) and t > 0.5 else 0), 0.6]
                                                        for t in times]}}
trace = {'clips': {clip: {'samples': {'source': samples(fps), '60': samples(60), '120': samples(120)}}}}
open(value('--out'), 'x').write(json.dumps(trace))
'''


def _fake_blender(tmp_path):
    import os
    import sys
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


@pytest.mark.parametrize('drift_cm, passed', [(0.0, True), (2.0, False)])
def test_the_reopened_file_is_measured_against_the_same_anchor(tmp_path, monkeypatch, drift_cm, passed):
    stage = _stage_script()
    packet, skeleton = packet_fixture()
    _, _, record = derive_interaction(packet, skeleton, request())
    monkeypatch.setenv('FAKE_DRIFT_CM', str(drift_cm))
    exported = tmp_path / 'animated.glb'
    exported.write_bytes(b'glb')
    measured = stage.reopened_contact(exported, request(), record, 10, _fake_blender(tmp_path),
                                      tmp_path / 'reopened.trace.json')
    assert measured['passed'] is passed
    assert set(measured['by_rate']) == {'source', '60', '120'}
    assert measured['tangential_drift_mm'] == pytest.approx(10 * drift_cm)
    assert measured['by_rate']['120']['samples'] == 61 and measured['by_rate']['source']['samples'] == 5
    assert stage.contact_passed(record, {'glb': measured, 'fbx': measured}) is passed
    assert stage.contact_passed(record, {}) is False


def test_only_the_chain_may_change():
    from reference_asset_compiler.animation_interaction import _untouched
    packet, _ = packet_fixture()
    before = packet['clips']['idle']
    after = copy.deepcopy(before)
    after['tracks']['calf'][3][0] += 1
    assert _untouched(before, after, ['thigh', 'calf', 'foot'], packet['bones'])['only_chain_changed'] is True
    after['tracks']['pelvis'][3][0] += 1
    assert _untouched(before, after, ['thigh', 'calf', 'foot'], packet['bones']) == {
        'only_chain_changed': False, 'other_bones_changed': ['pelvis']}


def test_an_existing_output_or_report_is_never_replaced(tmp_path):
    recipe = write_recipe(tmp_path)
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request(binding(recipe))))
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'receipt.json').write_text('an earlier receipt')
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started')
    result = run_stage(OPERATION, source, out / 'candidate.glb', out / 'receipt.json', repo_root=ROOT,
                       blender=str(blender))
    assert result['ok'] is False and 'choose a fresh output and report' in result['error']
    assert sorted(p.name for p in out.iterdir()) == ['receipt.json']
    assert (out / 'receipt.json').read_text() == 'an earlier receipt'


def test_the_stage_hands_over_only_a_glb_on_the_source_skeleton_keying_only_its_joints(tmp_path):
    # P04 blocker 1: Framewright refused the real candidate for keying "Rig" and for a
    # rest pose 2.3e-6 away from the library's. The stage now refuses both itself.
    from animation_fixtures import leg_glb
    stage = _stage_script()
    source = tmp_path / 'library.glb'
    source.write_bytes(leg_glb())
    good, rig, drifted = tmp_path / 'good.glb', tmp_path / 'rig.glb', tmp_path / 'drifted.glb'
    good.write_bytes(leg_glb())
    rig.write_bytes(leg_glb(extra_targets=('Rig',)))
    drifted.write_bytes(leg_glb(rest={'pelvis': {'translation': [0.0, 0.0200023, 0.0]}}))
    checked = stage.kept_skeleton({'baseline': good, 'candidate': good}, source)
    assert checked['candidate']['equal'] is True and checked['candidate']['animated_non_joints'] == []
    with pytest.raises(InteractionRefused, match='candidate GLB does not keep the source skeleton: '
                                                 'animation moves nodes that are not joints, starting with Rig'):
        stage.kept_skeleton({'baseline': good, 'candidate': rig}, source)
    with pytest.raises(InteractionRefused, match='baseline GLB does not keep the source skeleton: rest transforms'):
        stage.kept_skeleton({'baseline': drifted, 'candidate': good}, source)


def test_a_recipe_without_its_library_glb_is_refused_before_any_export(tmp_path):
    recipe = write_recipe(tmp_path)
    data = json.loads(recipe.read_text())
    data['provider']['components'][0]['artifact'] = binding(tmp_path / 'clips.json')
    recipe.write_text(json.dumps(data))
    source = tmp_path / 'request.json'
    source.write_text(json.dumps(request(binding(recipe))))
    out = tmp_path / 'out'
    out.mkdir()
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started: refused before any export')
    result = run_stage(OPERATION, source, out / 'candidate.glb', out / 'receipt.json', repo_root=ROOT,
                       blender=str(blender))
    assert result['ok'] is False and 'does not bind the GLB its skeleton was imported from' in result['error']
    assert list(out.iterdir()) == []
