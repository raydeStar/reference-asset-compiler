import copy
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from animation_fixtures import leg_glb, write_recipe
from reference_asset_compiler.animation_interaction import derive_interaction
from reference_asset_compiler.animation_interaction import REQUEST_SCHEMA as INTERACTION_REQUEST
from reference_asset_compiler.animation_motion import world_matrices
from reference_asset_compiler.animation_sequence import (
    FIELDS, OPERATION, RECEIPT_SCHEMA, REQUEST_SCHEMA, TOLERANCES, SequenceRefused, assemble, check_plan,
    max_blend_frames, planar_alignment, refuse_failed, validate_request)
from reference_asset_compiler.animation_workflow import SCHEMA, binding, load_recipe, skeleton_source
from reference_asset_compiler.io import encode_json
from reference_asset_compiler.stages import STAGES, StageError, describe_stages, run_stage

ROOT = Path(__file__).resolve().parents[1]

# A small figure on a root bone: hips, two legs ending in feet and one arm ending in a hand.
BONES = ['root', 'hips', 'thigh.L', 'foot.L', 'thigh.R', 'foot.R', 'arm', 'hand']
PARENTS = [-1, 0, 1, 2, 1, 4, 1, 6]
REST = {'root': [0, 0, 0], 'hips': [0, 0, 90], 'thigh.L': [10, 0, -5], 'foot.L': [0, 0, -80],
        'thigh.R': [-10, 0, -5], 'foot.R': [0, 0, -80], 'arm': [20, 0, 40], 'hand': [0, 30, 0]}
FEET = [{'name': 'left_foot', 'bone': 'foot.L'}, {'name': 'right_foot', 'bone': 'foot.R'}]
FPS = 24


def _yaw(degrees):
    half = math.radians(degrees) / 2
    return [0.0, 0.0, math.sin(half), math.cos(half)]


def _about_x(degrees):
    half = math.radians(degrees) / 2
    return [math.sin(half), 0.0, 0.0, math.cos(half)]


def clip(seconds, loop=False, root=None, arm=None, feet=None):
    """A clip sampled at 24 fps: root (x, y, yaw), the arm's swing in degrees and each foot's shift in x (cm)."""
    frames = round(seconds * FPS) + 1
    tracks = {b: [] for b in BONES}
    for f in range(frames):
        t = f / FPS
        x, y, yaw = root(t) if root else (0.0, 0.0, 0.0)
        left, right = feet(t) if feet else (0.0, 0.0)
        for bone in BONES:
            position, rotation = list(map(float, REST[bone])), [0.0, 0.0, 0.0, 1.0]
            if bone == 'root':
                position, rotation = [x, y, 0.0], _yaw(yaw)
            elif bone == 'arm':
                rotation = _about_x(arm(t) if arm else 0.0)
            elif bone == 'foot.L':
                position[0] += left
            elif bone == 'foot.R':
                position[0] += right
            # Rounded as the native binder rounds its packets.
            tracks[bone].append([round(v, 7) for v in (*position, *rotation)])
    moved = root is not None and any(abs(a - b) > 1e-9 for a, b in zip(root(seconds)[:2], root(0.0)[:2]))
    return {'fps': FPS, 'frames': frames, 'length': (frames - 1) / FPS, 'loop': loop, 'root_motion': moved,
            'tracks': tracks}


def sequence_packet():
    clips = {
        'Idle_Loop': clip(2.0, loop=True, arm=lambda t: 3 * math.sin(math.pi * t)),
        'Reach': clip(2.0, arm=lambda t: 60 * math.sin(math.pi * t / 2) ** 2),
        'Step': clip(1.0, feet=lambda t: (3.0, 0.0)),
        'Walk_Loop': clip(1.0, loop=True, feet=lambda t: (20 * math.sin(2 * math.pi * t), -20 * math.sin(2 * math.pi * t))),
        'Roll_RM': clip(1.0, root=lambda t: (0.0, 100.0 * t, 0.0)),
        'Turn_RM': clip(1.0, root=lambda t: (0.0, 50.0 * t, 90.0 * t)),
        'Offset_Idle': clip(1.0, root=lambda t: (5.0, 0.0, 0.0)),
        'Snap': clip(1.0, arm=lambda t: 90.0),
        'Shake': clip(1.0, arm=lambda t: 40 * math.sin(2 * math.pi * 4 * t)),
        'Open_Loop': clip(1.0, loop=True, arm=lambda t: 30 * t),
    }
    packet = {'bones': list(BONES), 'clips': clips, 'provenance': {'producer': 'fixture'}}
    skeleton = {'bones': list(BONES), 'parents': list(PARENTS), 'units': 'cm', 'up_axis': 'Z', 'rotation': 'xyzw'}
    return packet, skeleton


def span(span_id, action, clip_name, source_in, source_out, start, blend=None):
    data = {'id': span_id, 'action': action, 'clip': clip_name, 'source_in_frame': source_in,
            'source_out_frame': source_out, 'start_frame': start}
    if blend is not None:
        data['blend_in_frames'] = blend
    return data


HALL_010 = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('reach-1', 'reach', 'Reach', 0, 48, 27, 3)]


def request(spans=None, recipe=None, **changes):
    data = {'schema': REQUEST_SCHEMA, 'request_id': 'hall-010-sequence-attempt-1',
            'recipe': recipe or {'path': 'recipe.json', 'sha256': '0' * 64},
            'rate': {'numerator': FPS, 'denominator': 1}, 'spans': copy.deepcopy(HALL_010 if spans is None else spans),
            'root': 'in_place', 'feet': copy.deepcopy(FEET), 'clip': 'performance',
            'events': {'reach-1': [{'name': 'grip', 'source_s': 0.625}, {'name': 'knock', 'source_s': 0.875},
                                   {'name': 'release', 'source_s': 1.375}]}}
    data.update(changes)
    return data


