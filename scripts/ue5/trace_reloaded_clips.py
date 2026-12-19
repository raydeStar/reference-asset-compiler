# SPDX-License-Identifier: MIT
"""Import a RAC export into an isolated sandbox, then trace it from a fresh process.

Runs only inside a sandbox project that carries a rac-sandbox.json marker, so it
can never import into or save a game project. Configuration is explicit:

  RAC_TRACE_MODE     import | trace
  RAC_TRACE_FBX      the exported FBX (import mode)
  RAC_TRACE_PACKET   the UE-local packet the export came from: clip names, sample
                     rates, root-motion flags and declared events
  RAC_TRACE_FOLDER   a fresh /Game folder name for this attempt
  RAC_TRACE_OUTPUT   a fresh receipt (import) or trace (trace) JSON path

Launch headless:
  UnrealEditor-Cmd.exe <sandbox>.uproject -run=pythonscript -script=<this file>
      -unattended -nullrhi -nosplash -nopause -nosound

Import writes declared events as sync markers on a RACEvents track and sets root
motion where the packet's clip has it. Trace reloads the saved assets in a new
process and samples them exactly as the Blender trace does: landmark positions in
component space (UE-local centimetres) at every source frame and at 30, 60 and
120 Hz, root translation, root heading change and the markers as saved.
"""
import hashlib
import json
import math
import os
from pathlib import Path

import unreal

TRACE_SCHEMA = 'reference-asset-compiler.motion-trace.v1'
LANDMARKS = ('root', 'DEF-hips', 'DEF-head', 'DEF-hand.L', 'DEF-hand.R', 'DEF-foot.L', 'DEF-foot.R')
RATES = (30, 60, 120)
TRACK = 'RACEvents'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def sandbox():
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    marker = project / 'rac-sandbox.json'
    if not marker.is_file() or json.loads(marker.read_text()).get('schema') != 'reference-asset-compiler.ue-sandbox.v1':
        raise ValueError('this tool runs only in a marked RAC sandbox project')
    return project


def settings():
    folder = os.environ['RAC_TRACE_FOLDER']
    if not folder.replace('_', '').isalnum():
        raise ValueError('RAC_TRACE_FOLDER must be a plain name')
    packet_path = Path(os.environ['RAC_TRACE_PACKET']).resolve()
    packet = json.loads(packet_path.read_text(encoding='utf-8-sig'))
    output = Path(os.environ['RAC_TRACE_OUTPUT']).resolve()
    if output.exists():
        raise FileExistsError(f'choose a fresh output: {output}')
    return '/Game/' + folder, packet, packet_path, output


def clip_assets(folder, clips):
    found = {}
    for path in unreal.EditorAssetLibrary.list_assets(folder, recursive=True, include_folder=False):
        asset = unreal.load_asset(path)
        if not isinstance(asset, unreal.AnimSequence):
            continue
        name = str(asset.get_name())
        matches = [c for c in clips if name == c or name.endswith('_' + c)]
        if len(matches) == 1:
            if matches[0] in found:
                raise ValueError(f'two animations claim clip {matches[0]}')
            found[matches[0]] = asset
    missing = sorted(set(clips) - set(found))
    if missing:
        raise ValueError(f'clips absent after import: {missing}')
    return found


def the_mesh(folder, clips):
    """The one skeletal mesh whose skeleton every traced clip plays on."""
    skeletons = {a.get_editor_property('skeleton').get_path_name() for a in clips.values()}
    if len(skeletons) != 1:
        raise ValueError(f'the clips play on {len(skeletons)} skeletons')
    meshes = [unreal.load_asset(p) for p in unreal.EditorAssetLibrary.list_assets(folder, recursive=True, include_folder=False)]
    meshes = [m for m in meshes if isinstance(m, unreal.SkeletalMesh)
              and m.get_editor_property('skeleton').get_path_name() in skeletons]
    if len(meshes) != 1:
        raise ValueError(f'one skeletal mesh on the clips\' skeleton required, found {len(meshes)}')
    return meshes[0]


def set_property(obj, name, value, applied):
    try:
        obj.set_editor_property(name, value)
        applied[name] = str(value)
    except Exception as error:  # Engine versions name these differently; record, never guess.
        applied[name] = f'not set: {error}'


