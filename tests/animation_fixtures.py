"""Shared animation-workflow fixtures: a bent two-link leg packet and its bound recipe."""
import json
import struct

from reference_asset_compiler.animation_workflow import NATIVE_PRODUCER, SCHEMA, binding

LEG = ['pelvis', 'thigh', 'calf', 'foot']


def glb_bytes(document, binary=b''):
    """A GLB container: the JSON chunk, then a BIN chunk when there are bytes for one."""
    text = json.dumps(document, separators=(',', ':')).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    binary += b'\0' * (-len(binary) % 4)
    chunks = struct.pack('<II', len(text), 0x4E4F534A) + text
    if binary:
        chunks += struct.pack('<II', len(binary), 0x004E4942) + binary
    return struct.pack('<III', 0x46546C67, 2, 12 + len(chunks)) + chunks


def leg_glb(rest=None, inverse_binds=None, animate=('thigh',), extra_targets=()):
    """The leg as a library GLB: an armature node 'Rig' above four joints, a skin with
    inverse bind matrices, and one clip whose channels target the named nodes."""
    rest = rest or {'pelvis': {'translation': [0.0, 0.02, 0.0]}, 'thigh': {'rotation': [0.0, 0.0, 0.7071068, 0.7071068]},
                    'calf': {'translation': [0.0, 0.014142, 0.0], 'scale': [1.0, 0.9999999, 1.0]},
                    'foot': {'translation': [0.0, 0.014142, 0.0]}}
    nodes = [dict({'name': name}, **rest.get(name, {})) for name in LEG]
    for index in range(3):
        nodes[index]['children'] = [index + 1]
    nodes += [{'name': 'Leg', 'mesh': 0, 'skin': 0}, {'name': 'Rig', 'children': [4, 0]}]
    binds = inverse_binds or [[1.0 if r == c else 0.0 for r in range(4) for c in range(4)] for _ in LEG]
    binary = b''.join(struct.pack('<16f', *matrix) for matrix in binds)
    views = [{'buffer': 0, 'byteOffset': 0, 'byteLength': len(binary)}]
    accessors = [{'bufferView': 0, 'componentType': 5126, 'count': len(LEG), 'type': 'MAT4'}]
    times = struct.pack('<2f', 0.0, 1.0)
    views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(times)})
    accessors.append({'bufferView': 1, 'componentType': 5126, 'count': 2, 'type': 'SCALAR', 'min': [0.0], 'max': [1.0]})
    binary += times
    channels, samplers = [], []
    names = [n['name'] for n in nodes]
    for target in list(animate) + list(extra_targets):
        values = struct.pack('<8f', 0, 0, 0, 1, 0, 0, 0, 1)
        views.append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(values)})
        accessors.append({'bufferView': len(views) - 1, 'componentType': 5126, 'count': 2, 'type': 'VEC4'})
        binary += values
        samplers.append({'input': 1, 'output': len(accessors) - 1, 'interpolation': 'LINEAR'})
        channels.append({'sampler': len(samplers) - 1, 'target': {'node': names.index(target), 'path': 'rotation'}})
    document = {'asset': {'version': '2.0'}, 'scene': 0, 'scenes': [{'nodes': [5]}], 'nodes': nodes,
                'skins': [{'joints': [0, 1, 2, 3], 'inverseBindMatrices': 0}],
                'meshes': [{'primitives': [{'attributes': {'POSITION': 1}}]}],
                'accessors': accessors, 'bufferViews': views, 'buffers': [{'byteLength': len(binary)}],
                'animations': [{'name': 'idle', 'channels': channels, 'samplers': samplers}]}
    return glb_bytes(document, binary)


def packet_fixture():
    # A bent two-link leg, length sqrt(2) per segment, ending at (0,0,0).
    names = ['pelvis', 'thigh', 'calf', 'foot']
    xyz = [[0, 0, 2], [0, 0, 0], [1, 0, -1], [-1, 0, -1]]
    clip = {'fps': 10, 'frames': 11, 'length': 1., 'loop': True, 'root_motion': False,
            'contacts_s': {'l': .2, 'r': .7},
            'tracks': {n: [[*p, 0, 0, 0, 1] for _ in range(11)] for n, p in zip(names, xyz)}}
    packet = {'bones': names, 'clips': {'idle': clip}, 'provenance': {}}
    skeleton = {'bones': names, 'parents': [-1, 0, 1, 2], 'units': 'cm', 'up_axis': 'Z', 'rotation': 'xyzw'}
    return packet, skeleton


def write_recipe(tmp_path, packet=None, skeleton=None):
    """An inspected recipe on the native route; the leg packet unless another packet and skeleton are given."""
    if packet is None:
        packet, skeleton = packet_fixture()
    packet.setdefault('provenance', {})
    character = tmp_path / 'authority.blend'
    character.write_bytes(b'unchanged native authority')
    library = tmp_path / 'library.glb'
    library.write_bytes(leg_glb())
    # The native route: the authority was imported from this library GLB.
    packet['provenance'].update(producer=NATIVE_PRODUCER, library=binding(library))
    packet['provenance']['character_blend_sha256'] = binding(character)['sha256']
    skeleton['source_sha256'] = binding(character)['sha256']
    (tmp_path / 'clips.json').write_text(json.dumps(packet))
    (tmp_path / 'skeleton.json').write_text(json.dumps(skeleton))
    (tmp_path / 'license.txt').write_text('CC0-1.0 fixture motion; MIT fixture code')
    data = {'schema': SCHEMA, 'packet': binding(tmp_path/'clips.json'), 'character': binding(character),
            'pose_intent': 'A supported held stance',
            'coordinates': {'units': 'cm', 'up': 'Z', 'rotation': 'xyzw', 'space': 'UE-local'},
            'provider': {'kind': 'licensed-library', 'dependencies_complete': True, 'components': [
                {'name': 'motion', 'role': 'motion', 'license': 'CC0-1.0',
                 'artifact': binding(library), 'license_evidence': binding(tmp_path/'license.txt')},
                {'name': 'adapter', 'role': 'code', 'license': 'MIT',
                 'artifact': binding(tmp_path/'license.txt'), 'license_evidence': binding(tmp_path/'license.txt')}]},
            'mapping': [], 'skeleton': binding(tmp_path/'skeleton.json'), 'operations': [],
            'benchmark': {'idle': {'contacts': [{'bone': 'foot', 'interval_s': [0, 1], 'floor_z_cm': 0}]}}
            if 'idle' in packet['clips'] else {name: {'contacts': []} for name in packet['clips']}}
    path = tmp_path / 'recipe.json'
    path.write_text(json.dumps(data))
    return path
