"""Calibrate an existing Manny standing clip and its locomotion blend on an isolated review skeleton."""
import math

import unreal

import retarget_calibration as rc
from retarget_calibration import Xf, deg_axis, dot, from_to, length, scale, unit


def _rest_fingers(name, parent, cur, new, ref, axes, curl):
    """Flex each joint relative to the fitted hand, retaining the thumb's opposition."""
    digit, joint, side = name.split('_')
    rot = new[parent].rot * ref[parent].rotation.inversed() * ref[name].rotation
    if joint != 'metacarpal' and digit != 'thumb':
        strength = {'index': .80, 'middle': 1., 'ring': 1.12, 'pinky': 1.22}[digit]
        hand = 'hand_' + side
        hinge = (new[hand].rot * ref[hand].rotation.inversed()).rotate_vector(axes[0])
        angle = curl[int(joint)-1] * strength * (1 if side == 'l' else -1)
        rot = deg_axis(hinge, angle) * rot
    return Xf(cur.pos, rot)


def _finger(name):
    return name.startswith(('thumb_', 'pinky_', 'middle_', 'ring_', 'index_'))


def _solve_limb(cur, g, upper, lower, end, target, pole):
    """Bend toward the pole without resizing a limb to reach a mark."""
    elbow, tip = rc._two_bone(cur.pos, g[lower].pos, g[end].pos, g[upper].pos, target)
    line = unit(tip - cur.pos)
    across = elbow - cur.pos
    height = dot(across, line)
    bend = length(across - scale(line, height))
    axis = unit(pole - scale(line, dot(pole, line)))
    elbow = cur.pos + scale(line, height) + scale(axis, bend)
    return Xf(cur.pos, from_to(g[lower].pos - g[upper].pos, elbow - cur.pos) * g[upper].rot), tip


def _toward_child(cur, child, goal):
    return Xf(cur.pos, from_to(cur.rot.rotate_vector(child.pos), goal - cur.pos) * cur.rot)


def _hierarchy(names, parents):
    pins = {ik: source for source, ik in rc.PIN_DEFAULT if ik in names and source in names}
    late = set()
    for name in names:
        if name in pins or parents[name] in late:
            late.add(name)
    return sorted(names, key=lambda b: b in late), pins


def _stand(g, local, base, ref, axes, order, parents, pins, spec):
    fwd, lat, up = axes
    yaw = deg_axis(up, -spec['unwind_deg'])
    tilt = deg_axis(lat, -spec['straighten_deg'])
    new, targets = {}, {}
    for b in order:
        parent = parents[b]
        cur = new[parent].compose(local[b]) if parent else local[b]
        sign = -1 if b.endswith('_l') else 1
        side = b[-1]
        outward = scale(lat, sign)
        if b == 'pelvis':
            # Keep a little weight transfer, without taking the planted soles along for the ride.
            delta = cur.pos - base[b].pos
            cur = Xf(base[b].pos + scale(delta, .35) + scale(up, spec['pelvis_lift_cm']), yaw * cur.rot)
        elif b == 'spine_01':
            cur = Xf(cur.pos, tilt * cur.rot)
        elif b == 'neck_01':
            cur = Xf(cur.pos, g[b].rot)
        elif b in ('thigh_l', 'thigh_r'):
            foot, calf = 'foot_' + side, 'calf_' + side
            mark = scale(fwd, -sign * spec['stagger_cm'] / 2) + scale(outward, spec['width_cm'] / 2)
            mark += scale(up, spec['ankle_height_cm'])
            cur, targets[foot] = _solve_limb(cur, g, b, calf, foot, mark, fwd + scale(outward, .22))
        elif b in ('calf_l', 'calf_r'):
            foot = 'foot_' + side
            cur = _toward_child(cur, local[foot], targets[foot])
        elif b in ('foot_l', 'foot_r'):
            rot = deg_axis(up, sign * spec['toe_out_deg']) * deg_axis(lat, spec['sole_pitch_deg'])
            cur = Xf(cur.pos, rot * ref[b].rotation)
        elif b in ('ball_l', 'ball_r'):
            foot = 'foot_' + side
            cur = Xf(cur.pos, new[foot].rot * ref[foot].rotation.inversed() * ref[b].rotation)
        elif b in ('upperarm_l', 'upperarm_r'):
            hand, lower = 'hand_' + side, 'lowerarm_' + side
            d = length(g[lower].pos - g[b].pos)
            e = length(g[hand].pos - g[lower].pos)
            soft = math.radians(spec['elbow_deg'] + sign * 1.5)
            reach = math.sqrt(d*d + e*e + 2*d*e*math.cos(soft))
            # Carry the original breathing rhythm through the hands.
            drift = (g[hand].pos - g[b].pos) - (base[hand].pos - base[b].pos)
            aim = scale(fwd, 4.5 - sign * 1.5 + spec.get('wrist_forward_' + side, 0.))
            aim += scale(outward, spec['wrist_out_cm'] + spec.get('extra_out_' + side, 0.)) - scale(up, 50)
            mark = cur.pos + scale(unit(aim + scale(drift, .38)), reach)
            pole = scale(fwd, -1) + scale(outward, .32)
            cur, targets[hand] = _solve_limb(cur, g, b, lower, hand, mark, pole)
        elif b in ('lowerarm_l', 'lowerarm_r'):
            hand = 'hand_' + side
            cur = _toward_child(cur, local[hand], targets[hand])
        elif b in ('hand_l', 'hand_r'):
            finger = g['middle_01_' + side].pos - g[b].pos
            aim = unit(scale(fwd, .25) - up + scale(outward, spec.get('palm_slope_' + side, .025)))
            rot = from_to(finger, aim) * g[b].rot
            # Align the knuckle row, leaving the palm slightly turned toward the coat.
            row = g['index_01_' + side].pos - g['pinky_01_' + side].pos
            row = (rot * g[b].rot.inversed()).rotate_vector(row)
            goal = fwd + scale(outward, .13)
            cur = Xf(cur.pos, from_to(row - scale(aim, dot(row, aim)), goal - scale(aim, dot(goal, aim))) * rot)
        elif spec.get('curl_deg') and _finger(b):
            cur = _rest_fingers(b, parent, cur, new, ref, axes, spec['curl_deg'])
        elif b in pins:
            cur = new[pins[b]].compose(g[pins[b]].relative(g[b]))
        new[b] = cur
    return new


