import copy
import json

import pytest

from reference_asset_compiler import cli
from reference_asset_compiler.motion_trace import (compare_dispatch, compare_traces, simulate_dispatch,
                                                   simulate_turn, validate_trace)

LANDMARKS = ['root', 'hips', 'hand.L']


def samples(times, travel=(0.0, 0.0, 0.0)):
    end = times[-1] or 1
    root = [[travel[0] * t / end, travel[1] * t / end, travel[2] * t / end] for t in times]
    return {'times_s': list(times), 'root_cm': root, 'root_heading_change_deg': [0.0] * len(times),
            'landmarks_cm': {'root': [list(p) for p in root],
                             'hips': [[p[0], p[1], 90 + p[2]] for p in root],
                             'hand.L': [[30 + p[0], 10 * t + p[1], 120] for t, p in zip(times, root)]}}


def trace(consumer='native', travel=(0.0, 0.0, 0.0), events=None):
    clip = {'fps': 10, 'frames': 11, 'duration_s': 1.0, 'events': events or [], 'samples': {}}
    clip['samples']['source'] = samples([i / 10 for i in range(11)], travel)
    for hz in (30, 60, 120):
        clip['samples'][str(hz)] = samples([i / hz for i in range(hz + 1)], travel)
    return {'schema': 'reference-asset-compiler.motion-trace.v1', 'consumer': consumer, 'landmarks': LANDMARKS,
            'rest_landmarks_cm': {'root': [0, 0, 0], 'hips': [0, 0, 90], 'hand.L': [60, 0, 140]},
            'clips': {'Reach': clip}}


def findings(report, consumer):
    return report['consumers'][consumer]['findings']


def test_identical_consumers_agree_and_say_so():
    report = compare_traces(trace(), [trace('copy')])
    assert report['consumers']['copy']['within_threshold'] is True
    assert findings(report, 'copy') == []
    assert report['human_approved'] is False and report['gameplay_tested'] is False


def test_the_first_sample_beyond_one_millimetre_is_reported_with_its_landmark():
    candidate = trace('engine')
    hand = candidate['clips']['Reach']['samples']['source']['landmarks_cm']['hand.L']
    hand[6][1] += 0.05  # 0.5 mm: under the alarm
    hand[7][1] += 0.2  # 2 mm at 0.7 s: the first divergence
    hand[9][1] += 0.5  # 5 mm later: the worst, not the first
    report = compare_traces(trace(), [candidate])
    row = report['consumers']['engine']['clips']['Reach']['rates']['source']
    assert row['first_divergence'] == {'time_s': 0.7, 'sample': 7, 'landmark': 'hand.L', 'mm': pytest.approx(2.0)}
    assert row['worst'] == {'mm': pytest.approx(5.0), 'landmark': 'hand.L', 'time_s': 0.9}
    assert report['consumers']['engine']['within_threshold'] is False
    assert [f['kind'] for f in findings(report, 'engine')] == ['pose diverges']


def test_half_a_millimetre_is_inside_the_alarm():
    candidate = trace('engine')
    candidate['clips']['Reach']['samples']['60']['landmarks_cm']['hips'][30][2] += 0.05
    report = compare_traces(trace(), [candidate])
    assert report['consumers']['engine']['within_threshold'] is True
    assert report['consumers']['engine']['clips']['Reach']['rates']['60']['worst']['mm'] == pytest.approx(0.5)


def test_a_consumer_that_samples_differently_is_not_compared_point_by_point():
    candidate = trace('engine')
    shorter = candidate['clips']['Reach']['samples']['120']
    for key in ('times_s', 'root_cm', 'root_heading_change_deg'):
        shorter[key] = shorter[key][:-1]
    shorter['landmarks_cm'] = {k: v[:-1] for k, v in shorter['landmarks_cm'].items()}
    report = compare_traces(trace(), [candidate])
    assert {'kind': 'sampling differs', 'clip': 'Reach', 'rate': '120',
            'detail': '120 samples against 121'} in findings(report, 'engine')


