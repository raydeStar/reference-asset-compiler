"""One continuous clip from an ordered plan of spans, with every transition measured.

A studio asks for this through ``rac run-stage animation-sequence``. The request
binds an inspected animation recipe (from ``animation-recipe``) that holds every
clip the plan uses, and lists the spans in the order they start: which clip, which
of its frames, where those frames start on the output timeline and how many
frames the span blends in over. Consecutive spans overlap by exactly that many
frames; across the overlap each bone is crossfaded (translation linearly, rotation
by quaternion slerp, weight eased with a smoothstep), and outside it every span
plays its source frames exactly. The output timeline starts at frame 0 with the
first span, so a studio binds the assembled clip at its own frame 0.

Every transition is measured on the assembled packet before anything is written:

* the seam: how far the assembled pose leaves the span it continues at the blend's
  first and last frame (zero by construction; a guard on the blend itself);
* the pose gap the blend covers, at its first and last frame;
* each joint's velocity jump inside the blend, compared to that joint in the sources;
* foot slide during shared holds, including holds covering only part of the blend;
* root position and heading continuity where the blend starts and ends.

A transition beyond the stated tolerances is refused, naming the pair and the
number, and nothing is written. Version 1 keeps the source rate (no retiming), the
skeleton and the clips' own poses; the root is either kept in place or carried
continuously (travel and heading) from span to span.
"""
from __future__ import annotations

import copy
import math
from fractions import Fraction
from typing import Any

import numpy as np

from .animation_motion import matrices, transforms, validate_packet, validate_skeleton, world_matrices

OPERATION = 'animation-sequence'
REQUEST_SCHEMA = 'reference-asset-compiler.animation-sequence-request.v1'
RECEIPT_SCHEMA = 'reference-asset-compiler.animation-sequence-receipt.v1'
SUPPORTED_REQUESTS = (REQUEST_SCHEMA,)
FIELDS = {'schema', 'request_id', 'recipe', 'rate', 'spans', 'root', 'feet', 'events', 'clip', 'tolerances'}
OPTIONAL = {'events', 'tolerances'}
SPAN_FIELDS = {'id', 'action', 'clip', 'source_in_frame', 'source_out_frame', 'start_frame', 'blend_in_frames'}
ROOT_POLICIES = ('in_place', 'root_driven')
MAX_SPANS = 8
MAX_FEET = 4
BLEND = 'smoothstep crossfade: translation lerp and quaternion slerp per bone'
# Provisional review alarms, like the goal's 10 mm grounding alarm: starting points to
# calibrate against a good take, not quality claims. A request may set its own.
TOLERANCES = {
    'seam_cm': 0.001,
    'velocity_jump_cm_s': 150.0,
    'foot_slide_cm': 1.0,
    'plant_speed_cm_s': 10.0,
    'root_gap_cm': 1.0,
    'heading_gap_deg': 2.0,
    'loop_seam_cm': 1.0,
}


# Second differences of a packet rounded to 7 decimals carry about 1e-3 cm/s of noise: a
# blend matching its source clip exactly is not refused for that.
NOISE_CM_S = 0.01
# Refusals are ASCII: run-stage reads a stage's output in the console's own encoding.


class SequenceRefused(ValueError):
    """The plan cannot become one assembled clip; nothing was written."""


def _integer(value, label, low=None):
    if isinstance(value, bool) or not isinstance(value, int):
        raise SequenceRefused(f'{label} must be a whole number')
    if low is not None and value < low:
        raise SequenceRefused(f'{label} must be {low} or more')
    return value


def _vector(value, label):
    a = np.asarray(value, dtype=float) if isinstance(value, (list, tuple)) else None
    if a is None or a.shape != (3,) or not np.isfinite(a).all():
        raise SequenceRefused(f'{label} must be three finite numbers')
    return a


def _binding(value, label):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        raise SequenceRefused(f'{label} must be a {{path, sha256}} binding')
    if not isinstance(value['path'], str) or not value['path'].strip():
        raise SequenceRefused(f'{label}.path must name a file')
    digest = value['sha256']
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise SequenceRefused(f'{label}.sha256 must be 64 lower-case hexadecimal characters')
    return value


def max_blend_frames(fps: int) -> int:
    """The longest blend at this rate: half a second, rounded half away from zero, at least one frame."""
    return max(1, math.floor(fps * 0.5 + 0.5))