def standing(seq, mesh, source, source_mesh, spec, hold=False):
    skeleton = rc.skeleton_info(mesh)
    names, parents, ref = skeleton
    order, pins = _hierarchy(names, parents)
    axes = rc.body_axes(ref)
    n = rc._num_keys(source)
    times = [source.get_play_length() * i / (n - 1) for i in range(n)]
    assert n == rc._num_keys(seq)
    g = rc._sample(source, source_mesh, times, names, unreal.AnimPoseSpaces.WORLD)
    if not has_idle_motion(g):
        raise ValueError('Idle source has no motion. Restore the original clip before fitting it.')
    local = rc._sample(source, source_mesh, times, names, unreal.AnimPoseSpaces.LOCAL)
    old = rc._sample(seq, mesh, times, names, unreal.AnimPoseSpaces.LOCAL)
    tracks = {b: [] for b in names}
    for i in range(n):
        j = 0 if hold or i == n - 1 else i
        frame = _stand(g[j], local[j], g[0], ref, axes, order, parents, pins, spec)
        for b in names:
            p = parents[b]
            tracks[b].append(frame[p].relative(frame[b]) if p else frame[b])
    changed = rc._write_tracks(seq, names, old, tracks, 'RAC relaxed stance')
    if not unreal.EditorAssetLibrary.save_loaded_asset(seq, False):
        raise RuntimeError('Failed to save ' + seq.get_path_name())
    return changed


def has_idle_motion(frames):
    """A frozen source fits the envelope perfectly and produces an entirely lifeless idle."""
    return any(length(frame[b].pos - frames[0][b].pos) > .01
               for b in ('head', 'pelvis', 'hand_l', 'hand_r') for frame in frames[1:])


def _contact_offsets(frames, axes, side, spread, plant_height=2.0):
    """Stabilise each toe in travelled space, including a stance split across the loop seam."""
    fwd, lat, up = axes
    n = len(frames) - 1
    step = scale(frames[-1]['root'].pos - frames[0]['root'].pos, 1 / n)
    rel = [f['ball_' + side].pos - f['root'].pos for f in frames[:-1]]
    ground = min(dot(p, up) for p in rel)
    contact = [dot(p, up) < ground + plant_height for p in rel]
    if not any(contact) or all(contact):
        raise ValueError('Expected a full stride including a swing phase')
    def place(i):
        return rel[i % n] + scale(step, i)
    shift = [scale(up, 0)] * n
    for start in range(n):
        if not contact[start] or contact[start-1]:
            continue
        stop = start + 1
        while contact[stop % n]:
            stop += 1
        centre = scale(up, 0)
        for j in range(start, stop):
            centre += scale(place(j), 1 / (stop-start))
        for j in range(start-2, stop+2):
            index = j % n
            edge = min(stop-1, max(j, start))
            if j != edge and contact[index]:
                continue
            delta = centre - place(edge)
            planar = delta - scale(up, dot(delta, up))
            shift[index] = scale(planar, (1, .7, .25)[abs(j-edge)] * min(1., 3 / max(.001, length(planar))))
    return [a + scale(lat, spread if side == 'r' else -spread) for a in shift + shift[:1]]