def _pattern(message):
    return message.replace('(', r'\(').replace(')', r'\)').replace('{', r'\{').replace('}', r'\}')


def _spans(*changes):
    spans = copy.deepcopy(HALL_010)
    for index, key, value in changes:
        if value is None:
            spans[index].pop(key, None)
        else:
            spans[index][key] = value
    return spans


@pytest.mark.parametrize('change, message', [
    ({'schema': 'reference-asset-compiler.animation-sequence-request.v2'}, 'unsupported request'),
    ({'native_blend': 'x.blend'}, 'unknown request fields: native_blend'),
    ({'request_id': ' '}, 'request_id'),
    ({'recipe': {'path': 'recipe.json'}}, 'recipe must be a {path, sha256} binding'),
    ({'rate': {'numerator': 30000, 'denominator': 1001}}, 'not a whole number of frames per second'),
    ({'rate': {'numerator': 0, 'denominator': 1}}, 'positive integer'),
    ({'clip': 'a,b'}, 'without a comma or a bar'),
    ({'root': 'extract'}, 'root must be in_place or root_driven'),
    ({'feet': []}, 'feet must name one to 4 feet'),
    ({'feet': [{'name': 'left_foot'}]}, 'each foot gives name, bone'),
    ({'feet': [{'name': 'a', 'bone': 'foot.L'}, {'name': 'b', 'bone': 'foot.L'}]}, 'its own name and bone'),
    ({'tolerances': {'drift_mm': 10}}, 'tolerances may give'),
    ({'tolerances': {'foot_slide_cm': 0}}, 'tolerances.foot_slide_cm must be a positive number'),
    ({'spans': []}, 'spans must list one to 8 spans'),
    ({'spans': _spans((0, 'blend_in_frames', 2))}, 'is the first span and blends from nothing'),
    ({'spans': _spans((0, 'start_frame', 4), (1, 'start_frame', 31))}, 'starts at frame 4; the output timeline'),
    ({'spans': _spans((1, 'blend_in_frames', None))}, 'span 2 is missing blend_in_frames'),
    ({'spans': _spans((1, 'speed', 2))}, 'span 2 has unknown fields: speed'),
    ({'spans': _spans((1, 'source_out_frame', 0))}, 'must play forwards'),
    ({'spans': _spans((1, 'start_frame', 2.5))}, 'start_frame must be a whole number'),
    ({'spans': _spans((1, 'id', 'idle-1'))}, 'each span needs its own id'),
    # The plan's arithmetic, named by the pair that breaks it.
    ({'spans': _spans((1, 'start_frame', 33))},
     'transition 1->2 (idle-1 -> reach-1, idle -> reach): frames 30-33 have no motion'),
    ({'spans': _spans((1, 'start_frame', 30))}, 'idle-1 ends exactly where reach-1 starts (frame 30)'),
    ({'spans': _spans((1, 'start_frame', 14), (1, 'blend_in_frames', 16))},
     'the spans overlap by 16 frames; a transition blends at most 12'),
    ({'spans': _spans((1, 'blend_in_frames', 4))}, 'reach-1 blends in over 4 frames, but the spans overlap by 3'),
    ({'spans': _spans((1, 'source_out_frame', 2))}, 'reach-1 ends at frame 29, inside idle-1'),
    ({'spans': _spans((1, 'source_out_frame', 3))}, 'reach-1 ends at frame 30, inside idle-1 (which ends at 30)'),
    ({'spans': _spans((1, 'blend_in_frames', 2))}, 'reach-1 blends in over 2 frames, but the spans overlap by 3'),
    ({'spans': _spans((1, 'start_frame', 0))}, 'spans must be listed in the order they start'),
    ({'spans': HALL_010 + [span('look-1', 'look', 'Idle_Loop', 0, 40, 28, 47)]},
     'spans 1, 2 and 3 (idle-1, reach-1, look-1) all cover frame 28'),
    ({'events': {'walk-1': []}}, "events name span 'walk-1'"),
    ({'events': {'reach-1': [{'name': 'grip', 'time_s': 0.5}]}}, 'name and source_s only'),
    ({'events': {'reach-1': [{'name': 'grip', 'source_s': 2.5}]}},
     'event grip at 2.5 s is source frame 60 of Reach, outside span 2 (reach-1, reach)'),
    ({'events': {'idle-1': [{'name': 'grip', 'source_s': 0.5}], 'reach-1': [{'name': 'grip', 'source_s': 0.5}]}},
     'event names must be unique'),
])
def test_malformed_requests_and_broken_plans_are_refused_before_anything_is_read(change, message):
    with pytest.raises(SequenceRefused, match=_pattern(message)):
        validate_request(request(**change))


def test_a_missing_field_is_named_and_events_and_tolerances_are_optional():
    data = request()
    del data['feet']
    with pytest.raises(SequenceRefused, match='missing request fields: feet'):
        validate_request(data)
    data = request()
    del data['events']
    assert validate_request(data) is data


def test_the_longest_blend_is_half_a_second_rounded_half_away_from_zero():
    # Framewright's planner rounds the same way (MidpointRounding.AwayFromZero).
    assert [max_blend_frames(fps) for fps in (1, 2, 24, 25, 30, 60)] == [1, 1, 12, 13, 15, 30]