def test_events_that_vanish_or_move_fail_and_float_requantization_is_recorded():
    authored = [{'name': 'grip', 'time_s': 0.2}, {'name': 'release', 'time_s': 0.6}]
    missing = compare_traces(trace(events=authored), [trace('glb')])
    kinds = [f['kind'] for f in findings(missing, 'glb')]
    assert kinds == ['events differ']
    assert findings(missing, 'glb')[0]['detail']['missing'] == ['grip', 'release']
    moved = compare_traces(trace(events=authored), [trace('engine', events=[
        {'name': 'grip', 'time_s': 0.3}, {'name': 'release', 'time_s': 0.600000024}])])
    detail = findings(moved, 'engine')[0]['detail']
    assert detail['moved'] == [{'name': 'grip', 'reference_s': 0.2, 'candidate_s': 0.3}]
    assert findings(moved, 'engine')[1]['kind'] == 'event times requantized'
    same = compare_traces(trace(events=authored), [trace('engine', events=list(reversed(authored)))])
    assert findings(same, 'engine') == []


def test_renamed_bones_an_extra_root_and_a_changed_rest_pose_are_findings():
    candidate = trace('engine')
    candidate['bone_names'] = {'root': 'root', 'hips': 'hips', 'hand.L': 'hand_L'}
    candidate['skeleton_bones'] = ['Rig', 'root', 'hips', 'hand_L']
    candidate['rest_landmarks_cm'] = {'root': [0, 0, 0], 'hips': [0, 0, 90], 'hand.L': [30, 0, 100]}
    report = compare_traces(trace(), [candidate], packet_bones=['root', 'hips', 'hand.L'])
    kinds = {f['kind']: f for f in findings(report, 'engine')}
    assert kinds['bone names changed']['detail'] == {'hand.L': 'hand_L'}
    assert kinds['skeleton differs']['extra'] == ['Rig'] and kinds['skeleton differs']['consumer_root'] == 'Rig'
    assert kinds['rest pose differs from the reference bind pose']['worst_landmark'] == 'hand.L'
    assert kinds['rest pose differs from the reference bind pose']['mm'] == pytest.approx(500.0)
    # The pose itself still agrees: a pose trace cannot see any of the three.
    assert report['consumers']['engine']['within_threshold'] is True


def test_root_motion_left_in_the_pose_is_not_extracted():
    authored = trace(travel=(0, 400, 0))
    engine = trace('engine', travel=(0, 400, 0))
    engine['clips']['Reach']['root_motion_extracted_source'] = copy.deepcopy(
        engine['clips']['Reach']['samples']['source'])
    report = compare_traces(authored, [engine])
    found = [f for f in findings(report, 'engine') if f['kind'] == 'root motion not extracted']
    assert found and found[0]['left_in_pose_cm'] == [0.0, 400.0, 0.0] and found[0]['extracted_cm'] == [0.0, 0.0, 0.0]
    engine['clips']['Reach']['root_motion_extracted_source'] = samples([i / 10 for i in range(11)])
    report = compare_traces(authored, [engine])
    assert not [f for f in findings(report, 'engine') if f['kind'] == 'root motion not extracted']
    assert report['consumers']['engine']['clips']['Reach']['root_extraction']['extracted_travel_cm'] == [0, 400, 0]


