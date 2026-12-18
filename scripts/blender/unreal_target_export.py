# SPDX-License-Identifier: MIT
"""Unreal-target FBX files for a motion package: one rest-pose rig, then one file per clip.

    blender -b --factory-startup --python-exit-code 1 --python unreal_target_export.py -- \\
        rig --source animated.blend --skeleton skeleton.json --out rig.fbx --report rig.json
    blender ... -- clip --source animated.blend --skeleton skeleton.json --clip NAME --fps 30 \\
        --out clip.fbx --report clip.json

``animated.blend`` is what RAC's own export (``animation_pipeline.py export``) saved:
the native rig with each baked clip as an action. This script does not bake or
change motion; it re-expresses that scene for Unreal and checks the result.

Why the rig and the clips are separate files (G02). Unreal 5.8's Interchange
importer takes a skeleton's reference pose from the FBX bind pose, and when the
FBX SDK calls that bind pose invalid it rebinds the skin to the first take's
time-zero pose. Every UAL1 export trips that check (the index-finger chain sits
almost exactly at 90 degrees, near gimbal lock; the SDK's reason is not
observable headless), so an animated export gave Unreal a reference pose that was
Idle_Loop's first frame, 699 mm away from the rest pose at the right hand. A rig
file with no animation stack exported at rest makes time zero the rest pose
whatever the SDK decides: Unreal's reference pose then equals the authored rest.

Why centimetres. Exported in metres with FBX_SCALE_ALL the file says 100 units per
metre and Unreal pushes the dropped armature node's scale of 100 onto the root
bone. Here the armature and its skinned meshes are scaled by 100 and applied, pose
location keys are scaled by 100, and the scene unit is 1 cm, so every node is at
unit scale and the root bone keeps a scale of 1.

The session is never saved, so the FBX's ApplicationNativeFile field is empty: a
package file carries no local path. Each file is reopened and every bone is
compared with the source scene, at rest (rig) or at every source frame (clip).
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import bpy
from mathutils import Matrix

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'anim'))
from rotation_metrics import rotation_error_degrees  # noqa: E402

SCHEMA = 'reference-asset-compiler.unreal-target-export.v1'
POSITION_LIMIT_CM = 0.05
ROTATION_LIMIT_DEG = 0.1


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def deterministic_fbx():
    """Make Blender's FBX writer reproducible, or refuse.

    It stamps the wall-clock time into the header and derives object IDs from
    Python's hash(), which is salted per process, so two exports of the same scene
    differ in thousands of bytes. A package identifies a clip by its file hashes,
    and an unchanged clip must be skipped on reimport, so the header time is fixed
    at 1970-01-01 and each ID comes from sha256 of the same key instead.
    """
    import datetime
    from io_scene_fbx import export_fbx_bin, fbx_utils
    header, key_to_uuid = getattr(export_fbx_bin, 'fbx_header_elements', None), getattr(fbx_utils, '_key_to_uuid', None)
    if header is None or key_to_uuid is None:
        raise ValueError('this Blender FBX exporter cannot be made reproducible; refusing a non-reproducible export')

    def fixed_header(root, scene_data, time=None):
        return header(root, scene_data, datetime.datetime(1970, 1, 1))

    def stable_uuid(uuids, key):
        if isinstance(key, int) and 0 <= key < 2 ** 63:
            return key_to_uuid(uuids, key)
        digest = hashlib.sha256(repr(key).encode('utf-8')).digest()
        return key_to_uuid(uuids, int.from_bytes(digest[:8], 'little') % (2 ** 63 - 1))

    export_fbx_bin.fbx_header_elements = fixed_header
    fbx_utils._key_to_uuid = stable_uuid


def fcurves(action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                yield from bag.fcurves


def load(source):
    """Append the source's objects and actions into an empty session that has no file path."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    with bpy.data.libraries.load(str(source), link=False) as (available, wanted):
        wanted.objects = list(available.objects)
        wanted.actions = list(available.actions)
    scene = bpy.context.scene
    for obj in wanted.objects:
        scene.collection.objects.link(obj)
    if bpy.data.filepath:
        raise ValueError('the export session must not be a saved file')
    return scene