@pytest.mark.parametrize('spans, root, feet, message', [
    ([span('a', 'idle', 'Wave', 0, 10, 0)], 'in_place', FEET, 'span 1 (a, idle) plays Wave, which the recipe does not'),
    ([span('a', 'reach', 'Reach', 0, 60, 0)], 'in_place', FEET,
     'asks for source frames 0-60, but Reach has frames 0-48 and does not loop'),
    ([span('a', 'reach', 'Reach', 49, 52, 0)], 'in_place', FEET, 'has frames 0-48 and does not loop'),
    ([span('a', 'approach', 'Roll_RM', 0, 24, 0)], 'in_place', FEET, 'plays Roll_RM, which travels; ask for root_driven'),
    ([span('a', 'idle', 'Idle_Loop', 0, 30, 0)], 'in_place', [{'name': 'paw', 'bone': 'paw.L'}],
     'feet name bones the skeleton does not have: paw.L'),
])
def test_the_recipe_must_hold_every_clip_as_the_plan_asks(spans, root, feet, message):
    packet, skeleton = sequence_packet()
    with pytest.raises(SequenceRefused, match=_pattern(message)):
        check_plan(packet, skeleton, request(spans, root=root, feet=feet, events={}))


def test_the_recipe_rate_must_be_the_request_rate_because_nothing_is_retimed():
    packet, skeleton = sequence_packet()
    with pytest.raises(SequenceRefused, match='samples Idle_Loop at 24 fps, but this request\'s rate is 30 fps; '
                                              'ask animation-recipe for 30/1'):
        check_plan(packet, skeleton, request(rate={'numerator': 30, 'denominator': 1}, events={}))


def test_a_looping_clip_that_travels_is_not_repeated_and_every_span_animates_the_same_bones():
    packet, skeleton = sequence_packet()
    packet['clips']['Run_Loop'] = dict(clip(1.0, root=lambda t: (0.0, 100.0 * t, 0.0)), loop=True)
    with pytest.raises(SequenceRefused, match='repeats Run_Loop, a looping clip that travels'):
        check_plan(packet, skeleton, request([span('a', 'approach', 'Run_Loop', 0, 30, 0)], root='root_driven',
                                             events={}))
    # A rig whose travel is the armature object's: one clip carries that track and another does not.
    packet, skeleton = sequence_packet()
    packet['bones'][0] = skeleton['bones'][0] = 'base'
    for value in packet['clips'].values():
        value['tracks']['base'] = value['tracks'].pop('root')
    packet['clips']['Reach']['tracks']['root'] = packet['clips']['Reach']['tracks']['base']
    with pytest.raises(SequenceRefused, match='plays Reach, whose tracks differ from the first span'):
        check_plan(packet, skeleton, request(events={}))
    del packet['clips']['Reach']['tracks']['root']
    for value in packet['clips'].values():
        value['tracks']['root'] = value['tracks']['base']
    with pytest.raises(SequenceRefused, match='carries travel on the armature object'):
        check_plan(packet, skeleton, request(root='root_driven', events={}))


def _world(tracks, skeleton):
    return world_matrices({'tracks': {k: np.asarray(v) for k, v in tracks.items()}}, skeleton)


def test_outside_its_blends_each_span_plays_its_own_frames_exactly():
    packet, skeleton = sequence_packet()
    before = copy.deepcopy(packet)
    assembled, record = assemble(packet, skeleton, request())
    assert packet == before, 'the source packet is never edited'
    out = assembled['clips']['performance']
    assert list(assembled['clips']) == ['performance']
    assert out['frames'] == 76 == record['total_frames'] and out['fps'] == FPS and out['loop'] is False
    assert record['start_frame'] == 0 and record['retimed'] is False and record['duration_s'] == 75 / FPS
    idle, reach = packet['clips']['Idle_Loop']['tracks'], packet['clips']['Reach']['tracks']
    for bone in BONES:
        assert out['tracks'][bone][:28] == idle[bone][:28], bone
        assert out['tracks'][bone][30:] == reach[bone][3:49], bone
    assert out['root_motion'] is False
    # The span map and the provenance a consumer reads back.
    assert [(s['id'], s['start_frame'], s['end_frame'], s['blend_in_frames'], s['blend_out_frames'])
            for s in record['spans']] == [('idle-1', 0, 30, 0, 3), ('reach-1', 27, 75, 3, 0)]
    sequence = assembled['provenance']['sequence']
    assert sequence['operation'] == OPERATION and sequence['human_approved'] is False
    assert sequence['spans'] == record['spans'] and assembled['provenance']['producer'] == 'fixture'


def test_a_blend_eases_each_bone_from_one_span_to_the_next_with_exact_seams():
    packet, skeleton = sequence_packet()
    assembled, record = assemble(packet, skeleton, request())
    out = assembled['clips']['performance']['tracks']['arm']
    idle, reach = packet['clips']['Idle_Loop']['tracks']['arm'], packet['clips']['Reach']['tracks']['arm']
    for frame, u in ((28, 1 / 3), (29, 2 / 3)):
        weight = u * u * (3 - 2 * u)
        a, b = np.asarray(idle[frame][3:]), np.asarray(reach[frame - 27][3:])
        angle_a, angle_b = 2 * math.degrees(math.atan2(a[0], a[3])), 2 * math.degrees(math.atan2(b[0], b[3]))
        got = 2 * math.degrees(math.atan2(out[frame][3], out[frame][6]))
        # Two rotations about one axis: slerp is the eased angle between them.
        assert got == pytest.approx(angle_a + weight * (angle_b - angle_a), abs=1e-4)
    assert out[27] == idle[27] and out[30] == reach[3]
    transition = record['transitions'][0]
    assert transition['window'] == [27, 30] and transition['blend_frames'] == 3
    assert transition['seam_cm'] == {'start_cm': 0.0, 'end_cm': 0.0}
    assert transition['passed'] is True and transition['problems'] == []
    assert transition['pose_gap_cm']['start_joint'] == 'hand' and transition['pose_gap_cm']['start'] > 0


