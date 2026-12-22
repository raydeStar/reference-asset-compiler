"""Create a separate review mesh using the Aether Coat skeletal control and the prior fitted animation library."""
import json
import os
import re
import sys
from pathlib import Path

import unreal
sys.path.insert(0, str(Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())) / 'Tools'))
import CoatPhysics as cp  # noqa: E402


def build(job_path, out, version, momentum=None, wall_flare=None):
    if wall_flare is not None and not 0 <= wall_flare <= 1:
        raise ValueError('RAC_COAT_WALL_FLARE is between 0 and 1')
    job = json.loads(job_path.read_text(encoding='utf-8-sig'))
    ue = job['unreal']
    imp = json.loads((Path(job['paths']['unreal']) / 'import.json').read_text(encoding='utf-8-sig'))
    source = ue['dest']
    if not re.fullmatch(r'/Game/RAC/GameReview/\w+/V[0-9]+', source) or not re.fullmatch(r'V[0-9]+', version):
        raise ValueError('Requires separate versioned review folders')
    if not imp['ok'] or imp['dest'] != source or imp['mesh']['path'] != ue['mesh']:
        raise ValueError('The receipt and character disagree')
    folder = source.rsplit('/', 1)[0] + '/' + version
    tag = folder.split('/')[-2] + version
    path = folder + '/SK_' + tag
    lib = unreal.EditorAssetLibrary
    if lib.does_directory_exist(folder) or out.exists():
        raise ValueError('Choose a fresh review version')
    original = unreal.load_asset(ue['mesh'])
    if momentum:
        hull = json.loads(Path(momentum).read_text(encoding='utf-8'))
        if hull['source'] != ue['mesh'] or any(not 4 <= len(hull[k]) <= 1024 for k in ('left','right')):
            raise ValueError('Boot hulls must belong to the source review mesh')
    chains = cp.coat_chains(original)
    keys = {g+'_'+s for g in ('front','side','back') for s in 'lr'}
    if set(chains) != keys or any(len(v) != 3 for v in chains.values()):
        raise ValueError('Expected three links on each of six panels')
    mesh = lib.duplicate_asset(ue['mesh'], path)
    abp = cp._new_abp(mesh.get_editor_property('skeleton'), folder, 'ABP_' + tag + '_Drape')
    ed = cp._graph(abp)
    root = ed.list_nodes_of_class(unreal.AnimGraphNode_Root)[0]
    entry = cp._spawn(ed, 'input', -1200)
    comp = cp._spawn(ed, 'to_component', -900)
    node = ed.create_node_from_name('Animation|SkeletalControls|AetherCoat', unreal.Vector2D(-600, 0), [])
    if not node:
        raise RuntimeError('Build the Aether Coat runtime and editor modules before opening the review')
    local = cp._spawn(ed, 'to_local', -300)
    cp._link(entry, 'Pose', comp, 'LocalPose')
    if wall_flare is not None:      # 1 keeps the standing flare on a climbing wall, 0 hangs the skirt straight
        drape = node.get_editor_property('node')
        drape.set_editor_property('wall_flare', wall_flare)
        node.set_editor_property('node', drape)
    if momentum:
        # Resolve the legs before the hem tests them for clearance.
        transfer = ed.create_node_from_name('Animation|SkeletalControls|AetherMomentum',
                                            unreal.Vector2D(-755, 250), [])
        if not transfer:
            raise RuntimeError('Build the Aether Momentum animation modules first')
        inner = transfer.get_editor_property('node')
        if os.getenv('RAC_RUNNING_CUTS') == '1':
            inner.set_editor_property('running_cuts', True)
            ue['review_running_cuts'] = True
        for side in ('left', 'right'):
            inner.set_editor_property(side + '_sole', [unreal.Vector(*v) for v in hull[side]])
        transfer.set_editor_property('node', inner)
        cp._link(comp, 'ComponentPose', transfer, 'ComponentPose')
        if os.getenv('RAC_RECOVERY') == '1':
            if not ue.get('review_upper_body') or not ue.get('review_running_cuts'):
                raise ValueError('Recovery needs the fitted running review')
            breath = ed.create_node_from_name('Animation|SkeletalControls|AetherBreath',
                                              unreal.Vector2D(-605, 475), [])
            if not breath:
                raise RuntimeError('Build the Aether Breath runtime and editor modules first')
            cp._link(transfer, 'Pose', breath, 'ComponentPose')
            transfer = breath
            ue['review_recovery'] = True
            ue['review_animation_version'] = job['version']
        if os.getenv('RAC_TERRAIN_CONTACT') == '1':
            if not ue.get('review_recovery'):
                raise ValueError('Terrain needs the recovery graph')
            terrain = ed.create_node_from_name('Animation|SkeletalControls|AetherTerrain',
                                               unreal.Vector2D(-430, 700), [])
            if not terrain:
                raise RuntimeError('Build the Aether Terrain runtime and editor modules first')
            control = terrain.get_editor_property('node')
            for side in ('left', 'right'):
                control.set_editor_property(side + '_sole', [unreal.Vector(*v) for v in hull[side]])
                pairs = hull[side + '_heel']
                if len(pairs) % 2 or not 8 <= len(pairs) <= 1024:
                    raise ValueError('Use the paired heel calibration for this rig')
                control.set_editor_property(side + '_heel', [unreal.Vector4(*v) for v in pairs])
            terrain.set_editor_property('node', control)
            cp._link(transfer, 'Pose', terrain, 'ComponentPose')
            transfer = terrain
            ue['review_terrain'] = True
            ue['review_boot_samples'] = hull['boots_sha256']
        cp._link(transfer, 'Pose', node, 'ComponentPose')
        ue['review_momentum'] = True
    else:
        cp._link(comp, 'ComponentPose', node, 'ComponentPose')
    cp._link(node, 'Pose', local, 'ComponentPose')
    cp._link(local, 'Pose', root, 'Result')
    cp._finish(abp, ed)
    cp.assign_post_process(mesh, abp)
    if not lib.save_loaded_asset(mesh, False) or not lib.save_loaded_asset(abp, False):
        raise RuntimeError('Could not save coat review')
    out.mkdir(parents=True)
    imp['source_review'] = str(job_path)
    imp['coat_physics'] = dict(chains=chains, anim_blueprint=abp.get_path_name(), solver='AetherCoat')
    imp['mesh']['path'] = path
    imp['dest'] = folder
    ue.update(mesh=path, dest=folder, coat_physics={'solver':'AetherCoat'})
    if wall_flare is not None:
        ue['coat_physics']['wall_flare'] = imp['coat_physics']['wall_flare'] = wall_flare
    job.update(tag=tag, version=version)
    job['paths'].update(unreal=str(out), closeups=str(out/'closeups'))
    (out/'job.json').write_text(json.dumps(job, indent=2), encoding='utf-8')
    (out/'import.json').write_text(json.dumps(imp, indent=2), encoding='utf-8')
    print('COAT_REVIEW The tailor left the original in the wardrobe.', path)


if __name__ == '__main__':
    build(Path(os.environ['RAC_GAME_REVIEW_JOB']), Path(os.environ['RAC_COAT_OUT']),
          os.environ['RAC_COAT_VERSION'], os.environ.get('RAC_REVIEW_MOMENTUM'),
          float(os.environ['RAC_COAT_WALL_FLARE']) if os.environ.get('RAC_COAT_WALL_FLARE') else None)
