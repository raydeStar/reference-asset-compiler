"""scripts/ue5/motion_trace_check.py: an engine playback must match the reference firing rule tick for tick."""
import copy
import importlib.util
from fractions import Fraction
from pathlib import Path

import pytest

from reference_asset_compiler import motion_package as mp

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('motion_trace_check', ROOT / 'scripts/ue5/motion_trace_check.py')
check = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(check)

CLIP = {'id': 'interact', 'revision': 2, 'frames': 61, 'fps': {'numerator': 30, 'denominator': 1},
        'events': [{'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 5, 'denominator': 8}},
                   {'name': 'knock', 'kind': 'audio', 'time': {'numerator': 7, 'denominator': 8}},
                   {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 11, 'denominator': 8}}],
        'contacts': [{'opens_event': 'grip', 'closes_event': 'release'}]}


def engine_playback(hz, start, cancel_at=None, stop='cancel', native_late=0):
    """What the RACMotion performer records when it follows the rule exactly."""
    rule = mp.dispatch(CLIP['events'], hz, Fraction(2), start, cancel_at, ('grip', 'release'))
    released = [{'by': 'event:release' if r['by'] == 'release' else stop, 'tick': r['tick']}
                for r in rule['contact_released']]
    exit_ = ({'by': stop, 'tick': rule['cancel_tick']} if rule['cancel_tick'] is not None
             else {'by': 'end', 'tick': rule['end_tick']})
    return {'start_tick': start, 'end_tick': rule['end_tick'],
            'fired': [dict(f) for f in rule['fired']], 'contact_released': released, 'exits': [exit_],
            'engine_notifies': [{'name': f['name'], 'tick': f['tick'] + native_late} for f in rule['fired']]}


@pytest.mark.parametrize('hz', [30, 60, 120])
@pytest.mark.parametrize('cancel_at, stop', [(None, None), (Fraction(1, 2), 'cancel'), (Fraction(1), 'cancel'),
                                             (Fraction(1), 'interrupted'), (Fraction(8, 5), 'cancel'),
                                             (Fraction(7, 8), 'cancel')])
def test_a_playback_that_follows_the_rule_matches(hz, cancel_at, stop):
    outcome = check.check_playback(CLIP, hz, engine_playback(hz, 7, cancel_at, stop or 'cancel'), cancel_at, stop)
    assert outcome['matches_rule'], outcome['problems']


@pytest.mark.parametrize('tamper, words', [
    (lambda p: p['fired'][1].update(tick=p['fired'][1]['tick'] + 1), 'fired'),
    (lambda p: p['fired'].append(dict(p['fired'][0])), 'fired'),
    (lambda p: p['fired'].pop(), 'fired'),
    (lambda p: p['contact_released'].append(dict(p['contact_released'][0])), 'released'),
    (lambda p: p['contact_released'][0].update(by='end'), 'released'),
    (lambda p: p['exits'][0].update(tick=p['exits'][0]['tick'] + 1), 'exits'),
    (lambda p: p['exits'].append({'by': 'end', 'tick': 99}), 'exits'),
    (lambda p: p.update(end_tick=p['end_tick'] + 1), 'end tick'),
])
def test_a_playback_that_departs_from_the_rule_is_reported(tamper, words):
    playback = engine_playback(60, 15)
    tamper(playback)
    outcome = check.check_playback(CLIP, 60, playback, None, None)
    assert not outcome['matches_rule'] and any(words in p for p in outcome['problems'])


def test_a_cancellation_must_be_reported_with_its_cause_and_tick():
    playback = engine_playback(30, 7, Fraction(1), 'cancel')
    assert check.check_playback(CLIP, 30, playback, Fraction(1), 'cancel')['matches_rule']
    assert not check.check_playback(CLIP, 30, playback, Fraction(1), 'interrupted')['matches_rule']
    early = copy.deepcopy(playback)
    early['exits'][0]['tick'] -= 1
    early['contact_released'][0]['tick'] -= 1
    assert not check.check_playback(CLIP, 30, early, Fraction(1), 'cancel')['matches_rule']


def test_the_engine_notify_ticks_are_reported_not_required():
    outcome = check.check_playback(CLIP, 120, engine_playback(120, 30, native_late=1), None, None)
    assert outcome['matches_rule']
    assert [e['engine_late_by'] for e in outcome['engine_notifies']] == [[1], [1], [1]]
    assert [e['rule_tick'] for e in outcome['engine_notifies']] == [75, 105, 165]


def cooked_spelling(playback):
    """A cooked build reads 'release' back as the case its name table met first."""
    playback = copy.deepcopy(playback)
    for item in playback['fired'] + playback['engine_notifies']:
        if item['name'] == 'release':
            item['name'] = 'Release'
    for item in playback['contact_released']:
        item['by'] = item['by'].replace('event:release', 'event:Release')
    return playback


def test_a_cooked_build_is_matched_ignoring_name_case_and_only_then():
    playback = cooked_spelling(engine_playback(60, 15))
    exact = check.check_playback(CLIP, 60, playback, None, None)
    assert not exact['matches_rule'] and exact['names'] == 'exact'
    folded = check.check_playback(CLIP, 60, playback, None, None, fold_case=True)
    assert folded['matches_rule'], folded['problems']
    assert folded['names'] == 'case-insensitive (cooked build)'
    assert [f['name'] for f in folded['fired']] == ['grip', 'knock', 'release']
    assert [e['engine_ticks'] for e in folded['engine_notifies']][2] == [folded['rule_fired'][2]['tick'] - 15]
    # Case is all that is forgiven: a different name is still a different event.
    renamed = copy.deepcopy(playback)
    renamed['fired'][2]['name'] = 'released'
    assert not check.check_playback(CLIP, 60, renamed, None, None, fold_case=True)['matches_rule']


def test_a_package_whose_events_differ_only_in_case_cannot_be_matched_from_a_cooked_build():
    clip = copy.deepcopy(CLIP)
    clip['events'].append({'name': 'Knock', 'kind': 'gameplay', 'time': {'numerator': 9, 'denominator': 8}})
    playback = engine_playback(60, 15)
    outcome = check.check_playback(clip, 60, playback, None, None, fold_case=True)
    assert not outcome['matches_rule']
    assert any("cannot tell apart: ['Knock', 'knock']" in p for p in outcome['problems'])
