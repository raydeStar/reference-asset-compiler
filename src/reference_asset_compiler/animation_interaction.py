"""One bounded interaction candidate: hold an effector on an anchor for a declared contact.

A studio asks for this through ``rac run-stage interaction-candidate``. The request
names an inspected animation recipe (its packet, native character and skeleton are
hash-bound), one clip, one effector chain with its contact point, an anchor with
an explicit calibration, the events that open and close the contact and where the
clip sits in the shot. The answer is a candidate packet in which the existing
two-bone contact solver holds the effector on the anchor over that interval, plus
a receipt: the resolved anchor and how it was calibrated, contact measured against
the anchor before and after, every event's source and shot time, and the hashes of
everything read and written.

Nothing here retimes a clip, guesses a target or moves another limb. An anchor the
limb cannot reach is refused with its time and distance, and no candidate is
written. Version 1 holds one contact for a stationary actor.
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction
from typing import Any

import numpy as np

from .animation_motion import derive_packet, validate_packet, validate_skeleton, world_matrices

OPERATION = 'interaction-candidate'
REQUEST_SCHEMA = 'reference-asset-compiler.interaction-request.v1'
RECEIPT_SCHEMA = 'reference-asset-compiler.interaction-receipt.v1'
SUPPORTED_REQUESTS = (REQUEST_SCHEMA,)
FIELDS = {'schema', 'request_id', 'recipe', 'clip', 'effector', 'anchor', 'contact', 'events', 'placement',
          'tolerances'}


class InteractionRefused(ValueError):
    """The request cannot become a candidate; nothing was written."""


def _vector(value, label, unit=False):
    a = np.asarray(value, dtype=float) if isinstance(value, (list, tuple)) else None
    if a is None or a.shape != (3,) or not np.isfinite(a).all():
        raise InteractionRefused(f'{label} must be three finite numbers')
    if unit:
        length = float(np.linalg.norm(a))
        if length < 1e-6:
            raise InteractionRefused(f'{label} must not be zero')
        a = a / length
    return a


def _number(value, label, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise InteractionRefused(f'{label} must be a finite number')
    if (low is not None and value < low) or (high is not None and value > high):
        raise InteractionRefused(f'{label} must be between {low} and {high}')
    return float(value)


def validate_request(request: dict[str, Any]) -> dict[str, Any]:
    """Check the request's shape before anything is read from disk."""
    if not isinstance(request, dict):
        raise InteractionRefused('the request must be a JSON object')
    schema = request.get('schema')
    if schema not in SUPPORTED_REQUESTS:
        raise InteractionRefused(f'unsupported request {schema!r}; this compiler accepts {", ".join(SUPPORTED_REQUESTS)}')
    unknown = sorted(set(request) - FIELDS)
    if unknown:
        raise InteractionRefused(f'unknown request fields: {", ".join(unknown)}')
    missing = sorted(FIELDS - {'tolerances'} - set(request))
    if missing:
        raise InteractionRefused(f'missing request fields: {", ".join(missing)}')
    if not isinstance(request['request_id'], str) or not request['request_id'].strip():
        raise InteractionRefused('request_id must name the caller\'s attempt')
    if not isinstance(request['clip'], str) or not request['clip']:
        raise InteractionRefused('clip must name one clip')
    effector = request['effector']
    if not isinstance(effector, dict) or not isinstance(effector.get('name'), str):
        raise InteractionRefused('effector needs a name')
    chain = effector.get('chain')
    if not isinstance(chain, list) or len(chain) != 3 or not all(isinstance(b, str) and b for b in chain):
        raise InteractionRefused('effector.chain must name three consecutive bones, root side first')
    _vector(effector.get('offset_cm'), 'effector.offset_cm')
    if 'pole' in effector:
        _vector(effector['pole'], 'effector.pole', unit=True)
    anchor = request['anchor']
    if not isinstance(anchor, dict) or not isinstance(anchor.get('id'), str) or not anchor['id']:
        raise InteractionRefused('anchor needs an id')
    _vector(anchor.get('surface_normal'), 'anchor.surface_normal', unit=True)
    calibration = anchor.get('calibration')
    if not isinstance(calibration, dict) or calibration.get('method') not in ('explicit', 'effector_at'):
        raise InteractionRefused('anchor.calibration.method must be explicit or effector_at')
    if calibration['method'] == 'explicit':
        _vector(calibration.get('position_cm'), 'anchor.calibration.position_cm')
    else:
        _number(calibration.get('source_s'), 'anchor.calibration.source_s', 0)
        _vector(calibration.get('adjust_cm', [0, 0, 0]), 'anchor.calibration.adjust_cm')
    events = request['events']
    if not isinstance(events, list) or not events:
        raise InteractionRefused('events must list the declared events')
    names = [e.get('name') for e in events if isinstance(e, dict)]
    if len(names) != len(events) or not all(isinstance(n, str) and n for n in names) or len(set(names)) != len(names):
        raise InteractionRefused('each event needs a unique name')
    for event in events:
        _number(event.get('source_s'), f"event {event['name']}.source_s", 0)
    contact = request['contact']
    if not isinstance(contact, dict) or contact.get('opens') not in names or contact.get('closes') not in names:
        raise InteractionRefused('contact.opens and contact.closes must name declared events')
    _number(contact.get('blend_s', 0.08), 'contact.blend_s', 0)
    if contact.get('actor_velocity_cm_s', [0, 0, 0]) != [0, 0, 0]:
        raise InteractionRefused('version 1 holds a contact for a stationary actor only')
    placement = request['placement']
    rate = placement.get('rate') if isinstance(placement, dict) else None
    if not isinstance(rate, dict) or not all(isinstance(rate.get(k), int) and not isinstance(rate.get(k), bool)
                                               and rate[k] > 0 for k in ('numerator', 'denominator')):
        raise InteractionRefused('placement.rate needs positive integer numerator and denominator')
    start = placement.get('clip_start_frame')
    if isinstance(start, bool) or not isinstance(start, int) or start < 0:
        raise InteractionRefused('placement.clip_start_frame must be a whole frame')
    tolerances = request.get('tolerances', {})
    if not isinstance(tolerances, dict) or set(tolerances) - {'drift_mm', 'penetration_mm'}:
        raise InteractionRefused('tolerances may give drift_mm and penetration_mm only')
    for key in tolerances:
        _number(tolerances[key], f'tolerances.{key}', 0)
    return request


