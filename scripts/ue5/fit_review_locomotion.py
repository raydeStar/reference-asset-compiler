"""Apply a held or moving profile to an isolated game-review import. Keep untouched copies for repeat fits."""
import json
import math
import os
import re
import sys
from pathlib import Path

import unreal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import locomotion_fit as fit  # noqa: E402


def validate(profile):
    """Reject incompatible measurements before touching an animation asset."""
    def bound(name, value, low, high):
        if type(value) not in (int, float) or not math.isfinite(value) or not low <= value <= high:
            raise ValueError(f'{name} must be a finite number from {low} to {high}')

    stance = profile['stance']
    for name, low, high in (
            ('unwind_deg', -30, 30), ('straighten_deg', -15, 15), ('pelvis_lift_cm', -5, 5),
            ('stagger_cm', -40, 40), ('width_cm', 8, 45), ('ankle_height_cm', 1, 20),
            ('toe_out_deg', -10, 30), ('sole_pitch_deg', -20, 20),
            ('wrist_out_cm', 0, 16), ('elbow_deg', 5, 33)):
        bound(name, stance[name], low, high)
    for kind in ('Walk', 'Jog'):
        bound(kind, profile['spread_cm'][kind], -6, 8)
    for side in 'lr':
        bound('palm slope', stance.get('palm_slope_' + side, .025), -.35, .35)
        for stem in ('extra_out_', 'wrist_forward_'):
            bound(stem + side, stance.get(stem + side, 0.), -5, 5)
    for curl in [stance.get('curl_deg'), *profile.get('finger_curl_deg', {}).values()]:
        if curl is None:
            continue
        if not isinstance(curl, list) or len(curl) != 3:
            raise ValueError('Finger flexion needs three joint angles')
        for value in curl:
            bound('finger angle', value, 0, 90)
    bound('run_cm_s', profile['run_cm_s'], 100, 1000)
    bound('walk_cm_s', profile['walk_cm_s'], 1, profile['run_cm_s'] / 2)


def apply(job, profile, held):
    validate(profile)
    dest = job['unreal']['dest']
    if not re.fullmatch('/Game/RAC/GameReview/[A-Za-z0-9_]+/V[0-9]+', dest):
        raise ValueError('The locomotion pass only targets versioned review folders')
    folder = dest + '/Anims/'
    prefix = job['tag'] + '_'
    if not re.fullmatch('[A-Za-z0-9_]+', prefix):
        raise ValueError('Invalid review tag')
    lib = unreal.EditorAssetLibrary
    receipt = json.loads((Path(job['paths']['unreal']) / 'import.json').read_text(encoding='utf-8'))
    if not receipt['ok'] or receipt['dest'] != dest or receipt['mesh']['path'] != job['unreal']['mesh']:
        raise ValueError('Expected a successful import of the same character')
    mesh = unreal.load_asset(job['unreal']['mesh'])

    def asset(name):
        path = folder + prefix + name
        seq = unreal.load_asset(path)
        if not seq or str(seq.get_path_name()).split('.')[0] != path:
            raise ValueError('Missing or redirected review asset ' + path)
        return seq

    def backup(name):
        original = folder + prefix + name
        path = dest + '/BeforeFit/' + prefix + name
        existing = lib.does_asset_exist(path)
        result = unreal.load_asset(path) if existing else lib.duplicate_asset(original, path)
        if not result or result.get_path_name().split('.')[0] != path:
            raise RuntimeError('Could not preserve ' + original)
        # A duplicate in the commandlet's memory vanishes at shutdown unless its package is saved.
        if not existing and not lib.save_loaded_asset(result, False):
            raise RuntimeError('Failed to save the source clip ' + path)
        return result

    idle = 'MM_Idle'
    data = dict(held=held, profile=profile, dest=dest, fbx_sha256=receipt['fbx_sha256'])
    data['idle'] = fit.standing(asset(idle), mesh, backup(idle), mesh, profile['stance'], hold=held)
    if not held:
        speeds = {}
        for kind in ('Walk', 'Jog'):
            key = 'MF_Unarmed_' + kind + '_Fwd'
            data[kind] = fit.stride(asset(key), mesh, backup(key), mesh, profile['spread_cm'][kind],
                                    profile.get('finger_curl_deg', {}).get(kind))
            speeds[kind] = data[kind]['speed']
        key = 'BS_Idle_Walk_Run'
        backup(key)
        data['blend'] = fit.blend_speeds(asset(key), speeds, profile['run_cm_s'])
    return data


if __name__ == '__main__':
    job = json.loads(Path(os.environ['RAC_GAME_REVIEW_JOB']).read_text(encoding='utf-8'))
    profile = json.loads(Path(os.environ['RAC_LOCOMOTION_PROFILE']).read_text(encoding='utf-8'))
    held = os.environ.get('RAC_LOCOMOTION_HOLD') == '1'
    target = Path(job['paths']['unreal']) / ('held.json' if held else 'locomotion.json')
    target.write_text(json.dumps(apply(job, profile, held), indent=2), encoding='utf-8')
    if not held:
        # A sibling job lets a reviewer switch between the old and new input speeds.
        job['unreal']['walk_speed'] = profile['walk_cm_s']
        target.with_name('fitted-job.json').write_text(json.dumps(job, indent=2), encoding='utf-8')
    print('LOCOMOTION_FIT Even a hero needs his feet under him.', target)
