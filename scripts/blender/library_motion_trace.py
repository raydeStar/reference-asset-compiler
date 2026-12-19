# SPDX-License-Identifier: MIT
"""Bind a cleared library character as a native rig, or trace any reopened copy of it.

Run with Blender --background --factory-startup --python-exit-code 1 --python this_file --

  native --library library.glb --clips A,B --fps 30 --events events.json --out fresh-dir
      Imports an explicitly supplied, already licensed library file, saves it as the
      native authority (native.blend), writes a UE-local packet of the selected clips
      (clips.json) bound to that authority's hash, and traces the native actions.

  trace --source file.blend|.glb|.fbx --clips A,B --events events.json --consumer label --out trace.json
      Reopens one file in a fresh scene and traces the named clips the same way.

A trace samples the world position of a few landmark bones and the root bone's
translation and heading change at every source frame and at 30, 60 and 120 Hz. Positions are
UE-local centimetres (Blender world with Y negated, times 100), so traces from Blender
and from Unreal compare without a second conversion. Events are declared test markers
carried beside the clip; this script never detects or invents one.
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

AXES = Matrix.Diagonal((1., -1., 1., 1.))
LANDMARKS = ('root', 'DEF-hips', 'DEF-head', 'DEF-hand.L', 'DEF-hand.R', 'DEF-foot.L', 'DEF-foot.R')
RATES = (30, 60, 120)
TRACE_SCHEMA = 'reference-asset-compiler.motion-trace.v1'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def to_ue(m):
    m = AXES @ m @ AXES
    q = m.to_quaternion()
    return [*(m.translation * 100), q.x, q.y, q.z, q.w]


def the_rig():
    rigs = [o for o in bpy.context.scene.objects if o.type == 'ARMATURE']
    if len(rigs) != 1:
        raise ValueError(f'one armature required, found {len(rigs)}')
    rig = rigs[0]
    if any(abs(s - 1) > 1e-5 for s in rig.matrix_world.to_scale()):
        raise ValueError('the character rig must have unit object scale')
    return rig


def find_action(name, rig):
    matches = [a for a in bpy.data.actions if a.name == name or a.name.endswith('|' + name)]
    if len(matches) != 1:
        raise ValueError(f'cannot resolve exactly one action for {name}: {sorted(a.name for a in bpy.data.actions)}')
    return matches[0]


def set_time(scene, fps, seconds):
    frame = seconds * fps
    whole = math.floor(frame + 1e-9)
    scene.frame_set(whole, subframe=max(0., frame - whole))


def heading_change_deg(first, now):
    # Yaw of the root's world rotation relative to its first sample, in UE-local
    # degrees. Rotation(now) @ Rotation(first)^-1 does not depend on how a consumer
    # orients a bone's local axes, so Blender and Unreal compare directly.
    delta = (AXES @ now @ AXES).to_3x3() @ (AXES @ first @ AXES).to_3x3().transposed()
    x = delta.col[0]
    return math.degrees(math.atan2(x.y, x.x))


def point_cm(world, offset_cm):
    # A point fixed in a bone, given in that bone's UE-local axes in centimetres:
    # the same convention as a packet's contact offset.
    m = AXES @ world @ AXES
    return list(m.to_3x3() @ Vector(offset_cm) + m.translation * 100)


def sample(rig, action, fps, duration, landmarks, times, points=None):
    scene = bpy.context.scene
    rig.animation_data_create()
    rig.animation_data.action = action
    points = points or {}
    result = {'times_s': [round(t, 9) for t in times], 'landmarks_cm': {n: [] for n in landmarks},
              'root_cm': [], 'root_heading_change_deg': []}
    if points:
        result['points_cm'] = {n: [] for n in points}
    first = None
    for t in times:
        set_time(scene, fps, min(t, duration))
        for n in landmarks:
            world = rig.matrix_world @ rig.pose.bones[n].matrix
            result['landmarks_cm'][n].append([round(v, 6) for v in to_ue(world)[:3]])
        for n, (bone, offset) in points.items():
            world = rig.matrix_world @ rig.pose.bones[bone].matrix
            result['points_cm'][n].append([round(v, 6) for v in point_cm(world, offset)])
        root = rig.matrix_world @ rig.pose.bones[landmarks[0]].matrix
        first = root.copy() if first is None else first
        result['root_cm'].append([round(v, 6) for v in to_ue(root)[:3]])
        result['root_heading_change_deg'].append(round(heading_change_deg(first, root), 6))
    return result


def trace(rig, clips, fps, events, consumer, source, carrier, points=None):
    points = points or {}
    missing = [n for n in LANDMARKS if n not in rig.pose.bones] + [b for b, _ in points.values()
                                                                     if b not in rig.pose.bones]
    if missing:
        raise ValueError(f'landmark bones absent: {missing}')
    out = {'schema': TRACE_SCHEMA, 'consumer': consumer, 'source': source,
           'basis': 'UE-local: centimetres, Z up, Blender world with Y negated',
           'blender': bpy.app.version_string, 'script_sha256': sha(__file__),
           'landmarks': list(LANDMARKS), 'events_carrier': carrier, 'clips': {},
           'points': {n: {'bone': b, 'offset_cm': list(o)} for n, (b, o) in points.items()},
           'rest_landmarks_cm': {n: [round(v, 6) for v in to_ue(rig.matrix_world @ rig.data.bones[n].matrix_local)[:3]]
                                 for n in LANDMARKS}}
    for name in clips:
        action = find_action(name, rig)
        first, last = action.frame_range
        if abs(first) > 1e-3:
            raise ValueError(f'{name} starts at frame {first}; traces need a zero-based clip')
        frames = int(round(last)) + 1
        duration = (frames - 1) / fps
        record = {'fps': fps, 'frames': frames, 'duration_s': duration,
                  'events': events.get(name, []), 'samples': {}}
        record['samples']['source'] = sample(rig, action, fps, duration, LANDMARKS,
                                             [f / fps for f in range(frames)], points)
        for hz in RATES:
            count = round(duration * hz) + 1
            record['samples'][str(hz)] = sample(rig, action, fps, duration, LANDMARKS,
                                                [i / hz for i in range(count)], points)
        out['clips'][name] = record
    rig.animation_data.action = None
    return out


def read_events(path):
    if not path:
        return {}
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if data.get('schema') != 'reference-asset-compiler.declared-events.v1':
        raise ValueError('events must use reference-asset-compiler.declared-events.v1')
    return data['clips']


def native(args):
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = args.fps, 1.
    suffix = args.library.suffix.lower()
    if suffix != '.glb':
        raise ValueError('the native binding route reads a GLB library file')
    bpy.ops.import_scene.gltf(filepath=str(args.library.resolve()))
    rig = the_rig()
    if any(b.constraints for b in rig.pose.bones):
        raise ValueError('constrained rigs need a separate control-rig adapter')
    clips = args.clips.split(',')
    actions = {n: find_action(n, rig) for n in clips}
    # The native authority keeps every imported action, renamed to its clip name.
    for name, action in actions.items():
        action.name = name
        action.use_fake_user = True
    native_path = out / 'native.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(native_path))
    bpy.ops.wm.open_mainfile(filepath=str(native_path))
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = args.fps, 1.
    rig = the_rig()
    names = [b.name for b in rig.data.bones]  # Blender keeps bones parent first.
    local_rest = {b.name: b.parent.matrix_local.inverted() @ b.matrix_local if b.parent else b.matrix_local.copy()
                  for b in rig.data.bones}
    events = read_events(args.events)
    packet = {'bones': names, 'clips': {}, 'provenance': {
        'character_blend': str(native_path), 'character_blend_sha256': sha(native_path),
        'library': {'path': str(args.library.resolve()), 'sha256': sha(args.library)},
        'producer': 'scripts/blender/library_motion_trace.py native', 'producer_sha256': sha(__file__),
        'blender': bpy.app.version_string}}
    for name in clips:
        action = find_action(name, rig)
        rig.animation_data_create()
        rig.animation_data.action = action
        first, last = action.frame_range
        frames = int(round(last)) + 1
        tracks = {n: [] for n in names}
        for f in range(frames):
            scene.frame_set(f)
            for b in rig.pose.bones:
                tracks[b.name].append([round(v, 7) for v in to_ue(local_rest[b.name] @ b.matrix_basis)])
        root_travel = [tracks['root'][-1][i] - tracks['root'][0][i] for i in range(3)] if 'root' in tracks else [0, 0, 0]
        clip = {'fps': args.fps, 'frames': frames, 'length': (frames - 1) / args.fps, 'loop': name.endswith('_Loop'),
                'root_motion': math.dist(root_travel, (0, 0, 0)) > 1e-3, 'tracks': tracks}
        if events.get(name):
            clip['events'] = events[name]
        packet['clips'][name] = clip
    rig.animation_data.action = None
    (out / 'clips.json').write_text(json.dumps(packet), encoding='utf-8')
    source = {'path': str(native_path), 'sha256': sha(native_path)}
    traced = trace(rig, clips, args.fps, events, 'blender-native-authority', source,
                   'packet: declared markers bound beside the clip')
    (out / 'trace-native.json').write_text(json.dumps(traced), encoding='utf-8')
    print(f'NATIVE {native_path} {len(clips)} clips', flush=True)


def read_points(specs):
    """NAME=BONE:X,Y,Z, the point's offset in the bone's UE-local axes, centimetres."""
    points = {}
    for spec in specs or []:
        name, _, rest = spec.partition('=')
        bone, _, xyz = rest.rpartition(':')
        values = [float(v) for v in xyz.split(',')]
        if not name or not bone or len(values) != 3 or not all(math.isfinite(v) for v in values) or name in points:
            raise ValueError(f'--point needs a unique NAME=BONE:X,Y,Z, not {spec!r}')
        points[name] = (bone, values)
    return points


def reopen(args):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = args.fps, 1.
    path = args.source.resolve()
    suffix = path.suffix.lower()
    if suffix == '.blend':
        bpy.ops.wm.open_mainfile(filepath=str(path))
        scene = bpy.context.scene
        scene.render.fps, scene.render.fps_base = args.fps, 1.
    elif suffix == '.glb':
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif suffix == '.fbx':
        bpy.ops.import_scene.fbx(filepath=str(path), use_anim=True, anim_offset=0)
    else:
        raise ValueError('trace reads .blend, .glb or .fbx')
    rig = the_rig()
    source = {'path': str(path), 'sha256': sha(path), 'format': suffix[1:]}
    # GLB and FBX carry no RAC events. A sidecar is named as one, never as the file's own.
    carrier = 'sidecar: declared markers, not read from this file' if args.events else 'none: this file carries no events'
    traced = trace(rig, args.clips.split(','), args.fps, read_events(args.events), args.consumer, source, carrier,
                   read_points(args.point))
    out = args.out.resolve()
    with out.open('x', encoding='utf-8') as stream:
        json.dump(traced, stream)
    print(f'TRACED {path.name} -> {out}', flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='mode', required=True)
    n = sub.add_parser('native')
    n.add_argument('--library', type=Path, required=True)
    n.add_argument('--out', type=Path, required=True)
    t = sub.add_parser('trace')
    t.add_argument('--source', type=Path, required=True)
    t.add_argument('--consumer', required=True)
    t.add_argument('--out', type=Path, required=True)
    t.add_argument('--point', action='append', help='NAME=BONE:X,Y,Z: also trace a point fixed in a bone')
    for q in (n, t):
        q.add_argument('--clips', required=True)
        q.add_argument('--fps', type=int, required=True)
        q.add_argument('--events', type=Path)
    args = p.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if len(set(args.clips.split(','))) != len(args.clips.split(',')):
        raise ValueError('name each clip once')
    native(args) if args.mode == 'native' else reopen(args)


if __name__ == '__main__':
    main()