def frames_per_second(request: dict[str, Any]) -> int:
    rate = request['rate']
    return rate['numerator'] // rate['denominator']


def span_end(span: dict[str, Any]) -> int:
    """The output frame a span's last source frame lands on."""
    return span['start_frame'] + span['source_out_frame'] - span['source_in_frame']


def _label(index: int, span: dict[str, Any]) -> str:
    return f"span {index + 1} ({span['id']}, {span['action']})"


def _pair(index: int, spans: list[dict[str, Any]]) -> str:
    """Transition ``index`` hands span ``index`` over to span ``index + 1`` (both 0-based)."""
    a, b = spans[index], spans[index + 1]
    return f"transition {index + 1}->{index + 2} ({a['id']} -> {b['id']}, {a['action']} -> {b['action']})"


def tolerances(request: dict[str, Any]) -> dict[str, float]:
    return {**TOLERANCES, **{k: float(v) for k, v in (request.get('tolerances') or {}).items()}}


def validate_request(request: dict[str, Any]) -> dict[str, Any]:
    """Check the request's shape and the plan's arithmetic before anything is read from disk."""
    if not isinstance(request, dict):
        raise SequenceRefused('the request must be a JSON object')
    schema = request.get('schema')
    if schema not in SUPPORTED_REQUESTS:
        raise SequenceRefused(f'unsupported request {schema!r}; this compiler accepts {", ".join(SUPPORTED_REQUESTS)}')
    unknown = sorted(set(request) - FIELDS)
    if unknown:
        raise SequenceRefused(f'unknown request fields: {", ".join(unknown)}')
    missing = sorted(FIELDS - OPTIONAL - set(request))
    if missing:
        raise SequenceRefused(f'missing request fields: {", ".join(missing)}')
    if not isinstance(request['request_id'], str) or not request['request_id'].strip():
        raise SequenceRefused("request_id must name the caller's attempt")
    _binding(request['recipe'], 'recipe')
    rate = request['rate']
    if not isinstance(rate, dict) or set(rate) != {'numerator', 'denominator'} or not all(
            isinstance(rate[k], int) and not isinstance(rate[k], bool) and rate[k] > 0 for k in rate):
        raise SequenceRefused('rate needs positive integer numerator and denominator')
    if rate['numerator'] % rate['denominator']:
        raise SequenceRefused(f"rate {rate['numerator']}/{rate['denominator']} is not a whole number of frames per "
                              'second; the recipe samples whole frames')
    fps = frames_per_second(request)
    if not 1 <= fps <= 240:
        raise SequenceRefused('rate must be between 1 and 240 frames per second')
    clip = request['clip']
    if not isinstance(clip, str) or not clip.strip() or any(c in clip for c in ',|'):
        raise SequenceRefused('clip must name the assembled clip, without a comma or a bar')
    if request['root'] not in ROOT_POLICIES:
        raise SequenceRefused(f"root must be {' or '.join(ROOT_POLICIES)}")
    feet = request['feet']
    if not isinstance(feet, list) or not 1 <= len(feet) <= MAX_FEET:
        raise SequenceRefused(f'feet must name one to {MAX_FEET} feet, so foot slide can be measured')
    for foot in feet:
        if not isinstance(foot, dict) or not {'name', 'bone'} <= set(foot) or set(foot) - {'name', 'bone', 'offset_cm'}:
            raise SequenceRefused('each foot gives name, bone and optionally offset_cm')
        if not all(isinstance(foot[k], str) and foot[k].strip() for k in ('name', 'bone')):
            raise SequenceRefused('each foot needs a name and a bone')
        _vector(foot.get('offset_cm', [0, 0, 0]), f"foot {foot['name']}.offset_cm")
    if len({f['name'] for f in feet}) != len(feet) or len({f['bone'] for f in feet}) != len(feet):
        raise SequenceRefused('each foot needs its own name and bone')
    limits = request.get('tolerances', {})
    if not isinstance(limits, dict) or set(limits) - set(TOLERANCES):
        raise SequenceRefused(f"tolerances may give {', '.join(sorted(TOLERANCES))} only")
    for key, value in limits.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise SequenceRefused(f'tolerances.{key} must be a positive number')
    _validate_spans(request['spans'], fps)
    _validate_events(request.get('events', {}), request['spans'], fps)
    return request


