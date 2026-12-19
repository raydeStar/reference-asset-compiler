"""framewright.motion-package/1: the manifest, the files, staging, reimport and the event firing rule."""
import copy
import json
from fractions import Fraction
from pathlib import Path

import pytest

from reference_asset_compiler import motion_package as mp

ROOT = Path(__file__).resolve().parents[1]
BONES = ['root', 'DEF-hips', 'DEF-upper_arm.L', 'DEF-forearm.L', 'DEF-hand.L']
PARENTS = [-1, 0, 1, 2, 3]
REST = {'root': [0, 0, 0, 0, 0, 0, 1], 'DEF-hips': [0, -5.01, 91.67, 0, 0, 0, 1],
        'DEF-upper_arm.L': [15.2, 0, 50.1, 0, 0, 0.7071068, 0.7071068],
        'DEF-forearm.L': [0, 28.4, 0, 0, 0, 0, 1],
        'DEF-hand.L': [0, 30.3, 0, 0, 0, 0, 1]}
COMPONENT = mp.rest_component_cm(BONES, PARENTS, REST)
CHAIN = ['DEF-upper_arm.L', 'DEF-forearm.L', 'DEF-hand.L']


def put(root, relative, data):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode('utf-8'))
    return {'path': relative, 'sha256': mp.file_sha256(path), 'bytes': path.stat().st_size}


def package(root, **changes):
    """A small, valid package: three bones, one in-place reach with a held contact and its curve."""
    skeleton = {'schema': mp.SKELETON_SCHEMA, 'bones': BONES, 'parents': PARENTS, 'units': 'cm', 'rotation': 'xyzw',
                'up_axis': 'Z', 'armature_transform': [0, 0, 0, 0, 0, 0, 1], 'rest_local': REST}
    rest = {'schema': mp.REST_SCHEMA, 'bones': BONES, 'rest_local': REST, 'component_cm': COMPONENT}
    curve = {'schema': mp.CURVE_SCHEMA, 'name': 'HandIKAlpha', 'clip_id': 'reach',
             'fps': {'numerator': 10, 'denominator': 1}, 'values': [0, 0, 0.5, 1, 1, 1, 1, 0.5, 0, 0, 0]}
    manifest = {
        'schema': mp.SCHEMA, 'package_id': 'fixture-a', 'created': '2026-12-18T07:00:00Z',
        'producer': {'name': 'reference-asset-compiler', 'version': '0.5.0'},
        'formats': {k: dict(v) for k, v in mp.FORMATS.items()},
        'rig': {'skeleton_profile': 'fixture-arm', 'bone_count': len(BONES),
                'hierarchy_sha256': mp.hierarchy_sha256(BONES, PARENTS),
                'rest_pose_sha256': mp.rest_pose_sha256(REST, BONES),
                'files': {'skeleton': put(root, 'rig/skeleton.json', skeleton),
                          'rest_pose': put(root, 'rig/rest-pose.json', rest),
                          'fbx': put(root, 'rig/rig.fbx', b'rest rig')}},
        'clips': [{
            'id': 'reach', 'name': 'Reach', 'revision': 1, 'frames': 11,
            'fps': {'numerator': 10, 'denominator': 1}, 'duration_s': 1.0, 'root_motion': 'in_place',
            'root_travel_cm': [0, 0, 0],
            'files': {'fbx': put(root, 'clips/reach.fbx', b'reach fbx'), 'glb': put(root, 'clips/reach.glb', b'glb')},
            'events': [
                {'name': 'grip', 'kind': 'contact_open', 'time': {'numerator': 1, 'denominator': 4},
                 'frame': 2.5, 'time_s': 0.25},
                {'name': 'knock', 'kind': 'audio', 'time': {'numerator': 1, 'denominator': 2}, 'frame': 5.0,
                 'time_s': 0.5},
                {'name': 'release', 'kind': 'contact_close', 'time': {'numerator': 3, 'denominator': 4},
                 'frame': 7.5, 'time_s': 0.75}],
            'contacts': [{'effector': 'left_palm', 'anchor_id': 'door.handle', 'opens_event': 'grip',
                          'closes_event': 'release', 'opens_frame': 2.5, 'closes_frame': 7.5,
                          'chain': list(CHAIN), 'effector_offset_cm': [-0.02, -6.08, 0.26],
                          'anchor_cm': [14.2, 54.3, 127.59], 'weight_curve': 'HandIKAlpha'}],
            'curves': [{'name': 'HandIKAlpha', **put(root, 'curves/reach-HandIKAlpha.json', curve)}]}],
        'receipts': [put(root, 'receipts/build.json', {'schema': 'fixture-receipt'})],
        'license': {'id': 'CC0-1.0', 'evidence': put(root, 'license/License.txt', b'CC0 1.0 Universal')}}
    for key, value in changes.items():
        manifest[key] = value
    (root / mp.MANIFEST).write_text(json.dumps(manifest), encoding='utf-8')
    return manifest


