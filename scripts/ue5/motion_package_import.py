# SPDX-License-Identifier: MIT
"""Import a framewright.motion-package/1 into a marked Unreal sandbox, or verify it after reload.

Runs inside Unreal's Python (``-run=pythonscript``) and only in a project that carries
a rac-sandbox.json marker, so it can never import into or save a game project. The
project also needs the RACMotion plugin (scripts/ue5/motion_sandbox.py prepares one).
Configuration is explicit:

  RAC_MOTION_MODE     import | verify
  RAC_MOTION_PACKAGE  the package folder (import)
  RAC_MOTION_OUTPUT   a fresh receipt (import) or verification (verify) JSON path

Import stages and verifies the package (src/reference_asset_compiler/motion_package.py),
plans against the project's registry (Saved/RACMotion/registry.json), then imports:

* the rest rig FBX, once per rig, as /Game/RACMotion/Rig/Rig; its bones must map to the
  package skeleton by the explicit Unreal renaming with the same parents, its root
  must keep unit scale, and every bone's reference position must be within 1 mm of
  the package rest pose;
* each new or changed clip as an animation-only FBX onto that skeleton, into its own
  /Game/RACMotion/Clips/<id>/r<revision> folder, so a changed clip lands beside the
  old revision and never touches it. Frames, length and root travel are checked;
  root-driven clips get root motion; every event becomes a RAC Motion Event notify
  carrying its exact rational time; curves are written key for key; the package's
  clip facts are kept on the animation as RACMotionClipData.

Identical clips are skipped. A refused package, a failed check or a crash before the
registry is written deletes everything this run created and leaves the registry as
it was. Verify reloads in a fresh process and checks skeleton, reference pose, root
motion, events and curves against the staged package copy the import recorded.
Nothing renders; run headless with -nullrhi.
"""
import json
import math
import os
import shutil
import sys
import traceback
from fractions import Fraction
from pathlib import Path

import unreal

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from reference_asset_compiler import motion_package as mp  # noqa: E402

RECEIPT_SCHEMA = 'reference-asset-compiler.ue-motion-import.v1'
VERIFY_SCHEMA = 'reference-asset-compiler.ue-motion-verify.v1'
ROOT_FOLDER = '/'.join(['', 'Game', 'RACMotion'])
TRACK = 'RACEvents'
TRAVEL_TOLERANCE_CM = 0.1
# Unreal's enum member names for the package's event kinds, and back.
ENUM_OF_KIND = {'gameplay': 'GAMEPLAY', 'audio': 'AUDIO', 'fx': 'FX', 'contact_open': 'CONTACT_OPEN',
                'contact_close': 'CONTACT_CLOSE'}
KINDS = {member: kind for kind, member in ENUM_OF_KIND.items()}


class ConsumerRefused(Exception):
    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code = code


def sandbox():
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    marker = project / 'rac-sandbox.json'
    try:
        marked = json.loads(marker.read_text(encoding='utf-8')).get('schema') == 'reference-asset-compiler.ue-sandbox.v1'
    except (OSError, ValueError):
        marked = False
    if not marked:
        raise ConsumerRefused('sandbox', 'this tool runs only in a marked RAC sandbox project')
    if not hasattr(unreal, 'RACMotionScripting'):
        raise ConsumerRefused('plugin', 'the RACMotion plugin is not loaded in this project')
    return project


def store(project):
    return project / 'Saved' / 'RACMotion'


def load_registry(project):
    path = store(project) / 'registry.json'
    if not path.exists():
        return mp.empty_registry()
    return json.loads(path.read_text(encoding='utf-8'))


def fresh_output():
    output = Path(os.environ['RAC_MOTION_OUTPUT']).resolve()
    if output.exists():
        raise FileExistsError(f'choose a fresh output: {output.name}')
    return output


def vec(v):
    return [v.x, v.y, v.z]


def engine_skeleton(skeleton):
    names, parents, local = unreal.RACMotionScripting.get_reference_skeleton(skeleton)
    return [str(n) for n in names], [int(p) for p in parents], local