def _validate_spans(spans, fps):
    if not isinstance(spans, list) or not 1 <= len(spans) <= MAX_SPANS:
        raise SequenceRefused(f'spans must list one to {MAX_SPANS} spans, in the order they start')
    for index, span in enumerate(spans):
        where = f'span {index + 1}'
        if not isinstance(span, dict):
            raise SequenceRefused(f'{where} must be an object')
        unknown = sorted(set(span) - SPAN_FIELDS)
        if unknown:
            raise SequenceRefused(f'{where} has unknown fields: {", ".join(unknown)}')
        needed = SPAN_FIELDS - ({'blend_in_frames'} if index == 0 else set())
        missing = sorted(needed - set(span))
        if missing:
            raise SequenceRefused(f'{where} is missing {", ".join(missing)}')
        for key in ('id', 'action', 'clip'):
            if not isinstance(span[key], str) or not span[key].strip():
                raise SequenceRefused(f'{where} needs a non-empty {key}')
        where = _label(index, span)
        _integer(span['source_in_frame'], f'{where} source_in_frame', 0)
        _integer(span['source_out_frame'], f'{where} source_out_frame', 0)
        _integer(span['start_frame'], f'{where} start_frame', 0)
        if span['source_out_frame'] <= span['source_in_frame']:
            raise SequenceRefused(f'{where} must play forwards: source_out_frame after source_in_frame')
        if index == 0:
            if 'blend_in_frames' in span:
                raise SequenceRefused(f'{where} is the first span and blends from nothing; give it no blend_in_frames')
            if span['start_frame'] != 0:
                raise SequenceRefused(f"{where} starts at frame {span['start_frame']}; the output timeline starts at "
                                      'frame 0 with the first span')
        else:
            _integer(span['blend_in_frames'], f'{where} blend_in_frames', 1)
    ids = [s['id'] for s in spans]
    if len(set(ids)) != len(ids):
        raise SequenceRefused('each span needs its own id')
    longest = max_blend_frames(fps)
    for index in range(len(spans) - 1):
        a, b = spans[index], spans[index + 1]
        pair = _pair(index, spans)
        if b['start_frame'] <= a['start_frame']:
            raise SequenceRefused(f'{pair}: spans must be listed in the order they start')
        if span_end(b) <= span_end(a):
            raise SequenceRefused(f"{pair}: {b['id']} ends at frame {span_end(b)}, inside {a['id']} (which ends at "
                                  f'{span_end(a)}); each span must hand over to the next')
        overlap = span_end(a) - b['start_frame']
        if overlap < 0:
            raise SequenceRefused(f"{pair}: frames {span_end(a)}-{b['start_frame']} have no motion; overlap the "
                                  f'spans by 1 to {longest} frames')
        if overlap == 0:
            raise SequenceRefused(f"{pair}: {a['id']} ends exactly where {b['id']} starts (frame {b['start_frame']}), "
                                  f'so there is nothing to blend; overlap them by 1 to {longest} frames')
        if overlap > longest:
            raise SequenceRefused(f'{pair}: the spans overlap by {overlap} frames; a transition blends at most '
                                  f'{longest} (half a second at {fps} fps)')
        if b['blend_in_frames'] != overlap:
            raise SequenceRefused(f"{pair}: {b['id']} blends in over {b['blend_in_frames']} frames, but the spans "
                                  f'overlap by {overlap}; a blend is exactly the previous span\'s tail')
        if index + 2 < len(spans) and spans[index + 2]['start_frame'] < span_end(a):
            c = spans[index + 2]
            raise SequenceRefused(f"spans {index + 1}, {index + 2} and {index + 3} ({a['id']}, {b['id']}, {c['id']}) "
                                  f"all cover frame {c['start_frame']}; a frame blends at most two spans")


def _validate_events(events, spans, fps):
    if not isinstance(events, dict):
        raise SequenceRefused('events must map span ids to their events')
    by_id = {s['id']: (i, s) for i, s in enumerate(spans)}
    names = []
    for span_id, items in events.items():
        if span_id not in by_id:
            raise SequenceRefused(f'events name span {span_id!r}, which the plan does not have')
        index, span = by_id[span_id]
        if not isinstance(items, list):
            raise SequenceRefused(f'events for {span_id} must be a list')
        for item in items:
            if not isinstance(item, dict) or set(item) != {'name', 'source_s'}:
                raise SequenceRefused(f'each event for {span_id} gives name and source_s only')
            if not isinstance(item['name'], str) or not item['name'].strip():
                raise SequenceRefused(f'an event for {span_id} has no name')
            value = item['source_s']
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise SequenceRefused(f"event {item['name']} needs a non-negative source_s")
            frame = _source_frame(value, fps)
            if not span['source_in_frame'] <= frame <= span['source_out_frame']:
                raise SequenceRefused(
                    f"event {item['name']} at {value} s is source frame {float(frame):g} of {span['clip']}, outside "
                    f"{_label(index, span)}, which plays source frames {span['source_in_frame']}-"
                    f"{span['source_out_frame']}")
            names.append(item['name'])
    if len(set(names)) != len(names):
        raise SequenceRefused('event names must be unique across the plan')


