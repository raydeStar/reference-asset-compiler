"""scripts/ue5/motion_playtest.py: the cooked playtest's receipt measures and checks; it never judges."""
import copy
import importlib.util
import json
import os
import shutil
import zipfile
from fractions import Fraction
from pathlib import Path

import pytest

from reference_asset_compiler import motion_package as mp

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


playtest = load('motion_playtest', 'scripts/ue5/motion_playtest.py')
trace_check = load('motion_trace_check_for_playtest', 'scripts/ue5/motion_trace_check.py')
fixture = load('motion_package_fixture', 'tests/test_motion_package.py')
sandbox_tool = load('motion_sandbox', 'scripts/ue5/motion_sandbox.py')

INTERACTION = {'schema': playtest.INTERACTION_SCHEMA,
               'anchor': {'id': 'door.handle', 'position_cm': [14.2, 54.3, 127.59], 'surface_normal': [0.0, -2.0, 0.0]}}
REFUSAL = 'warp refused: an in-place clip has no root travel to warp'


def make_package(root, interaction=INTERACTION):
    receipts = [fixture.put(root, 'receipts/build.json', {'schema': 'fixture-receipt'})]
    if interaction is not None:
        receipts.append(fixture.put(root, 'receipts/reach-receipt.json', interaction))
    return fixture.package(root, receipts=receipts)


def scenario_trace(clip, hz, case, start=40, cancel=None, by=None, move=0.0, warp=False, tail=3):
    """A trace as the playtest director writes it when the performer follows the rule."""
    duration = Fraction(clip['frames'] - 1) / Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
    rule = mp.dispatch(clip['events'], hz, duration, start, cancel, ('grip', 'release'))
    stopped = rule['cancel_tick'] is not None
    exit_tick = rule['cancel_tick'] if stopped else rule['end_tick']
    kinds = {e['name']: e['kind'] for e in clip['events']}
    released = [{'by': 'event:release' if r['by'] == 'release' else (by if r['by'] == 'cancel' else r['by']),
                 'tick': r['tick']} for r in rule['contact_released']]
    grip = next((f['tick'] for f in rule['fired'] if f['name'] == 'grip'), None)
    let_go = released[0]['tick'] if released else None
    frames = []
    for tick in range(start - 1, exit_tick + tail + 1):
        held = grip is not None and grip <= tick < let_go
        pushed = min(tick, exit_tick) - start + 1 if move and tick >= start else 0
        hand = [50.0 + 0.1 * (tick - start), -14.0, 128.0]
        frames.append({
            'tick': tick, 'game_time_s': tick / hz, 'game_dt_s': 1 / hz, 'app_dt_s': 1 / hz, 'wall_ms': 1000 / hz,
            'game_thread_ms': 1.5, 'render_thread_ms': 2.0, 'rhi_thread_ms': 0.5, 'gpu_ms': 2.5,
            'capsule': [-move * pushed / hz, 0.0, 88.5], 'root_component': [0.0, 0.0, 0.0], 'hand': hand,
            'knob': [hand[0] + 1.0, hand[1], hand[2]] if held else [54.3, -14.2, 128.1],
            'active': start <= tick < exit_tick, 'contact_open': held, 'prop_attached': held, 'ik_enabled': False,
            'move_input': bool(move) and start <= tick <= exit_tick, 'ik_alpha': 0.0, 'curve': 1.0 if held else 0.0,
            'montage_position': (tick - start) / hz, 'montage_weight': 1.0})
    trace = {
        'schema': playtest.TRACE_SCHEMA, 'test': 'RAC.Playtest.Exit' if stopped else 'RAC.Playtest.Performance',
        'case': case, 'tick_hz': hz, 'simulation': 'cooked Development game', 'clip': clip['id'],
        'clips': {clip['id']: f'r{clip["revision"]} /Game/RACMotion/Clips/reach/r1/Reach'},
        'package_id': 'fixture-a', 'content_sha256': mp.clip_content_sha256(clip), 'root_motion': clip['root_motion'],
        'look': 'what to look at',
        'playback': {'start_tick': start, 'end_tick': rule['end_tick'],
                     'fired': [{'name': f['name'], 'kind': kinds[f['name']], 'tick': f['tick'], 'scheduled_tick': f['tick'],
                                'game_time_s': f['tick'] / hz} for f in rule['fired']],
                     'engine_notifies': [{'name': f['name'], 'tick': f['tick']} for f in rule['fired']],
                     'contact_released': released,
                     'exits': [{'by': by if stopped else 'end', 'tick': exit_tick, 'contact_was_open': False,
                                'prop_was_attached': False, 'ik_was_enabled': False}]},
        'refusals': [REFUSAL] if warp else [],
        'move': {'speed_cm_s': move, 'direction': [-1.0, 0.0, 0.0],
                 'input_ticks': exit_tick - start + 1 if move else 0},
        'warp': {'requested': warp, 'applied': False, 'target': [30.0, 40.0, 88.5], 'bound_cm': 60.0} if warp
        else {'requested': False, 'applied': False},
        'frames': frames, 'problem': None}
    if cancel is not None:
        trace.update(at={'numerator': cancel.numerator, 'denominator': cancel.denominator}, at_s=float(cancel), by=by,
                     stop_tick=mp.cancel_tick(cancel, hz, start))
    if move:
        trace['test'] = 'RAC.Playtest.Move'
    if warp:
        trace['test'] = 'RAC.Playtest.Warp'
    return trace