def rewrite(root, manifest):
    (root / mp.MANIFEST).write_text(json.dumps(manifest), encoding='utf-8')


def test_a_well_formed_package_verifies_and_matches_the_published_schema(tmp_path):
    jsonschema = pytest.importorskip('jsonschema')
    manifest = package(tmp_path)
    assert mp.verify_package(tmp_path) == manifest
    schema = json.loads((ROOT / 'schemas/motion-package.schema.json').read_text(encoding='utf-8'))
    jsonschema.validate(manifest, schema)
    assert set(schema['properties']) == mp.TOP_FIELDS == set(schema['required'])
    assert set(schema['$defs']['clip']['properties']) == mp.CLIP_FIELDS
    assert set(schema['$defs']['event']['properties']) == mp.EVENT_FIELDS
    assert set(schema['$defs']['contact']['properties']) == mp.CONTACT_FIELDS
    assert set(schema['properties']['rig']['properties']) == mp.RIG_FIELDS
    assert schema['$defs']['event']['properties']['kind']['enum'] == list(mp.EVENT_KINDS)
    assert set(schema['properties']['license']['properties']['id']['enum']) == mp.OPEN_DATA
    for bad in ({'schema': 'framewright.motion-package/2'}, {'clips': []}, {'extra': 1}):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(dict(manifest, **bad), schema)


def test_the_licence_allowlist_is_the_workflow_allowlist():
    from reference_asset_compiler.animation_workflow import OPEN_DATA
    assert mp.OPEN_DATA == OPEN_DATA


def edit(path, value):
    def change(manifest):
        target = manifest
        for key in path[:-1]:
            target = target[key]
        if value is DELETE:
            del target[path[-1]]
        else:
            target[path[-1]] = value
    return change


DELETE = object()
CLIP = ('clips', 0)


