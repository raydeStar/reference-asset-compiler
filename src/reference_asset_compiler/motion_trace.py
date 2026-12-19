"""Compare motion traces from several consumers and replay their events.

A trace (``reference-asset-compiler.motion-trace.v1``) is what one consumer shows
of a clip after it has been written and reopened: landmark positions and the root
in UE-local centimetres at every source frame and at 30, 60 and 120 Hz, the root's
heading change and the events it carries. ``compare_traces`` reports, per consumer
and clip, the first sample where any landmark leaves the reference by more than a
threshold (1 mm by default: the goal's playback alarm), together with differences a
pose trace cannot show: renamed or extra bones, a rest pose that is no longer the
bind pose, events that moved or vanished and root motion the engine did not
extract.

``simulate_dispatch`` and ``simulate_turn`` are simulations, labelled as such in
every result. They replay event times and extracted root travel through a minimal
fixed-tick controller so that turn and cancellation failures can be captured
without a playable build. They prove nothing about an engine's own notify
dispatch, blend windows or capsule movement.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np

TRACE_SCHEMA = 'reference-asset-compiler.motion-trace.v1'
COMPARISON_SCHEMA = 'reference-asset-compiler.motion-trace-comparison.v1'
SIMULATION_SCHEMA = 'reference-asset-compiler.dispatch-simulation.v1'
RATES = ('source', '30', '60', '120')
SIMULATION_SCOPE = ('simulation: a minimal fixed-tick controller replaying traced event times and root '
                    'travel; not engine notify dispatch, not a playable build')


def validate_trace(trace: dict[str, Any]) -> dict[str, Any]:
    if trace.get('schema') != TRACE_SCHEMA:
        raise ValueError('expected a reference-asset-compiler.motion-trace.v1 trace')
    landmarks = trace.get('landmarks')
    if not isinstance(landmarks, list) or not landmarks or len(set(landmarks)) != len(landmarks):
        raise ValueError('a trace names its landmarks once each')
    clips = trace.get('clips')
    if not isinstance(clips, dict) or not clips:
        raise ValueError('a trace carries named clips')
    for name, clip in clips.items():
        for rate in RATES:
            sample = clip.get('samples', {}).get(rate)
            if sample is None:
                raise ValueError(f'{name}: no {rate} samples')
            count = len(sample['times_s'])
            if count < 2 or any(len(sample['landmarks_cm'].get(n, [])) != count for n in landmarks):
                raise ValueError(f'{name}/{rate}: every landmark needs one position per sample')
            values = np.asarray([sample['landmarks_cm'][n] for n in landmarks], dtype=float)
            if values.shape[-1] != 3 or not np.isfinite(values).all():
                raise ValueError(f'{name}/{rate}: finite three-component positions required')
        for event in clip.get('events', []):
            if not isinstance(event.get('name'), str) or not math.isfinite(event.get('time_s', math.nan)):
                raise ValueError(f'{name}: events need a name and a finite time')
    return trace


def _first_divergence(reference, candidate, landmarks, threshold_mm):
    times = np.asarray(reference['times_s'], dtype=float)
    other = np.asarray(candidate['times_s'], dtype=float)
    if times.shape != other.shape or np.abs(times - other).max() > 1e-6:
        return {'comparable': False, 'reason': f'{len(other)} samples against {len(times)}'}
    worst = {'mm': 0.0, 'landmark': None, 'time_s': None}
    first = None
    for i in range(len(times)):
        for name in landmarks:
            mm = 10 * float(np.linalg.norm(np.subtract(candidate['landmarks_cm'][name][i],
                                                       reference['landmarks_cm'][name][i])))
            if mm > worst['mm']:
                worst = {'mm': mm, 'landmark': name, 'time_s': float(times[i])}
            if first is None and mm > threshold_mm:
                first = {'time_s': float(times[i]), 'sample': i, 'landmark': name, 'mm': mm}
    heading = np.abs(np.subtract(candidate['root_heading_change_deg'], reference['root_heading_change_deg']))
    return {'comparable': True, 'first_divergence': first, 'worst': worst,
            'heading_change_difference_deg': float(heading.max())}


def _events(reference, candidate, tolerance_s):
    ref = sorted((e['name'], float(e['time_s'])) for e in reference)
    got = sorted((e['name'], float(e['time_s'])) for e in candidate)
    names_ref, names_got = sorted(n for n, _ in ref), sorted(n for n, _ in got)
    result = {'reference': [list(e) for e in ref], 'candidate': [list(e) for e in got],
              'same_names': names_ref == names_got, 'moved': [], 'missing': [], 'extra': []}
    remaining = list(got)
    for name, time in ref:
        match = [e for e in remaining if e[0] == name]
        if not match:
            result['missing'].append(name)
            continue
        nearest = min(match, key=lambda e: abs(e[1] - time))
        remaining.remove(nearest)
        if abs(nearest[1] - time) > tolerance_s:
            result['moved'].append({'name': name, 'reference_s': time, 'candidate_s': nearest[1]})
        elif nearest[1] != time:
            result.setdefault('requantized', []).append(
                {'name': name, 'reference_s': time, 'candidate_s': nearest[1], 'difference_s': nearest[1] - time})
    result['extra'] = [e[0] for e in remaining]
    result['passed'] = result['same_names'] and not result['moved'] and not result['missing']
    return result


def _travel(sample):
    root = np.asarray(sample['root_cm'], dtype=float)
    return (root[-1] - root[0]).tolist()


def compare_traces(reference: dict[str, Any], candidates: list[dict[str, Any]], threshold_mm: float = 1.0,
                   packet_bones: list[str] | None = None) -> dict[str, Any]:
    """Every candidate consumer against the reference, clip by clip and rate by rate."""
    if not math.isfinite(threshold_mm) or threshold_mm <= 0:
        raise ValueError('threshold_mm must be positive')
    validate_trace(reference)
    landmarks = reference['landmarks']
    report = {'schema': COMPARISON_SCHEMA, 'reference': reference['consumer'], 'threshold_mm': threshold_mm,
              'landmarks': landmarks, 'consumers': {}, 'human_approved': False, 'gameplay_tested': False}
    for candidate in candidates:
        validate_trace(candidate)
        if candidate['landmarks'] != landmarks:
            raise ValueError(f"{candidate['consumer']}: traced different landmarks")
        findings: list[dict[str, Any]] = []
        names = candidate.get('bone_names') or {n: n for n in landmarks}
        renamed = {k: v for k, v in names.items() if k != v}
        if renamed:
            findings.append({'kind': 'bone names changed', 'detail': renamed})
        if packet_bones and candidate.get('skeleton_bones'):
            native = set(packet_bones)
            imported = [n for n in candidate['skeleton_bones']]
            mapped = {names.get(n, n) for n in packet_bones} | {n.replace('.', '_') for n in packet_bones}
            extra = [n for n in imported if n not in native and n not in mapped]
            if extra or len(imported) != len(packet_bones):
                findings.append({'kind': 'skeleton differs', 'packet_bones': len(packet_bones),
                                 'consumer_bones': len(imported), 'extra': extra,
                                 'consumer_root': imported[0] if imported else None})
        if reference.get('rest_landmarks_cm') and candidate.get('rest_landmarks_cm'):
            rest = {n: 10 * float(np.linalg.norm(np.subtract(candidate['rest_landmarks_cm'][n],
                                                              reference['rest_landmarks_cm'][n])))
                    for n in landmarks}
            worst = max(rest, key=rest.get)
            if rest[worst] > threshold_mm:
                findings.append({'kind': 'rest pose differs from the reference bind pose', 'worst_landmark': worst,
                                 'mm': rest[worst], 'by_landmark_mm': rest})
        clips = {}
        for name, ref_clip in reference['clips'].items():
            got = candidate['clips'].get(name)
            if got is None:
                clips[name] = {'present': False}
                findings.append({'kind': 'clip missing', 'clip': name})
                continue
            row = {'present': True, 'duration_difference_s': abs(got['duration_s'] - ref_clip['duration_s']),
                   'frames': [ref_clip['frames'], got['frames']], 'rates': {},
                   'events': _events(ref_clip.get('events', []), got.get('events', []), 0.5 / ref_clip['fps'])}
            for rate in RATES:
                row['rates'][rate] = _first_divergence(ref_clip['samples'][rate], got['samples'][rate],
                                                       landmarks, threshold_mm)
            if not row['events']['passed']:
                findings.append({'kind': 'events differ', 'clip': name, 'detail': row['events']})
            if row['events'].get('requantized'):
                findings.append({'kind': 'event times requantized', 'clip': name,
                                 'detail': row['events']['requantized']})
            extracted = got.get('root_motion_extracted_source')
            if extracted is not None:
                authored = _travel(ref_clip['samples']['source'])
                left = _travel(extracted)
                removed = np.subtract(_travel(got['samples']['source']), left)
                row['root_extraction'] = {'authored_travel_cm': authored, 'extracted_travel_cm': removed.tolist(),
                                          'left_in_pose_cm': left, 'root_lock': got.get('root_lock')}
                if np.linalg.norm(left) * 10 > threshold_mm:
                    findings.append({'kind': 'root motion not extracted', 'clip': name,
                                     'left_in_pose_cm': left, 'extracted_cm': removed.tolist(),
                                     'authored_cm': authored})
            for rate, result in row['rates'].items():
                if not result['comparable']:
                    findings.append({'kind': 'sampling differs', 'clip': name, 'rate': rate,
                                     'detail': result['reason']})
                elif result['first_divergence']:
                    findings.append({'kind': 'pose diverges', 'clip': name, 'rate': rate,
                                     **result['first_divergence']})
            clips[name] = row
        report['consumers'][candidate['consumer']] = {
            'events_carrier': candidate.get('events_carrier'), 'clips': clips, 'findings': findings,
            'within_threshold': not any(f['kind'] in ('pose diverges', 'clip missing', 'sampling differs')
                                        for f in findings)}
    return report


def simulate_dispatch(events: list[dict[str, Any]], duration_s: float, rate_hz: int,
                      contact: tuple[str, str] | None = None, cancel_at_s: float | None = None) -> dict[str, Any]:
    """Fire each event on the first tick at or after its time; cancellation stops the clip.

    A tick at time t fires every event e with previous < e <= t (the first tick fires
    events at exactly zero). A contact opens on its first event and is released once,
    by its closing event or by cancellation. Nothing fires after a cancellation.
    """
    if rate_hz <= 0 or not math.isfinite(duration_s) or duration_s <= 0:
        raise ValueError('a positive rate and duration are required')
    ticks = round(duration_s * rate_hz)
    pending = sorted((float(e['time_s']), e['name']) for e in events)
    fired: list[dict[str, Any]] = []
    releases, contact_open, cancelled_tick = [], False, None
    previous = -math.inf
    for tick in range(ticks + 1):
        now = tick / rate_hz
        if cancel_at_s is not None and now >= cancel_at_s:
            cancelled_tick = tick
            if contact_open:
                releases.append({'tick': tick, 'by': 'cancel'})
                contact_open = False
            break
        for time, name in [p for p in pending if previous < p[0] <= now]:
            pending.remove((time, name))
            fired.append({'tick': tick, 'time_s': now, 'name': name, 'event_s': time})
            if contact and name == contact[0]:
                contact_open = True
            elif contact and name == contact[1] and contact_open:
                releases.append({'tick': tick, 'by': name})
                contact_open = False
        previous = now
    names = [f['name'] for f in fired]
    return {'rate_hz': rate_hz, 'cancel_at_s': cancel_at_s, 'cancelled_tick': cancelled_tick, 'fired': fired,
            'releases': releases, 'stuck_contact': contact_open,
            'fired_once': len(names) == len(set(names)),
            'released_once': len(releases) <= 1 and not contact_open}


def compare_dispatch(reference_events, candidate_events, duration_s, contact=None,
                     rates=(30, 60, 120), cancellations=()):
    """Replay authored and reloaded event times through the same controller and compare ticks."""
    cases = [None, *cancellations]
    report = {'schema': SIMULATION_SCHEMA, 'scope': SIMULATION_SCOPE, 'cases': [], 'failures': []}
    for rate in rates:
        for cancel in cases:
            a = simulate_dispatch(reference_events, duration_s, rate, contact, cancel)
            b = simulate_dispatch(candidate_events, duration_s, rate, contact, cancel)
            case = {'rate_hz': rate, 'cancel_at_s': cancel, 'reference': a, 'candidate': b}
            report['cases'].append(case)
            for label, run in (('reference', a), ('candidate', b)):
                if not run['fired_once'] or not run['released_once']:
                    report['failures'].append({'rate_hz': rate, 'cancel_at_s': cancel, 'run': label,
                                               'kind': 'duplicate event or contact not released once'})
            ticks_a = {f['name']: f['tick'] for f in a['fired']}
            ticks_b = {f['name']: f['tick'] for f in b['fired']}
            for name in sorted(set(ticks_a) | set(ticks_b)):
                if ticks_a.get(name) != ticks_b.get(name):
                    report['failures'].append({'rate_hz': rate, 'cancel_at_s': cancel, 'event': name,
                                               'kind': 'event fires on a different tick',
                                               'reference_tick': ticks_a.get(name),
                                               'candidate_tick': ticks_b.get(name),
                                               'late_ms': None if name not in ticks_a or name not in ticks_b else
                                               1000 * (ticks_b[name] - ticks_a[name]) / rate})
    report['passed'] = not report['failures']
    return report


def simulate_turn(authored: dict[str, Any], consumer: dict[str, Any] | None, turn_deg: float,
                  turn_at_s: float, rate_hz: int = 60) -> dict[str, Any]:
    """Replay a root-motion clip while the actor turns: where do the capsule and the mesh end up?

    ``authored`` is the reference clip's source samples. ``consumer`` holds the reloaded
    clip's ordinary and root-extracted samples; a capsule moves by what the engine
    extracted, rotated by the actor's yaw at that tick, and the mesh adds whatever
    travel was left in the pose. Without ``consumer`` the authored travel is all
    extracted, which is the intended result.
    """
    times = np.asarray(authored['times_s'], dtype=float)
    root = np.asarray(authored['root_cm'], dtype=float)
    if consumer is not None:
        posed = np.asarray(consumer['samples']['root_cm'], dtype=float)
        left = np.asarray(consumer['extracted']['root_cm'], dtype=float)
        removed = posed - left
    else:
        removed, left = root - root[0], np.zeros_like(root)
    duration = float(times[-1])
    ticks = round(duration * rate_hz)
    capsule, yaw = np.zeros(3), 0.0
    separation = 0.0
    previous = np.interp(0, times, removed[:, 0]), np.interp(0, times, removed[:, 1]), np.interp(0, times, removed[:, 2])
    for tick in range(1, ticks + 1):
        t = tick / rate_hz
        if (tick - 1) / rate_hz >= turn_at_s - 1e-9:
            # The actor has turned before this tick's travel began.
            yaw = math.radians(turn_deg)
        now = tuple(np.interp(t, times, removed[:, i]) for i in range(3))
        delta = np.subtract(now, previous)
        previous = now
        c, s = math.cos(yaw), math.sin(yaw)
        capsule += np.array([c * delta[0] - s * delta[1], s * delta[0] + c * delta[1], delta[2]])
        residual = np.array([np.interp(t, times, left[:, i]) - left[0, i] for i in range(3)])
        separation = max(separation, float(np.linalg.norm(residual[:2])))
    return {'scope': SIMULATION_SCOPE, 'turn_deg': turn_deg, 'turn_at_s': turn_at_s, 'rate_hz': rate_hz,
            'capsule_end_cm': capsule.round(4).tolist(),
            'capsule_travel_cm': float(np.linalg.norm(capsule[:2])),
            'max_mesh_capsule_separation_cm': separation}
