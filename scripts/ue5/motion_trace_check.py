# SPDX-License-Identifier: MIT
"""Compare RAC.Motion engine traces with the package firing rule, tick for tick.

The engine tests (integrations/unreal/RACMotion, RACMotionTests) write one JSON trace
per test and rate. This replays every playback in them with the reference rule,
``motion_package.dispatch``, from the package's exact event times, and requires the
engine to have fired the same events on the same ticks, released the contact on the
same tick by the same cause, and ended or stopped on the same tick. The ticks on which
the engine's own float-time notifies fired are compared too, and reported, never
required: they are the behaviour the rule replaces.

The cooked playtest (RACMotionPlaytest, scripts/ue5/motion_playtest.py) writes traces of
the same shape whose test is RAC.Playtest.*; they name their clip, and a stopped one gives
its stop time as an exact fraction (``at``) beside ``at_s``. Files of another schema are
skipped.

  py -3.12 scripts/ue5/motion_trace_check.py <traces folder> <package> [<package> ...] --output <json>
"""
from __future__ import annotations

import argparse
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from reference_asset_compiler import motion_package as mp  # noqa: E402

TRACE_SCHEMA = 'reference-asset-compiler.ue-motion-trace.v1'
CLIP_OF_TEST = {'RAC.Motion.RootDriven': 'roll-rm', 'RAC.Motion.Warp': 'roll-rm', 'RAC.Motion.Contact': 'interact',
                'RAC.Motion.Exit': 'interact'}
PLAYTEST = 'RAC.Playtest.'


def clips_by_revision(packages: list[Path]) -> dict[tuple[str, int], dict]:
    found = {}
    for package in packages:
        for clip in mp.verify_package(package)['clips']:
            found[(clip['id'], clip['revision'])] = clip
    return found


def revision_of(trace: dict, clip_id: str) -> int:
    return int(trace['clips'][clip_id].split()[0].lstrip('r'))


def event_names(clip: dict, fold_case: bool):
    """How an engine's event names map to the package's, and the declared names it cannot tell apart.

    A cooked Unreal build does not keep an FName's case (WITH_CASE_PRESERVING_NAME is editor-only):
    'release' reads back as whatever case the name table met first, 'Release' for one. With
    ``fold_case`` a name is matched to the one package event it equals ignoring case; a package that
    declares two events equal ignoring case cannot be matched that way and is reported.
    """
    if not fold_case:
        return (lambda name: name), []
    folded = {}
    for event in clip['events']:
        folded.setdefault(event['name'].casefold(), set()).add(event['name'])
    ambiguous = sorted(name for names in folded.values() if len(names) > 1 for name in names)

    def canon(name):
        names = folded.get(name.casefold(), ())
        return next(iter(names)) if len(names) == 1 else name
    return canon, ambiguous