def test_events_land_on_the_output_timeline_exactly():
    packet, skeleton = sequence_packet()
    data = request(events={'idle-1': [{'name': 'breath', 'source_s': 1.1875}],
                           'reach-1': [{'name': 'grip', 'source_s': 0.625}, {'name': 'release', 'source_s': 1.375},
                                       {'name': 'third', 'source_s': 1 / 3}]})
    assembled, record = assemble(packet, skeleton, validate_request(data))
    rows = {e['name']: e for e in record['events']}
    assert rows['grip'] == {'name': 'grip', 'span': 'reach-1', 'source_s': 0.625, 'output_frame': 42.0,
                            'output_s': 1.75, 'on_frame': True, 'in_blend': False}
    assert rows['release']['output_frame'] == 60.0
    assert rows['breath']['output_frame'] == 28.5 and rows['breath']['on_frame'] is False
    assert rows['breath']['in_blend'] is True
    assert rows['third']['output_frame'] == 35.0 and rows['third']['on_frame'] is True
    assert [e['name'] for e in record['events']] == ['breath', 'third', 'grip', 'release']
    assert assembled['clips']['performance']['events'][2] == {'name': 'grip', 'time_s': 1.75}


def test_a_looping_clip_starts_again_from_its_second_frame_and_must_close():
    packet, skeleton = sequence_packet()
    spans = [span('idle-1', 'idle', 'Idle_Loop', 30, 70, 0), span('reach-1', 'reach', 'Reach', 0, 48, 37, 3)]
    assembled, record = assemble(packet, skeleton, request(spans, events={}))
    out, idle = assembled['clips']['performance']['tracks'], packet['clips']['Idle_Loop']['tracks']
    # Source frame 48 is the loop's last, which is its first; 49 plays as frame 1.
    assert out['arm'][18] == idle['arm'][48] and out['arm'][19] == idle['arm'][1]
    assert record['spans'][0]['loop_repeats'] == 1 and record['spans'][0]['loop_seam_cm'] < 1e-6
    spans[0]['clip'] = 'Open_Loop'
    spans[0]['source_in_frame'], spans[0]['source_out_frame'] = 0, 40
    with pytest.raises(SequenceRefused, match='repeats Open_Loop, but its last frame is 15.529 cm from its first'):
        assemble(packet, skeleton, request(spans, events={}))


def test_root_driven_carries_travel_and_heading_from_span_to_span():
    packet, skeleton = sequence_packet()
    spans = [span('roll-1', 'approach', 'Roll_RM', 0, 24, 0), span('roll-2', 'approach', 'Roll_RM', 0, 24, 20, 4)]
    assembled, record = assemble(packet, skeleton, request(spans, root='root_driven', events={}))
    root = np.asarray(assembled['clips']['performance']['tracks']['root'])
    # The second roll starts where the first is at frame 20 and keeps going: 100 cm/s for 44 frames in all.
    assert root[:, 1] == pytest.approx(np.arange(45) * 100 / 24, abs=1e-5)
    assert assembled['clips']['performance']['root_motion'] is True
    assert record['spans'][1]['root_alignment']['travel_cm'] == pytest.approx([0, 2000 / 24, 0])
    transition = record['transitions'][0]
    assert transition['root']['position_gap_cm'] == {'start': pytest.approx(0, abs=1e-5),
                                                    'end': pytest.approx(0, abs=1e-5)}
    assert transition['passed'] is True
    spans = [span('turn-1', 'pivot', 'Turn_RM', 0, 24, 0), span('turn-2', 'pivot', 'Turn_RM', 0, 24, 18, 6)]
    assembled, record = assemble(packet, skeleton, request(spans, root='root_driven', events={}))
    world = _world(assembled['clips']['performance']['tracks'], skeleton)
    heading = [math.degrees(math.atan2(m[1, 0], m[0, 0])) for m in world[:, 0]]
    # 90 degrees a second: 18 frames of the first turn, then 24 more of the second, carried on.
    assert heading[18] == pytest.approx(67.5, abs=1e-4) and heading[42] == pytest.approx(157.5, abs=1e-4)
    assert record['spans'][1]['root_alignment']['heading_deg'] == pytest.approx(67.5)
    assert record['transitions'][0]['root']['heading_gap_deg']['start'] == pytest.approx(0, abs=1e-4)
    # In place, the same plan keeps each span's own root and is refused for travelling.
    with pytest.raises(SequenceRefused, match='travels'):
        assemble(packet, skeleton, request(spans, events={}))


def test_planar_alignment_moves_and_turns_in_the_ground_plane_only():
    def pose(x, y, z, yaw, pitch=0.0):
        from scipy.spatial.transform import Rotation
        m = np.eye(4)
        m[:3, :3] = Rotation.from_euler('ZX', [yaw, pitch], degrees=True).as_matrix()
        m[:3, 3] = [x, y, z]
        return m
    before, own = pose(50, 20, 3, 30), pose(-5, 7, 9, -60, pitch=10)
    moved = planar_alignment(before, own) @ own
    assert moved[:2, 3] == pytest.approx([50, 20]) and moved[2, 3] == pytest.approx(9)
    assert math.degrees(math.atan2(moved[1, 0] - moved[0, 1], moved[0, 0] + moved[1, 1])) == pytest.approx(30)


def test_a_planted_foot_that_slides_in_the_blend_is_refused_by_pair_and_number():
    packet, skeleton = sequence_packet()
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('step-1', 'stop', 'Step', 0, 24, 24, 6)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    left, right = record['transitions'][0]['foot_slide']
    assert left['planted_in_both'] is True and left['slide_cm'] == pytest.approx(3.0)
    assert left['source_slide_cm'] == pytest.approx(0.0) and right['slide_cm'] == pytest.approx(0.0)
    with pytest.raises(SequenceRefused, match=_pattern(
            'transition 1->2 (idle-1 -> step-1, idle -> stop): left_foot (foot.L) slides 3.00 cm while '
            'planted in both clips (limit 1 cm)')):
        refuse_failed(record, spans)
    _, looser = assemble(packet, skeleton, request(spans, events={}, tolerances={'foot_slide_cm': 3.5}))
    refuse_failed(looser, spans)