def stride(seq, mesh, source, source_mesh, spread, curl=None):
    names, parents, ref = rc.skeleton_info(mesh)
    axes = rc.body_axes(ref)
    order, pins = _hierarchy(names, parents)
    n = rc._num_keys(source)
    times = [source.get_play_length()*i/(n-1) for i in range(n)]
    g = rc._sample(source, source_mesh, times, names, unreal.AnimPoseSpaces.WORLD)
    loc = rc._sample(source, source_mesh, times, names, unreal.AnimPoseSpaces.LOCAL)
    old = rc._sample(seq, mesh, times, names, unreal.AnimPoseSpaces.LOCAL)
    correction = {s: _contact_offsets(g, axes, s, spread) for s in 'lr'}
    tracks = {b: [] for b in names}
    for i, frame in enumerate(g):
        new, targets = {}, {}
        for b in order:
            p = parents[b]
            cur = new[p].compose(loc[i][b]) if p else loc[i][b]
            side = b[-1]
            foot = 'foot_' + side
            if b in ('thigh_l', 'thigh_r'):
                calf = 'calf_' + side
                target = frame[foot].pos + correction[side][i]
                knee, targets[foot] = rc._two_bone(cur.pos, frame[calf].pos, frame[foot].pos, frame[b].pos, target)
                cur = Xf(cur.pos, from_to(frame[calf].pos-frame[b].pos, knee-cur.pos)*cur.rot)
            elif b in ('calf_l', 'calf_r'):
                cur = _toward_child(cur, loc[i][foot], targets[foot])
            elif b in ('foot_l', 'foot_r'):
                cur = Xf(cur.pos, frame[b].rot)
            elif curl and _finger(b):
                cur = _rest_fingers(b, p, cur, new, ref, axes, curl)
            elif b in pins:
                cur = new[pins[b]].compose(frame[pins[b]].relative(frame[b]))
            new[b] = cur
            tracks[b].append(new[p].relative(cur) if p else cur)
    changed = rc._write_tracks(seq, names, old, tracks, 'RAC stride contacts')
    if not unreal.EditorAssetLibrary.save_loaded_asset(seq, False):
        raise RuntimeError('Failed to save ' + seq.get_path_name())
    speed = length(g[-1]['root'].pos - g[0]['root'].pos) / source.get_play_length()
    return {'bones': changed, 'speed': speed}


def blend_speeds(bs, speeds, game_speed):
    """Move all directions together and retime each row to its forward clip's measured travel."""
    params = list(bs.get_editor_property('blend_parameters'))
    rows = list(bs.get_editor_property('sample_data'))
    if 'speed' not in str(params[1].get_editor_property('display_name')).lower():
        raise ValueError('Expected a direction/speed blend space')
    params[1].set_editor_property('max', float(game_speed))
    params[1].set_editor_property('grid_num', 6)
    summary = {}
    for row in rows:
        clip = row.get_editor_property('animation')
        name = clip.get_name()
        v = row.get_editor_property('sample_value')
        kind = 'Walk' if '_Walk_' in name else 'Jog' if '_Jog_' in name else None
        if not kind:
            if v.y != 0:
                raise ValueError('Unexpected moving sample ' + name)
            continue
        v.y = float(game_speed) / (2 if kind == 'Walk' else 1)
        rate = v.y / speeds[kind]
        row.set_editor_property('sample_value', v)
        row.set_editor_property('rate_scale', rate)
        summary[kind] = [v.y, rate]
    bs.set_editor_property('blend_parameters', params)
    bs.set_editor_property('sample_data', rows)
    if not unreal.EditorAssetLibrary.save_loaded_asset(bs, False):
        raise RuntimeError('Failed to save ' + bs.get_path_name())
    return summary
