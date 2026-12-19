# SPDX-License-Identifier: MIT
"""Check a cooked RAC motion playtest at its fixed rates and write one receipt.

The playtest (integrations/unreal/RACMotion, module RACMotionPlaytest) plays one imported
motion-package clip in a cooked Development game, with rendering on, at a fixed tick. For
each rate it writes run.json, one trace per scenario (traces/*.json, the shape
motion_trace_check.py replays) and a CSV profile; scripts/run_motion_playtest.ps1 adds
runner.json (exit code, wall time, Unreal Insights trace, GPU snapshot, crash checks).

This replays every trace against the package firing rule, then checks, per rate:

* the tick was truly fixed: every frame advanced game time by exactly 1/Hz;
* the rate was held: frames came at the rate in real time (achieved Hz, frame-time and
  GPU-time p50/p95/max), so game time kept up with the clock;
* the scenarios' mechanics: one exit each, by the expected cause on the rule's tick; the
  prop and IK let go on the exit; an in-place clip does not drift; the controller's
  movement travels what it should; a warp an in-place clip cannot take is refused;
* the clip played is the package's: package id, manifest and clip content hashes.

It records numbers. How the motion looks is the artist's verdict, which this tool never
writes: the receipt's ``human_verdict`` stays null.

  py -3.12 scripts/ue5/motion_playtest.py receipt --runs <folder with 30hz/ 60hz/ 120hz/> \\
      --package <package zip or folder> [--package ...] --output <receipt.json>
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.util
import json
import math
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from reference_asset_compiler import motion_package as mp  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('motion_trace_check', Path(__file__).with_name('motion_trace_check.py'))
trace_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trace_check)

RECEIPT_SCHEMA = 'reference-asset-compiler.ue-motion-playtest.v1'
RUN_SCHEMA = 'reference-asset-compiler.ue-motion-playtest-run.v1'
RUNNER_SCHEMA = 'reference-asset-compiler.ue-motion-playtest-runner.v1'
TRACE_SCHEMA = 'reference-asset-compiler.ue-motion-trace.v1'
INTERACTION_SCHEMA = 'reference-asset-compiler.interaction-receipt.v1'
RATES = (30, 60, 120)
FIXED_DT_TOLERANCE_S = 1e-6
# Frames must come at the rate: the mean real frame time within 5% of the tick.
RATE_HELD_SHARE = 0.95
LATE_FRAME_SHARE = 1.5
IN_PLACE_DRIFT_CM = 0.1
MOVE_TOLERANCE_SHARE = 0.02
MOVE_TOLERANCE_CM = 0.5
PROP_RIGID_CM = 0.1
WARP_LANDING_CM = 2.0
CSV_COLUMNS = ('FrameTime', 'GameThreadTime', 'RenderThreadTime', 'RHIThreadTime', 'GPUTime')
FIXED_RATE_METHOD = (
    "UEngine::bUseFixedFrameRate with FixedFrameRate = the rate, set by the playtest director at BeginPlay "
    "(r.VSync 0). Unreal then makes every frame advance game time by exactly 1/Hz and waits so frames "
    "come at that rate in real time (UEngine::UpdateTimeAndHandleMaxTickRate); a slow frame lets game "
    "time fall behind the clock instead of stretching the tick. Chosen over -UseFixedTimeStep -FPS=, "
    "which fixes the step but runs unpaced as fast as it can, and over t.MaxFPS, which paces frames "
    "but keeps a variable real-time step. Every frame's step is recorded and checked here.")
VERDICT_NOTE = ('Whether the motion looks right is the artist\'s verdict, given after watching the playtest '
                '(scripts/play_motion_playtest.ps1). This receipt measures and never records one.')


class PlaytestError(Exception):
    pass


# --- Package identity ---------------------------------------------------------------

def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def extract_package(archive: Path, into: Path) -> Path:
    """Unpack a package zip (one top folder or none) and return its root; refuse escaping names."""
    with zipfile.ZipFile(archive) as bundle:
        for name in bundle.namelist():
            pure = PurePosixPath(name)
            if pure.is_absolute() or '..' in pure.parts or ':' in name:
                raise PlaytestError(f'{archive.name}: unsafe entry {name!r}')
        bundle.extractall(into)
    if (into / mp.MANIFEST).is_file():
        return into
    roots = [p for p in into.iterdir() if p.is_dir() and (p / mp.MANIFEST).is_file()]
    if len(roots) != 1:
        raise PlaytestError(f'{archive.name}: no single package folder inside')
    return roots[0]


def package_identity(source: Path, root: Path) -> dict:
    """What a package is: its id, archive and manifest hashes, and each clip's content hash."""
    manifest = mp.verify_package(root)
    identity = {'package_id': manifest['package_id'], 'source': source.name,
                'manifest_sha256': mp.file_sha256(root / mp.MANIFEST),
                'clips': {f'{c["id"]}@r{c["revision"]}': mp.clip_content_sha256(c) for c in manifest['clips']}}
    if source.is_file():
        identity['zip_sha256'] = _sha256(source)
    return identity