def test_a_foot_that_steps_in_either_clip_is_not_called_planted():
    packet, skeleton = sequence_packet()
    spans = [span('walk-1', 'approach', 'Walk_Loop', 0, 30, 0), span('idle-1', 'stop', 'Idle_Loop', 0, 30, 24, 6)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    for row in record['transitions'][0]['foot_slide']:
        assert row['planted_in_both'] is False and row['measured'] is False and row['slide_cm'] is None
        assert row['outgoing_speed_cm_s'] > TOLERANCES['plant_speed_cm_s']


def test_a_jerky_blend_is_refused_but_a_jerky_source_is_not_held_against_it():
    packet, skeleton = sequence_packet()
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 12, 0), span('snap-1', 'reach', 'Snap', 0, 24, 11, 1)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    jump = record['transitions'][0]['velocity_jump_cm_s']
    assert jump['joint'] == 'hand' and jump['worst'] > 500 and jump['allowed'] == 150.0
    with pytest.raises(SequenceRefused, match=r'transition 1->2 .*: worst joint velocity jump \d+\.\d cm/s '
                                              r'\(hand, frame 1[12]\) exceeds the 150 cm/s limit'):
        refuse_failed(record, spans)
    # Shake continuing into itself: the blend adds nothing the clip does not already do.
    spans = [span('shake-1', 'idle', 'Shake', 0, 12, 0), span('shake-2', 'idle', 'Shake', 10, 20, 10, 2)]
    _, record = assemble(packet, skeleton, request(spans, events={}, tolerances={'velocity_jump_cm_s': 1}))
    jump = record['transitions'][0]['velocity_jump_cm_s']
    assert jump['sources_worst'] > 1 and jump['allowed'] == pytest.approx(jump['sources_worst'] + 0.01)
    assert jump['worst'] == pytest.approx(jump['sources_worst'], abs=1e-3) and record['passed'] is True


def test_in_place_roots_that_stand_apart_are_refused():
    packet, skeleton = sequence_packet()
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('idle-2', 'idle', 'Offset_Idle', 0, 24, 27, 3)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    assert record['transitions'][0]['root']['position_gap_cm']['start'] == pytest.approx(5.0)
    with pytest.raises(SequenceRefused, match='the roots are 5.00 cm apart where the blend starts'):
        refuse_failed(record, spans)


def test_every_assembled_value_is_rounded_as_the_native_binder_rounds():
    packet, skeleton = sequence_packet()
    assembled, _ = assemble(packet, skeleton, request())
    for bone, frames in assembled['clips']['performance']['tracks'].items():
        for frame in frames:
            assert all(round(v, 7) == v for v in frame), bone


def test_an_event_in_a_span_that_starts_into_its_clip_lands_after_the_skipped_frames():
    packet, skeleton = sequence_packet()
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('reach-1', 'reach', 'Reach', 6, 48, 27, 3)]
    # Source frame 24 of Reach is the span's 18th frame, which starts at 27.
    _, record = assemble(packet, skeleton, validate_request(request(spans, events={'reach-1': [{'name': 'grip', 'source_s': 1.0}]})))
    assert record['events'][0]['output_frame'] == 45.0
    with pytest.raises(SequenceRefused, match='source frame 3 of Reach, outside span 2'):
        validate_request(request(spans, events={'reach-1': [{'name': 'grip', 'source_s': 0.125}]}))


def test_a_blend_takes_the_shorter_way_round_when_a_clip_stores_the_other_sign():
    packet, skeleton = sequence_packet()
    quarter = math.sqrt(0.5)

    def turned(sign):
        # Idle with the arm turned a quarter about Z, its quaternions stored with either sign.
        out = copy.deepcopy(packet['clips']['Idle_Loop'])
        out['loop'] = False
        for frame in out['tracks']['arm']:
            x, y, z, w = frame[3:]
            q = (quarter * x + quarter * y, quarter * y - quarter * x, quarter * z + quarter * w, quarter * w - quarter * z)
            frame[3:] = [round(sign * v, 7) for v in q]
        return out

    packet['clips']['Turned'], packet['clips']['Turned_Stored_Negated'] = turned(1), turned(-1)
    loose = {'velocity_jump_cm_s': 10000}
    arms = []
    for name in ('Turned', 'Turned_Stored_Negated'):
        spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('idle-2', 'idle', name, 0, 24, 24, 6)]
        assembled, _ = assemble(packet, skeleton, request(spans, events={}, tolerances=loose))
        arms.append(np.asarray(assembled['clips']['performance']['tracks']['arm']))
    # The same rotation either way: every blended frame agrees up to the quaternion's sign.
    for frame in range(24, 31):
        assert abs(float(np.dot(arms[0][frame, 3:], arms[1][frame, 3:]))) == pytest.approx(1.0, abs=1e-6), frame


def test_a_planted_foot_that_swings_out_and_back_in_the_blend_is_measured_at_its_furthest():
    packet, skeleton = sequence_packet()
    twisted = copy.deepcopy(packet['clips']['Idle_Loop'])
    twisted['loop'] = False
    half = math.sqrt(0.5)
    for frame in twisted['tracks']['thigh.L']:
        frame[3:] = [0.0, 0.0, 1.0, 0.0]  # half a turn about Z
    for frame in twisted['tracks']['foot.L']:
        frame[0] = -5.0  # turned back to where the other clip has it
    for frame in packet['clips']['Idle_Loop']['tracks']['foot.L']:
        frame[0] = 5.0
    packet['clips']['Twisted'] = twisted
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('idle-2', 'idle', 'Twisted', 24, 48, 24, 6)]
    _, record = assemble(packet, skeleton, request(spans, events={}, tolerances={'velocity_jump_cm_s': 10000}))
    left = record['transitions'][0]['foot_slide'][0]
    assert left['planted_in_both'] is True and left['source_slide_cm'] == pytest.approx(0, abs=1e-5)
    # Both clips put the foot in one place; halfway through the turn it is 5 cm from there.
    assert left['slide_cm'] == pytest.approx(5.0, abs=0.05) and half
    with pytest.raises(SequenceRefused, match=r'left_foot \(foot.L\) slides 5.0\d cm'):
        refuse_failed(record, spans)