def check_rig(mesh, package_root, manifest):
    """Skeleton, hierarchy, root scale and reference pose against the package. Returns the bone map and report."""
    skeleton_doc = json.loads((package_root / manifest['rig']['files']['skeleton']['path']).read_text(encoding='utf-8'))
    rest_doc = json.loads((package_root / manifest['rig']['files']['rest_pose']['path']).read_text(encoding='utf-8'))
    skeleton = mesh.get_editor_property('skeleton')
    names, parents, local = engine_skeleton(skeleton)
    mapping = mp.check_engine_skeleton(skeleton_doc['bones'], skeleton_doc['parents'], names, parents)
    root_scale = vec(local[0].scale3d)
    if max(abs(s - 1.0) for s in root_scale) > 1e-4:
        raise ConsumerRefused('rig.scale', f'the imported root bone has scale {root_scale}; it must be 1')
    reference = unreal.AnimPoseExtensions.get_reference_pose(skeleton)
    engine_cm = {engine: vec(unreal.AnimPoseExtensions.get_bone_pose(reference, engine, unreal.AnimPoseSpaces.WORLD).translation)
                 for engine in mapping.values()}
    report = {'bones': len(names), 'root': names[0], 'root_scale': root_scale,
              'mapping_renamed': {s: e for s, e in mapping.items() if s != e}}
    report.update(mp.compare_reference_pose(mapping, engine_cm, rest_doc['component_cm']))
    return mapping, report


def root_travel(anim, mesh, root):
    """Root travel over the clip as stored, and what is left in the pose when root motion is extracted."""
    keep = unreal.AnimPoseEvaluationOptions()
    keep.set_editor_property('optional_skeletal_mesh', mesh)
    keep.set_editor_property('extract_root_motion', False)
    pull = unreal.AnimPoseEvaluationOptions()
    pull.set_editor_property('optional_skeletal_mesh', mesh)
    pull.set_editor_property('extract_root_motion', True)
    length = float(anim.get_play_length())
    at = {}
    for label, options in (('stored', keep), ('extracting', pull)):
        first = unreal.AnimPoseExtensions.get_anim_pose_at_time(anim, 0.0, options)
        last = unreal.AnimPoseExtensions.get_anim_pose_at_time(anim, length, options)
        a = vec(unreal.AnimPoseExtensions.get_bone_pose(first, root, unreal.AnimPoseSpaces.WORLD).translation)
        b = vec(unreal.AnimPoseExtensions.get_bone_pose(last, root, unreal.AnimPoseSpaces.WORLD).translation)
        at[label] = [b[i] - a[i] for i in range(3)]
    return at['stored'], at['extracting']