@pytest.mark.parametrize('change, code, words', [
    (edit(('schema',), 'framewright.motion-package/2'), 'schema', 'unsupported manifest'),
    (edit(('surprise',), 1), 'shape', 'unknown fields: surprise'),
    (edit(('license',), DELETE), 'shape', 'missing: license'),
    (edit(('producer', 'name'), 'C:\\Users\\someone\\rac'), 'private', 'looks like a local path'),
    (edit(('producer', 'version'), '/home/someone/rac'), 'private', 'looks like a local path'),
    (edit((*CLIP, 'files', 'fbx', 'path'), '/clips/reach.fbx'), 'path.absolute', 'not package-relative'),
    (edit((*CLIP, 'files', 'fbx', 'path'), 'C:clips/reach.fbx'), 'path.absolute', 'not package-relative'),
    (edit((*CLIP, 'files', 'fbx', 'path'), 'clips\\reach.fbx'), 'path.absolute', 'not package-relative'),
    (edit((*CLIP, 'files', 'fbx', 'path'), 'clips/../../outside.fbx'), 'path.escape', '".."'),
    (edit((*CLIP, 'files', 'fbx', 'path'), 'clips/./reach.fbx'), 'path.escape', '"."'),
    (edit((*CLIP, 'files', 'fbx', 'path'), 'rig/reach.fbx'), 'path', 'must lie under clips/'),
    (edit((*CLIP, 'files', 'glb', 'path'), 'clips/reach.fbx'), 'shape', 'must be a .glb file'),
    (edit((*CLIP, 'files', 'fbx', 'sha256'), 'ABC'), 'shape', 'hexadecimal'),
    (edit((*CLIP, 'files', 'fbx', 'bytes'), -1), 'shape', 'non-negative'),
    (edit(('formats', 'fbx', 'length_unit'), 'm'), 'units', 'formats.fbx'),
    (edit(('formats', 'glb', 'up_axis'), 'Z'), 'units', 'formats.glb'),
    (edit((*CLIP, 'fps'), {'numerator': 0, 'denominator': 1}), 'shape', 'fps.numerator'),
    (edit((*CLIP, 'duration_s'), 1.1), 'clip.duration', '(frames - 1) / fps'),
    (edit((*CLIP, 'root_motion'), 'sometimes'), 'clip.root_motion', 'one of'),
    (edit((*CLIP, 'root_travel_cm'), [0, 12.5, 0]), 'clip.root_motion', 'in_place but its root travels'),
    (edit((*CLIP, 'events', 0, 'kind'), 'haptic'), 'event.kind', 'one of'),
    (edit((*CLIP, 'events', 1, 'time'), {'numerator': 3, 'denominator': 2}), 'event.range', 'after the clip ends'),
    (edit((*CLIP, 'events', 1, 'frame'), 6), 'event.frame', 'time x fps'),
    (edit((*CLIP, 'events', 1, 'time_s'), 0.5000001), 'event.time', 'exact time'),
    (edit((*CLIP, 'events', 1, 'name'), 'grip'), 'event.name', 'declared twice'),
    (edit((*CLIP, 'events', 0, 'kind'), 'gameplay'), 'contact.event', 'contact_open'),
    (edit((*CLIP, 'contacts'), []), 'contact.event', 'contact events without a contact'),
    (edit((*CLIP, 'contacts', 0, 'closes_event'), 'knock'), 'contact.event', 'contact_close'),
    (edit((*CLIP, 'contacts', 0, 'closes_frame'), 7.0), 'contact.frame', 'disagree'),
    (edit((*CLIP, 'contacts', 0, 'chain'), CHAIN[:2]), 'contact.chain', 'three distinct bones'),
    (edit((*CLIP, 'contacts', 0, 'chain'), [CHAIN[0], CHAIN[0], CHAIN[2]]), 'contact.chain', 'three distinct'),
    (edit((*CLIP, 'contacts', 0, 'anchor_cm'), [14.2, 54.3]), 'shape', 'anchor_cm'),
    (edit((*CLIP, 'contacts', 0, 'effector_offset_cm'), [0, float('nan'), 0]), 'shape', 'effector_offset_cm'),
    (edit((*CLIP, 'contacts', 0, 'weight_curve'), 'LeftHandIKAlpha'), 'contact.curve', 'weight_curve'),
    (edit(('license', 'id'), 'CC-BY-NC-4.0'), 'license', 'not admitted'),
    (edit(('receipts',), []), 'shape', 'receipts'),
    (edit((*CLIP, 'id'), 'Reach Clip'), 'clip.id', 'slug'),
    (edit((*CLIP, 'revision'), 0), 'shape', 'revision'),
])
def test_a_malformed_manifest_is_refused_with_a_named_rule(tmp_path, change, code, words):
    manifest = package(tmp_path)
    change(manifest)
    with pytest.raises(mp.PackageRefused) as refused:
        mp.validate_manifest(manifest)
    assert refused.value.code == code and words in str(refused.value)


def test_two_clips_may_not_share_an_id_or_a_name(tmp_path):
    manifest = package(tmp_path)
    manifest['clips'].append(copy.deepcopy(manifest['clips'][0]))
    with pytest.raises(mp.PackageRefused, match='clip.duplicate'):
        mp.validate_manifest(manifest)


def test_an_event_on_a_rate_with_a_denominator_is_checked_exactly(tmp_path):
    manifest = package(tmp_path)
    clip = manifest['clips'][0]
    clip['fps'] = {'numerator': 30000, 'denominator': 1001}
    clip['frames'] = 31
    clip['duration_s'] = float(30 / Fraction(30000, 1001))
    for event in clip['events']:
        event['frame'] = float(Fraction(event['time']['numerator'], event['time']['denominator']) * Fraction(30000, 1001))
    for contact in clip['contacts']:
        contact['opens_frame'], contact['closes_frame'] = clip['events'][0]['frame'], clip['events'][2]['frame']
    mp.validate_manifest(manifest)