def _packet_exporter(monkeypatch):
    """scripts/blender/animation_packet.py, loaded without Blender for its pure helpers."""
    import importlib.util
    import sys
    import types
    from pathlib import Path
    mathutils = types.ModuleType('mathutils')
    mathutils.Matrix = types.SimpleNamespace(Diagonal=lambda values: values)
    mathutils.Quaternion = mathutils.Vector = object
    monkeypatch.setitem(sys.modules, 'bpy', types.ModuleType('bpy'))
    monkeypatch.setitem(sys.modules, 'mathutils', mathutils)
    monkeypatch.setattr(sys, 'path', list(sys.path))
    path = Path(__file__).resolve().parents[1] / 'scripts/blender/animation_packet.py'
    spec = importlib.util.spec_from_file_location('animation_packet_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_native_root_bone_stays_the_fbx_top_bone_so_unreal_can_extract_its_travel(monkeypatch):
    exporter = _packet_exporter(monkeypatch)
    # Unreal makes any other top node a new, motionless root bone and takes root motion
    # from it; "Armature" is the one name it drops (G01: Roll_RM kept all 499 cm in the pose).
    assert exporter.fbx_root_name(['root', 'DEF-hips', 'DEF-hand.L'], 'Rig') == 'Armature'
    # A synthetic packet root is the armature object's own animation: it must stay a bone.
    assert exporter.fbx_root_name(['DEF-hips', 'DEF-hand.L'], 'Rig') == 'Rig'


def test_traces_are_validated_before_comparison():
    bad = trace()
    bad['schema'] = 'something else'
    with pytest.raises(ValueError, match='motion-trace.v1'):
        validate_trace(bad)
    bad = trace()
    bad['clips']['Reach']['samples']['30']['landmarks_cm']['hips'][3] = [0, float('nan'), 0]
    with pytest.raises(ValueError, match='finite'):
        validate_trace(bad)
    bad = trace()
    del bad['clips']['Reach']['samples']['120']
    with pytest.raises(ValueError, match='no 120 samples'):
        validate_trace(bad)
    with pytest.raises(ValueError, match='different landmarks'):
        other = trace('engine')
        other['landmarks'] = ['root', 'hips', 'hand.R']
        other['clips']['Reach']['samples'] = {r: dict(s, landmarks_cm={
            'root': s['landmarks_cm']['root'], 'hips': s['landmarks_cm']['hips'], 'hand.R': s['landmarks_cm']['hand.L']})
            for r, s in other['clips']['Reach']['samples'].items()}
        compare_traces(trace(), [other])


EVENTS = [{'name': 'grip', 'time_s': 0.625}, {'name': 'knock', 'time_s': 0.875}, {'name': 'release', 'time_s': 1.375}]


def test_events_fire_once_on_their_first_crossing_and_the_contact_releases_once():
    run = simulate_dispatch(EVENTS, 2.0, 24, ('grip', 'release'))
    assert [(f['name'], f['tick']) for f in run['fired']] == [('grip', 15), ('knock', 21), ('release', 33)]
    assert run['releases'] == [{'tick': 33, 'by': 'release'}]
    assert run['fired_once'] and run['released_once'] and not run['stuck_contact']
    exact = simulate_dispatch([{'name': 'start', 'time_s': 0.0}], 1.0, 30)
    assert exact['fired'][0]['tick'] == 0


@pytest.mark.parametrize('cancel, names, released_by', [
    (0.5, [], []), (1.0, ['grip', 'knock'], ['cancel']), (1.6, ['grip', 'knock', 'release'], ['release'])])
def test_cancellation_stops_events_and_releases_an_open_contact_exactly_once(cancel, names, released_by):
    run = simulate_dispatch(EVENTS, 2.0, 60, ('grip', 'release'), cancel)
    assert [f['name'] for f in run['fired']] == names
    assert [r['by'] for r in run['releases']] == released_by
    assert run['released_once'] and not run['stuck_contact']
    assert all(f['time_s'] < cancel for f in run['fired'])


def test_a_requantized_marker_on_a_tick_boundary_fires_one_tick_late():
    authored = [{'name': 'takeoff', 'time_s': 0.2}]
    reloaded = [{'name': 'takeoff', 'time_s': 0.200000003}]
    report = compare_dispatch(authored, reloaded, 1.0, rates=(30, 60, 120))
    assert [(f['rate_hz'], f['reference_tick'], f['candidate_tick']) for f in report['failures']] == [
        (30, 6, 7), (60, 12, 13), (120, 24, 25)]
    assert report['failures'][0]['late_ms'] == pytest.approx(1000 / 30)
    assert report['scope'].startswith('simulation')
    assert compare_dispatch(authored, authored, 1.0)['passed'] is True


def test_a_turn_bends_extracted_travel_and_unextracted_travel_leaves_the_capsule():
    authored = trace(travel=(0, 400, 0))['clips']['Reach']['samples']['source']
    straight = simulate_turn(authored, None, 0.0, 0.5)
    assert straight['capsule_end_cm'] == pytest.approx([0, 400, 0], abs=1e-6)
    turned = simulate_turn(authored, None, 90.0, 0.5)
    assert turned['capsule_end_cm'] == pytest.approx([-200, 200, 0], abs=1e-6)
    assert turned['max_mesh_capsule_separation_cm'] == 0
    stuck = simulate_turn(authored, {'samples': authored, 'extracted': authored}, 90.0, 0.5)
    assert stuck['capsule_travel_cm'] == pytest.approx(0, abs=1e-9)
    assert stuck['max_mesh_capsule_separation_cm'] == pytest.approx(400)


def test_trace_compare_command_writes_a_comparison(tmp_path, capsys):
    reference, candidate = tmp_path / 'a.json', tmp_path / 'b.json'
    reference.write_text(json.dumps(trace()))
    moved = trace('engine')
    moved['clips']['Reach']['samples']['30']['landmarks_cm']['root'][4][0] += 0.3
    candidate.write_text(json.dumps(moved))
    output = tmp_path / 'comparison.json'
    assert cli.main(['animation', 'trace-compare', str(reference), str(candidate), '--output', str(output)]) == 0
    written = json.loads(output.read_text())
    assert written['consumers']['engine']['clips']['Reach']['rates']['30']['first_divergence']['sample'] == 4
    # Retained evidence: the same answer may be written again, a different one may not.
    assert cli.main(['animation', 'trace-compare', str(reference), str(candidate), '--output', str(output)]) == 0
    assert cli.main(['animation', 'trace-compare', str(reference), str(reference), '--output', str(output)]) == 2
    assert 'refusing to overwrite' in capsys.readouterr().err


def _script(relative):
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / relative
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_baseline_driver_runs_unreal_only_in_a_marked_sandbox(tmp_path):
    import types
    driver = _script('scripts/anim/consumer_baseline.py')
    project = tmp_path / 'Game' / 'Game.uproject'
    project.parent.mkdir()
    project.write_text('{}')
    args = types.SimpleNamespace(sandbox=project, unreal_cmd='never-run.exe')
    with pytest.raises(ValueError, match='marked RAC sandbox'):
        driver.unreal(args, 'import', tmp_path / 'out.json', 'Trace_a', None, tmp_path / 'p.json')
    (project.parent / 'rac-sandbox.json').write_text(json.dumps({'schema': 'something else'}))
    with pytest.raises(ValueError, match='marked RAC sandbox'):
        driver.unreal(args, 'import', tmp_path / 'out.json', 'Trace_a', None, tmp_path / 'p.json')
    made = driver.sandbox(tmp_path / 'Sandbox')
    marker = json.loads((made.parent / 'rac-sandbox.json').read_text())
    assert marker['schema'] == driver.SANDBOX_SCHEMA and json.loads(made.read_text())['Plugins']
    with pytest.raises(FileExistsError):
        driver.sandbox(tmp_path / 'Sandbox')


def test_the_unreal_trace_refuses_a_project_without_the_sandbox_marker(tmp_path, monkeypatch):
    import runpy
    import sys
    import types
    project = tmp_path / 'UserGame'
    project.mkdir()
    errors = []
    fake = types.ModuleType('unreal')
    fake.Paths = types.SimpleNamespace(project_dir=lambda: str(project),
                                       convert_relative_path_to_full=lambda p: p)
    fake.log_error, fake.log = errors.append, errors.append
    fake.EditorAssetLibrary = types.SimpleNamespace(
        does_directory_exist=lambda *_: pytest.fail('touched the project before the guard'))
    monkeypatch.setitem(sys.modules, 'unreal', fake)
    output = tmp_path / 'trace.json'
    for mode in ('import', 'trace'):
        monkeypatch.setenv('RAC_TRACE_MODE', mode)
        monkeypatch.setenv('RAC_TRACE_OUTPUT', str(output))
        monkeypatch.setenv('RAC_TRACE_FOLDER', 'Trace_a')
        monkeypatch.setenv('RAC_TRACE_PACKET', str(tmp_path / 'missing.json'))
        with pytest.raises(ValueError, match='marked RAC sandbox'):
            runpy.run_path(str(_script_path('scripts/ue5/trace_reloaded_clips.py')))
        failure = output.with_suffix('.failed.json')
        assert 'marked RAC sandbox' in json.loads(failure.read_text())['error']
        failure.unlink()
    assert not output.exists() and errors


def _script_path(relative):
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / relative


def test_the_armature_object_is_keyed_only_when_it_stands_in_for_a_root_bone(monkeypatch):
    exporter = _packet_exporter(monkeypatch)
    rooted = ['root', 'DEF-hips', 'DEF-hand.L']
    # P04 blocker 1: a skeleton with its own root bone keyed its armature node "Rig" with
    # constant identity channels, and Framewright refused the clip for moving a non-bone.
    assert exporter.armature_carries_root(rooted, [{'tracks': {'root': [], 'DEF-hips': []}}]) is False
    # Without a root bone a packet root track is the armature object's own animation, and
    # every clip in the bundle keys it so one clip's travel cannot leak into another.
    rootless = ['DEF-hips', 'DEF-hand.L']
    assert exporter.armature_carries_root(rootless, [{'tracks': {'DEF-hips': []}},
                                                     {'tracks': {'root': [], 'DEF-hips': []}}]) is True
    assert exporter.armature_carries_root(rootless, [{'tracks': {'DEF-hips': []}}]) is False