def check_clip(anim, mesh, clip, mapping, fresh):
    """Frames, length, root motion, events, curves and package data of one imported clip."""
    report = {'asset': anim.get_path_name()}
    fps = Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
    frames = int(unreal.AnimationLibrary.get_num_frames(anim))
    length = float(anim.get_play_length())
    report.update(unreal_frames=frames, length_s=length)
    mp.compare_engine_frames(clip, frames, length)
    if anim.get_editor_property('skeleton') != mesh.get_editor_property('skeleton'):
        raise ConsumerRefused('clip.skeleton', f'{clip["id"]} plays on another skeleton')
    root = next(iter(mapping.values()))  # parents precede children, so the first bone is the root
    stored, extracting = root_travel(anim, mesh, root)
    driven = clip['root_motion'] == 'root_driven'
    enabled = bool(unreal.AnimationLibrary.is_root_motion_enabled(anim))
    report.update(root_motion_enabled=enabled, root_travel_stored_cm=stored, root_left_in_pose_extracting_cm=extracting,
                  root_travel_package_cm=clip['root_travel_cm'])
    if enabled != driven:
        raise ConsumerRefused('clip.root_motion', f'{clip["id"]}: root motion is {enabled}, the package says {clip["root_motion"]}')
    if math.dist(stored, clip['root_travel_cm']) > TRAVEL_TOLERANCE_CM:
        raise ConsumerRefused('clip.root_travel', f'{clip["id"]}: the root travels {stored} cm, the package {clip["root_travel_cm"]}')
    if driven and math.hypot(*extracting) > TRAVEL_TOLERANCE_CM:
        raise ConsumerRefused('clip.root_motion', f'{clip["id"]}: {extracting} cm of travel stays in the pose')
    notifies, triggers = unreal.RACMotionScripting.get_event_notifies(anim)
    events = []
    for notify, trigger in zip(notifies, triggers):
        events.append({'name': str(notify.get_editor_property('event_name')),
                       'kind': KINDS[notify.get_editor_property('kind').name],
                       'time': {'numerator': int(notify.get_editor_property('time_numerator')),
                                'denominator': int(notify.get_editor_property('time_denominator'))},
                       'clip_id': str(notify.get_editor_property('clip_id')),
                       'revision': int(notify.get_editor_property('revision')),
                       'engine_trigger_s': float(trigger)})
    report['events'] = events
    mp.compare_engine_events(clip, events)
    report['curves'] = {}
    for curve in clip['curves']:
        values = json.loads((fresh / curve['path']).read_text(encoding='utf-8'))['values']
        times, keys = unreal.AnimationLibrary.get_float_keys(anim, curve['name'])
        worst = max((abs(a - b) for a, b in zip(keys, values)), default=0.0)
        worst_time = max((abs(t - float(i / fps)) for i, t in enumerate(times)), default=0.0)
        report['curves'][curve['name']] = {'keys': len(keys), 'worst_value_error': worst, 'worst_time_error_s': worst_time}
        if len(keys) != len(values) or worst > 1e-6 or worst_time > 1e-5:
            raise ConsumerRefused('clip.curves', f'{clip["id"]}: curve {curve["name"]} does not match the package')
    data = unreal.RACMotionScripting.get_clip_data(anim)
    if data is None:
        raise ConsumerRefused('clip.data', f'{clip["id"]}: the package data is not on the animation')
    facts = {'clip_id': str(data.get_editor_property('clip_id')), 'revision': int(data.get_editor_property('revision')),
             'content_sha256': str(data.get_editor_property('content_sha256')),
             'frames': int(data.get_editor_property('frames')),
             'contacts': [{'chain': [str(b) for b in c.get_editor_property('chain')],
                           'weight_curve': str(c.get_editor_property('weight_curve')),
                           'anchor_cm': vec(c.get_editor_property('anchor_cm')),
                           'effector_offset_cm': vec(c.get_editor_property('effector_offset_cm'))}
                          for c in data.get_editor_property('contacts')]}
    report['clip_data'] = facts
    wanted_contacts = [{'chain': [mapping[b] for b in c['chain']], 'weight_curve': c['weight_curve'],
                        'anchor_cm': c['anchor_cm'], 'effector_offset_cm': c['effector_offset_cm']} for c in clip['contacts']]
    same_contacts = len(facts['contacts']) == len(wanted_contacts) and all(
        a['chain'] == b['chain'] and a['weight_curve'] == b['weight_curve']
        and math.dist(a['anchor_cm'], b['anchor_cm']) < 1e-4 and math.dist(a['effector_offset_cm'], b['effector_offset_cm']) < 1e-4
        for a, b in zip(facts['contacts'], wanted_contacts))
    if (facts['clip_id'] != clip['id'] or facts['revision'] != clip['revision'] or facts['frames'] != clip['frames']
            or facts['content_sha256'] != mp.clip_content_sha256(clip) or not same_contacts):
        raise ConsumerRefused('clip.data', f'{clip["id"]}: the package data on the animation disagrees with the package')
    return report


def import_task(filename, folder, name, options):
    task = unreal.AssetImportTask()
    task.filename = str(filename)
    task.destination_path = folder
    task.destination_name = name
    task.automated = True
    task.save = False
    task.replace_existing = False
    task.options = options
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    return [str(p) for p in task.imported_object_paths]


def import_rig(fbx, folder):
    options = unreal.FbxImportUI()
    options.import_mesh = True
    options.import_as_skeletal = True
    options.mesh_type_to_import = unreal.FBXImportType.FBXIT_SKELETAL_MESH
    options.automated_import_should_detect_type = False
    options.import_animations = False
    options.import_materials = False
    options.import_textures = False
    options.create_physics_asset = False
    paths = import_task(fbx, folder, 'Rig', options)
    meshes = [a for a in (unreal.load_asset(p) for p in paths) if isinstance(a, unreal.SkeletalMesh)]
    if len(meshes) != 1:
        raise ConsumerRefused('rig.import', f'the rig FBX gave {len(meshes)} skeletal meshes')
    return meshes[0], paths