def do_import():
    project = sandbox()
    folder, packet, packet_path, output = settings()
    fbx = Path(os.environ['RAC_TRACE_FBX']).resolve()
    if unreal.EditorAssetLibrary.does_directory_exist(folder):
        raise FileExistsError(f'{folder} exists; every attempt imports into a fresh folder')
    rates = {c['fps'] for c in packet['clips'].values()}
    if len(rates) != 1:
        raise ValueError('import one sample rate per attempt')
    rate = next(iter(rates))
    task = unreal.AssetImportTask()
    task.filename = str(fbx)
    task.destination_path = folder
    task.destination_name = 'Character'
    task.automated = True
    task.save = False
    options = unreal.FbxImportUI()
    options.import_mesh = True
    options.import_as_skeletal = True
    options.mesh_type_to_import = unreal.FBXImportType.FBXIT_SKELETAL_MESH
    options.automated_import_should_detect_type = False
    options.import_animations = True
    options.import_materials = False
    options.import_textures = False
    options.create_physics_asset = False
    applied = {}
    anim = options.anim_sequence_import_data
    set_property(anim, 'use_default_sample_rate', False, applied)
    set_property(anim, 'custom_sample_rate', int(rate), applied)
    set_property(anim, 'import_bone_tracks', True, applied)
    set_property(anim, 'remove_redundant_keys', False, applied)
    task.options = options
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    clips = clip_assets(folder, list(packet['clips']))
    record = {'schema': 'reference-asset-compiler.ue-sandbox-import.v1', 'project': project.name,
              'engine': unreal.SystemLibrary.get_engine_version(), 'fbx': {'path': str(fbx), 'sha256': sha(fbx)},
              'packet': {'path': str(packet_path), 'sha256': sha(packet_path)}, 'folder': folder,
              'import_settings': applied, 'imported': [str(p) for p in task.imported_object_paths], 'clips': {}}
    for name, asset in clips.items():
        clip = packet['clips'][name]
        if clip.get('root_motion'):
            unreal.AnimationLibrary.set_root_motion_enabled(asset, True)
        unreal.AnimationLibrary.add_animation_notify_track(asset, TRACK)
        for event in clip.get('events', []):
            unreal.AnimationLibrary.add_animation_sync_marker(asset, event['name'], float(event['time_s']), TRACK)
        record['clips'][name] = {'asset': asset.get_path_name(), 'root_motion': clip.get('root_motion', False),
                                 'events_written': clip.get('events', [])}
    if not unreal.EditorAssetLibrary.save_directory(folder, only_if_is_dirty=False, recursive=True):
        raise RuntimeError('the sandbox assets did not save')
    with output.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, indent=1)
    unreal.log('RAC_TRACE_IMPORT_OK ' + str(output))


def bone_names(mesh):
    skeleton = mesh.get_editor_property('skeleton')
    names = {}
    reference = [str(n) for n in unreal.AnimPoseExtensions.get_bone_names(unreal.AnimPoseExtensions.get_reference_pose(skeleton))]
    for wanted in LANDMARKS:
        candidates = [wanted, wanted.replace('.', '_')]
        hit = [c for c in candidates if c in reference]
        if not hit:
            raise ValueError(f'landmark {wanted} absent from the imported skeleton: {reference[:12]}...')
        names[wanted] = hit[0]
    return names, reference


def sample(anim, options, names, duration, times):
    result = {'times_s': [round(t, 9) for t in times], 'landmarks_cm': {n: [] for n in LANDMARKS},
              'root_cm': [], 'root_heading_change_deg': []}
    first = None
    for t in times:
        pose = unreal.AnimPoseExtensions.get_anim_pose_at_time(anim, min(t, duration), options)
        for wanted in LANDMARKS:
            p = unreal.AnimPoseExtensions.get_bone_pose(pose, names[wanted], unreal.AnimPoseSpaces.WORLD).translation
            result['landmarks_cm'][wanted].append([round(p.x, 6), round(p.y, 6), round(p.z, 6)])
        root = unreal.AnimPoseExtensions.get_bone_pose(pose, names['root'], unreal.AnimPoseSpaces.WORLD)
        result['root_cm'].append([round(root.translation.x, 6), round(root.translation.y, 6), round(root.translation.z, 6)])
        first = root.rotation if first is None else first
        x = root.rotation.rotate_vector(first.unrotate_vector(unreal.Vector(1, 0, 0)))
        result['root_heading_change_deg'].append(round(math.degrees(math.atan2(x.y, x.x)), 6))
    return result