def test_in_place_roots_that_face_apart_are_refused():
    packet, skeleton = sequence_packet()
    packet['clips']['Turned_Idle'] = clip(1.0, root=lambda t: (0.0, 0.0, 30.0))
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('idle-2', 'idle', 'Turned_Idle', 0, 24, 27, 3)]
    _, record = assemble(packet, skeleton, request(spans, events={}, tolerances={'velocity_jump_cm_s': 10000}))
    assert record['transitions'][0]['root']['heading_gap_deg']['start'] == pytest.approx(30.0, abs=1e-4)
    with pytest.raises(SequenceRefused, match='the roots face 30.00 deg apart where the blend starts'):
        refuse_failed(record, spans)


def test_the_seam_guard_names_an_assembled_pose_that_leaves_its_spans():
    from reference_asset_compiler import animation_sequence as sequence
    packet, skeleton = sequence_packet()
    data = request(events={})
    assembled, record = assemble(packet, skeleton, data)
    out = assembled['clips']['performance']
    out['tracks']['hand'][27][1] += 1.0
    spans = data['spans']
    per_span = [sequence._span_tracks(packet['clips'][s['clip']], s)[0] for s in spans]
    rows = sequence._measure(out, per_span, spans, skeleton, data, FPS, record['tolerances'])
    assert rows[0]['seam_cm']['start_cm'] == pytest.approx(1.0)
    assert 'the assembled pose leaves its spans by 1.0000 cm at a blend edge (limit 0.001 cm)' in rows[0]['problems']


def test_the_same_request_gives_the_same_bytes():
    packet, skeleton = sequence_packet()
    first, record = assemble(packet, skeleton, request())
    second, again = assemble(copy.deepcopy(packet), copy.deepcopy(skeleton), request())
    assert encode_json(first) == encode_json(second) and record == again


def test_the_assembled_clip_feeds_interaction_candidate_with_beats_on_the_output_frames():
    packet, skeleton = sequence_packet()
    assembled, _ = assemble(packet, skeleton, request())
    contact = {'schema': INTERACTION_REQUEST, 'request_id': 'hall-010-interaction', 'recipe': {
        'path': 'recipe.json', 'sha256': '0' * 64}, 'clip': 'performance',
        'effector': {'name': 'hand', 'chain': ['hips', 'arm', 'hand'], 'offset_cm': [0, 0, 0]},
        'anchor': {'id': 'door.handle', 'surface_normal': [0, -1, 0],
                   'calibration': {'method': 'effector_at', 'source_s': 1.75, 'adjust_cm': [0, 0, -2]}},
        'contact': {'opens': 'grip', 'closes': 'release', 'blend_s': 0.1},
        'events': [{'name': 'grip', 'source_s': 1.75}, {'name': 'knock', 'source_s': 2.0},
                   {'name': 'release', 'source_s': 2.5}],
        'placement': {'rate': {'numerator': FPS, 'denominator': 1}, 'clip_start_frame': 0}}
    _, _, record = derive_interaction(assembled, skeleton, contact)
    assert [(e['name'], e['output_frame']) for e in record['events']] == [('grip', 42.0), ('knock', 48.0),
                                                                          ('release', 60.0)]
    assert record['candidate_contact']['passed'] is True and record['baseline_contact']['passed'] is False


# --- the stage ---------------------------------------------------------------------------------------------------


def test_the_stage_is_listed_with_the_request_version_it_accepts():
    stage = STAGES[OPERATION]
    assert stage['produces'] == RECEIPT_SCHEMA and stage['accepts'] == (REQUEST_SCHEMA,)
    assert stage['needs'] == ('blender',) and stage['runner'] == 'python'
    listed = {s['stage']: s for s in describe_stages(ROOT, blender=None)['stages']}[OPERATION]
    assert listed['accepts'] == [REQUEST_SCHEMA] and listed['produces'] == RECEIPT_SCHEMA
    assert listed['arguments'] == ['source', 'output', 'report'] and listed['output_suffix'] == '.json'
    with pytest.raises(StageError, match='Unknown stage animation-sequence-v2'):
        run_stage('animation-sequence-v2', ROOT / 'pyproject.toml', ROOT / 'x.json', ROOT / 'x.json', repo_root=ROOT)


def _recipe(tmp_path):
    packet, skeleton = sequence_packet()
    return write_recipe(tmp_path, packet, skeleton)


def _never(tmp_path):
    blender = tmp_path / 'blender.exe'
    blender.write_text('never started: the request is refused before Blender runs')
    return str(blender)


def _run(tmp_path, data, blender=None, out=None):
    out = out or tmp_path / 'out'
    out.mkdir(exist_ok=True)
    source = out.parent / f'{out.name}-request.json'
    source.write_text(json.dumps(data))
    return run_stage(OPERATION, source, out / 'recipe.json', out / 'receipt.json', repo_root=ROOT,
                     blender=blender or _never(tmp_path)), out