def import_clip(fbx, folder, name, skeleton, fps):
    options = unreal.FbxImportUI()
    options.import_mesh = False
    options.import_as_skeletal = True
    options.mesh_type_to_import = unreal.FBXImportType.FBXIT_ANIMATION
    options.automated_import_should_detect_type = False
    options.import_animations = True
    options.skeleton = skeleton
    options.import_materials = False
    options.import_textures = False
    options.create_physics_asset = False
    data = options.anim_sequence_import_data
    if fps.denominator != 1:
        raise ConsumerRefused('clip.fps', f'{name}: Unreal\'s FBX import takes a whole sample rate; {fps} is not')
    for key, value in (('use_default_sample_rate', False), ('custom_sample_rate', int(fps)),
                       ('import_bone_tracks', True), ('remove_redundant_keys', False)):
        data.set_editor_property(key, value)
    paths = import_task(fbx, folder, name, options)
    anims = [a for a in (unreal.load_asset(p) for p in paths) if isinstance(a, unreal.AnimSequence)]
    if len(anims) != 1:
        raise ConsumerRefused('clip.import', f'{name}: the clip FBX gave {len(anims)} animations')
    return anims[0], paths


def author_clip(anim, clip, manifest, mapping, fresh):
    fps = Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
    if clip['root_motion'] == 'root_driven':
        unreal.AnimationLibrary.set_root_motion_enabled(anim, True)
    if clip['events']:
        unreal.AnimationLibrary.add_animation_notify_track(anim, TRACK)
    for event in clip['events']:
        notify = unreal.AnimationLibrary.add_animation_notify_event(anim, TRACK, float(mp.event_time(event)),
                                                                     unreal.RACMotionEventNotify)
        notify.set_editor_property('event_name', event['name'])
        notify.set_editor_property('kind', getattr(unreal.RACMotionEventKind, ENUM_OF_KIND[event['kind']]))
        notify.set_editor_property('time_numerator', int(event['time']['numerator']))
        notify.set_editor_property('time_denominator', int(event['time']['denominator']))
        notify.set_editor_property('clip_id', clip['id'])
        notify.set_editor_property('revision', int(clip['revision']))
    for curve in clip['curves']:
        values = json.loads((fresh / curve['path']).read_text(encoding='utf-8'))['values']
        unreal.AnimationLibrary.add_curve(anim, curve['name'], unreal.RawCurveTrackTypes.RCT_FLOAT, False)
        unreal.AnimationLibrary.add_float_curve_keys(anim, curve['name'], [float(i / fps) for i in range(len(values))],
                                                     [float(v) for v in values])
    data = unreal.new_object(unreal.RACMotionClipData, outer=anim)
    data.set_editor_property('package_id', manifest['package_id'])
    data.set_editor_property('clip_id', clip['id'])
    data.set_editor_property('clip_name', clip['name'])
    data.set_editor_property('revision', int(clip['revision']))
    data.set_editor_property('content_sha256', mp.clip_content_sha256(clip))
    data.set_editor_property('fps_numerator', int(clip['fps']['numerator']))
    data.set_editor_property('fps_denominator', int(clip['fps']['denominator']))
    data.set_editor_property('frames', int(clip['frames']))
    data.set_editor_property('root_motion', unreal.RACRootMotionPolicy.ROOT_DRIVEN if clip['root_motion'] == 'root_driven'
                             else unreal.RACRootMotionPolicy.IN_PLACE)
    data.set_editor_property('root_travel_cm', unreal.Vector(*clip['root_travel_cm']))
    contacts = []
    for c in clip['contacts']:
        contact = unreal.RACMotionContact()
        contact.set_editor_property('effector', c['effector'])
        contact.set_editor_property('anchor_id', c['anchor_id'])
        contact.set_editor_property('opens_event', c['opens_event'])
        contact.set_editor_property('closes_event', c['closes_event'])
        contact.set_editor_property('chain', [mapping[b] for b in c['chain']])
        contact.set_editor_property('effector_offset_cm', unreal.Vector(*c['effector_offset_cm']))
        contact.set_editor_property('anchor_cm', unreal.Vector(*c['anchor_cm']))
        contact.set_editor_property('weight_curve', c['weight_curve'])
        contacts.append(contact)
    data.set_editor_property('contacts', contacts)
    data.set_editor_property('curves', [c['name'] for c in clip['curves']])
    if not unreal.RACMotionScripting.set_clip_data(anim, data):
        raise ConsumerRefused('clip.data', f'{clip["id"]}: the package data did not attach')


