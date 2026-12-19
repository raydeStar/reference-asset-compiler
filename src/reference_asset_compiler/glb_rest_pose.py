"""Keep an exported clip GLB on exactly the skeleton it was authored against.

A clip RAC exports through Blender comes back with its skeleton re-derived from
Blender's bone matrices: the joint rest transforms drift from the source GLB by a
few parts in a million (2.3e-6 on DEF-thigh.R's scale for the UAL1 mannequin), and
the inverse bind matrices by as much. That is invisible in motion, but a consumer
that identifies a skeleton exactly (the ``rac-skeleton-v1`` fingerprint, quantized
at 1e-6) sees another skeleton, and refuses the clip. So does a consumer that
refuses a clip animating a node that is not a bone.

This module restores the source's values rather than loosening the consumers:

* :func:`restore_rest_pose` copies each joint's rest translation, rotation and scale
  from the source GLB's node, and the source skin's inverse bind matrices, into the
  exported GLB, after checking the two describe the same skeleton (same joint names
  in the same skin order, same parents) and that every difference is float drift,
  not a change. The copied values are the source's values exactly; the rest of the
  file is untouched.
* :func:`skeleton_identity` is the check a stage runs on what it hands over: the
  skeleton equals the source's exactly (names, parents, rest transforms, inverse
  bind matrices), the fingerprints agree, and no animation channel targets a node
  that is not a joint.

Only the standard library is used, so Blender's Python can run it right after the
export and before the export is reopened and measured.
"""
from __future__ import annotations

import json
import math
import os
import struct
import tempfile
from pathlib import Path
from typing import Any

from .glb_skeleton import GLB_MAGIC, JSON_CHUNK, GlbSkeletonError, skeleton_joints
from .skeleton_fingerprint import skeleton_fingerprint

BIN_CHUNK = 0x004E4942
SCHEMA = 'reference-asset-compiler.glb-rest-pose.v1'
# Float drift Blender's round trip introduces is a few parts in a million. Anything
# larger is a real change to the skeleton, which this refuses to paper over.
DRIFT_LIMIT = {'translation': 1e-5, 'rotation': 1e-5, 'scale': 1e-5, 'inverse_bind': 1e-4}
REST_KEYS = ('translation', 'rotation', 'scale')
FLOAT = 5126


class RestPoseRefused(ValueError):
    """The exported skeleton is not the source skeleton; nothing was rewritten."""


def read_chunks(path: Path) -> list[tuple[int, bytes]]:
    return parse_chunks(Path(path).read_bytes())


def parse_chunks(data: bytes) -> list[tuple[int, bytes]]:
    if len(data) < 20:
        raise GlbSkeletonError('This file is too short to be a GLB container.')
    magic, version, declared = struct.unpack_from('<III', data, 0)
    if magic != GLB_MAGIC or version != 2 or declared != len(data):
        raise GlbSkeletonError('This file is not a complete GLB version 2 container.')
    chunks, offset = [], 12
    while offset < len(data):
        if offset + 8 > len(data):
            raise GlbSkeletonError('This GLB ends inside a chunk header.')
        length, kind = struct.unpack_from('<II', data, offset)
        if offset + 8 + length > len(data):
            raise GlbSkeletonError('This GLB is truncated: a chunk claims more bytes than the file holds.')
        chunks.append((kind, data[offset + 8:offset + 8 + length]))
        offset += 8 + length
    if not chunks or chunks[0][0] != JSON_CHUNK:
        raise GlbSkeletonError('A GLB starts with its JSON chunk.')
    return chunks


def document_of(chunks: list[tuple[int, bytes]]) -> dict[str, Any]:
    return json.loads(chunks[0][1].decode('utf-8'))


def binary_of(chunks: list[tuple[int, bytes]]) -> bytes | None:
    return next((body for kind, body in chunks[1:] if kind == BIN_CHUNK), None)