def test_a_transition_beyond_tolerance_is_refused_through_the_stage_and_writes_nothing(tmp_path):
    recipe = _recipe(tmp_path)
    spans = [span('idle-1', 'idle', 'Idle_Loop', 0, 30, 0), span('step-1', 'stop', 'Step', 0, 24, 24, 6)]
    result, out = _run(tmp_path, request(spans, binding(recipe), events={}))
    assert result['ok'] is False and result['exit_code'] == 1
    assert result['error'].startswith('transition 1->2 (idle-1 -> step-1, idle -> stop): left_foot')
    assert '3.00 cm' in result['error'] and list(out.iterdir()) == []


def test_a_request_bound_to_another_recipe_or_one_without_its_library_glb_is_refused(tmp_path):
    recipe = _recipe(tmp_path)
    stale = binding(recipe)
    stale['sha256'] = 'f' * 64
    result, out = _run(tmp_path, request(recipe=stale))
    assert result['ok'] is False and result['error'].startswith('hash mismatch') and list(out.iterdir()) == []
    data = json.loads(recipe.read_text())
    data['provider']['components'][0]['artifact'] = binding(tmp_path / 'clips.json')
    recipe.write_text(json.dumps(data))
    result, out = _run(tmp_path, request(recipe=binding(recipe)))
    assert result['ok'] is False and 'does not bind the GLB its skeleton was imported from' in result['error']
    assert list(out.iterdir()) == []


def test_an_existing_output_or_report_is_never_replaced(tmp_path):
    recipe = _recipe(tmp_path)
    out = tmp_path / 'out'
    out.mkdir()
    (out / 'receipt.json').write_text('an earlier receipt')
    result, _ = _run(tmp_path, request(recipe=binding(recipe)), out=out)
    assert result['ok'] is False and 'choose a fresh output and report' in result['error']
    assert sorted(p.name for p in out.iterdir()) == ['receipt.json']
    assert (out / 'receipt.json').read_text() == 'an earlier receipt'


def test_the_stage_without_blender_says_so():
    with pytest.raises(StageError, match='This stage needs Blender'):
        run_stage(OPERATION, ROOT / 'pyproject.toml', ROOT / 'x.json', ROOT / 'y.json', repo_root=ROOT,
                  blender=str(ROOT / 'no-such-blender.exe'))


# A stand-in for Blender's export route: it writes the GLB it is told to keep the skeleton of
# (or another GLB, to test the refusal), an FBX, a .blend and the export receipt.
FAKE_EXPORT = r'''
import json, os, shutil, sys
from pathlib import Path
args = sys.argv[sys.argv.index('--') + 1:]
value = lambda flag: args[args.index(flag) + 1]
assert value('--mode') == 'export', args
out = Path(value('--out')); out.mkdir(parents=True)
clip = value('--clips')
shutil.copyfile(os.environ.get('FAKE_EXPORT_GLB') or value('--rest-source'), out / 'animated.glb')
passed = not os.environ.get('FAKE_EXPORT_DRIFTS')
(out / 'animated.fbx').write_bytes(b'fbx ' + Path(value('--packet')).read_bytes()[:64])
(out / 'animated.blend').write_bytes(b'blend')
row = {'position_error_cm': 0.0 if passed else 2.5, 'orientation_error_deg': 0.0, 'samples': 1, 'passed': passed}
(out / 'receipt.json').write_text(json.dumps({
    'technical_passed': passed, 'glb_roundtrip': {clip: row}, 'fbx_roundtrip': {clip: row},
    'native_fingerprint_before': 'same', 'native_fingerprint_after': 'same', 'armature_object_keyed': False,
    'glb_rest_pose': {'restored_joints': 0}, 'error': None if passed else 'the reopened FBX is 2.5 cm from the packet'}))
'''


def _fake_blender(tmp_path):
    script = tmp_path / 'fake_blender.py'
    script.write_text(FAKE_EXPORT)
    if os.name == 'nt':
        launcher = tmp_path / 'blender.bat'
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = tmp_path / 'blender'
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return str(launcher)


def test_the_stage_assembles_binds_exports_and_receipts_the_whole_plan(tmp_path):
    recipe = _recipe(tmp_path)
    result, out = _run(tmp_path, request(recipe=binding(recipe)), blender=_fake_blender(tmp_path))
    assert result['ok'] is True, result
    receipt = result['receipt']
    assert receipt['schema'] == RECEIPT_SCHEMA and receipt['contract_version'] == 1
    assert receipt['operation'] == OPERATION and receipt['request_id'] == 'hall-010-sequence-attempt-1'
    assert receipt['human_approved'] is False and receipt['production_ready'] is False
    assert receipt['recipe'] == {'path': 'recipe.json', 'sha256': binding(out / 'recipe.json')['sha256']}
    for key, record in receipt['outputs'].items():
        assert binding(record['path'])['sha256'] == record['sha256'], key
    assert receipt['total_frames'] == 76 and receipt['start_frame'] == 0 and receipt['clip'] == 'performance'
    assert [(e['name'], e['output_frame']) for e in receipt['events']] == [('grip', 42.0), ('knock', 48.0),
                                                                           ('release', 60.0)]
    assert [t['passed'] for t in receipt['transitions']] == [True] and receipt['passed'] is True
    assert receipt['skeleton_identity']['equal'] is True and receipt['skeleton_identity']['animated_non_joints'] == []
    assert receipt['skeleton_identity']['source'] == binding(tmp_path / 'library.glb')
    assert receipt['export']['native_fingerprint_unchanged'] is True
    # The delivered recipe is an inspected animation-recipe.v1 on the same character and skeleton,
    # binding only the assembled clip, so interaction-candidate reads it unchanged.
    recipe_data, packet, skeleton = load_recipe(out / 'recipe.json')
    source = json.loads(recipe.read_text())
    assert recipe_data['schema'] == SCHEMA and list(packet['clips']) == ['performance']
    assert recipe_data['character']['sha256'] == source['character']['sha256']
    assert recipe_data['skeleton']['sha256'] == source['skeleton']['sha256'] and skeleton['bones'] == BONES
    assert recipe_data['parent_recipe'] == binding(recipe)
    assert [c['role'] for c in recipe_data['provider']['components']] == ['motion', 'code', 'code']
    assert recipe_data['provider']['components'][-1]['artifact']['path'].endswith('animation_sequence.py')
    assert skeleton_source(recipe_data, packet, out) == (tmp_path / 'library.glb').resolve()
    assert packet['provenance']['sequence']['request_id'] == 'hall-010-sequence-attempt-1'
    assert sorted(p.name for p in out.iterdir()) == ['receipt.json', 'recipe-sequence-attempt001', 'recipe.json']
    # The same request again, elsewhere: the same assembled bytes.
    again, other = _run(tmp_path, request(recipe=binding(recipe)), blender=_fake_blender(tmp_path),
                        out=tmp_path / 'again')
    assert again['ok'] is True
    assert again['receipt']['outputs']['packet']['sha256'] == receipt['outputs']['packet']['sha256']