def _source_frame(seconds, fps) -> Fraction:
    return Fraction(seconds).limit_denominator(1_000_000) * fps


def root_bone(skeleton: dict[str, Any]) -> str:
    """The one bone with no parent, which carries the skeleton's travel and heading."""
    tops = [b for b, p in zip(skeleton['bones'], skeleton['parents']) if p < 0]
    if len(tops) != 1:
        raise SequenceRefused(f'the skeleton has {len(tops)} top bones; version 1 carries travel on exactly one')
    return tops[0]


def check_plan(packet: dict[str, Any], skeleton: dict[str, Any], request: dict[str, Any]) -> None:
    """Refuse what the recipe cannot play as asked, by name, before anything is assembled."""
    validate_packet(packet)
    validate_skeleton(skeleton, packet['bones'])
    fps = frames_per_second(request)
    spans = request['spans']
    tracks = None
    for index, span in enumerate(spans):
        where = _label(index, span)
        clip = packet['clips'].get(span['clip'])
        if clip is None:
            raise SequenceRefused(f"{where} plays {span['clip']}, which the recipe does not hold; it holds: "
                                  f"{', '.join(sorted(packet['clips']))}")
        if clip['fps'] != fps:
            raise SequenceRefused(f"the recipe samples {span['clip']} at {clip['fps']:g} fps, but this request's rate "
                                  f'is {fps} fps; ask animation-recipe for {fps}/1. Version 1 does not retime.')
        last = clip['frames'] - 1
        if span['source_out_frame'] > last and not clip['loop']:
            raise SequenceRefused(f"{where} asks for source frames {span['source_in_frame']}-"
                                  f"{span['source_out_frame']}, but {span['clip']} has frames 0-{last} and does "
                                  'not loop')
        if span['source_in_frame'] > last:
            raise SequenceRefused(f"{where} starts at source frame {span['source_in_frame']}, after {span['clip']}'s "
                                  f'last frame {last}')
        if request['root'] == 'in_place' and clip['root_motion']:
            raise SequenceRefused(f"{where} plays {span['clip']}, which travels; ask for root_driven, or choose an "
                                  'in-place clip')
        if span['source_out_frame'] > last and clip['root_motion']:
            raise SequenceRefused(f"{where} repeats {span['clip']}, a looping clip that travels; version 1 does not "
                                  'repeat travel')
        if tracks is None:
            tracks = set(clip['tracks'])
        elif set(clip['tracks']) != tracks:
            raise SequenceRefused(f"{where} plays {span['clip']}, whose tracks differ from the first span's; every "
                                  'span must animate the same bones')
    if request['root'] == 'root_driven':
        if 'root' in tracks and 'root' not in packet['bones']:
            raise SequenceRefused('this packet carries travel on the armature object, not a root bone; version 1 '
                                  'carries travel on a root bone only')
        root_bone(skeleton)
    absent = [f['bone'] for f in request['feet'] if f['bone'] not in packet['bones']]
    if absent:
        raise SequenceRefused(f"feet name bones the skeleton does not have: {', '.join(absent)}")


def _wrap(index: int, period: int) -> int:
    """A looping clip's last frame is its first: past it, the clip starts again from frame 1."""
    return index if index <= period else index % period


def _span_tracks(clip, span, align=None, root=None, basis=None):
    """A span's tracks over its own output frames, in order, with its root aligned if asked."""
    period = clip['frames'] - 1
    count = span['source_out_frame'] - span['source_in_frame'] + 1
    indices = [_wrap(span['source_in_frame'] + i, period) for i in range(count)]
    tracks = {name: np.asarray(values, dtype=float)[indices] for name, values in clip['tracks'].items()}
    if align is not None:
        # Rounded as the native binder rounds, so the assembled clip copies exactly these values.
        world = basis @ matrices(tracks[root])
        tracks[root] = np.round(transforms(np.linalg.inv(basis) @ align @ world), 7)
    return tracks, indices