CASES = [('performance', {}), ('move', {'move': 40.0}), ('warp', {'warp': True}),
         ('cancel-before-grip', {'cancel': Fraction(1, 8), 'by': 'cancel'}),
         ('cancel-during-contact', {'cancel': Fraction(1, 3), 'by': 'cancel'}),
         ('cancel-on-knock-tick', {'cancel': Fraction(1, 2), 'by': 'cancel'}),
         ('cancel-after-release', {'cancel': Fraction(7, 8), 'by': 'cancel'}),
         ('interrupt-during-contact', {'cancel': Fraction(1, 3), 'by': 'interrupted'})]


def write_rate(runs, clip, hz, csv_rows=20):
    folder = runs / f'{hz}hz'
    (folder / 'traces').mkdir(parents=True)
    for index, (case, options) in enumerate(CASES):
        trace = scenario_trace(clip, hz, case, start=40 + 100 * index, **options)
        (folder / 'traces' / f'{index + 1:02d}-{case}-{hz}hz.json').write_text(json.dumps(trace), encoding='utf-8')
    run = {'schema': playtest.RUN_SCHEMA, 'engine': '5.8.0', 'build_configuration': 'Development', 'cooked': True,
           'rhi': 'D3D12', 'gpu_adapter': 'test adapter', 'tick_hz': hz,
           'timing': {'use_fixed_frame_rate': True, 'fixed_frame_rate': float(hz)},
           'clip': {'id': clip['id'], 'revision': clip['revision'], 'package_id': 'fixture-a',
                    'content_sha256': mp.clip_content_sha256(clip), 'asset': '/Game/RACMotion/Clips/reach/r1/Reach'},
           'problems': [], 'completed': True, 'exit_code': 0}
    (folder / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    runner = {'schema': playtest.RUNNER_SCHEMA, 'tick_hz': hz, 'launched': True, 'exit_code': 0, 'timed_out': False,
              'wall_seconds': 20.0, 'pid': 4242, 'insights_trace': f'insights-{hz}hz.utrace', 'insights_trace_bytes': 1000,
              'log': 'game.log', 'crash_check': {'clean': True}}
    (folder / 'runner.json').write_text(json.dumps(runner), encoding='utf-8')
    # The layout Unreal writes: EVENTS first, rows that grow as stats appear, the full header
    # again at the end and a metadata row last.
    lines = ['EVENTS,FrameTime,GameThreadTime,RenderThreadTime']
    lines += [f',{1000 / hz:.3f},1.5,2.0' if i < 2 else f'{"RAC start##0.1" if i == 2 else ""},{1000 / hz:.3f},1.5,2.0,'
              f'{2.0 + i % 3}' for i in range(csv_rows)]
    lines += ['EVENTS,FrameTime,GameThreadTime,RenderThreadTime,GPUTime',
              '[HasHeaderRowAtEnd],1,[platform],Windows,[commandline],"x -y"']
    (folder / f'frames-{hz}hz.csv').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return folder


@pytest.fixture
def played(tmp_path):
    package_root = tmp_path / 'package'
    manifest = make_package(package_root)
    runs = tmp_path / 'runs'
    for hz in playtest.RATES:
        write_rate(runs, manifest['clips'][0], hz)
    return package_root, runs, manifest


def rewrite_trace(runs, hz, case, change):
    path = next((runs / f'{hz}hz' / 'traces').glob(f'*-{case}-{hz}hz.json'))
    trace = json.loads(path.read_text(encoding='utf-8'))
    change(trace)
    path.write_text(json.dumps(trace), encoding='utf-8')


def test_a_playtest_that_follows_the_rule_at_every_rate_passes_and_leaves_the_verdict_empty(played):
    package_root, runs, manifest = played
    receipt, reports = playtest.build_receipt(runs, [package_root])
    assert receipt['passed'], [r['problems'] for r in receipt['rates']]
    assert receipt['human_verdict'] is None and receipt['human_verdict_owner'] == 'the artist'
    assert 'bUseFixedFrameRate' in receipt['fixed_rate_method']
    for rate in receipt['rates']:
        hz = rate['tick_hz']
        assert rate['frames']['fixed_tick'] and rate['frames']['rate_held']
        assert rate['frames']['achieved_hz'] == pytest.approx(hz, rel=1e-6)
        assert rate['frames']['frame_ms']['p50'] == pytest.approx(1000 / hz, abs=1e-3)
        assert rate['frames']['gpu_ms']['max'] == 2.5
        assert rate['events_on_expected_ticks'] and rate['trace_check'] == {'playbacks': 8, 'mismatches': 0}
        assert rate['csv_profile']['frames'] == 20 and rate['csv_profile']['columns']['GPUTime']['max'] == 4.0
        assert [e['by'] for e in rate['exits']] == ['end'] * 3 + ['cancel'] * 4 + ['interrupted']
        assert all(e['tick'] == e['rule_tick'] for e in rate['exits'])
        assert rate['package']['content_matches_package'] and rate['package']['package_id'] == 'fixture-a'
        knock = next(s for s in rate['scenarios'] if s['case'] == 'cancel-on-knock-tick')
        assert [f['name'] for f in knock['fired']] == ['grip']
        assert knock['checks']['exit']['tick'] == hz // 2
        assert reports[hz]['mismatches'] == 0
    assert receipt['played'] == [receipt['rates'][0]['package']]


def cook_spelling(trace):
    """A cooked build reads 'release' back in the case its name table met first."""
    playback = trace['playback']
    for item in playback['fired'] + playback['engine_notifies']:
        item['name'] = item['name'].capitalize()
    for item in playback['contact_released']:
        item['by'] = item['by'].replace('event:release', 'event:Release')


def test_a_cooked_build_that_spells_an_event_in_another_case_is_matched_to_it(played):
    package_root, runs, _ = played
    for case, _options in CASES:
        rewrite_trace(runs, 60, case, cook_spelling)
    receipt, _ = playtest.build_receipt(runs, [package_root])
    assert receipt['passed'], [r['problems'] for r in receipt['rates']]
    performance = next(s for s in receipt['rates'][1]['scenarios'] if s['case'] == 'performance')
    assert [(f['name'], f['event']) for f in performance['fired']][-1] == ('Release', 'release')
    assert all(f['tick'] == f['rule_tick'] for f in performance['fired'])


def test_a_frame_that_did_not_advance_exactly_one_tick_breaks_the_fixed_tick(played):
    package_root, runs, _ = played
    rewrite_trace(runs, 60, 'performance', lambda t: t['frames'][5].update(app_dt_s=1 / 59))
    receipt, _ = playtest.build_receipt(runs, [package_root])
    rate = next(r for r in receipt['rates'] if r['tick_hz'] == 60)
    assert not receipt['passed'] and not rate['frames']['fixed_tick']
    assert all(r['passed'] for r in receipt['rates'] if r['tick_hz'] != 60)


def test_frames_that_came_slower_than_the_rate_mean_the_rate_was_not_held(played):
    package_root, runs, _ = played

    def slow(trace):
        for frame in trace['frames']:
            frame['wall_ms'] = 1000 / 100
    for case, _options in CASES:
        rewrite_trace(runs, 120, case, slow)
    receipt, _ = playtest.build_receipt(runs, [package_root])
    rate = next(r for r in receipt['rates'] if r['tick_hz'] == 120)
    assert not rate['frames']['rate_held'] and rate['frames']['achieved_hz'] == pytest.approx(100)
    assert rate['frames']['fixed_tick'] and not receipt['passed']


def test_a_gap_in_the_recorded_ticks_is_reported(played):
    package_root, runs, _ = played
    rewrite_trace(runs, 30, 'move', lambda t: t['frames'].pop(4))
    receipt, _ = playtest.build_receipt(runs, [package_root])
    move = next(s for s in receipt['rates'][0]['scenarios'] if s['case'] == 'move')
    assert not move['passed'] and move['contiguous']


@pytest.mark.parametrize('case, change, words', [
    ('performance', lambda t: t['playback']['fired'][1].update(tick=t['playback']['fired'][1]['tick'] + 1), 'fired'),
    ('cancel-on-knock-tick', lambda t: t['playback']['exits'][0].update(by='end'), 'exits'),
    ('cancel-during-contact', lambda t: [f.update(prop_attached=True) for f in t['frames'][-2:]], 'still held'),
    ('interrupt-during-contact', lambda t: t['frames'][-1].update(ik_alpha=0.3), 'still held'),
    ('performance', lambda t: t['frames'][-1].update(capsule=[0.5, 0.0, 88.5]), 'drifted'),
    ('move', lambda t: t['move'].update(input_ticks=t['move']['input_ticks'] + 30), 'moved the capsule'),
    ('warp', lambda t: t.update(refusals=[]), 'not refused'),
    ('performance', lambda t: next(f for f in t['frames'] if f['prop_attached']).update(knob=[0.0, 0.0, 0.0]),
     'held prop moved'),
    ('cancel-before-grip', lambda t: t.update(problem='the action did not exit within its length plus 3 s'), 'did not exit'),
])
def test_a_scenario_whose_mechanics_depart_is_reported(played, case, change, words):
    package_root, runs, _ = played
    rewrite_trace(runs, 60, case, change)
    receipt, _ = playtest.build_receipt(runs, [package_root])
    rate = next(r for r in receipt['rates'] if r['tick_hz'] == 60)
    scenario = next(s for s in rate['scenarios'] if s['case'] == case)
    assert not scenario['passed'] and not receipt['passed']
    assert any(words in p for p in scenario['problems']), scenario['problems']


@pytest.mark.parametrize('change, words', [
    (lambda run, runner: run['clip'].update(content_sha256='0' * 64), 'is not the package'),
    (lambda run, runner: run['clip'].update(package_id='fw-other'), 'in none of the packages'),
    (lambda run, runner: run['timing'].update(fixed_frame_rate=0.0), 'not held at a fixed'),
    (lambda run, runner: run.update(build_configuration='Shipping'), 'not a cooked Development game'),
    (lambda run, runner: run.update(completed=False), 'did not complete'),
    (lambda run, runner: runner.update(exit_code=3), 'the game exited 3'),
    (lambda run, runner: runner.update(timed_out=True, exit_code=None), 'timed out: True'),
    (lambda run, runner: runner.update(insights_trace_bytes=0), 'Insights'),
    (lambda run, runner: runner.update(crash_check={'clean': False}), 'crash check'),
])
def test_a_run_that_is_not_the_package_or_not_clean_is_reported(played, change, words):
    package_root, runs, _ = played
    folder = runs / '30hz'
    run = json.loads((folder / 'run.json').read_text(encoding='utf-8'))
    runner = json.loads((folder / 'runner.json').read_text(encoding='utf-8'))
    change(run, runner)
    (folder / 'run.json').write_text(json.dumps(run), encoding='utf-8')
    (folder / 'runner.json').write_text(json.dumps(runner), encoding='utf-8')
    receipt, _ = playtest.build_receipt(runs, [package_root])
    assert not receipt['passed'] and receipt['human_verdict'] is None
    assert any(words in p for p in receipt['rates'][0]['problems']), receipt['rates'][0]['problems']


def test_a_missing_rate_or_profile_is_a_failure_not_a_skip(played):
    package_root, runs, _ = played
    shutil.rmtree(runs / '120hz')
    (runs / '60hz' / 'frames-60hz.csv').unlink()
    receipt, _ = playtest.build_receipt(runs, [package_root])
    problems = {r['tick_hz']: r['problems'] for r in receipt['rates']}
    assert not receipt['passed'] and problems[120] == ['no run folder 120hz'] and 'no CSV profile' in problems[60]


def test_the_cli_reads_package_zips_and_refuses_to_overwrite(played, tmp_path, capsys):
    package_root, runs, manifest = played
    archive = tmp_path / 'fixture-a.zip'
    with zipfile.ZipFile(archive, 'w') as bundle:
        for path in package_root.rglob('*'):
            if path.is_file():
                bundle.write(path, 'fixture-a/' + path.relative_to(package_root).as_posix())
    output = tmp_path / 'out' / 'receipt.json'
    assert playtest.main(['receipt', '--runs', str(runs), '--package', str(archive), '--output', str(output)]) == 0
    receipt = json.loads(output.read_text(encoding='utf-8'))
    assert receipt['packages'][0]['zip_sha256'] == mp.file_sha256(archive)
    assert receipt['packages'][0]['manifest_sha256'] == mp.file_sha256(package_root / mp.MANIFEST)
    assert receipt['rates'][0]['package']['zip_sha256'] == mp.file_sha256(archive)
    assert sorted(p.name for p in output.parent.iterdir()) == [
        'receipt-trace-check-120hz.json', 'receipt-trace-check-30hz.json', 'receipt-trace-check-60hz.json', 'receipt.json']
    assert json.loads(output.with_name('receipt-trace-check-60hz.json').read_text())['playbacks'] == 8
    before = output.read_bytes()
    assert playtest.main(['receipt', '--runs', str(runs), '--package', str(archive), '--output', str(output)]) == 2
    assert output.read_bytes() == before and 'fresh output' in capsys.readouterr().err


def test_an_archive_entry_that_escapes_is_refused(tmp_path):
    archive = tmp_path / 'bad.zip'
    with zipfile.ZipFile(archive, 'w') as bundle:
        bundle.writestr('../outside.json', '{}')
    with pytest.raises(playtest.PlaytestError):
        playtest.extract_package(archive, tmp_path / 'into')
    assert not (tmp_path / 'outside.json').exists()


def test_the_door_faces_the_interaction_receipts_anchor_normal(tmp_path):
    manifest = make_package(tmp_path / 'a')
    clip = manifest['clips'][0]
    assert playtest.anchor_surface_normal(tmp_path / 'a', manifest, clip) == ([0.0, -1.0, 0.0], 'receipts/reach-receipt.json')
    other = copy.deepcopy(INTERACTION)
    other['anchor']['id'] = 'door.other'
    moved = copy.deepcopy(INTERACTION)
    moved['anchor']['position_cm'] = [0.0, 0.0, 0.0]
    for index, interaction in enumerate((other, moved, None)):
        root = tmp_path / f'b{index}'
        manifest = make_package(root, interaction)
        assert playtest.anchor_surface_normal(root, manifest, manifest['clips'][0]) == (None, None)


def test_percentiles_are_nearest_rank_and_the_csv_stops_at_its_footer(tmp_path):
    assert playtest.percentile(list(range(1, 101)), 0.95) == 95
    assert playtest.percentile([3.0], 0.5) == 3.0 and playtest.percentile([], 0.5) is None
    assert playtest.spread([4, 1, 2, 3]) == {'p50': 2.0, 'p95': 4.0, 'max': 4.0, 'mean': 2.5, 'samples': 4}
    path = tmp_path / 'p.csv'
    path.write_text('EVENTS,FrameTime\n,16.6\nPSO##0.1,17.0,4\nEVENTS,FrameTime,GPUTime\n[HasHeaderRowAtEnd],1,[x],y\n',
                    encoding='utf-8')
    profile = playtest.read_csv_profile(path)
    assert profile['frames'] == 2 and profile['columns']['FrameTime']['max'] == 17.0
    assert profile['columns']['GPUTime']['samples'] == 1 and set(profile['columns']) == {'FrameTime', 'GPUTime'}
    path.write_text('EVENTS,FrameTime\n,16.6\n,17.0\n', encoding='utf-8')
    assert playtest.read_csv_profile(path)['frames'] == 2


def test_the_trace_check_replays_playtest_traces_with_their_exact_stop_time(tmp_path):
    manifest = make_package(tmp_path / 'package')
    clip = manifest['clips'][0]
    traces = tmp_path / 'traces'
    traces.mkdir()
    # 1/3 s has no exact binary form; the trace's fraction, not at_s, decides the stop tick.
    trace = scenario_trace(clip, 30, 'cancel-during-contact', cancel=Fraction(1, 3), by='cancel')
    trace['at_s'] = 0.3333
    (traces / '01.json').write_text(json.dumps(trace), encoding='utf-8')
    (traces / 'run.json').write_text(json.dumps({'schema': playtest.RUN_SCHEMA}), encoding='utf-8')
    report = trace_check.check(traces, [tmp_path / 'package'])
    assert report['playbacks'] == 1 and report['mismatches'] == 0, report
    assert report['results'][0]['rule_exit'] == {'by': 'cancel', 'tick': 40 + 10}
    del trace['at']
    (traces / '01.json').write_text(json.dumps(trace), encoding='utf-8')
    assert trace_check.check(traces, [tmp_path / 'package'])['mismatches'] == 0
    trace['at_s'] = 0.3
    (traces / '01.json').write_text(json.dumps(trace), encoding='utf-8')
    assert trace_check.check(traces, [tmp_path / 'package'])['mismatches'] == 1


def make_sandbox(folder, marked=True):
    folder.mkdir()
    if marked:
        (folder / 'rac-sandbox.json').write_text(json.dumps({'schema': sandbox_tool.MARKER_SCHEMA}), encoding='utf-8')
    (folder / 'Playtest.uproject').write_text(json.dumps({'FileVersion': 3}), encoding='utf-8')
    return folder


def test_the_playtest_sandbox_boots_the_playtest_map_and_cooks_it(tmp_path):
    folder = make_sandbox(tmp_path / 'sandbox')
    result = sandbox_tool.prepare(folder, playtest=True)
    assert result['playtest'] is True
    game = (folder / 'Config/DefaultGame.ini').read_text(encoding='utf-8')
    engine = (folder / 'Config/DefaultEngine.ini').read_text(encoding='utf-8')
    keys = (folder / 'Config/DefaultInput.ini').read_text(encoding='utf-8')
    assert '+MapsToCook=(FilePath="/Game/RACMotionPlaytest/Playtest")' in game and '/Game/RACMotion")' in game
    assert 'GameDefaultMap=/Game/RACMotionPlaytest/Playtest.Playtest' in engine
    assert 'GlobalDefaultGameMode=/Script/RACMotionPlaytest.RACMotionPlaytestGameMode' in engine
    assert 'DefaultViewportMouseCaptureMode=NoCapture' in keys
    plugin = json.loads((folder / 'Plugins/RACMotion/RACMotion.uplugin').read_text(encoding='utf-8'))
    assert {'Name': 'RACMotionPlaytest', 'Type': 'Runtime', 'LoadingPhase': 'Default'} in plugin['Modules']
    assert (folder / 'Plugins/RACMotion/Source/RACMotionPlaytest/Private/RACMotionPlaytestDirector.cpp').is_file()
    # Prepared again without the playtest: the tool's own files are rewritten, the plain cook kept.
    sandbox_tool.prepare(folder)
    assert 'MapsToCook' not in (folder / 'Config/DefaultGame.ini').read_text(encoding='utf-8')


def test_the_playtest_sandbox_refuses_config_it_did_not_write_before_writing_anything(tmp_path):
    folder = make_sandbox(tmp_path / 'sandbox')
    (folder / 'Config').mkdir()
    (folder / 'Config/DefaultEngine.ini').write_text('[/Script/EngineSettings.GameMapsSettings]\n', encoding='utf-8')
    before = (folder / 'Playtest.uproject').read_bytes()
    with pytest.raises(sandbox_tool.SandboxRefused, match='DefaultEngine.ini'):
        sandbox_tool.prepare(folder, playtest=True)
    assert (folder / 'Playtest.uproject').read_bytes() == before
    assert not (folder / 'Source').exists() and not (folder / 'Config/DefaultGame.ini').exists()
    sandbox_tool.prepare(folder)  # a plain sandbox leaves DefaultEngine.ini alone
    with pytest.raises(sandbox_tool.SandboxRefused, match='marker'):
        sandbox_tool.prepare(make_sandbox(tmp_path / 'game', marked=False), playtest=True)
    clash = make_sandbox(tmp_path / 'clash')
    (clash / 'Playtest.uproject').rename(clash / 'RACMotionPlaytest.uproject')
    with pytest.raises(sandbox_tool.SandboxRefused, match='share its name'):
        sandbox_tool.prepare(clash, playtest=True)
    assert sorted(p.name for p in clash.iterdir()) == ['RACMotionPlaytest.uproject', 'rac-sandbox.json']


def test_a_trace_the_rule_check_cannot_replay_is_not_counted_as_on_time(played):
    package_root, runs, _ = played
    rewrite_trace(runs, 60, 'performance', lambda t: t.update(test='RAC.Unknown'))
    receipt, _ = playtest.build_receipt(runs, [package_root])
    rate = next(r for r in receipt['rates'] if r['tick_hz'] == 60)
    performance = next(s for s in rate['scenarios'] if s['case'] == 'performance')
    assert not rate['events_on_expected_ticks'] and rate['trace_check'] == {'playbacks': 7, 'mismatches': 0}
    assert 'the trace check did not replay this playback' in performance['problems'] and not receipt['passed']


STAND_IN_GAME = r'''import shutil, sys
from pathlib import Path
args = dict(a.lstrip('-').split('=', 1) for a in sys.argv[1:] if '=' in a)
flags = {a.lstrip('-') for a in sys.argv[1:] if '=' not in a}
assert 'RACPlaytestQuit' in flags and 'windowed' in flags, sys.argv
assert ('trace' in args) == ('tracefile' in args) and args.get('trace', 'cpu,gpu,frame,bookmark,log') == 'cpu,gpu,frame,bookmark,log'
source = Path(__file__).parent / 'recorded' / (args['RACPlaytestHz'] + 'hz')
shutil.copytree(source, args['RACPlaytestOut'], dirs_exist_ok=True)
if 'tracefile' in args:
    Path(args['tracefile']).write_bytes(b'utrace stand-in')
Path(args['abslog']).write_text('stand-in log', encoding='utf-8')
'''


@pytest.mark.skipif(not (shutil.which('powershell') and Path('C:/Windows').exists()), reason='Windows PowerShell')
@pytest.mark.parametrize('insights', [False, True])
def test_the_runner_launches_once_per_rate_with_a_crash_check_and_writes_the_receipt(tmp_path, insights):
    import subprocess
    import sys
    package_root = tmp_path / 'package'
    manifest = make_package(package_root)
    recorded = tmp_path / 'game' / 'recorded'
    for hz in playtest.RATES:
        folder = write_rate(recorded, manifest['clips'][0], hz)
        (folder / 'runner.json').unlink()
    (tmp_path / 'game' / 'stand_in.py').write_text(STAND_IN_GAME, encoding='utf-8')
    game = tmp_path / 'game' / 'Game.cmd'
    game.write_text(f'@echo off\r\n"{sys.executable}" "{tmp_path / "game" / "stand_in.py"}" %*\r\n', encoding='utf-8')
    archive = tmp_path / 'cook' / 'playtest'
    archive.parent.mkdir()
    (tmp_path / 'cook' / 'playtest.cook.json').write_text(json.dumps({
        'schema': 'reference-asset-compiler.ue-motion-playtest-cook.v1', 'configuration': 'Development',
        'executable': str(game)}), encoding='utf-8')
    output = tmp_path / 'runs'

    def run():
        return subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts/run_motion_playtest.ps1'),
             '-Archive', str(archive), '-Output', str(output), '-Package', str(package_root), '-PauseSeconds', '0',
             '-TimeoutSeconds', '30', '-GpuBusyPercent', '100', '-GpuSamples', '1', '-GpuSampleSeconds', '0',
             '-UnrealProcesses', 'rac-test-no-such-process', '-CompilerPython', sys.executable]
            + (['-Insights'] if insights else []),
            capture_output=True, text=True, timeout=240)
    result = run()
    assert result.returncode == 0, result.stdout + result.stderr
    receipt = json.loads((output / 'receipt.json').read_text(encoding='utf-8'))
    assert receipt['passed'] and receipt['human_verdict'] is None
    for rate in receipt['rates']:
        runner = json.loads((output / f'{rate["tick_hz"]}hz' / 'runner.json').read_text(encoding='utf-8-sig'))
        assert runner['exit_code'] == 0 and runner['timed_out'] is False and runner['crash_check']['clean'] is True
        assert runner['insights_requested'] is insights
        assert runner['insights_trace_bytes'] == (len(b'utrace stand-in') if insights else 0)
        assert any(a.startswith('-trace=') for a in runner['arguments']) is insights
        assert f'-RACPlaytestHz={rate["tick_hz"]}' in runner['arguments']
        assert runner['gpu_gate']['clear'] is True and len(runner['gpu_gate']['rounds']) == 1
        assert runner['gpu_gate']['rounds'][0]['other_unreal'] == []
    assert 'MOTION_PLAYTEST_MEASURED' in result.stdout
    again = run()
    assert again.returncode != 0 and 'Output exists' in again.stdout + again.stderr