def test_an_export_that_does_not_keep_the_library_skeleton_is_refused_and_hands_nothing_over(tmp_path, monkeypatch):
    recipe = _recipe(tmp_path)
    keyed = tmp_path / 'keyed.glb'
    keyed.write_bytes(leg_glb(extra_targets=('Rig',)))
    monkeypatch.setenv('FAKE_EXPORT_GLB', str(keyed))
    result, out = _run(tmp_path, request(recipe=binding(recipe)), blender=_fake_blender(tmp_path))
    assert result['ok'] is False
    assert result['error'] == ('the assembled GLB does not keep the source skeleton: animation moves nodes that are '
                               'not joints, starting with Rig')
    assert sorted(p.name for p in out.iterdir()) == ['recipe-sequence-attempt001']
    failure = json.loads((out / 'recipe-sequence-attempt001' / 'failure.json').read_text())
    assert failure['request_id'] == 'hall-010-sequence-attempt-1' and 'Rig' in failure['error']


def test_an_export_that_does_not_reopen_within_tolerance_hands_nothing_over(tmp_path, monkeypatch):
    recipe = _recipe(tmp_path)
    monkeypatch.setenv('FAKE_EXPORT_DRIFTS', '1')
    result, out = _run(tmp_path, request(recipe=binding(recipe)), blender=_fake_blender(tmp_path))
    assert result['ok'] is False
    assert result['error'] == ('the assembled clip did not export and reopen within tolerance: the reopened FBX is 2.5 cm '
                               'from the packet')
    assert sorted(p.name for p in out.iterdir()) == ['recipe-sequence-attempt001']
    assert (out / 'recipe-sequence-attempt001' / 'failure.json').is_file()


def test_the_published_schema_describes_the_request_the_stage_accepts():
    jsonschema = pytest.importorskip('jsonschema')
    from reference_asset_compiler.animation_sequence import OPTIONAL, SPAN_FIELDS
    schema = json.loads((ROOT / 'schemas/animation-sequence-request.schema.json').read_text(encoding='utf-8'))
    assert set(schema['properties']) == FIELDS and schema['additionalProperties'] is False
    assert schema['properties']['schema']['const'] == REQUEST_SCHEMA
    assert set(schema['required']) == FIELDS - OPTIONAL
    item = schema['properties']['spans']['items']
    assert set(item['properties']) == SPAN_FIELDS and item['additionalProperties'] is False
    assert set(schema['properties']['tolerances']['properties']) == set(TOLERANCES)
    jsonschema.validate(request(), schema)
    for change in ({'native_blend': 'x.blend'}, {'root': 'extract'}, {'spans': []},
                   {'feet': [{'name': 'a', 'bone': 'b', 'heel': 1}]}, {'tolerances': {'drift_mm': 1}},
                   {'spans': [dict(HALL_010[0], speed=2)]}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(request(**change), schema)


def test_hand_motion_cannot_hide_a_new_foot_snap():
    packet, skeleton = sequence_packet()
    packet['clips']['Shift'] = copy.deepcopy(packet['clips']['Shake'])
    for pose in packet['clips']['Shift']['tracks']['foot.L']:
        pose[2] += 12.
    spans = [span('a', 'idle', 'Shake', 0, 12, 0), span('b', 'idle', 'Shift', 11, 20, 11, 1)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    with pytest.raises(SequenceRefused, match=r'foot.L, frame 1[12]'):
        refuse_failed(record, spans)


def test_foot_can_finish_a_step_then_skate_during_the_same_crossfade():
    packet, skeleton = sequence_packet()
    packet['clips']['Land'] = clip(1., feet=lambda t: (3. if t > 0 else 4., 0.))
    spans = [span('a', 'idle', 'Idle_Loop', 0, 30, 0), span('b', 'land', 'Land', 0, 24, 24, 6)]
    _, record = assemble(packet, skeleton, request(spans, events={}))
    with pytest.raises(SequenceRefused, match=r'left_foot .*frames 25.*30'):
        refuse_failed(record, spans)


def test_partial_holds_preserve_real_steps_and_ignore_isolated_slow_samples():
    from reference_asset_compiler.animation_sequence import _shared_holds

    # Two short holds with a step between. The single quiet interval at the end is too short.
    p = np.zeros((10, 3))
    p[:, 0] = [0, 0, 0, 0, 3, 3, 3, 3, 6, 6]
    _, _, planted, windows = _shared_holds(p, p, p, 30, 12, 10)
    assert not planted
    assert [w['frames'] for w in windows] == [[12, 15], [16, 19]]
    assert all(w['slide_cm'] == 0 and w['source_slide_cm'] == 0 for w in windows)
    assert not _shared_holds(p, p, p, 60, 12, 10)[-1]