def imported_rate(anim):
    # UE 5.8's Python exposes no frame-rate getter; derive it from what it does expose.
    frames = int(unreal.AnimationLibrary.get_num_frames(anim))
    length = float(unreal.AnimationLibrary.get_sequence_length(anim))
    return {'frames': frames, 'length_s': length, 'frames_per_second': frames / length if length else None}


def do_trace():
    project = sandbox()
    folder, packet, packet_path, output = settings()
    clips = clip_assets(folder, list(packet['clips']))
    mesh = the_mesh(folder, clips)
    names, reference = bone_names(mesh)
    options = unreal.AnimPoseEvaluationOptions()
    options.set_editor_property('optional_skeletal_mesh', mesh)
    applied = {}
    set_property(options, 'extract_root_motion', False, applied)
    set_property(options, 'incorporate_root_motion_into_pose', True, applied)
    out = {'schema': TRACE_SCHEMA, 'consumer': 'unreal-sandbox-after-reload', 'project': project.name,
           'engine': unreal.SystemLibrary.get_engine_version(),
           'source': {'folder': folder, 'mesh': mesh.get_path_name(), 'packet_sha256': sha(packet_path)},
           'basis': 'UE component space: centimetres, Z up', 'script_sha256': sha(__file__),
           'landmarks': list(LANDMARKS), 'bone_names': names, 'skeleton_bones': reference,
           'evaluation_settings': applied, 'events_carrier': 'sync markers on the saved animation, read after reload',
           'clips': {}}
    reference = unreal.AnimPoseExtensions.get_reference_pose(mesh.get_editor_property('skeleton'))
    out['rest_landmarks_cm'] = {}
    for wanted in LANDMARKS:
        p = unreal.AnimPoseExtensions.get_bone_pose(reference, names[wanted], unreal.AnimPoseSpaces.WORLD).translation
        out['rest_landmarks_cm'][wanted] = [round(p.x, 6), round(p.y, 6), round(p.z, 6)]
    extracting = unreal.AnimPoseEvaluationOptions()
    extracting.set_editor_property('optional_skeletal_mesh', mesh)
    extracting.set_editor_property('extract_root_motion', True)
    for name, anim in clips.items():
        fps = packet['clips'][name]['fps']
        duration = float(anim.get_play_length())
        frames = int(unreal.AnimationLibrary.get_num_frames(anim)) + 1
        markers = [{'name': str(m.marker_name), 'time_s': round(float(m.time), 9)}
                   for m in unreal.AnimationLibrary.get_animation_sync_markers(anim)]
        record = {'fps': fps, 'frames': frames, 'duration_s': duration,
                  'imported_rate': imported_rate(anim),
                  'root_motion': bool(unreal.AnimationLibrary.is_root_motion_enabled(anim)),
                  'root_lock': str(unreal.AnimationLibrary.get_root_motion_lock_type(anim)),
                  'events': sorted(markers, key=lambda e: (e['time_s'], e['name'])), 'samples': {}}
        source_frames = round(duration * fps) + 1
        record['samples']['source'] = sample(anim, options, names, duration, [f / fps for f in range(source_frames)])
        for hz in RATES:
            count = round(duration * hz) + 1
            record['samples'][str(hz)] = sample(anim, options, names, duration, [i / hz for i in range(count)])
        if record['root_motion']:
            # What a controller consuming root motion would leave in the pose: the
            # travel the engine extracts is removed, whatever is left still moves.
            record['root_motion_extracted_source'] = sample(
                anim, extracting, names, duration, [f / fps for f in range(source_frames)])
        out['clips'][name] = record
    with output.open('x', encoding='utf-8') as stream:
        json.dump(out, stream)
    unreal.log('RAC_TRACE_OK ' + str(output))


def main():
    mode = os.environ.get('RAC_TRACE_MODE')
    if mode == 'import':
        do_import()
    elif mode == 'trace':
        do_trace()
    else:
        raise ValueError('RAC_TRACE_MODE must be import or trace')


try:
    main()
except Exception as failure:  # The commandlet's exit code is unreliable; leave a readable failure.
    unreal.log_error('RAC_TRACE_FAILED ' + repr(failure))
    target = os.environ.get('RAC_TRACE_OUTPUT')
    if target and not Path(target).exists():
        Path(target).with_suffix('.failed.json').write_text(json.dumps({'error': repr(failure)}))
    raise