@pytest.mark.parametrize('tamper, code', [
    (lambda root: (root / 'clips/reach.fbx').unlink(), 'file.missing'),
    (lambda root: (root / 'clips/reach.fbx').write_bytes(b'reach fbx!'), 'file.size'),
    (lambda root: (root / 'clips/reach.fbx').write_bytes(b'reach FBX'), 'file.hash'),
    (lambda root: (root / mp.MANIFEST).unlink(), 'file.missing'),
])
def test_a_missing_resized_or_changed_file_is_refused(tmp_path, tamper, code):
    package(tmp_path)
    tamper(tmp_path)
    with pytest.raises(mp.PackageRefused) as refused:
        mp.verify_package(tmp_path)
    assert refused.value.code == code


def rebind(root, manifest, key, relative, value):
    manifest['rig']['files'][key] = put(root, relative, value)
    rewrite(root, manifest)


def test_the_skeleton_rest_pose_and_curves_must_be_what_the_rig_identity_says(tmp_path):
    manifest = package(tmp_path)
    skeleton = json.loads((tmp_path / 'rig/skeleton.json').read_text())
    # A reparented bone: the file is bound by hash, but the rig identity no longer describes it.
    rebind(tmp_path, manifest, 'skeleton', 'rig/skeleton.json', dict(skeleton, parents=[-1, 0, 1, 2, 2]))
    with pytest.raises(mp.PackageRefused, match='hierarchy_sha256 does not describe'):
        mp.verify_package(tmp_path)
    manifest = package(tmp_path)
    moved = dict(REST, **{'DEF-hand.L': [73.99, -1.53, 52.41, 0, 0, 0.7071068, 0.7071068]})
    rest = json.loads((tmp_path / 'rig/rest-pose.json').read_text())
    rebind(tmp_path, manifest, 'rest_pose', 'rig/rest-pose.json', dict(rest, rest_local=moved))
    with pytest.raises(mp.PackageRefused, match='rest_pose_sha256 does not describe'):
        mp.verify_package(tmp_path)
    manifest = package(tmp_path)
    rebind(tmp_path, manifest, 'skeleton', 'rig/skeleton.json', dict(skeleton, units='m'))
    with pytest.raises(mp.PackageRefused, match='centimetres'):
        mp.verify_package(tmp_path)
    manifest = package(tmp_path)
    curve = json.loads((tmp_path / 'curves/reach-HandIKAlpha.json').read_text())
    manifest['clips'][0]['curves'][0].update(put(tmp_path, 'curves/reach-HandIKAlpha.json',
                                                 dict(curve, values=curve['values'][:-1])))
    rewrite(tmp_path, manifest)
    with pytest.raises(mp.PackageRefused, match='one value per frame'):
        mp.verify_package(tmp_path)
    # The component positions the consumer checks Unreal's reference pose against follow from the rest transforms.
    manifest = package(tmp_path)
    rest = json.loads((tmp_path / 'rig/rest-pose.json').read_text())
    moved = dict(COMPONENT, **{'DEF-hand.L': [p + 0.05 for p in COMPONENT['DEF-hand.L']]})
    rebind(tmp_path, manifest, 'rest_pose', 'rig/rest-pose.json', dict(rest, component_cm=moved))
    with pytest.raises(mp.PackageRefused, match='not where the local rest transforms put it'):
        mp.verify_package(tmp_path)


def test_a_contact_chain_must_be_one_limb_of_the_rig(tmp_path):
    manifest = package(tmp_path)
    manifest['clips'][0]['contacts'][0]['chain'] = ['DEF-upper_arm.L', 'DEF-forearm.L', 'DEF-hand.R']
    rewrite(tmp_path, manifest)
    with pytest.raises(mp.PackageRefused, match='names bones the rig does not have'):
        mp.verify_package(tmp_path)
    manifest['clips'][0]['contacts'][0]['chain'] = ['DEF-hips', 'DEF-forearm.L', 'DEF-hand.L']
    rewrite(tmp_path, manifest)
    with pytest.raises(mp.PackageRefused, match='not one parent-to-child limb'):
        mp.verify_package(tmp_path)


def test_the_file_resolver_refuses_a_path_outside_the_package_by_itself(tmp_path):
    root = tmp_path / 'package'
    root.mkdir()
    assert mp._resolve(root.resolve(), 'clips/a.fbx') == (root / 'clips' / 'a.fbx').resolve()
    for escaping in ('../outside.fbx', 'clips/../../outside.fbx'):
        with pytest.raises(mp.PackageRefused) as refused:
            mp._resolve(root.resolve(), escaping)
        assert refused.value.code == 'path.escape'