def find_rig(scene, bones):
    rigs = [o for o in scene.objects if o.type == 'ARMATURE' and [b.name for b in o.data.bones] == bones]
    if len(rigs) != 1:
        raise ValueError('expected exactly one armature with the package bones in skeleton order')
    rig = rigs[0]
    if any(abs(v - e) > 1e-6 for row, erow in zip(rig.matrix_world, Matrix.Identity(4)) for v, e in zip(row, erow)):
        raise ValueError('the native rig object must sit at the origin with unit scale')
    if any(b.constraints for b in rig.pose.bones):
        raise ValueError('constrained rigs need a control-rig adapter')
    return rig


def keep_only(scene, rig, skinned):
    """Remove everything but the rig and (for the rig file) the meshes it deforms."""
    removed = []
    for obj in list(scene.objects):
        if obj is rig:
            continue
        deformed = obj.type == 'MESH' and obj.parent is rig and any(
            m.type == 'ARMATURE' and m.object is rig for m in obj.modifiers)
        if not (skinned and deformed):
            removed.append(obj.name)
            bpy.data.objects.remove(obj, do_unlink=True)
    return sorted(removed)


def world(rig):
    return {b.name: (rig.matrix_world @ b.matrix) for b in rig.pose.bones}


def to_centimetres(scene, rig):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in scene.objects:
        if obj is rig or obj.parent is rig:
            obj.select_set(True)
    bpy.context.view_layer.objects.active = rig
    rig.scale = (100, 100, 100)
    bpy.context.view_layer.update()
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    scaled = 0
    for action in bpy.data.actions:
        for curve in fcurves(action):
            if curve.data_path.startswith('pose.bones[') and curve.data_path.endswith('.location'):
                for key in curve.keyframe_points:
                    key.co.y *= 100
                    key.handle_left.y *= 100
                    key.handle_right.y *= 100
                scaled += 1
            elif not curve.data_path.startswith('pose.bones['):
                raise ValueError(f'action {action.name} animates {curve.data_path}, not a bone')
    scene.unit_settings.scale_length = 0.01
    if any(abs(s - 1) > 1e-6 for o in scene.objects for s in o.matrix_world.to_scale()):
        raise ValueError('after conversion every exported node must have unit scale')
    return scaled


def compare(expected, actual, names):
    worst_cm, worst_deg, where = 0.0, 0.0, None
    for frame, (want, got) in enumerate(zip(expected, actual)):
        for name in names:
            distance = (got[name].translation - want[name].translation).length * 100
            if distance > worst_cm:
                worst_cm, where = distance, (frame, name)
            worst_deg = max(worst_deg, rotation_error_degrees(got[name].to_quaternion(), want[name].to_quaternion()))
    return {'position_error_cm': worst_cm, 'orientation_error_deg': worst_deg, 'worst_at': where,
            'samples': len(expected), 'passed': worst_cm < POSITION_LIMIT_CM and worst_deg < ROTATION_LIMIT_DEG}


def reopen(path, names, fps, frames):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = fps, 1.0
    bpy.ops.import_scene.fbx(filepath=str(path), use_anim=frames is not None, anim_offset=0,
                             ignore_leaf_bones=False, automatic_bone_orientation=False)
    rigs = [o for o in scene.objects if o.type == 'ARMATURE']
    if len(rigs) != 1 or [b.name for b in rigs[0].data.bones] != names:
        raise ValueError(f'{path.name} does not reopen as one armature with the package bones in order')
    rig = rigs[0]
    meshes = sorted(o.name for o in scene.objects if o.type == 'MESH')
    if frames is None:
        bpy.context.view_layer.update()
        return rig, [world(rig)], meshes
    actions = list(bpy.data.actions)
    if len(actions) != 1:
        raise ValueError(f'{path.name} reopens with {len(actions)} actions; a clip file carries one')
    rig.animation_data_create()
    rig.animation_data.action = actions[0]
    samples = []
    for frame in range(frames):
        scene.frame_set(frame)
        samples.append(world(rig))
    return rig, samples, meshes