def encode_glb(document: dict[str, Any], chunks: list[tuple[int, bytes]], binary: bytes | None) -> bytes:
    """The container with a new JSON chunk and (optionally) a new BIN chunk; other chunks kept."""
    text = json.dumps(document, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode('utf-8')
    text += b' ' * (-len(text) % 4)
    body = [(JSON_CHUNK, text)]
    for kind, data in chunks[1:]:
        body.append((kind, binary if kind == BIN_CHUNK and binary is not None else data))
    payload = b''.join(struct.pack('<II', len(data), kind) + data for kind, data in body)
    return struct.pack('<III', GLB_MAGIC, 2, 12 + len(payload)) + payload


def _replace(path: Path, data: bytes) -> None:
    handle, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(handle, 'wb') as stream:
            stream.write(data)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def animated_non_joints(document: dict[str, Any]) -> list[str]:
    """Names of nodes an animation channel targets that are not joints of any skin."""
    nodes = document.get('nodes') or []
    joints = {j for skin in document.get('skins') or [] for j in skin.get('joints') or []}
    found = set()
    for animation in document.get('animations') or []:
        for channel in animation.get('channels') or []:
            node = (channel.get('target') or {}).get('node')
            if isinstance(node, int) and node not in joints:
                found.add(nodes[node].get('name') or f'node {node}' if 0 <= node < len(nodes) else f'node {node}')
    return sorted(found)


def _first_skin(document: dict[str, Any], label: str) -> dict[str, Any]:
    skins = document.get('skins') or []
    if not skins:
        raise RestPoseRefused(f'the {label} GLB has no skin')
    return skins[0]


def _inverse_binds(document: dict[str, Any], binary: bytes | None, label: str):
    """(byte offset into BIN, list of 16-float tuples) for the first skin's inverse bind matrices."""
    skin = _first_skin(document, label)
    index = skin.get('inverseBindMatrices')
    if index is None:
        return None, None
    accessor = document['accessors'][index]
    view = document['bufferViews'][accessor['bufferView']]
    if (accessor.get('componentType') != FLOAT or accessor.get('type') != 'MAT4' or accessor.get('sparse')
            or view.get('byteStride', 64) != 64 or view.get('buffer', 0) != 0 or binary is None):
        raise RestPoseRefused(f'the {label} GLB stores its inverse bind matrices in a layout this does not read')
    offset = view.get('byteOffset', 0) + accessor.get('byteOffset', 0)
    count = accessor['count']
    if count != len(skin['joints']) or offset + 64 * count > len(binary):
        raise RestPoseRefused(f'the {label} GLB has one inverse bind matrix per joint, or it is malformed')
    values = struct.unpack_from(f'<{16 * count}f', binary, offset)
    return offset, [values[16 * i:16 * i + 16] for i in range(count)]


def _aligned(a, b):
    """Rotation difference with q and -q treated as the same rotation."""
    if sum(x * y for x, y in zip(a, b)) < 0:
        b = [-v for v in b]
    return max(abs(x - y) for x, y in zip(a, b))


def _compare(source_doc, source_bin, candidate_doc, candidate_bin):
    """Check two GLBs carry the same skeleton up to float drift. Returns the drift per kind."""
    source, candidate = skeleton_joints(source_doc), skeleton_joints(candidate_doc)
    names = [j['name'] for j in source]
    if [j['name'] for j in candidate] != names:
        missing = sorted(set(names) - {j['name'] for j in candidate})
        extra = sorted({j['name'] for j in candidate} - set(names))
        raise RestPoseRefused(f'the exported skin is not the source skin: missing {missing[:4]}, extra {extra[:4]}, '
                              'or the joint order differs')
    drift = {key: 0.0 for key in DRIFT_LIMIT}
    worst = {key: None for key in DRIFT_LIMIT}
    for a, b in zip(source, candidate):
        if a['parent'] != b['parent']:
            raise RestPoseRefused(f'joint {a["name"]} hangs from {b["parent"]!r} in the export, '
                                  f'from {a["parent"]!r} in the source')
        for key in REST_KEYS:
            if key == 'rotation':
                value = _aligned(a[key], b[key])
            else:
                value = max(abs(x - y) for x, y in zip(a[key], b[key]))
            if not math.isfinite(value):
                raise RestPoseRefused(f'joint {a["name"]} has a non-finite {key}')
            if value > drift[key]:
                drift[key], worst[key] = value, a['name']
    _, source_ibm = _inverse_binds(source_doc, source_bin, 'source')
    _, candidate_ibm = _inverse_binds(candidate_doc, candidate_bin, 'exported')
    if (source_ibm is None) != (candidate_ibm is None):
        raise RestPoseRefused('one GLB has inverse bind matrices and the other does not')
    for name, a, b in zip(names, source_ibm or [], candidate_ibm or []):
        value = max(abs(x - y) for x, y in zip(a, b))
        if value > drift['inverse_bind']:
            drift['inverse_bind'], worst['inverse_bind'] = value, name
    for key, limit in DRIFT_LIMIT.items():
        if drift[key] > limit:
            raise RestPoseRefused(f'the exported {key.replace("_", " ")} of {worst[key]} differs from the source by '
                                  f'{drift[key]:.3g}, more than float drift ({limit:g}); the skeleton changed')
    return drift, worst


def restore_rest_pose(exported: Path | str, source: Path | str) -> dict[str, Any]:
    """Rewrite ``exported`` so its skeleton is the source's exactly. Refuses a different skeleton.

    Copies each joint node's ``translation``, ``rotation`` and ``scale`` keys from the
    source node (removing a key the source leaves at its default) and the source
    skin's inverse bind matrices, byte for byte. Animation, meshes, weights and
    everything else stay as exported.
    """
    exported, source = Path(exported), Path(source)
    source_chunks, chunks = read_chunks(source), read_chunks(exported)
    source_doc, document = document_of(source_chunks), document_of(chunks)
    source_bin, binary = binary_of(source_chunks), binary_of(chunks)
    drift, worst = _compare(source_doc, source_bin, document, binary)
    source_skin, skin = _first_skin(source_doc, 'source'), _first_skin(document, 'exported')
    changed = []
    for source_index, index in zip(source_skin['joints'], skin['joints']):
        before = {k: document['nodes'][index].get(k) for k in REST_KEYS}
        for key in REST_KEYS:
            if key in source_doc['nodes'][source_index]:
                document['nodes'][index][key] = list(source_doc['nodes'][source_index][key])
            else:
                document['nodes'][index].pop(key, None)
        if {k: document['nodes'][index].get(k) for k in REST_KEYS} != before:
            changed.append(document['nodes'][index].get('name'))
    new_binary = binary
    offset, _ = _inverse_binds(document, binary, 'exported')
    if offset is not None:
        source_offset, _ = _inverse_binds(source_doc, source_bin, 'source')
        size = 64 * len(skin['joints'])
        new_binary = binary[:offset] + source_bin[source_offset:source_offset + size] + binary[offset + size:]
    restored = encode_glb(document, chunks, new_binary)
    problems = _skeleton_problems(document_of(parse_chunks(restored)), new_binary, source_doc, source_bin)
    if problems:
        raise RestPoseRefused('the restored skeleton would still differ from the source: ' + '; '.join(problems))
    _replace(exported, restored)
    identity = skeleton_identity(exported, source)
    return {'schema': SCHEMA, 'restored_joints': len(changed), 'joints': len(skin['joints']),
            'drift_before': {k: float(v) for k, v in drift.items()},
            'worst_joint_before': worst, 'drift_limit': dict(DRIFT_LIMIT),
            'inverse_bind_matrices_copied': offset is not None, 'identity': identity}


def _skeleton_problems(document, binary, source_doc, source_bin) -> list[str]:
    joints, source_joints = skeleton_joints(document), skeleton_joints(source_doc)
    problems = []
    if [j['name'] for j in joints] != [j['name'] for j in source_joints]:
        problems.append('joint names or order differ')
    elif [j['parent'] for j in joints] != [j['parent'] for j in source_joints]:
        problems.append('joint parents differ')
    else:
        moved = [a['name'] for a, b in zip(source_joints, joints)
                 if any(tuple(map(float, a[k])) != tuple(map(float, b[k])) for k in REST_KEYS)]
        if moved:
            problems.append(f'rest transforms differ at {len(moved)} joints, starting with {moved[0]}')
        try:
            _, ibm = _inverse_binds(document, binary, 'exported')
            _, source_ibm = _inverse_binds(source_doc, source_bin, 'source')
        except RestPoseRefused as refused:
            problems.append(str(refused))
        else:
            if ibm != source_ibm:
                problems.append('inverse bind matrices differ')
    if _fingerprint(joints) != _fingerprint(source_joints):
        problems.append('the rac-skeleton-v1 fingerprints differ')
    return problems


def _fingerprint(joints):
    return skeleton_fingerprint(joints) if joints else None


def skeleton_identity(glb: Path | str, source: Path | str) -> dict[str, Any]:
    """Does ``glb`` carry exactly the source's skeleton, and animate only its joints?"""
    chunks, source_chunks = read_chunks(Path(glb)), read_chunks(Path(source))
    document, source_doc = document_of(chunks), document_of(source_chunks)
    problems = _skeleton_problems(document, binary_of(chunks), source_doc, binary_of(source_chunks))
    others = animated_non_joints(document)
    if others:
        problems.append(f'animation moves nodes that are not joints, starting with {others[0]}')
    joints, source_joints = skeleton_joints(document), skeleton_joints(source_doc)
    fingerprint, source_fingerprint = _fingerprint(joints), _fingerprint(source_joints)
    return {'equal': not problems, 'problems': problems, 'joints': len(joints),
            'fingerprint': fingerprint, 'source_fingerprint': source_fingerprint,
            'animated_non_joints': others,
            'scope': 'first skin: joint names, order, parents, rest translation/rotation/scale, inverse bind '
                     'matrices, and every animation channel target'}