def effector_points(clip, skeleton, chain_end, offset_cm, times):
    """World (actor-space) positions of the effector's contact point at the given clip times."""
    from .animation_motion import sample_clip
    sampled = dict(clip, tracks=sample_clip(clip, times), frames=len(times))
    world = world_matrices(sampled, skeleton)
    index = skeleton['bones'].index(chain_end)
    offset = np.asarray(offset_cm, dtype=float)
    return np.einsum('fij,j->fi', world[:, index, :3, :3], offset) + world[:, index, :3, 3]


def measure_contact(clip, skeleton, request, anchor_cm, interval_s):
    """How far the contact point strays from the anchor across the declared contact."""
    effector = request['effector']
    start, end = interval_s
    step = 1 / clip['fps']
    # Twice the source rate, ending exactly on the closing event.
    times = np.linspace(start, end, max(1, math.ceil((end - start) / (step / 2) - 1e-9)) + 1)
    points = effector_points(clip, skeleton, effector['chain'][-1], effector['offset_cm'], times)
    return contact_report(times, points, request, anchor_cm, interval_s)


def contact_report(times, points, request, anchor_cm, interval_s):
    """Drift along the surface and depth through it, for contact points at the given times."""
    start, end = interval_s
    times = np.asarray(times, dtype=float)
    points = np.asarray(points, dtype=float)
    inside = (times >= start - 1e-9) & (times <= end + 1e-9)
    if inside.sum() < 2:
        raise InteractionRefused('fewer than two samples fall inside the contact')
    times, points = times[inside], points[inside]
    step = float(np.diff(times).min()) if len(times) > 1 else 0.0
    normal = _vector(request['anchor']['surface_normal'], 'surface normal', unit=True)
    offsets = points - np.asarray(anchor_cm)
    normal_part = offsets @ normal
    tangential = np.linalg.norm(offsets - np.outer(normal_part, normal), axis=1)
    penetration = np.maximum(0, -normal_part)
    tolerances = {'drift_mm': 10.0, 'penetration_mm': 5.0, **request.get('tolerances', {})}
    drift_mm, depth_mm = 10 * float(tangential.max()), 10 * float(penetration.max())
    return {'interval_s': [start, end], 'samples': len(times), 'sample_step_s': step,
            'tangential_drift_mm': drift_mm, 'worst_drift_at_s': float(times[int(tangential.argmax())]),
            'penetration_mm': depth_mm, 'separation_mm': 10 * float(np.abs(normal_part).max()),
            'tolerances': tolerances,
            'passed': drift_mm <= tolerances['drift_mm'] and depth_mm <= tolerances['penetration_mm'],
            'scope': 'declared skeletal contact point against the anchor; not skinned-surface or collision proof'}


