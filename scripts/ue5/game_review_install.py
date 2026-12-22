"""Make a reviewed character the game's playable hero, or read back what is installed. Run by install_game_review.ps1.

RAC_INSTALL_MODE install | verify; RAC_INSTALL_REVIEW the folder holding import.json; RAC_INSTALL_BLUEPRINT the player
Blueprint; RAC_INSTALL_SETTINGS a JSON object of extra numbers for the player itself (melee_trace_radius);
RAC_INSTALL_OUT the receipt. Writes the player Blueprint and nothing else: the settings game_review_play.py puts on for
a session, kept."""
import json
import os
import traceback
from pathlib import Path

import unreal

OUT = Path(os.environ['RAC_INSTALL_OUT'])
MODE = os.environ['RAC_INSTALL_MODE']
BLUEPRINT = os.environ['RAC_INSTALL_BLUEPRINT']
SETTINGS = json.loads(os.environ.get('RAC_INSTALL_SETTINGS') or '{}')
IMPORT = json.loads((Path(os.environ['RAC_INSTALL_REVIEW']) / 'import.json').read_text(encoding='utf-8-sig'))
STATES = ('idle', 'combat', 'climb', 'hang', 'glide', 'hurt')


def package(asset):
    return asset.get_path_name().split('.')[0] if asset else None


def player():
    blueprint = unreal.load_asset(BLUEPRINT)
    if not blueprint:
        raise RuntimeError(f'no player Blueprint at {BLUEPRINT}')
    pawn = unreal.get_default_object(blueprint.generated_class())

    def component(name):
        kind = getattr(unreal, name, None)
        found = pawn.get_component_by_class(kind) if kind else None
        if not found:
            raise RuntimeError(f'the player has no {name}')
        return found
    return blueprint, pawn, component


def expression(face, name):
    return {str(k): round(v, 4) for k, v in face.get_editor_property(f'{name}_expression').items()}


def wanted():
    """What this review asks of the player, from its own receipt."""
    out = {'mesh': IMPORT['mesh']['path'], 'anim_class': IMPORT['anim_blueprints'][0], 'override_materials': 0,
           'settings': {k: float(v) for k, v in SETTINGS.items()},
           'slots': {f"{owner or 'character'}.{prop}": IMPORT['mapping'][source]
                     for owner, prop, source in IMPORT['player_anim_slots'] if source in IMPORT['mapping']},
           'climb': {k: float(v) for k, v in ((IMPORT.get('climb_reach') or {}).get('settings') or {}).items()}}
    glider = IMPORT.get('glider_grip') or {}
    if glider.get('flight_offset'):
        out['flight_offset'] = glider['flight_offset']
    if (IMPORT.get('coat_physics') or {}).get('solver') == 'AetherCoat':
        out['pose_mesh_after_climb'] = True      # the drape reads the wall after the climb has placed him
    return out


def state(want):
    _, pawn, component = player()
    body, face = pawn.get_editor_property('mesh'), component('AetherFaceComponent')
    offset = component('AetherGliderComponent').get_editor_property('flight_offset')
    now = {'mesh': package(body.get_editor_property('skeletal_mesh_asset')),
           'anim_class': package(body.get_editor_property('anim_class')),
           'override_materials': len([m for m in body.get_editor_property('override_materials') if m]),
           'settings': {k: pawn.get_editor_property(k) for k in want['settings']},
           'slots': {key: package((pawn if key.startswith('character.') else component(key.split('.')[0]))
                                  .get_editor_property(key.split('.')[1])) for key in want['slots']},
           'climb': {k: component('ClimbingComponent').get_editor_property(k) for k in want['climb']},
           'flight_offset': [offset.translation.x, offset.translation.y, offset.translation.z,
                             offset.rotation.x, offset.rotation.y, offset.rotation.z, offset.rotation.w],
           'pose_mesh_after_climb': component('AetherTraversalAnimComponent').get_editor_property('pose_mesh_after_climb')}
    morphs = {str(m.get_name()) for m in unreal.load_asset(now['mesh']).get_editor_property('morph_targets')}
    used = {str(face.get_editor_property(f'blink_{side}_morph')) for side in ('left', 'right')}
    for name in STATES:
        used |= set(expression(face, name))
    for shape in face.get_editor_property('viseme_morphs').values():
        used |= {str(k) for k in shape.get_editor_property('morphs').keys()}
    now['face_shapes_missing'] = sorted(used - morphs)
    return now