def test_the_runner_never_starts_beside_a_running_process_of_the_same_game(tmp_path):
    import subprocess
    import sys
    # Named after the interpreter running this test, so a process of that name is certainly running.
    game = tmp_path / 'game' / f'{Path(sys.executable).stem}.cmd'
    game.parent.mkdir()
    game.write_text('@echo off\r\necho launched> "%~dp0launched.txt"\r\n', encoding='utf-8')
    archive = tmp_path / 'cook' / 'playtest'
    archive.parent.mkdir()
    (tmp_path / 'cook' / 'playtest.cook.json').write_text(json.dumps({
        'schema': 'reference-asset-compiler.ue-motion-playtest-cook.v1', 'configuration': 'Development',
        'executable': str(game)}), encoding='utf-8')
    package_root = tmp_path / 'package'
    make_package(package_root)
    output = tmp_path / 'runs'
    result = subprocess.run(
        ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts/run_motion_playtest.ps1'),
         '-Archive', str(archive), '-Output', str(output), '-Package', str(package_root), '-PauseSeconds', '0',
         '-GpuBusyPercent', '100', '-GpuSamples', '1', '-GpuSampleSeconds', '0', '-GpuWaitMinutes', '0',
         '-UnrealProcesses', 'rac-test-no-such-process', '-CompilerPython', sys.executable],
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 3, result.stdout + result.stderr
    assert 'MOTION_PLAYTEST_STOPPED another Unreal process was running' in result.stdout
    assert 'for 0 minutes before the 30 Hz launch' in result.stdout
    runner = json.loads((output / '30hz' / 'runner.json').read_text(encoding='utf-8-sig'))
    assert runner['launched'] is False and 'another Unreal process' in runner['refused']
    assert not (game.parent / 'launched.txt').exists()
    assert not (output / 'receipt.json').exists() and not (output / '60hz').exists()


