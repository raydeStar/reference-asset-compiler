# SPDX-License-Identifier: MIT
"""Build the cooked motion playtest's map in a marked RAC sandbox.

Runs in the editor, headless, after motion_package_import.py has imported at least one
package, in a project prepared by ``scripts/ue5/motion_sandbox.py --playtest``:

  UnrealEditor-Cmd.exe <project> -ExecutePythonScript=<this file> -nullrhi -unattended -nosplash -stdout

Not ``-run=pythonscript``: a commandlet has no editor world to place actors in (the
placement calls return nothing). The editor quits once the script returns.

  RAC_MOTION_OUTPUT   a fresh receipt JSON path

It creates /Game/RACMotionPlaytest/Playtest once (an existing map is refused, not
rebuilt): a floor, movable light, and one RACMotionPlaytestDirector at the origin that
names the registry's rig and every imported clip revision, plus the anchor surface
normal from the newest contact clip's interaction receipt so the stand-in door faces
the way the package says. The director picks the clip at run time and spawns the
character, knob, door and cameras itself; the map's game mode
(RACMotionPlaytestGameMode) spawns no pawn.
"""
import json
import os
import sys
import traceback
from pathlib import Path

import unreal

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
import motion_playtest  # noqa: E402
from reference_asset_compiler import motion_package as mp  # noqa: E402

SCHEMA = 'reference-asset-compiler.ue-motion-playtest-map.v1'
MAP = '/'.join(['', 'Game', 'RACMotionPlaytest', 'Playtest'])
CUBE, SPHERE, PLANE = '/Engine/BasicShapes/Cube', '/Engine/BasicShapes/Sphere', '/Engine/BasicShapes/Plane'
MATERIAL = '/Engine/BasicShapes/BasicShapeMaterial'


class Refused(Exception):
    def __init__(self, code, message):
        super().__init__(f'{code}: {message}')
        self.code = code


def sandbox():
    project = Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))
    try:
        marked = json.loads((project / 'rac-sandbox.json').read_text(encoding='utf-8')).get('schema') == \
            'reference-asset-compiler.ue-sandbox.v1'
    except (OSError, ValueError):
        marked = False
    if not marked:
        raise Refused('sandbox', 'this tool runs only in a marked RAC sandbox project')
    if not hasattr(unreal, 'RACMotionPlaytestDirector'):
        raise Refused('plugin', 'the RACMotionPlaytest module is not loaded in this project')
    return project


def load(path, kind):
    asset = unreal.load_asset(path)
    if not isinstance(asset, kind):
        raise Refused('asset', f'{path} does not load as {kind.__name__}')
    return asset


def placed(actor, what, label):
    """Everything is movable, so no lighting build goes stale."""
    if actor is None:
        raise Refused('level', f'{what} could not be placed (run in the editor, not as a commandlet)')
    if actor.root_component is not None:
        actor.root_component.set_mobility(unreal.ComponentMobility.MOVABLE)
    actor.set_actor_label(label)
    return actor