def clip_folder(clip):
    return f'{ROOT_FOLDER}/Clips/{clip["id"].replace("-", "_").replace(".", "_")}/r{clip["revision"]}'


def remove(created_paths, created_folders):
    library = unreal.EditorAssetLibrary
    for path in reversed(created_paths):
        if library.does_asset_exist(path):
            library.delete_asset(path)
    for folder in reversed(created_folders):
        if library.does_directory_exist(folder):
            library.delete_directory(folder)


def content_files(project):
    folder = project / 'Content' / 'RACMotion'
    return sorted(str(f.relative_to(project).as_posix()) for f in folder.rglob('*') if f.is_file()) if folder.exists() else []


def run_import(project, source, record, created_paths, created_folders, staged_box):
    registry = load_registry(project)
    before = mp.canonical_sha256(registry)
    staged, manifest = mp.stage_package(source, store(project) / 'staging')
    staged_box.append(staged)
    record.update(package_id=manifest['package_id'], staged=staged.name,
                  manifest_sha256=mp.file_sha256(staged / mp.MANIFEST))
    plan = mp.plan_import(manifest, registry)
    record['plan'] = plan
    library = unreal.EditorAssetLibrary
    rig_folder = f'{ROOT_FOLDER}/Rig'
    if plan['rig'] == 'establish':
        if library.does_directory_exist(rig_folder):
            raise ConsumerRefused('target', f'{rig_folder} holds content the registry does not know')
        created_folders.append(rig_folder)
        mesh, paths = import_rig(staged / manifest['rig']['files']['fbx']['path'], rig_folder)
        created_paths += paths
    else:
        mesh = unreal.load_asset(registry['rig']['asset'])
        if not isinstance(mesh, unreal.SkeletalMesh):
            raise ConsumerRefused('target', 'the registry rig asset does not load')
    mapping, record['rig'] = check_rig(mesh, staged, manifest)
    record['rig']['action'] = plan['rig']
    record['rig']['asset'] = mesh.get_path_name()
    skeleton = mesh.get_editor_property('skeleton')
    by_id = {c['id']: c for c in manifest['clips']}
    assets, record['clips'] = {}, {}
    for step in plan['clips']:
        clip = by_id[step['id']]
        if step['action'] == 'skip':
            record['clips'][clip['id']] = {'action': 'skip', 'reason': step['reason']}
            continue
        folder = clip_folder(clip)
        if library.does_directory_exist(folder):
            raise ConsumerRefused('target', f'{folder} holds content the registry does not know')
        created_folders.append(folder)
        fps = Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
        anim, paths = import_clip(staged / clip['files']['fbx']['path'], folder, clip['name'], skeleton, fps)
        created_paths += paths
        author_clip(anim, clip, manifest, mapping, staged)
        report = check_clip(anim, mesh, clip, mapping, staged)
        report.update(action=step['action'], revision=clip['revision'], reason=step['reason'])
        record['clips'][clip['id']] = report
        assets[clip['id']] = anim.get_path_name()
    for path in created_paths:
        if library.does_asset_exist(path) and not library.save_asset(path, only_if_is_dirty=False):
            raise ConsumerRefused('save', f'{path} did not save')
    updated = mp.record_import(registry, manifest, plan, assets, mesh.get_path_name())
    updated.setdefault('packages', {})[manifest['package_id']] = {'staged': staged.name,
                                                                 'manifest_sha256': record['manifest_sha256']}
    if mp.canonical_sha256(load_registry(project)) != before:
        raise ConsumerRefused('registry', 'the registry changed during this import')
    mp.write_json_atomic(store(project) / 'registry.json', updated)
    record['outcome'] = 'imported'
    record['registry_sha256'] = mp.canonical_sha256(updated)