def test_bone_names_map_to_unreal_explicitly_and_the_hierarchy_is_checked():
    assert mp.unreal_bone_names(BONES) == {'root': 'root', 'DEF-hips': 'DEF-hips', 'DEF-upper_arm.L': 'DEF-upper_arm_L',
                                           'DEF-forearm.L': 'DEF-forearm_L', 'DEF-hand.L': 'DEF-hand_L'}
    engine = ['root', 'DEF-hips', 'DEF-upper_arm_L', 'DEF-forearm_L', 'DEF-hand_L']
    assert mp.check_engine_skeleton(BONES, PARENTS, engine, [-1, 0, 1, 2, 3])['DEF-hand.L'] == 'DEF-hand_L'
    with pytest.raises(mp.PackageRefused, match='engine hierarchy differs at'):
        mp.check_engine_skeleton(BONES, PARENTS, engine, [-1, 0, 1, 2, 2])
    with pytest.raises(mp.PackageRefused, match=r"missing \['DEF-hand_L'\]"):
        mp.check_engine_skeleton(BONES, PARENTS, engine[:4] + ['DEF-hand.L'], [-1, 0, 1, 2, 3])
    with pytest.raises(mp.PackageRefused, match='collide after Unreal renaming'):
        mp.unreal_bone_names(['hand.L', 'hand_L'])
    with pytest.raises(mp.PackageRefused, match='does not map'):
        mp.unreal_bone_names(['hand|L'])


def test_staging_copies_only_the_bound_files_and_verifies_the_copy(tmp_path):
    source = tmp_path / 'package'
    manifest = package(source)
    (source / 'notes.txt').write_text('not part of the package')
    staged, staged_manifest = mp.stage_package(source, tmp_path / 'staging')
    assert staged_manifest == manifest and staged.parent == tmp_path / 'staging'
    files = sorted(p.relative_to(staged).as_posix() for p in staged.rglob('*') if p.is_file())
    assert files == sorted([mp.MANIFEST] + [b['path'] for b in mp.bindings(manifest)])
    assert mp.verify_package(staged) == manifest


def test_a_refused_package_leaves_no_staging_behind(tmp_path):
    source = tmp_path / 'package'
    package(source)
    (source / 'clips/reach.glb').write_bytes(b'GLB')
    with pytest.raises(mp.PackageRefused, match='file.hash'):
        mp.stage_package(source, tmp_path / 'staging')
    assert not (tmp_path / 'staging').exists() or list((tmp_path / 'staging').iterdir()) == []


def imported(manifest):
    plan = mp.plan_import(manifest, mp.empty_registry())
    return mp.record_import(mp.empty_registry(), manifest, plan, {c['id']: f'/Game/{c["id"]}' for c in manifest['clips']},
                            '/Game/Rig')


def test_reimport_skips_identical_clips_and_imports_a_changed_one_beside_the_old(tmp_path):
    manifest = package(tmp_path)
    plan = mp.plan_import(manifest, mp.empty_registry())
    assert plan['rig'] == 'establish' and [s['action'] for s in plan['clips']] == ['new']
    registry = imported(manifest)
    again = mp.plan_import(manifest, registry)
    assert again['rig'] == 'same' and again['clips'][0]['action'] == 'skip'
    changed = copy.deepcopy(manifest)
    changed['clips'][0]['files']['fbx']['sha256'] = 'f' * 64
    changed['clips'][0]['revision'] = 2
    plan = mp.plan_import(changed, registry)
    assert plan['clips'][0]['action'] == 'candidate' and plan['clips'][0]['revision'] == 2
    after = mp.record_import(registry, changed, plan, {'reach': '/Game/reach_r2'}, None)
    assert [r['revision'] for r in after['clips']['reach']['revisions']] == [1, 2]
    assert after['clips']['reach']['revisions'][0] == registry['clips']['reach']['revisions'][0]
    # A changed event is a changed clip too, even when every file is the same.
    retimed = copy.deepcopy(manifest)
    retimed['clips'][0]['events'][1]['time'] = {'numerator': 3, 'denominator': 5}
    retimed['clips'][0]['revision'] = 2
    assert mp.plan_import(retimed, registry)['clips'][0]['action'] == 'candidate'
    # So is a moved anchor: where the clip meets the world is part of what it is.
    moved = copy.deepcopy(manifest)
    moved['clips'][0]['contacts'][0]['anchor_cm'] = [14.2, 60.0, 127.59]
    moved['clips'][0]['revision'] = 2
    assert mp.plan_import(moved, registry)['clips'][0]['action'] == 'candidate'