def build(project, record):
    store = project / 'Saved' / 'RACMotion'
    registry = json.loads((store / 'registry.json').read_text(encoding='utf-8'))
    if registry.get('rig') is None or not registry.get('clips'):
        raise Refused('registry', 'nothing is imported: run motion_package_import.py first')
    if unreal.EditorAssetLibrary.does_asset_exist(MAP):
        raise Refused('target', f'{MAP} exists; this tool builds it once, in a fresh sandbox')
    rig = load(registry['rig']['asset'], unreal.SkeletalMesh)
    clips, listed = [], []
    newest_contact = None
    for clip_id, entry in sorted(registry['clips'].items()):
        for revision in entry['revisions']:
            anim = load(revision['asset'], unreal.AnimSequence)
            clips.append(anim)
            listed.append({'id': clip_id, 'revision': revision['revision'], 'asset': revision['asset'],
                           'package_id': revision['package_id'], 'content_sha256': revision['content_sha256']})
            staged = store / 'staging' / registry['packages'][revision['package_id']]['staged']
            manifest = mp.verify_package(staged)
            clip = next(c for c in manifest['clips'] if c['id'] == clip_id)
            if clip['contacts'] and (newest_contact is None or revision['revision'] > newest_contact[0]['revision']):
                newest_contact = (clip, staged, manifest)
    normal, source = None, None
    if newest_contact:
        clip, staged, manifest = newest_contact
        normal, source = motion_playtest.anchor_surface_normal(staged, manifest, clip)
        if source:
            source = f'{manifest["package_id"]}/{source}'
    record.update(rig=registry['rig']['asset'], clips=listed, anchor_surface_normal=normal, anchor_surface_source=source)

    levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    if not levels.new_level(MAP):
        raise Refused('level', f'{MAP} could not be created')
    # new_level saves the empty map at once: a failure from here on removes it again.
    record['created_map'] = True
    existing = actors.get_all_level_actors()
    if existing:
        actors.destroy_actors(existing)
    if actors.get_all_level_actors():
        raise Refused('level', f'{MAP} could not be cleared')

    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    origin, level = unreal.Vector(0, 0, 0), unreal.Rotator()
    material = load(MATERIAL, unreal.MaterialInterface)
    floor = placed(actors.spawn_actor_from_object(load(PLANE, unreal.StaticMesh), origin, level), 'the floor', 'Floor')
    floor.static_mesh_component.set_material(0, material)
    floor.static_mesh_component.set_collision_enabled(unreal.CollisionEnabled.NO_COLLISION)
    floor.set_actor_scale3d(unreal.Vector(30.0, 30.0, 1.0))
    # unreal.Rotator is (roll, pitch, yaw).
    sun = placed(actors.spawn_actor_from_class(unreal.DirectionalLight, unreal.Vector(0, 0, 500),
                                               unreal.Rotator(roll=0.0, pitch=-40.0, yaw=-130.0)), 'the sun', 'Sun')
    sun.light_component.set_intensity(6.0)
    placed(actors.spawn_actor_from_class(unreal.SkyAtmosphere, origin, level), 'the sky atmosphere', 'SkyAtmosphere')
    sky = placed(actors.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(0, 0, 500), level), 'the sky light',
                 'SkyLight')
    sky.light_component.set_editor_property('real_time_capture', True)

    director = placed(actors.spawn_actor_from_class(unreal.RACMotionPlaytestDirector, origin, level), 'the director',
                      'PlaytestDirector')
    director.set_editor_property('rig', rig)
    director.set_editor_property('clips', clips)
    director.set_editor_property('block_mesh', load(CUBE, unreal.StaticMesh))
    director.set_editor_property('knob_mesh', load(SPHERE, unreal.StaticMesh))
    director.set_editor_property('marker_material', material)
    if normal:
        director.set_editor_property('anchor_surface_normal', unreal.Vector(*normal))
        director.set_editor_property('anchor_surface_source', source)

    world.get_world_settings().set_editor_property('default_game_mode', unreal.RACMotionPlaytestGameMode.static_class())
    if not levels.save_current_level():
        raise Refused('level', f'{MAP} did not save')
    record.update(map=MAP, saved=True, game_mode='/Script/RACMotionPlaytest.RACMotionPlaytestGameMode',
                  actors=sorted(a.get_actor_label() for a in actors.get_all_level_actors()))


def remove_map(record):
    """Take away the map a failed run created, so the next run starts from the same sandbox."""
    try:
        unreal.EditorLoadingAndSavingUtils.new_blank_map(False)
        unreal.EditorAssetLibrary.delete_asset(MAP)
    except Exception as error:  # noqa: BLE001 - recorded, and the existence check below decides
        record['cleanup_error'] = str(error)
    record['map_removed'] = not unreal.EditorAssetLibrary.does_asset_exist(MAP)


def main():
    output = Path(os.environ['RAC_MOTION_OUTPUT']).resolve()
    if output.exists():
        raise FileExistsError(f'choose a fresh output: {output.name}')
    record = {'schema': SCHEMA, 'engine': unreal.SystemLibrary.get_engine_version(), 'saved': False}
    try:
        project = sandbox()
        record['project'] = project.name
        build(project, record)
    except BaseException as failure:
        record['refusal'] = {'code': getattr(failure, 'code', type(failure).__name__), 'message': str(failure)}
        if not isinstance(failure, (Refused, mp.PackageRefused)):
            record['traceback'] = traceback.format_exc()
        if record.get('created_map'):
            remove_map(record)
    with output.open('x', encoding='utf-8') as stream:
        json.dump(record, stream, indent=1)
    unreal.log(f'RAC_MOTION_PLAYTEST_MAP_{"SAVED" if record["saved"] else "REFUSED"} {output.name}')


main()