def _twist_z(rotation) -> float:
    """The angle about Z (up) of a rotation matrix, in radians: its heading."""
    return math.atan2(rotation[1, 0] - rotation[0, 1], rotation[0, 0] + rotation[1, 1])


def planar_alignment(previous, incoming):
    """The turn about Z and the travel in the ground plane that put ``incoming`` where ``previous`` is.

    Both are world 4x4 transforms of the root. Height, pitch and roll stay the
    incoming clip's own: only travel and heading are carried.
    """
    yaw = _twist_z(previous[:3, :3] @ incoming[:3, :3].T)
    turn = np.eye(4)
    turn[:2, :2] = [[math.cos(yaw), -math.sin(yaw)], [math.sin(yaw), math.cos(yaw)]]
    moved = turn @ incoming
    turn[:2, 3] = previous[:2, 3] - moved[:2, 3]
    return turn


def _smoothstep(u):
    return u * u * (3 - 2 * u)


def _slerp(a, b, weight):
    """Shortest-arc spherical interpolation of xyzw quaternions, row by row."""
    dot = np.sum(a * b, axis=-1, keepdims=True)
    b = np.where(dot < 0, -b, b)
    dot = np.abs(dot)
    theta = np.arccos(np.clip(dot, -1.0, 1.0))
    small = theta < 1e-6
    sin = np.where(small, 1.0, np.sin(theta))
    wa = np.where(small, 1 - weight, np.sin((1 - weight) * theta) / sin)
    wb = np.where(small, weight, np.sin(weight * theta) / sin)
    result = wa * a + wb * b
    return result / np.linalg.norm(result, axis=-1, keepdims=True)


def _blend(a, b, weight):
    position = (1 - weight) * a[..., :3] + weight * b[..., :3]
    return np.concatenate((position, _slerp(a[..., 3:], b[..., 3:], weight)), axis=-1)


def _positions(tracks, skeleton, feet):
    """World joint positions and foot points (cm) for a dict of [frames, 7] tracks."""
    world = world_matrices({'tracks': tracks}, skeleton)
    names = skeleton['bones']
    points = {}
    for foot in feet:
        i = names.index(foot['bone'])
        offset = np.asarray(foot.get('offset_cm', [0, 0, 0]), dtype=float)
        points[foot['name']] = np.einsum('fij,j->fi', world[:, i, :3, :3], offset) + world[:, i, :3, 3]
    return world, points


def _joint_jumps(positions, fps, frames):
    """Peak velocity change and its frame per joint. A waving hand cannot excuse a snapping foot."""
    worst = np.zeros(positions.shape[1])
    at = np.full(len(worst), -1, dtype=int)
    for f in frames:
        change = np.linalg.norm(positions[f + 1] - 2 * positions[f] + positions[f - 1], axis=-1) * fps
        at[change > worst] = f
        np.maximum(worst, change, out=worst)
    return worst, at


def _shared_holds(outgoing, incoming, path, fps, start, threshold):
    """Intervals of low source speed. Ignore isolated slow samples near a swing reversal."""
    def speeds(p):
        return np.linalg.norm(np.diff(p, axis=0), axis=-1) * fps

    def travel(p):
        return float(np.linalg.norm(p[:, :2] - p[0, :2], axis=-1).max())

    a, b = speeds(outgoing), speeds(incoming)
    still = (a <= threshold) & (b <= threshold)
    full = bool(still.all())
    windows = []
    # Indices of consecutive still intervals also delimit the inclusive frame range.
    edges = np.flatnonzero(np.diff(np.r_[False, still, False]))
    for first, last in edges.reshape(-1, 2):
        if not full and last - first < max(2, math.ceil(fps / 12)):
            continue
        span = slice(first, last + 1)
        windows.append({'frames': [int(start + first), int(start + last)],
                        'slide_cm': travel(path[span]),
                        'source_slide_cm': max(travel(outgoing[span]), travel(incoming[span]))})
    return float(a.max()), float(b.max()), full, windows


