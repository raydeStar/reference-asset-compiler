"""An exported clip GLB keeps the source GLB's skeleton exactly and keys only its joints.

P04 blocker 1: Framewright refused the real interaction candidate because its clip
keyed the armature node "Rig" and its rest transforms had drifted by up to 2.3e-6
from the library's, so the rac-skeleton-v1 fingerprint differed.
"""
import struct

import pytest

from animation_fixtures import glb_bytes, leg_glb
from reference_asset_compiler.glb_rest_pose import (
    RestPoseRefused, animated_non_joints, binary_of, document_of, read_chunks, restore_rest_pose, skeleton_identity)
from reference_asset_compiler.glb_skeleton import read_skeleton
from reference_asset_compiler.skeleton_fingerprint import skeleton_fingerprint

SOURCE_REST = {'pelvis': {'translation': [0.0, 0.02, 0.0]},
               'thigh': {'rotation': [0.0, 0.0, 0.7071068, 0.7071068]},
               'calf': {'translation': [0.0, 0.014142, 0.0], 'scale': [1.0, 0.9999999, 1.0]},
               'foot': {'translation': [0.0, 0.014142, 0.0]}}
# What Blender writes back: every value a few parts in a million away, and a scale
# key on the pelvis the source leaves at its default.
DRIFTED_REST = {'pelvis': {'translation': [1e-9, 0.0200006, 0.0], 'scale': [1.0000023, 1.0, 1.0]},
                'thigh': {'rotation': [0.0, 1e-7, 0.7071059, 0.7071077]},
                'calf': {'translation': [0.0, 0.0141426, 0.0], 'scale': [1.0, 1.0000011, 1.0]},
                'foot': {'translation': [0.0, 0.014142, 2e-8]}}


def identity_binds(shift=0.0):
    return [[1.0 if r == c else 0.0 for r in range(4) for c in range(4)][:12] + [0.0, -0.01 * i + shift, 0.0, 1.0]
            for i in range(4)]


def write(path, data):
    path.write_bytes(data)
    return path


def test_a_drifted_export_gets_the_source_rest_pose_and_bind_matrices_back_exactly(tmp_path):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    exported = write(tmp_path / 'animated.glb', leg_glb(DRIFTED_REST, identity_binds(2.5e-6)))
    before = read_chunks(exported)
    assert skeleton_fingerprint(read_skeleton(exported)) != skeleton_fingerprint(read_skeleton(source))

    report = restore_rest_pose(exported, source)

    assert report['restored_joints'] == 4 and report['inverse_bind_matrices_copied'] is True
    assert report['drift_before']['scale'] == pytest.approx(2.3e-6, rel=0.01)
    assert report['worst_joint_before']['scale'] == 'pelvis'
    assert report['identity']['equal'] is True and report['identity']['problems'] == []
    # The joint nodes now hold the source's values, and a key the source leaves at its
    # default is gone rather than set to one.
    nodes = {n['name']: n for n in document_of(read_chunks(exported))['nodes']}
    source_nodes = {n['name']: n for n in document_of(read_chunks(source))['nodes']}
    for name in SOURCE_REST:
        assert {k: nodes[name].get(k) for k in ('translation', 'rotation', 'scale')} == \
               {k: source_nodes[name].get(k) for k in ('translation', 'rotation', 'scale')}
    assert 'scale' not in nodes['pelvis']
    assert read_skeleton(exported) == read_skeleton(source)
    assert skeleton_fingerprint(read_skeleton(exported)) == skeleton_fingerprint(read_skeleton(source))
    # Only the inverse bind matrices changed in the binary chunk; the animation did not.
    old, new = binary_of(before), binary_of(read_chunks(exported))
    assert len(old) == len(new) and old[256:] == new[256:] and new[:256] == binary_of(read_chunks(source))[:256]


def test_restoring_an_already_exact_export_changes_no_value(tmp_path):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    exported = write(tmp_path / 'animated.glb', leg_glb(SOURCE_REST, identity_binds()))
    report = restore_rest_pose(exported, source)
    assert report['restored_joints'] == 0 and report['identity']['equal'] is True
    assert binary_of(read_chunks(exported)) == binary_of(read_chunks(source))