@pytest.mark.parametrize('change, code', [
    (lambda m: m['clips'][0]['files']['fbx'].update(sha256='f' * 64), 'reimport.revision'),
    (lambda m: m['rig'].update(rest_pose_sha256='e' * 64), 'reimport.rig'),
    (lambda m: m['rig'].update(hierarchy_sha256='e' * 64), 'reimport.rig'),
    (lambda m: m['clips'][0].update(id='reach-two'), 'reimport.name'),
    (lambda m: m['clips'][0].update(name='ReachOut'), 'reimport.name'),
])
def test_an_unrelated_replacement_is_refused_whole(tmp_path, change, code):
    manifest = package(tmp_path)
    registry = imported(manifest)
    other = copy.deepcopy(manifest)
    change(other)
    with pytest.raises(mp.PackageRefused) as refused:
        mp.plan_import(other, registry)
    assert refused.value.code == code


EVENTS = [{'name': 'grip', 'time': {'numerator': 5, 'denominator': 8}},
          {'name': 'knock', 'time': {'numerator': 7, 'denominator': 8}},
          {'name': 'release', 'time': {'numerator': 11, 'denominator': 8}}]


@pytest.mark.parametrize('time, hz, tick', [
    (Fraction(1, 5), 30, 6), (Fraction(1, 5), 60, 12), (Fraction(1, 5), 120, 24),  # exact ticks fire on that tick
    (Fraction(9, 10), 30, 27), (Fraction(9, 10), 60, 54), (Fraction(9, 10), 120, 108),
    (Fraction(5, 8), 30, 19), (Fraction(5, 8), 60, 38), (Fraction(5, 8), 120, 75),
    (Fraction(0), 30, 0), (Fraction(2), 30, 60),
])
def test_an_event_fires_on_the_first_tick_at_or_after_its_exact_time(time, hz, tick):
    assert mp.fire_tick(time, hz) == tick
    assert mp.fire_tick(time, hz, start_tick=1000) == 1000 + tick


def test_the_float32_time_unreal_stored_is_why_the_rule_takes_exact_time():
    import struct
    stored = Fraction(struct.unpack('<f', struct.pack('<f', 0.2))[0])
    # G01: Roll_RM takeoff at 0.2 s reached Unreal as 0.200000003 and fired one tick late.
    assert [mp.fire_tick(stored, hz) for hz in (30, 60, 120)] == [7, 13, 25]
    assert [mp.fire_tick(Fraction(1, 5), hz) for hz in (30, 60, 120)] == [6, 12, 24]
    with pytest.raises(ValueError):
        mp.fire_tick(0.2, 30)


@pytest.mark.parametrize('hz', [30, 60, 120])
def test_each_event_fires_once_and_a_cancellation_releases_the_contact_once(hz):
    full = mp.dispatch(EVENTS, hz, Fraction(2), start_tick=7, contact=('grip', 'release'))
    assert [f['name'] for f in full['fired']] == ['grip', 'knock', 'release']
    assert full['contact_released'] == [{'by': 'release', 'tick': mp.fire_tick(Fraction(11, 8), hz, 7)}]
    before = mp.dispatch(EVENTS, hz, Fraction(2), start_tick=7, cancel_at=Fraction(1, 2), contact=('grip', 'release'))
    assert before['fired'] == [] and before['contact_released'] == []
    during = mp.dispatch(EVENTS, hz, Fraction(2), start_tick=7, cancel_at=Fraction(1), contact=('grip', 'release'))
    assert [f['name'] for f in during['fired']] == ['grip', 'knock']
    assert during['contact_released'] == [{'by': 'cancel', 'tick': 7 + hz}]
    after = mp.dispatch(EVENTS, hz, Fraction(2), start_tick=7, cancel_at=Fraction(8, 5), contact=('grip', 'release'))
    assert [f['name'] for f in after['fired']] == ['grip', 'knock', 'release']
    assert [r['by'] for r in after['contact_released']] == ['release']
    # A cancellation on the very tick of an event wins: the event does not fire.
    same = mp.dispatch(EVENTS, hz, Fraction(2), cancel_at=Fraction(5, 8), contact=('grip', 'release'))
    assert same['fired'] == [] and same['contact_released'] == []
    # A closing event whose contact never opened releases nothing.
    unopened = mp.dispatch(EVENTS[1:], hz, Fraction(2), contact=('grip', 'release'))
    assert [f['name'] for f in unopened['fired']] == ['knock', 'release'] and unopened['contact_released'] == []
    # A cancellation after the clip ended cancels nothing.
    late = mp.dispatch(EVENTS, hz, Fraction(2), cancel_at=Fraction(3), contact=('grip', 'release'))
    assert late['cancel_tick'] is None and [r['by'] for r in late['contact_released']] == ['release']