def assemble(packet: dict[str, Any], skeleton: dict[str, Any], request: dict[str, Any]):
    """Assemble the plan into one clip and measure every transition. Returns (packet, record).

    The record's transitions carry ``passed`` and ``problems``; :func:`refuse_failed`
    turns failures into a refusal. Nothing is written here.
    """
    check_plan(packet, skeleton, request)
    fps = frames_per_second(request)
    spans = request['spans']
    names = skeleton['bones']
    limits = tolerances(request)
    root = root_bone(skeleton) if request['root'] == 'root_driven' else None
    basis = matrices(skeleton.get('armature_transform', [0, 0, 0, 0, 0, 0, 1]))
    placed, per_span = [], []
    for index, span in enumerate(spans):
        clip = packet['clips'][span['clip']]
        align = None
        if root is not None and index > 0:
            previous, start = per_span[-1], spans[index - 1]['start_frame']
            before = basis @ matrices(previous[root][span['start_frame'] - start])
            own = basis @ matrices(np.asarray(clip['tracks'][root][span['source_in_frame']], dtype=float))
            align = planar_alignment(before, own)
        tracks, indices = _span_tracks(clip, span, align, root, basis)
        per_span.append(tracks)
        wraps = sum(1 for a, b in zip(indices, indices[1:]) if b < a)
        entry = {'id': span['id'], 'action': span['action'], 'clip': span['clip'],
                 'source_in_frame': span['source_in_frame'], 'source_out_frame': span['source_out_frame'],
                 'start_frame': span['start_frame'], 'end_frame': span_end(span),
                 'blend_in_frames': span.get('blend_in_frames', 0),
                 'blend_out_frames': (span_end(span) - spans[index + 1]['start_frame']) if index + 1 < len(spans) else 0,
                 'loop_repeats': wraps}
        if wraps:
            ends, _ = _positions({n: np.asarray(v, dtype=float)[[0, -1]] for n, v in clip['tracks'].items()},
                                 skeleton, [])
            seam = np.linalg.norm(ends[1, :, :3, 3] - ends[0, :, :3, 3], axis=-1)
            entry['loop_seam_cm'] = float(seam.max())
            if seam.max() > limits['loop_seam_cm']:
                raise SequenceRefused(f'{_label(index, span)} repeats {span["clip"]}, but its last frame is '
                                      f'{seam.max():.3f} cm from its first ({names[int(seam.argmax())]}), over the '
                                      f"{limits['loop_seam_cm']:g} cm loop seam limit; it does not loop cleanly")
        if align is not None:
            entry['root_alignment'] = {'travel_cm': [float(v) for v in align[:3, 3]],
                                       'heading_deg': math.degrees(_twist_z(align[:3, :3]))}
        placed.append(entry)

    total = span_end(spans[-1]) + 1
    keys = list(per_span[0])
    assembled = {k: np.zeros((total, 7)) for k in keys}
    for index, span in enumerate(spans):
        # Outside its blends a span plays its own frames exactly; the copy of the next
        # span overwrites this one's tail, and the blend below writes the overlap.
        start, end = span['start_frame'], span_end(span)
        for key in keys:
            assembled[key][start:end + 1] = per_span[index][key]
        if index:
            s, e = start, span_end(spans[index - 1])
            first = s - spans[index - 1]['start_frame']
            weight = _smoothstep((np.arange(s, e + 1) - s) / (e - s))[:, None]
            for key in keys:
                outgoing = per_span[index - 1][key][first:first + e - s + 1]
                incoming = per_span[index][key][:e - s + 1]
                assembled[key][s + 1:e] = np.round(_blend(outgoing, incoming, weight), 7)[1:-1]
                # The seams are exact: the blend's first frame is the outgoing span's, its last the incoming's.
                assembled[key][s], assembled[key][e] = outgoing[0], incoming[-1]

    tracks = {k: assembled[k].tolist() for k in keys}
    carrier = 'root' if 'root' in tracks else names[[i for i, p in enumerate(skeleton['parents']) if p < 0][0]]
    travel = np.asarray(tracks[carrier][-1][:3]) - np.asarray(tracks[carrier][0][:3])
    events = _place_events(request, fps)
    clip = {'fps': fps, 'frames': total, 'length': (total - 1) / fps, 'loop': False,
            'root_motion': bool(np.linalg.norm(travel) > 1e-3), 'tracks': tracks,
            'events': [{'name': e['name'], 'time_s': e['output_s']} for e in events]}
    result = {'bones': list(packet['bones']), 'clips': {request['clip']: clip},
              'provenance': copy.deepcopy(packet.get('provenance', {}))}
    result['provenance']['sequence'] = {
        'operation': OPERATION, 'request_id': request['request_id'], 'source_clips': sorted({s['clip'] for s in spans}),
        'spans': placed, 'root': request['root'], 'blend': BLEND, 'retimed': False, 'human_approved': False}
    validate_packet(result)

    transitions = _measure(result['clips'][request['clip']], per_span, spans, skeleton, request, fps, limits)
    record = {'clip': request['clip'], 'rate': {'numerator': fps, 'denominator': 1}, 'total_frames': total,
              'duration_s': (total - 1) / fps, 'start_frame': 0, 'root': request['root'],
              'root_motion': clip['root_motion'], 'blend': BLEND, 'retimed': False, 'spans': placed,
              'events': events, 'transitions': transitions, 'tolerances': limits,
              'feet': [dict(f, offset_cm=list(map(float, f.get('offset_cm', [0, 0, 0])))) for f in request['feet']],
              'passed': all(t['passed'] for t in transitions)}
    return result, record