def check_playback(clip: dict, hz: int, playback: dict, cancel_at: Fraction | None, stop_cause: str | None,
                   fold_case: bool = False) -> dict:
    duration = Fraction(clip['frames'] - 1) / Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
    contact = (clip['contacts'][0]['opens_event'], clip['contacts'][0]['closes_event']) if clip['contacts'] else None
    start = int(playback['start_tick'])
    expected = mp.dispatch(clip['events'], hz, duration, start, cancel_at, contact)
    canon, ambiguous = event_names(clip, fold_case)
    fired = [{'name': canon(e['name']), 'tick': int(e['tick'])} for e in playback['fired']]
    released = [{'by': canon(r['by'].removeprefix('event:')), 'tick': int(r['tick'])} for r in playback['contact_released']]
    want_released = [dict(r, by=stop_cause if r['by'] == 'cancel' and stop_cause else r['by'])
                     for r in expected['contact_released']]
    exits = [{'by': e['by'], 'tick': int(e['tick'])} for e in playback['exits']]
    want_exit = ({'by': stop_cause, 'tick': expected['cancel_tick']} if expected['cancel_tick'] is not None
                 else {'by': 'end', 'tick': expected['end_tick']})
    problems = []
    if ambiguous:
        problems.append(f'the package declares events a cooked build cannot tell apart: {ambiguous}')
    if fired != expected['fired']:
        problems.append(f'fired {fired} where the rule fires {expected["fired"]}')
    if released != want_released:
        problems.append(f'released {released} where the rule releases {want_released}')
    if exits != [want_exit]:
        problems.append(f'exits {exits} where the rule ends {want_exit}')
    if int(playback['end_tick']) != expected['end_tick']:
        problems.append(f'end tick {playback["end_tick"]} against {expected["end_tick"]}')
    times = {e['name']: mp.event_time(e) for e in clip['events']}
    native = {}
    for item in playback.get('engine_notifies', []):
        native.setdefault(canon(item['name']), []).append(int(item['tick']))
    engine = []
    for event in clip['events']:
        rule = mp.fire_tick(times[event['name']], hz, start)
        ticks = native.get(event['name'], [])
        engine.append({'name': event['name'], 'kind': event['kind'], 'time': str(times[event['name']]),
                       'rule_tick': rule - start, 'engine_ticks': [t - start for t in ticks],
                       'engine_late_by': [t - rule for t in ticks]})
    return {'start_tick': start, 'matches_rule': not problems, 'problems': problems, 'fired': fired,
            'released': released, 'exits': exits, 'engine_notifies': engine, 'rule_fired': expected['fired'],
            'rule_exit': want_exit, 'names': 'case-insensitive (cooked build)' if fold_case else 'exact'}


def stop_of(trace: dict) -> tuple[Fraction | None, str | None]:
    """The time and cause a trace's playback was stopped by, if it was: the exact ``at`` fraction
    when the trace gives one, else ``at_s``."""
    if 'by' not in trace:
        return None, None
    at = trace.get('at')
    if isinstance(at, dict):
        return Fraction(int(at['numerator']), int(at['denominator'])), trace['by']
    return Fraction(str(trace['at_s'])), trace['by']


def check(traces: Path, packages: list[Path]) -> dict:
    clips = clips_by_revision(packages)
    results, failures = [], 0
    for path in sorted(traces.glob('*.json')):
        trace = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(trace, dict) or trace.get('schema') != TRACE_SCHEMA:
            continue
        hz = int(trace['tick_hz'])
        test = trace['test']
        fold_case = False
        if test == 'RAC.Motion.Repeat':
            plays = [(p, p['clip'], None, None) for p in trace['playbacks']]
        elif test.startswith(PLAYTEST):
            fold_case = bool(trace.get('cooked', True))
            cancel, stop = stop_of(trace)
            plays = [(trace['playback'], trace['clip'], cancel, stop)]
        elif test in CLIP_OF_TEST:
            cancel = stop = None
            if test == 'RAC.Motion.Exit':
                cancel, stop = stop_of(trace)
            plays = [(trace['playback'], CLIP_OF_TEST[test], cancel, stop)]
            if 'base_playback' in trace:
                plays.append((trace['base_playback'], CLIP_OF_TEST[test], None, None))
        else:
            continue
        for playback, clip_id, cancel, stop in plays:
            clip = clips[(clip_id, revision_of(trace, clip_id))]
            outcome = check_playback(clip, hz, playback, cancel, stop, fold_case)
            outcome.update(trace=path.name, clip=f'{clip_id}@r{clip["revision"]}', tick_hz=hz,
                           case=trace.get('case'))
            failures += not outcome['matches_rule']
            results.append(outcome)
    return {'schema': 'reference-asset-compiler.ue-motion-trace-check.v1', 'playbacks': len(results),
            'mismatches': failures, 'results': results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('traces', type=Path)
    parser.add_argument('packages', type=Path, nargs='+')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args(argv)
    report = check(args.traces, args.packages)
    args.output.write_bytes((json.dumps(report, indent=1) + '\n').encode('utf-8'))
    print(json.dumps({'playbacks': report['playbacks'], 'mismatches': report['mismatches']}))
    return 0 if report['playbacks'] and not report['mismatches'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