def do_import():
    project = sandbox()
    output = fresh_output()
    source = Path(os.environ['RAC_MOTION_PACKAGE']).resolve()
    record = {'schema': RECEIPT_SCHEMA, 'project': project.name, 'engine': unreal.SystemLibrary.get_engine_version(),
              'package': source.name, 'outcome': 'refused'}
    created_paths, created_folders, staged_box = [], [], []
    files_before = content_files(project)
    registry_path = store(project) / 'registry.json'
    registry_before = mp.file_sha256(registry_path) if registry_path.exists() else None
    try:
        run_import(project, source, record, created_paths, created_folders, staged_box)
    except BaseException as failure:
        record['refusal'] = {'code': getattr(failure, 'code', type(failure).__name__), 'message': str(failure)}
        if not isinstance(failure, (ConsumerRefused, mp.PackageRefused)):
            record['traceback'] = traceback.format_exc()
        # Let go of every engine object the failed run still holds, then delete what it created.
        traceback.clear_frames(failure.__traceback__)
        del failure
        unreal.SystemLibrary.collect_garbage()
        remove(created_paths, created_folders)
        for staged in staged_box:
            shutil.rmtree(staged, ignore_errors=True)
        record['left_in_memory'] = [p for p in created_paths if unreal.EditorAssetLibrary.does_asset_exist(p)]
        record['content_files_unchanged'] = content_files(project) == files_before
        record['registry_unchanged'] = (mp.file_sha256(registry_path) if registry_path.exists() else None) == registry_before
        record['staging_removed'] = all(not s.exists() for s in staged_box)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, indent=1)
    unreal.log(f'RAC_MOTION_IMPORT_{record["outcome"].upper()} {output.name}')


def do_verify():
    project = sandbox()
    output = fresh_output()
    registry = load_registry(project)
    out = {'schema': VERIFY_SCHEMA, 'project': project.name, 'engine': unreal.SystemLibrary.get_engine_version(),
           'process': 'fresh: assets loaded from disk, nothing imported in this process', 'passed': False}
    try:
        if registry.get('rig') is None:
            raise ConsumerRefused('registry', 'nothing is imported')
        packages = registry.get('packages', {})
        rig_package = store(project) / 'staging' / packages[registry['rig']['package_id']]['staged']
        rig_manifest = mp.verify_package(rig_package)
        mesh = unreal.load_asset(registry['rig']['asset'])
        mapping, out['rig'] = check_rig(mesh, rig_package, rig_manifest)
        out['clips'] = {}
        for clip_id, entry in sorted(registry['clips'].items()):
            for revision in entry['revisions']:
                package_root = store(project) / 'staging' / packages[revision['package_id']]['staged']
                manifest = mp.verify_package(package_root)
                clip = next(c for c in manifest['clips'] if c['id'] == clip_id)
                if mp.clip_content_sha256(clip) != revision['content_sha256']:
                    raise ConsumerRefused('registry', f'{clip_id} r{revision["revision"]} no longer matches its package')
                anim = unreal.load_asset(revision['asset'])
                if not isinstance(anim, unreal.AnimSequence):
                    raise ConsumerRefused('clip.asset', f'{revision["asset"]} does not load')
                out['clips'][f'{clip_id}@r{revision["revision"]}'] = check_clip(anim, mesh, clip, mapping, package_root)
        out['passed'] = True
    except BaseException as failure:
        out['refusal'] = {'code': getattr(failure, 'code', type(failure).__name__), 'message': str(failure)}
        if not isinstance(failure, (ConsumerRefused, mp.PackageRefused)):
            out['traceback'] = traceback.format_exc()
    with output.open('x', encoding='utf-8') as stream:
        json.dump(out, stream, indent=1)
    unreal.log(f'RAC_MOTION_VERIFY_{"PASSED" if out["passed"] else "FAILED"} {output.name}')


def main():
    mode = os.environ.get('RAC_MOTION_MODE')
    if mode == 'import':
        do_import()
    elif mode == 'verify':
        do_verify()
    else:
        raise ValueError('RAC_MOTION_MODE must be import or verify')


main()