def test_the_engine_reference_pose_must_be_the_package_rest_within_a_millimetre():
    mapping = mp.unreal_bone_names(BONES)
    engine = {mapping[b]: list(COMPONENT[b]) for b in BONES}
    report = mp.compare_reference_pose(mapping, engine, COMPONENT)
    assert report['reference_pose_worst_mm'] == 0.0 and report['tolerance_mm'] == 1.0
    near = copy.deepcopy(engine)
    near['DEF-hand_L'][0] += 0.09
    assert mp.compare_reference_pose(mapping, near, COMPONENT)['reference_pose_worst_bone'] == 'DEF-hand_L'
    # G01: a clip frame taken as the reference pose put the hand 699 mm from the rest.
    far = copy.deepcopy(engine)
    far['DEF-hand_L'][2] -= 0.11
    with pytest.raises(mp.PackageRefused, match='DEF-hand_L') as refused:
        mp.compare_reference_pose(mapping, far, COMPONENT)
    assert refused.value.code == 'rig.rest'
    missing = {k: v for k, v in engine.items() if k != 'DEF-forearm_L'}
    with pytest.raises(mp.PackageRefused, match='DEF-forearm_L'):
        mp.compare_reference_pose(mapping, missing, COMPONENT)


def engine_events(manifest):
    clip = manifest['clips'][0]
    return [{'name': e['name'], 'kind': e['kind'], 'time': dict(e['time']), 'clip_id': clip['id'],
             'revision': clip['revision'], 'engine_trigger_s': float(mp.event_time(e))} for e in clip['events']]


@pytest.mark.parametrize('tamper, words', [
    (lambda ev: ev.pop(), 'events'),
    (lambda ev: ev.append(dict(ev[0])), 'events'),
    (lambda ev: ev[0]['time'].update(numerator=26, denominator=100), 'exact time'),
    (lambda ev: ev[1].update(kind='fx'), 'exact time or kind'),
    (lambda ev: ev[2].update(revision=2), 'another clip revision'),
    (lambda ev: ev[2].update(clip_id='other'), 'another clip revision'),
    (lambda ev: ev[1].update(engine_trigger_s=0.5001), 'sits at'),
])
def test_the_engine_must_store_every_event_once_with_its_exact_time_and_kind(tmp_path, tamper, words):
    manifest = package(tmp_path)
    clip = manifest['clips'][0]
    mp.compare_engine_events(clip, engine_events(manifest))
    # The float32 time an engine stores is within the trigger tolerance and accepted.
    import struct
    stored = engine_events(manifest)
    for event in stored:
        event['engine_trigger_s'] = struct.unpack('<f', struct.pack('<f', event['engine_trigger_s']))[0]
    mp.compare_engine_events(clip, stored)
    events = engine_events(manifest)
    tamper(events)
    with pytest.raises(mp.PackageRefused, match=words) as refused:
        mp.compare_engine_events(clip, events)
    assert refused.value.code == 'clip.events'


def test_an_engine_counts_frame_intervals_and_must_agree_on_length(tmp_path):
    clip = package(tmp_path)['clips'][0]
    mp.compare_engine_frames(clip, 10, 1.0)
    for intervals, length, code in ((11, 1.0, 'clip.frames'), (14, 1.0, 'clip.frames'), (10, 1.001, 'clip.duration')):
        with pytest.raises(mp.PackageRefused) as refused:
            mp.compare_engine_frames(clip, intervals, length)
        assert refused.value.code == code