STAND_IN_UAT = '''
import os, sys
from pathlib import Path
values = dict(arg[1:].split('=', 1) for arg in sys.argv[1:] if arg.startswith('-') and '=' in arg)
print('stand-in uat NO_PROXY=' + os.environ.get('NO_PROXY', ''))
print('stand-in uat \\u00e9t\\u00e9 ok')
name = Path(values['project']).stem
exe = Path(values['archivedirectory']) / 'Windows' / name / 'Binaries' / 'Win64' / (name + '.exe')
exe.parent.mkdir(parents=True)
exe.write_bytes(b'stand-in game')
'''


def test_the_cook_wrapper_stages_the_game_offline_and_logs_utf8(tmp_path):
    import subprocess
    import sys
    engine = tmp_path / 'Engine'
    (engine / 'Binaries' / 'Win64').mkdir(parents=True)
    (engine / 'Binaries' / 'Win64' / 'UnrealEditor-Cmd.exe').write_bytes(b'')
    (engine / 'Build' / 'BatchFiles').mkdir(parents=True)
    (engine / 'Build' / 'uat.py').write_text(STAND_IN_UAT, encoding='utf-8')
    (engine / 'Build' / 'BatchFiles' / 'RunUAT.bat').write_text(
        f'@echo off\r\nset PYTHONIOENCODING=utf-8\r\n"{sys.executable}" "{engine / "Build" / "uat.py"}" %*\r\n',
        encoding='utf-8')
    project = tmp_path / 'Sandbox' / 'Sandbox.uproject'
    project.parent.mkdir()
    project.write_text('{}', encoding='utf-8')
    (project.parent / 'rac-sandbox.json').write_text(json.dumps({'schema': 'reference-asset-compiler.ue-sandbox.v1'}),
                                                     encoding='utf-8')
    (project.parent / 'Config').mkdir()
    (project.parent / 'Config' / 'DefaultEngine.ini').write_text(
        'GlobalDefaultGameMode=/Script/RACMotionPlaytest.RACMotionPlaytestGameMode\n', encoding='utf-8')
    copy = project.parent / 'Plugins' / 'RACMotion'
    shutil.copytree(sandbox_tool.PLUGIN, copy, ignore=shutil.ignore_patterns('Binaries', 'Intermediate'))
    (copy / sandbox_tool.COPY_MARKER).write_text('{}', encoding='utf-8')
    map_receipt = tmp_path / 'map.json'
    map_receipt.write_text(json.dumps({'saved': True, 'map': '/Game/RACMotionPlaytest/Playtest'}), encoding='utf-8')
    archive = tmp_path / 'cook' / 'playtest'
    environment = dict(os.environ, RAC_UNREAL_CMD=str(engine / 'Binaries' / 'Win64' / 'UnrealEditor-Cmd.exe'),
                       HTTP_PROXY='http://127.0.0.1:9', HTTPS_PROXY='http://127.0.0.1:9', NO_PROXY='localhost,127.0.0.1,::1')

    def cook():
        return subprocess.run(
            ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ROOT / 'scripts/cook_motion_playtest.ps1'),
             '-Project', str(project), '-MapReceipt', str(map_receipt), '-Archive', str(archive),
             '-CompilerPython', sys.executable],
            capture_output=True, text=True, timeout=120, env=environment)
    result = cook()
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'MOTION_PLAYTEST_COOK_OK' in result.stdout and 'Not launched' in result.stdout
    log = Path(f'{archive}.cook.log').read_bytes()
    assert not log.startswith(b'\xff\xfe') and not log.startswith(b'\xef\xbb\xbf')
    text = log.decode('utf-8')
    # Staging's .NET client matches NO_PROXY against the bracketed IPv6 loopback.
    assert 'stand-in uat NO_PROXY=localhost,127.0.0.1,::1,[::1]' in text
    receipt = json.loads(Path(f'{archive}.cook.json').read_text(encoding='utf-8'))
    assert receipt['configuration'] == 'Development' and receipt['executable'].endswith('Sandbox.exe')
    assert receipt['plugin_sha256'] == sandbox_tool.plugin_digest(sandbox_tool.PLUGIN)
    again = cook()
    assert again.returncode != 0 and 'Archive exists' in again.stdout + again.stderr
    # A copy that is not this checkout's is refused before anything is built.
    header = copy / 'Source' / 'RACMotionPlaytest' / 'Public' / 'RACMotionPlaytestDirector.h'
    header.write_bytes(header.read_bytes() + b'// stale\n')
    archive = tmp_path / 'cook' / 'second'
    stale = cook()
    assert stale.returncode != 0 and 'is not this checkout' in stale.stdout + stale.stderr
    assert not Path(f'{archive}.cook.log').exists() and not archive.exists()