def resolve_anchor(clip, skeleton, request):
    calibration = request['anchor']['calibration']
    if calibration['method'] == 'explicit':
        position = _vector(calibration['position_cm'], 'anchor position')
        return position, {'method': 'explicit', 'position_cm': position.tolist(),
                          'frame': 'actor space, UE-local centimetres, Z up'}
    duration = (clip['frames'] - 1) / clip['fps']
    at = float(calibration['source_s'])
    if at > duration + 1e-9:
        raise InteractionRefused(f'calibration time {at} s is outside the {duration:.4f} s clip')
    effector = request['effector']
    point = effector_points(clip, skeleton, effector['chain'][-1], effector['offset_cm'], [at])[0]
    adjust = _vector(calibration.get('adjust_cm', [0, 0, 0]), 'adjust')
    return point + adjust, {'method': 'effector_at', 'source_s': at, 'effector_point_cm': point.tolist(),
                            'adjust_cm': adjust.tolist(), 'position_cm': (point + adjust).tolist(),
                            'frame': 'actor space, UE-local centimetres, Z up'}


def event_map(request, duration_s):
    """Source seconds to shot frames, exactly; events after the clip are reported, not attached."""
    rate = request['placement']['rate']
    per_second = Fraction(rate['numerator'], rate['denominator'])
    start = request['placement']['clip_start_frame']
    contact = {request['contact']['opens'], request['contact']['closes']}
    rows, beyond = [], []
    for event in request['events']:
        source = float(event['source_s'])
        frame = start + Fraction(source).limit_denominator(1_000_000) * per_second
        if source > duration_s + 1e-9:
            if event['name'] in contact:
                raise InteractionRefused(f"{event['name']} at {source} s is outside the {duration_s:.4f} s clip; "
                                         'the contact must open and close inside it')
            beyond.append({'name': event['name'], 'source_s': source, 'output_frame': float(frame),
                           'reason': f'after the {duration_s:.4f} s clip ends; another candidate covers it'})
            continue
        rows.append({'name': event['name'], 'source_s': source, 'output_s': float(frame / per_second),
                     'output_frame': float(frame), 'on_frame': frame.denominator == 1})
    return rows, beyond