@pytest.mark.parametrize('change, message', [
    (lambda rest, binds: rest['calf'].update(translation=[0.0, 0.0151, 0.0]), 'translation of calf'),
    (lambda rest, binds: rest['thigh'].update(rotation=[0.0, 0.0, 0.70, 0.714]), 'rotation of thigh'),
    (lambda rest, binds: rest['foot'].update(scale=[1.001, 1.0, 1.0]), 'scale of foot'),
    (lambda rest, binds: binds[2].__setitem__(13, 0.5), 'inverse bind of calf'),
])
def test_a_real_skeleton_change_is_refused_and_the_file_is_left_alone(tmp_path, change, message):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    rest = {k: dict(v) for k, v in DRIFTED_REST.items()}
    binds = identity_binds()
    change(rest, binds)
    exported = write(tmp_path / 'animated.glb', leg_glb(rest, binds))
    original = exported.read_bytes()
    with pytest.raises(RestPoseRefused, match=message):
        restore_rest_pose(exported, source)
    assert exported.read_bytes() == original


def renamed(data, old, new):
    chunks = read_chunks_bytes(data)
    document = document_of(chunks)
    for node in document['nodes']:
        if node.get('name') == old:
            node['name'] = new
    return glb_bytes(document, binary_of(chunks))


def reparented(data):
    chunks = read_chunks_bytes(data)
    document = document_of(chunks)
    document['nodes'][1]['children'] = []
    document['nodes'][0]['children'] = [1, 2]
    return glb_bytes(document, binary_of(chunks))


def read_chunks_bytes(data):
    from reference_asset_compiler.glb_rest_pose import parse_chunks
    return parse_chunks(data)


@pytest.mark.parametrize('edit, message', [
    (lambda data: renamed(data, 'calf', 'shin'), 'not the source skin'),
    (reparented, 'hangs from'),
])
def test_another_skeleton_is_refused_rather_than_relabelled(tmp_path, edit, message):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    exported = write(tmp_path / 'animated.glb', edit(leg_glb(DRIFTED_REST, identity_binds())))
    original = exported.read_bytes()
    with pytest.raises(RestPoseRefused, match=message):
        restore_rest_pose(exported, source)
    assert exported.read_bytes() == original


def test_a_clip_that_keys_the_armature_node_is_not_the_source_skeleton(tmp_path):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    exported = write(tmp_path / 'animated.glb', leg_glb(SOURCE_REST, identity_binds(), extra_targets=('Rig',)))
    assert animated_non_joints(document_of(read_chunks(exported))) == ['Rig']
    identity = skeleton_identity(exported, source)
    assert identity['equal'] is False and identity['animated_non_joints'] == ['Rig']
    assert identity['problems'] == ['animation moves nodes that are not joints, starting with Rig']
    # The skeleton itself is still the source's: only the channel is wrong.
    assert identity['fingerprint'] == identity['source_fingerprint']


def test_identity_names_a_reparented_joint(tmp_path):
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    exported = write(tmp_path / 'animated.glb', reparented(leg_glb(SOURCE_REST, identity_binds())))
    identity = skeleton_identity(exported, source)
    assert identity['equal'] is False
    assert identity['problems'][0] == 'joint parents differ'


def test_identity_sees_drift_the_fingerprint_rounds_away(tmp_path):
    # 2e-7 is below the fingerprint's 1e-6 quantum, so only an exact comparison sees it.
    source = write(tmp_path / 'library.glb', leg_glb(SOURCE_REST, identity_binds()))
    rest = {k: dict(v) for k, v in SOURCE_REST.items()}
    rest['foot'] = {'translation': [0.0, 0.0141422, 0.0]}
    exported = write(tmp_path / 'animated.glb', leg_glb(rest, identity_binds()))
    identity = skeleton_identity(exported, source)
    assert identity['fingerprint'] == identity['source_fingerprint']
    assert identity['equal'] is False and identity['problems'] == ['rest transforms differ at 1 joints, starting with foot']
    exported.write_bytes(leg_glb(SOURCE_REST, identity_binds(1e-7)))
    assert skeleton_identity(exported, source)['problems'] == ['inverse bind matrices differ']


def test_a_truncated_container_is_refused():
    from reference_asset_compiler.glb_rest_pose import parse_chunks
    data = leg_glb()
    with pytest.raises(ValueError, match='complete GLB'):
        parse_chunks(data[:-4])
    with pytest.raises(ValueError, match='JSON chunk'):
        parse_chunks(struct.pack('<III', 0x46546C67, 2, 20) + struct.pack('<II', 0, 0x004E4942))