def anchor_surface_normal(root: Path, manifest: dict, clip: dict) -> tuple[list[float] | None, str | None]:
    """The anchor surface's outward normal for the clip's first contact, from the package's
    interaction receipt (actor space, the frame the contact's anchor_cm is in), and that receipt's path."""
    if not clip.get('contacts'):
        return None, None
    contact = clip['contacts'][0]
    for entry in manifest.get('receipts', []):
        try:
            receipt = json.loads((root / PurePosixPath(entry['path'])).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(receipt, dict) or receipt.get('schema') != INTERACTION_SCHEMA:
            continue
        anchor = receipt.get('anchor') or {}
        normal, position = anchor.get('surface_normal'), anchor.get('position_cm')
        if anchor.get('id') != contact['anchor_id'] or not isinstance(normal, list) or len(normal) != 3:
            continue
        if not isinstance(position, list) or len(position) != 3 or math.dist(position, contact['anchor_cm']) > 0.01:
            continue
        length = math.sqrt(sum(float(v) ** 2 for v in normal))
        if length < 1e-6:
            continue
        return [float(v) / length for v in normal], entry['path']
    return None, None


# --- Numbers --------------------------------------------------------------------------

def percentile(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile: the smallest value at or above ``share`` of the samples."""
    ordered = sorted(values)
    if not ordered:
        return None
    return ordered[max(1, math.ceil(share * len(ordered))) - 1]


def spread(values) -> dict | None:
    values = [float(v) for v in values]
    if not values:
        return None
    return {'p50': round(percentile(values, 0.5), 3), 'p95': round(percentile(values, 0.95), 3),
            'max': round(max(values), 3), 'mean': round(sum(values) / len(values), 3), 'samples': len(values)}


def read_csv_profile(path: Path) -> dict:
    """FrameTime, thread and GPU times from an Unreal CSV profile, as p50/p95/max.

    Unreal writes the EVENTS column first, a header naming the stats known when the capture
    began, then one row per frame (rows grow as stats appear), and at the end the full header
    again followed by a metadata row ('[HasHeaderRowAtEnd],1,...'). Stats are only appended, so a
    column keeps its index; the full header at the end names them all.
    """
    with path.open(newline='', encoding='utf-8', errors='replace') as stream:
        rows = [row for row in csv.reader(stream) if row]
    if not rows:
        return {'path': path.name, 'frames': 0, 'columns': {}}
    header, end = [h.strip() for h in rows[0]], len(rows)
    if rows[-1][0].startswith('['):
        meta = [cell.strip() for cell in rows[-1]]
        end -= 1
        if '[HasHeaderRowAtEnd]' in meta and meta[meta.index('[HasHeaderRowAtEnd]') + 1:][:1] == ['1'] and end > 1:
            header = [h.strip() for h in rows[end - 1]]
            end -= 1
    data = rows[1:end]
    columns = {}
    for name in CSV_COLUMNS:
        if name in header:
            index = header.index(name)
            values = []
            for row in data:
                try:
                    values.append(float(row[index]))
                except (IndexError, ValueError):
                    continue
            columns[name] = spread(values)
    return {'path': path.name, 'frames': len(data), 'columns': columns}


def _horizontal(a, b) -> float:
    return math.hypot(float(a[0]) - float(b[0]), float(a[1]) - float(b[1]))


# --- One rate -----------------------------------------------------------------------

def check_frames(frames: list[dict], hz: int) -> dict:
    """The fixed tick and the real frame rate, over every recorded frame of every scenario."""
    step = 1.0 / hz
    bad_steps = [f['tick'] for f in frames
                 if abs(float(f['app_dt_s']) - step) > FIXED_DT_TOLERANCE_S
                 or abs(float(f['game_dt_s']) - step) > FIXED_DT_TOLERANCE_S]
    wall = [float(f['wall_ms']) for f in frames if float(f['wall_ms']) > 0.0]
    budget = 1000.0 / hz
    achieved = len(wall) / (sum(wall) / 1000.0) if wall else 0.0
    gpu = [float(f['gpu_ms']) for f in frames]
    return {
        'frames': len(frames), 'fixed_step_s': step,
        'fixed_tick': bool(frames) and not bad_steps, 'frames_off_step': bad_steps[:20],
        'achieved_hz': round(achieved, 3), 'rate_held': achieved >= RATE_HELD_SHARE * hz,
        'late_frames': sum(1 for w in wall if w > LATE_FRAME_SHARE * budget),
        'frame_ms': spread(wall), 'budget_ms': round(budget, 3),
        'gpu_ms': spread(gpu) if any(v > 0.0 for v in gpu) else None,
        'game_thread_ms': spread(f['game_thread_ms'] for f in frames),
        'render_thread_ms': spread(f['render_thread_ms'] for f in frames),
        'rhi_thread_ms': spread(f['rhi_thread_ms'] for f in frames),
    }


def contiguous(trace: dict, hz: int) -> list[str]:
    """Each recorded frame is the next tick, one fixed step of game time after the last."""
    problems = []
    frames = trace.get('frames', [])
    for before, after in zip(frames, frames[1:]):
        if int(after['tick']) != int(before['tick']) + 1:
            problems.append(f'tick {before["tick"]} is followed by {after["tick"]}')
        elif abs(float(after['game_time_s']) - float(before['game_time_s']) - 1.0 / hz) > FIXED_DT_TOLERANCE_S * 10:
            problems.append(f'tick {after["tick"]} is {float(after["game_time_s"]) - float(before["game_time_s"]):.6f} s '
                            f'after the last, not 1/{hz}')
    return problems[:10]


def check_scenario(trace: dict, outcome: dict | None) -> dict:
    """The mechanics of one scenario beyond the firing rule."""
    playback, frames = trace['playback'], trace.get('frames', [])
    case = trace.get('case')
    in_place = trace.get('root_motion') == 'in_place'
    exits = playback.get('exits', [])
    start = int(playback['start_tick'])
    checks, problems = {}, []
    expected_by = trace.get('by', 'end')
    exit_tick = int(exits[0]['tick']) if exits else None
    checks['exit'] = {'by': exits[0]['by'] if exits else None, 'expected_by': expected_by,
                      'tick': None if exit_tick is None else exit_tick - start,
                      'rule_tick': None if outcome is None else int(outcome['rule_exit']['tick']) - start}
    if len(exits) != 1 or exits[0]['by'] != expected_by:
        problems.append(f'exits {exits} where one exit by {expected_by} was expected')
    checks['events_on_rule_ticks'] = bool(outcome and outcome['matches_rule'])
    if outcome is None:
        problems.append('the trace check did not replay this playback')
    elif not outcome['matches_rule']:
        problems.extend(outcome['problems'])
    if exit_tick is not None:
        after = [f for f in frames if int(f['tick']) >= exit_tick]
        held = [f['tick'] for f in after if f['prop_attached'] or f['contact_open'] or f['ik_enabled']]
        weighted = [f['tick'] for f in after if int(f['tick']) > exit_tick and float(f['ik_alpha']) != 0.0]
        checks['let_go_on_exit'] = not held and not weighted and bool(after)
        if held or weighted or not after:
            problems.append(f'the prop, contact or IK was still held after the exit on ticks {sorted(set(held + weighted))[:10]}')
    attached = [f for f in frames if f['prop_attached']]
    if attached:
        gaps = [math.dist(f['hand'], f['knob']) for f in attached]
        checks['prop_follows_hand_cm'] = round(max(gaps) - min(gaps), 4)
        if max(gaps) - min(gaps) > PROP_RIGID_CM:
            problems.append(f'the held prop moved {max(gaps) - min(gaps):.3f} cm against the hand')
    checks['contact_held_ticks'] = len(attached)
    move = trace.get('move') or {}
    if frames and float(move.get('speed_cm_s', 0.0)) > 0.0:
        direction = move['direction']
        want = [float(direction[i]) * float(move['speed_cm_s']) * int(move['input_ticks']) / int(trace['tick_hz'])
                for i in range(3)]
        got = [float(frames[-1]['capsule'][i]) - float(frames[0]['capsule'][i]) for i in range(3)]
        miss = math.hypot(got[0] - want[0], got[1] - want[1])
        allowed = max(MOVE_TOLERANCE_CM, MOVE_TOLERANCE_SHARE * math.hypot(want[0], want[1]))
        checks['move'] = {'expected_cm': [round(v, 3) for v in want[:2]], 'travelled_cm': [round(v, 3) for v in got[:2]],
                          'miss_cm': round(miss, 3), 'allowed_cm': round(allowed, 3), 'input_ticks': move['input_ticks']}
        if miss > allowed:
            problems.append(f'the controller moved the capsule {got[:2]} where {want[:2]} was expected')
    elif frames and in_place:
        drift = max(_horizontal(f['capsule'], frames[0]['capsule']) for f in frames)
        root = max(_horizontal(f['root_component'], frames[0]['root_component']) for f in frames)
        checks['in_place_drift_cm'] = {'capsule': round(drift, 4), 'root_bone': round(root, 4)}
        if drift > IN_PLACE_DRIFT_CM or root > IN_PLACE_DRIFT_CM:
            problems.append(f'the in-place clip drifted {drift:.3f} cm (capsule) and {root:.3f} cm (root bone)')
    warp = trace.get('warp') or {}
    if warp.get('requested'):
        refusals = [r for r in trace.get('refusals', []) if 'warp' in r]
        if in_place:
            checks['warp'] = {'refused': bool(refusals), 'applied': warp.get('applied'), 'refusals': refusals}
            if not refusals or warp.get('applied'):
                problems.append('a warp on an in-place clip was not refused')
        else:
            landing = _horizontal(frames[-1]['capsule'], warp['target']) if frames else None
            checks['warp'] = {'applied': warp.get('applied'), 'landing_miss_cm': landing}
            if not warp.get('applied') or landing is None or landing > WARP_LANDING_CM:
                problems.append(f'the warp was not applied or landed {landing} cm from its target')
    if trace.get('problem'):
        problems.append(str(trace['problem']))
    return {'case': case, 'test': trace.get('test'), 'checks': checks, 'passed': not problems, 'problems': problems}


def check_rate(folder: Path, hz: int, packages: list[Path], identities: list[dict]) -> tuple[dict, dict]:
    """One rate's run: (summary for the receipt, the full trace-check report)."""
    problems = []
    summary = {'tick_hz': hz, 'folder': folder.name}
    run = _load(folder / 'run.json', RUN_SCHEMA, problems)
    runner = _load(folder / 'runner.json', RUNNER_SCHEMA, problems)
    traces_dir = folder / 'traces'
    traces = []
    for path in sorted(traces_dir.glob('*.json')) if traces_dir.is_dir() else []:
        trace = json.loads(path.read_text(encoding='utf-8'))
        if trace.get('schema') == TRACE_SCHEMA:
            traces.append((path, trace))
    if not traces:
        problems.append('no scenario traces')
    report = trace_check.check(traces_dir, packages) if traces else {'playbacks': 0, 'mismatches': 0, 'results': []}
    by_trace = {r['trace']: r for r in report['results']}
    if runner:
        summary['runner'] = {k: runner.get(k) for k in ('exit_code', 'timed_out', 'wall_seconds', 'pid', 'insights_requested',
                                                         'insights_trace', 'insights_trace_bytes', 'log', 'crash_check',
                                                         'nvidia_smi_before', 'nvidia_smi_after')}
        if runner.get('exit_code') != 0 or runner.get('timed_out'):
            problems.append(f'the game exited {runner.get("exit_code")} (timed out: {runner.get("timed_out")})')
        # Runs before -Insights was optional always asked for one.
        if runner.get('insights_requested', True) and not runner.get('insights_trace_bytes'):
            problems.append('no Unreal Insights trace was written')
        if (runner.get('crash_check') or {}).get('clean') is not True:
            problems.append('the crash check around the launch was not clean')
    if run:
        timing = run.get('timing') or {}
        summary.update(engine=run.get('engine'), build_configuration=run.get('build_configuration'), cooked=run.get('cooked'),
                       rhi=run.get('rhi'), gpu_adapter=run.get('gpu_adapter'), viewport=run.get('viewport'), timing=timing,
                       clip=run.get('clip'))
        if int(run.get('tick_hz', 0)) != hz or not timing.get('use_fixed_frame_rate') \
                or float(timing.get('fixed_frame_rate', 0)) != float(hz):
            problems.append(f'the run was not held at a fixed {hz} Hz: {timing}')
        if run.get('build_configuration') != 'Development' or run.get('cooked') is not True:
            problems.append(f'not a cooked Development game: {run.get("build_configuration")}, cooked {run.get("cooked")}')
        if not run.get('completed') or run.get('exit_code') != 0:
            problems.append(f'the playtest did not complete: {run.get("problems")}')
        problems.extend(f'playtest: {p}' for p in run.get('problems', []))
        summary['package'] = _played_package(run.get('clip') or {}, identities, problems)
    frames = [f for _, t in traces for f in t.get('frames', [])]
    summary['frames'] = check_frames(frames, hz)
    if not summary['frames']['fixed_tick']:
        problems.append(f'{len(summary["frames"]["frames_off_step"])}+ frames did not advance exactly 1/{hz} s')
    if not summary['frames']['rate_held']:
        problems.append(f'the rate was not held: {summary["frames"]["achieved_hz"]} Hz achieved')
    csv_path = folder / f'frames-{hz}hz.csv'
    summary['csv_profile'] = read_csv_profile(csv_path) if csv_path.is_file() else None
    if summary['csv_profile'] is None:
        problems.append('no CSV profile')
    elif not summary['csv_profile']['frames'] or not (summary['csv_profile']['columns'].get('FrameTime') or {}).get('samples'):
        problems.append('the CSV profile holds no frame times')
    scenarios = []
    for path, trace in traces:
        outcome = by_trace.get(path.name)
        result = check_scenario(trace, outcome)
        result['trace'] = path.name
        start = int(trace['playback']['start_tick'])
        rule = {f['name']: int(f['tick']) - start for f in (outcome or {}).get('rule_fired', [])}
        # The engine's spelling, and the package event it was matched to (cooked builds lose FName case).
        matched = [f['name'] for f in (outcome or {}).get('fired', [])]
        result['fired'] = [{'name': f['name'], 'event': matched[i] if i < len(matched) else f['name'],
                            'tick': int(f['tick']) - start,
                            'rule_tick': rule.get(matched[i] if i < len(matched) else f['name']),
                            'game_time_s': f.get('game_time_s'), 'clip_time_s': f.get('clip_time_s')}
                           for i, f in enumerate(trace['playback']['fired'])]
        result['rule_fired'] = rule
        result['contiguous'] = contiguous(trace, hz)
        if result['contiguous']:
            result['problems'].extend(result['contiguous'])
            result['passed'] = False
        scenarios.append(result)
        if not result['passed']:
            problems.append(f'{result["case"]}: ' + '; '.join(result['problems']))
    summary['scenarios'] = scenarios
    summary['trace_check'] = {'playbacks': report['playbacks'], 'mismatches': report['mismatches']}
    summary['events_on_expected_ticks'] = bool(report['playbacks']) and report['mismatches'] == 0 \
        and report['playbacks'] == len(traces)
    summary['exits'] = [{'case': s['case'], **s['checks']['exit']} for s in scenarios]
    summary['problems'] = problems
    summary['passed'] = not problems
    return summary, report


def _played_package(clip: dict, identities: list[dict], problems: list[str]) -> dict:
    key = f'{clip.get("id")}@r{clip.get("revision")}'
    for identity in identities:
        if identity['package_id'] == clip.get('package_id') and key in identity['clips']:
            matches = identity['clips'][key] == clip.get('content_sha256')
            if not matches:
                problems.append(f'{key}: the cooked clip content {clip.get("content_sha256")} is not the package\'s')
            return {'package_id': identity['package_id'], 'source': identity['source'],
                    'zip_sha256': identity.get('zip_sha256'), 'manifest_sha256': identity['manifest_sha256'],
                    'clip': key, 'content_sha256': clip.get('content_sha256'), 'content_matches_package': matches,
                    'asset': clip.get('asset')}
    problems.append(f'{key} from {clip.get("package_id")} is in none of the packages given')
    return {'package_id': clip.get('package_id'), 'clip': key, 'content_matches_package': False}


def _load(path: Path, schema: str, problems: list[str]) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        problems.append(f'{path.name} is missing or unreadable: {error}')
        return None
    if not isinstance(value, dict) or value.get('schema') != schema:
        problems.append(f'{path.name} is not {schema}')
        return None
    return value


def build_receipt(runs: Path, sources: list[Path], rates=RATES, scratch: Path | None = None) -> tuple[dict, dict]:
    """The receipt over every rate, and each rate's trace-check report."""
    with tempfile.TemporaryDirectory(dir=scratch) as unpacked:
        roots, identities = [], []
        for index, source in enumerate(sources):
            root = extract_package(source, Path(unpacked) / str(index)) if source.is_file() else source
            roots.append(root)
            identities.append(package_identity(source, root))
        results, reports = [], {}
        for hz in rates:
            folder = runs / f'{hz}hz'
            if not folder.is_dir():
                results.append({'tick_hz': hz, 'passed': False, 'problems': [f'no run folder {folder.name}']})
                continue
            summary, report = check_rate(folder, hz, roots, identities)
            results.append(summary)
            reports[hz] = report
    played = {json.dumps(r.get('package'), sort_keys=True) for r in results if r.get('package')}
    receipt = {
        'schema': RECEIPT_SCHEMA,
        'created_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
        'what': 'a cooked Development Win64 playtest of one motion-package clip at fixed ticks, rendering on',
        'fixed_rate_method': FIXED_RATE_METHOD,
        'packages': identities,
        'played': [json.loads(p) for p in sorted(played)],
        'rates': results,
        'passed': bool(results) and all(r.get('passed') for r in results),
        'human_verdict': None,
        'human_verdict_owner': 'the artist',
        'human_verdict_note': VERDICT_NOTE,
    }
    return receipt, reports


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    receipt = commands.add_parser('receipt', help='check every rate and write the receipt')
    receipt.add_argument('--runs', type=Path, required=True, help='the folder holding 30hz/, 60hz/, 120hz/')
    receipt.add_argument('--package', type=Path, action='append', required=True, help='a package zip or folder')
    receipt.add_argument('--rates', type=int, nargs='+', default=list(RATES))
    receipt.add_argument('--output', type=Path, required=True, help='a fresh receipt path')
    args = parser.parse_args(argv)
    output = args.output.resolve()
    targets = [output] + [output.with_name(f'{output.stem}-trace-check-{hz}hz.json') for hz in args.rates]
    if any(t.exists() for t in targets):
        print(f'refused: choose a fresh output ({output.name} or its trace checks exist)', file=sys.stderr)
        return 2
    try:
        built, reports = build_receipt(args.runs.resolve(), [p.resolve() for p in args.package], args.rates)
    except (PlaytestError, mp.PackageRefused, zipfile.BadZipFile) as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    output.parent.mkdir(parents=True, exist_ok=True)
    for hz, report in reports.items():
        output.with_name(f'{output.stem}-trace-check-{hz}hz.json').write_bytes(
            (json.dumps(report, indent=1) + '\n').encode('utf-8'))
    output.write_bytes((json.dumps(built, indent=1) + '\n').encode('utf-8'))
    print(json.dumps({'passed': built['passed'], 'rates': [
        {'tick_hz': r['tick_hz'], 'passed': r.get('passed'), 'achieved_hz': (r.get('frames') or {}).get('achieved_hz'),
         'events_on_expected_ticks': r.get('events_on_expected_ticks'), 'problems': len(r.get('problems', []))}
        for r in built['rates']]}))
    return 0 if built['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