def test_a_csv_profile_without_frame_times_is_a_problem_not_a_pass(played):
    package_root, runs, _ = played
    (runs / '30hz' / 'frames-30hz.csv').write_text('EVENTS,GPUTime\n,3\nEVENTS,GPUTime\n[HasHeaderRowAtEnd],1\n',
                                                   encoding='utf-8')
    receipt, _ = playtest.build_receipt(runs, [package_root])
    rate = receipt['rates'][0]
    assert not rate['passed'] and 'the CSV profile holds no frame times' in rate['problems']


def test_the_plugin_check_ignores_build_output_and_line_endings_but_not_content(tmp_path):
    folder = tmp_path / 'Sandbox'
    folder.mkdir()
    (folder / 'rac-sandbox.json').write_text(json.dumps({'schema': sandbox_tool.MARKER_SCHEMA}), encoding='utf-8')
    (folder / 'Sandbox.uproject').write_text('{}', encoding='utf-8')
    with pytest.raises(sandbox_tool.SandboxRefused, match='no RACMotion copy'):
        sandbox_tool.check_plugin(folder)
    copy = folder / 'Plugins' / 'RACMotion'
    shutil.copytree(sandbox_tool.PLUGIN, copy, ignore=shutil.ignore_patterns('Binaries', 'Intermediate'))
    (copy / sandbox_tool.COPY_MARKER).write_text('{}', encoding='utf-8')
    (copy / 'Binaries').mkdir()
    (copy / 'Binaries' / 'module.dll').write_bytes(b'built')
    source = copy / 'Source' / 'RACMotionPlaytest' / 'Private' / 'RACMotionPlaytestModule.cpp'
    source.write_bytes(source.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n'))
    assert sandbox_tool.check_plugin(folder)['same']
    assert sandbox_tool.main([str(folder), '--check-plugin']) == 0
    source.write_bytes(source.read_bytes() + b'// edited\r\n')
    assert not sandbox_tool.check_plugin(folder)['same']
    assert sandbox_tool.main([str(folder), '--check-plugin']) == 3