def install(want):
    blueprint, pawn, component = player()
    body = pawn.get_editor_property('mesh')
    path = want['anim_class']
    mesh, animation = unreal.load_asset(want['mesh']), unreal.load_class(None, f"{path}.{path.rsplit('/', 1)[-1]}_C")
    if not mesh or not animation:
        raise RuntimeError('the review is not in this game project: run its Unreal import first')
    pawn.modify()
    body.modify()
    body.set_skeletal_mesh_asset(mesh)
    body.set_editor_property('override_materials', [])
    body.set_anim_instance_class(animation)
    for key, clip in want['slots'].items():
        owner, prop = key.split('.')
        target = pawn if owner == 'character' else component(owner)
        target.modify()
        asset = unreal.load_asset(clip)
        if not asset:
            raise RuntimeError(f'missing animation {clip}')
        target.set_editor_property(prop, asset)
    if 'flight_offset' in want:
        glider, offset = component('AetherGliderComponent'), want['flight_offset']
        glider.modify()
        glider.set_editor_property('flight_offset', unreal.Transform(
            unreal.Vector(*offset[:3]), unreal.Quat(*offset[3:]).rotator(), unreal.Vector(1, 1, 1)))
    climb = component('ClimbingComponent')
    climb.modify()
    for key, value in want['climb'].items():
        climb.set_editor_property(key, value)
    traversal = component('AetherTraversalAnimComponent')
    traversal.modify()
    traversal.set_editor_property('pose_mesh_after_climb', want.get('pose_mesh_after_climb', False))
    # An empty expression table plays the component's own default; this one leaves out the shapes the face lacks.
    face, stock = component('AetherFaceComponent'), unreal.get_default_object(unreal.AetherFaceComponent)
    face.modify()
    morphs = {str(m.get_name()) for m in mesh.get_editor_property('morph_targets')}
    for name in STATES:
        if expression(face, name):
            continue
        kept = unreal.Map(unreal.Name, float)
        for key, value in stock.get_editor_property(f'{name}_expression').items():
            if str(key) in morphs:
                kept[key] = value
        face.set_editor_property(f'{name}_expression', kept)
    for key, value in want['settings'].items():
        pawn.set_editor_property(key, value)
    unreal.BlueprintEditorLibrary.compile_blueprint(blueprint)
    if not unreal.EditorAssetLibrary.save_loaded_asset(blueprint, False):
        raise RuntimeError('the player Blueprint did not save')


def differences(want, now):
    """Every requested value that did not stick, by name."""
    wrong = [k for k in ('mesh', 'anim_class', 'override_materials') if now[k] != want[k]]
    wrong += [f'slots.{k}' for k, v in want['slots'].items() if now['slots'][k] != v]
    wrong += [f'{part}.{k}' for part in ('climb', 'settings') for k, v in want[part].items()
              if abs(now[part][k] - v) > 1e-3]
    if 'flight_offset' in want and any(abs(a - b) > 1e-3 for a, b in zip(now['flight_offset'], want['flight_offset'])):
        wrong.append('flight_offset')
    if now['pose_mesh_after_climb'] != want.get('pose_mesh_after_climb', False):
        wrong.append('pose_mesh_after_climb')
    return wrong + [f'face shape {name} missing' for name in now['face_shapes_missing']]


report = {'mode': MODE, 'blueprint': BLUEPRINT, 'ok': False}
try:
    report['want'] = wanted()
    report['before'] = state(report['want'])
    if MODE == 'install':
        install(report['want'])
    report['now'] = state(report['want'])
    report['wrong'] = differences(report['want'], report['now'])
    report['ok'] = not report['wrong']
except Exception:
    report['error'] = traceback.format_exc()
OUT.write_text(json.dumps(report, indent=1), encoding='utf-8')