def _place_events(request, fps):
    spans = {s['id']: (i, s) for i, s in enumerate(request['spans'])}
    rows = []
    for span_id, items in (request.get('events') or {}).items():
        index, span = spans[span_id]
        for item in items:
            frame = span['start_frame'] + _source_frame(item['source_s'], fps) - span['source_in_frame']
            blend_in = (span['start_frame'], span['start_frame'] + span.get('blend_in_frames', 0))
            following = request['spans'][index + 1] if index + 1 < len(request['spans']) else None
            blend_out = (following['start_frame'], span_end(span)) if following else None
            in_blend = (span.get('blend_in_frames', 0) and blend_in[0] < frame < blend_in[1]) or bool(
                blend_out and blend_out[0] < frame < blend_out[1])
            rows.append({'name': item['name'], 'span': span_id, 'source_s': float(item['source_s']),
                         'output_frame': float(frame), 'output_s': float(frame / fps),
                         'on_frame': frame.denominator == 1, 'in_blend': bool(in_blend)})
    return sorted(rows, key=lambda r: (r['output_frame'], r['name']))


def _measure(clip, per_span, spans, skeleton, request, fps, limits):
    names = skeleton['bones']
    feet = request['feet']
    world, points = _positions({k: np.asarray(v) for k, v in clip['tracks'].items()}, skeleton, feet)
    positions = world[:, :, :3, 3]
    top = names.index(root_bone(skeleton)) if sum(p < 0 for p in skeleton['parents']) == 1 else 0
    rows = []
    for index in range(len(spans) - 1):
        a, b = spans[index], spans[index + 1]
        s, e = b['start_frame'], span_end(a)
        out_world, out_points = _positions(per_span[index], skeleton, feet)
        in_world, in_points = _positions(per_span[index + 1], skeleton, feet)
        oi = lambda f: f - a['start_frame']  # noqa: E731
        ii = lambda f: f - b['start_frame']  # noqa: E731
        out_pos, in_pos = out_world[:, :, :3, 3], in_world[:, :, :3, 3]

        def gap(x, y):
            distance = np.linalg.norm(x - y, axis=-1)
            return float(distance.max()), names[int(distance.argmax())]

        seam = {'start_cm': gap(positions[s], out_pos[oi(s)])[0], 'end_cm': gap(positions[e], in_pos[ii(e)])[0]}
        pose_start, pose_start_joint = gap(out_pos[oi(s)], in_pos[ii(s)])
        pose_end, pose_end_joint = gap(out_pos[oi(e)], in_pos[ii(e)])
        peaks, peak_frames = _joint_jumps(positions, fps, range(s, e + 1))
        joint = int(peaks.argmax())
        jump, at = float(peaks[joint]), int(peak_frames[joint])
        out_frames = [f for f in range(max(s - 1, a['start_frame'] + 1), e) if oi(f) + 1 < len(out_pos)]
        in_frames = [f for f in range(s + 1, min(e + 2, span_end(b))) if ii(f) >= 1]
        source_peaks = np.maximum(_joint_jumps(out_pos, fps, map(oi, out_frames))[0],
                                  _joint_jumps(in_pos, fps, map(ii, in_frames))[0])
        allowances = np.maximum(limits['velocity_jump_cm_s'], source_peaks + NOISE_CM_S)
        source_jump, allowed_jump = float(source_peaks[joint]), float(allowances[joint])
        slides = []
        for foot in feet:
            name = foot['name']
            out_speed, in_speed, planted, holds = _shared_holds(
                out_points[name][oi(s):oi(e) + 1], in_points[name][ii(s):ii(e) + 1],
                points[name][s:e + 1], fps, s, limits['plant_speed_cm_s'])
            slides.append({'foot': name, 'bone': foot['bone'], 'outgoing_speed_cm_s': out_speed,
                           'incoming_speed_cm_s': in_speed, 'planted_in_both': planted,
                           'slide_cm': holds[0]['slide_cm'] if planted else None,
                           'source_slide_cm': holds[0]['source_slide_cm'] if planted else None,
                           'measured': planted, 'partial_holds': [] if planted else holds,
                           'note': None if planted else 'No full-window hold. See partial_holds for shared intervals.'})
        root_out = out_world[:, top]
        root_in = in_world[:, top]

        def heading(x, y):
            return abs(math.degrees(_twist_z(x[:3, :3] @ y[:3, :3].T)))

        root = {'bone': names[top],
                'position_gap_cm': {'start': float(np.linalg.norm(root_out[oi(s), :3, 3] - root_in[ii(s), :3, 3])),
                                    'end': float(np.linalg.norm(root_out[oi(e), :3, 3] - root_in[ii(e), :3, 3]))},
                'heading_gap_deg': {'start': heading(root_out[oi(s)], root_in[ii(s)]),
                                    'end': heading(root_out[oi(e)], root_in[ii(e)])},
                'velocity_jump_cm_s': float(peaks[top])}
        problems = []
        if max(seam.values()) > limits['seam_cm']:
            problems.append(f"the assembled pose leaves its spans by {max(seam.values()):.4f} cm at a blend edge "
                            f"(limit {limits['seam_cm']:g} cm)")
        if np.any(peaks > allowances):
            bad = int(np.argmax(peaks - allowances))
            problems.append(f'worst joint velocity jump {peaks[bad]:.1f} cm/s ({names[bad]}, frame {peak_frames[bad]}) '
                            f"exceeds the {limits['velocity_jump_cm_s']:g} cm/s limit and the {source_peaks[bad]:.1f} "
                            'cm/s this joint reaches in the sources')
        for row in slides:
            if row['measured'] and row['slide_cm'] > limits['foot_slide_cm']:
                problems.append(f"{row['foot']} ({row['bone']}) slides {row['slide_cm']:.2f} cm while planted in both "
                                f"clips (limit {limits['foot_slide_cm']:g} cm)")
            for hold in row['partial_holds']:
                if hold['slide_cm'] > max(limits['foot_slide_cm'], hold['source_slide_cm'] + 1e-5):
                    first, last = hold['frames']
                    problems.append(f"{row['foot']} ({row['bone']}) slides {hold['slide_cm']:.2f} cm during "
                                    f"a shared hold on frames {first} to {last} (limit {limits['foot_slide_cm']:g} cm)")
        if root['position_gap_cm']['start'] > limits['root_gap_cm']:
            problems.append(f"the roots are {root['position_gap_cm']['start']:.2f} cm apart where the blend starts "
                            f"(limit {limits['root_gap_cm']:g} cm)")
        if root['heading_gap_deg']['start'] > limits['heading_gap_deg']:
            problems.append(f"the roots face {root['heading_gap_deg']['start']:.2f} deg apart where the blend "
                            f"starts (limit {limits['heading_gap_deg']:g} deg)")
        rows.append({'from': a['id'], 'to': b['id'], 'from_action': a['action'], 'to_action': b['action'],
                     'pair': [index + 1, index + 2], 'blend_frames': e - s, 'window': [s, e],
                     'seam_cm': seam,
                     'pose_gap_cm': {'start': pose_start, 'start_joint': pose_start_joint,
                                     'end': pose_end, 'end_joint': pose_end_joint},
                     'velocity_jump_cm_s': {'worst': jump, 'joint': names[joint], 'frame': at,
                                            'sources_worst': source_jump, 'allowed': allowed_jump},
                     'foot_slide': slides, 'root': root,
                     'passed': not problems, 'problems': problems})
    return rows


def refuse_failed(record: dict[str, Any], spans: list[dict[str, Any]]) -> None:
    """Refuse the plan if any transition is beyond its tolerances, naming each pair and its numbers."""
    failed = [(i, t) for i, t in enumerate(record['transitions']) if not t['passed']]
    if failed:
        raise SequenceRefused('; '.join(f"{_pair(i, spans)}: {', '.join(t['problems'])}" for i, t in failed))