def derive_interaction(packet, skeleton, request):
    """Validate, calibrate, solve and measure. Returns (baseline, candidate, record)."""
    validate_request(request)
    validate_packet(packet)
    validate_skeleton(skeleton, packet['bones'])
    name = request['clip']
    if name not in packet['clips']:
        raise InteractionRefused(f'clip {name} is not in the packet')
    clip = packet['clips'][name]
    if clip.get('root_motion'):
        raise InteractionRefused('version 1 holds a contact for a stationary actor; this clip carries root motion')
    effector = request['effector']
    absent = [b for b in effector['chain'] if b not in packet['bones']]
    if absent:
        raise InteractionRefused(f'effector bones absent from the skeleton: {", ".join(absent)}')
    duration = (clip['frames'] - 1) / clip['fps']
    events = {e['name']: float(e['source_s']) for e in request['events']}
    timeline, not_covered = event_map(request, duration)
    opens, closes = events[request['contact']['opens']], events[request['contact']['closes']]
    if not opens < closes:
        raise InteractionRefused('the contact must open before it closes')
    anchor, calibration = resolve_anchor(clip, skeleton, request)
    blend = float(request['contact'].get('blend_s', 0.08))
    # The solver places the limb at source frames and eases in and out inside its
    # interval. Hold it fully from the source frame at or before the opening event
    # to the one at or after the closing event, and ease outside that, so every
    # moment of the contact is interpolated between two held frames.
    fps = clip['fps']
    held = [math.floor(opens * fps + 1e-9) / fps, math.ceil(closes * fps - 1e-9) / fps]
    if held[0] - blend < -1e-9 or held[1] + blend > duration + 1e-9:
        raise InteractionRefused(f'no room to ease {blend} s into and out of the contact inside the clip; '
                                 'shorten blend_s or choose a longer clip')
    baseline = derive_packet(packet, [{'op': 'select', 'clips': [name]}], skeleton)
    operation = {'op': 'solve_contact', 'clip': name, 'chain': effector['chain'],
                 'interval_s': [max(0.0, held[0] - blend), min(duration, held[1] + blend)],
                 'target_cm': anchor.tolist(), 'offset_cm': list(effector['offset_cm']),
                 'actor_velocity_cm_s': [0, 0, 0], 'blend_s': blend}
    if 'pole' in effector:
        operation['pole'] = list(effector['pole'])
    try:
        candidate = derive_packet(baseline, [operation], skeleton)
    except ValueError as error:
        reach = _reach(baseline['clips'][name], skeleton, effector, anchor, opens, closes)
        raise InteractionRefused(f"anchor {request['anchor']['id']} is out of reach of {effector['name']}: {error}. "
                                 f"{reach}") from error
    candidate = copy.deepcopy(candidate)
    candidate['clips'][name]['events'] = [{'name': e['name'], 'time_s': e['source_s']} for e in timeline]
    baseline['clips'][name]['events'] = copy.deepcopy(candidate['clips'][name]['events'])
    record = {'clip': name, 'anchor': {'id': request['anchor']['id'], 'position_cm': anchor.tolist(),
                                       'surface_normal': _vector(request['anchor']['surface_normal'], 'n', True).tolist(),
                                       'calibration': calibration},
              'effector': {'name': effector['name'], 'chain': effector['chain'], 'offset_cm': effector['offset_cm']},
              'contact': {'opens': request['contact']['opens'], 'closes': request['contact']['closes'],
                          'interval_s': [opens, closes], 'blend_s': blend,
                          'held_frames_s': held, 'solved_interval_s': operation['interval_s']},
              'operation': operation, 'events': timeline, 'events_not_covered': not_covered,
              'baseline_contact': measure_contact(baseline['clips'][name], skeleton, request, anchor, [opens, closes]),
              'candidate_contact': measure_contact(candidate['clips'][name], skeleton, request, anchor,
                                                   [opens, closes]),
              'untouched_bones': _untouched(baseline['clips'][name], candidate['clips'][name], effector['chain'],
                                            packet['bones']),
              'retimed': False}
    return baseline, candidate, record


def _untouched(before, after, chain, bones):
    moved = [b for b in bones if b not in chain and before['tracks'][b] != after['tracks'][b]]
    return {'only_chain_changed': not moved, 'other_bones_changed': moved}


def _reach(clip, skeleton, effector, anchor, opens, closes):
    times = np.arange(clip['frames']) / clip['fps']
    world = world_matrices(clip, skeleton)
    names = skeleton['bones']
    a, b, c = (names.index(n) for n in effector['chain'])
    selected = (times >= opens - 1e-9) & (times <= closes + 1e-9)
    upper = np.linalg.norm(world[0, b, :3, 3] - world[0, a, :3, 3])
    lower = np.linalg.norm(world[0, c, :3, 3] - world[0, b, :3, 3])
    distance = np.linalg.norm(world[selected, a, :3, 3] - anchor, axis=1)
    return (f'The shoulder end of the chain is {distance.min():.1f}-{distance.max():.1f} cm from the anchor during '
            f'the contact; the limb reaches {upper + lower:.1f} cm. Move the anchor, the actor or the pose first.')