def main():
    argv = sys.argv[sys.argv.index('--') + 1:]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('rig', 'clip'))
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--skeleton', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    parser.add_argument('--clip')
    parser.add_argument('--fps', type=int, default=30)
    args = parser.parse_args(argv)
    if args.out.exists() or args.report.exists():
        raise FileExistsError('choose a fresh output and report')
    if (args.mode == 'clip') != bool(args.clip):
        raise ValueError('--clip names the action of a clip file, and only of one')
    skeleton = json.loads(args.skeleton.read_text(encoding='utf-8'))
    names = skeleton['bones']
    report = {'schema': SCHEMA, 'mode': args.mode, 'clip': args.clip, 'source_sha256': sha(args.source),
              'skeleton_sha256': sha(args.skeleton), 'script_sha256': sha(__file__),
              'blender': bpy.app.version_string, 'fbx': {'length_unit': 'cm', 'up_axis': 'Z', 'space': 'unreal',
                                                       'axis_forward': '-Z', 'axis_up': 'Y', 'unit_scale': 1.0},
              'human_approved': False}
    scene = load(args.source)
    scene.render.fps, scene.render.fps_base = args.fps, 1.0
    rig = find_rig(scene, names)
    report['removed_objects'] = keep_only(scene, rig, skinned=args.mode == 'rig')
    report['meshes'] = sorted(o.name for o in scene.objects if o.type == 'MESH')
    if args.mode == 'rig':
        if rig.animation_data:
            rig.animation_data.action = None
        for bone in rig.pose.bones:
            bone.matrix_basis = Matrix.Identity(4)
        for action in list(bpy.data.actions):
            bpy.data.actions.remove(action)
        bpy.context.view_layer.update()
        expected, frames = [world(rig)], None
    else:
        matches = [a for a in bpy.data.actions if a.name == args.clip]
        if len(matches) != 1:
            raise ValueError(f'the source has no single action named {args.clip}')
        action = matches[0]
        for other in list(bpy.data.actions):
            if other is not action:
                bpy.data.actions.remove(other)
        rig.animation_data_create()
        rig.animation_data.action = action
        first, last = action.frame_range
        if first != 0:
            raise ValueError(f'{args.clip} starts on frame {first}; clips start on frame 0')
        frames = int(round(last)) + 1
        scene.frame_start, scene.frame_end = 0, frames - 1
        expected = []
        for frame in range(frames):
            scene.frame_set(frame)
            expected.append(world(rig))
        report['frames'] = frames
    report['location_curves_scaled'] = to_centimetres(scene, rig)
    own = rig.name
    rig.name = 'Armature'
    if rig.name != 'Armature':
        raise ValueError('another object is already named Armature')
    scene.frame_set(0)
    deterministic_fbx()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    common = dict(filepath=str(args.out), add_leaf_bones=False, apply_scale_options='FBX_SCALE_ALL',
                  axis_forward='-Z', axis_up='Y', use_custom_props=False, embed_textures=False, path_mode='STRIP')
    if args.mode == 'rig':
        bpy.ops.export_scene.fbx(object_types={'ARMATURE', 'MESH'}, bake_anim=False, **common)
    else:
        bpy.ops.export_scene.fbx(object_types={'ARMATURE'}, bake_anim=True, bake_anim_use_all_actions=False,
                                 bake_anim_use_nla_strips=False, bake_anim_simplify_factor=0.0,
                                 bake_anim_force_startend_keying=True, **common)
    report['native_rig_name'] = own
    data = args.out.read_bytes()
    report['contains_local_path'] = any(token in data for token in (b':\\Users\\', b':/Users/', b'/home/'))
    if report['contains_local_path']:
        raise ValueError('the FBX carries a local path')
    _, actual, meshes = reopen(args.out, names, args.fps, frames)
    report['reopened_meshes'] = meshes
    report['roundtrip'] = compare(expected, actual, names)
    report['output'] = {'sha256': sha(args.out), 'bytes': args.out.stat().st_size}
    report['technical_passed'] = report['roundtrip']['passed'] and meshes == report['meshes']
    with args.report.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, indent=1, allow_nan=False)
    print(f'UNREAL_TARGET_EXPORT {args.mode} passed={report["technical_passed"]} '
          f'{report["roundtrip"]["position_error_cm"]:.6f} cm {report["roundtrip"]["orientation_error_deg"]:.6f} deg',
          flush=True)
    if not report['technical_passed']:
        sys.exit(1)


if __name__ == '__main__':
    main()
