"""``framewright.motion-package/1``: a versioned, opt-in motion package and its consumer checks.

A motion package carries approved skeletal clips from a producer (Framewright, or
RAC's own export for fixtures) to a game consumer. It is a folder with one
``motion-package.json`` manifest and the files it names. Every path is relative to
the package folder; every file is bound by sha256 and byte size. Nothing in it is a
local path, a user name or a credential.

This module is the consumer's contract, shared by the CLI, the tests and the
Unreal sandbox importer (which runs it inside Unreal's own Python, 3.11, so it uses
the standard library only):

* :func:`validate_manifest` refuses a manifest whose shape, paths, identities,
  rates, events, contacts or units are wrong, before any file is read;
* :func:`verify_package` reads the files and refuses a missing, escaped, resized or
  changed file, and checks the skeleton, rest pose and curve contents;
* :func:`stage_package` copies a verified package into a fresh staging folder and
  verifies the copy, so the importer never reads the producer's folder twice;
* :func:`plan_import` decides, per clip, skip / new / candidate, or refuses the
  whole package (a different rig, a clip id reused under another name, a name
  reused by another clip id, a reused revision with different bytes);
* :func:`fire_tick` and :func:`dispatch` are the event firing rule: an event at the
  exact rational time ``t`` fires once, on the first fixed tick at or after ``t``.

Refusals raise :class:`PackageRefused` with a stable ``code`` and a message that
names the offending field. Nothing here imports into an engine or approves a clip.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import uuid
from fractions import Fraction
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SCHEMA = 'framewright.motion-package/1'
MANIFEST = 'motion-package.json'
CURVE_SCHEMA = 'framewright.motion-curve/1'
REST_SCHEMA = 'framewright.motion-rest-pose/1'
SKELETON_SCHEMA = 'reference-asset-compiler.animation-skeleton.v1'
REGISTRY_SCHEMA = 'reference-asset-compiler.motion-registry.v1'
EVENT_KINDS = ('gameplay', 'audio', 'fx', 'contact_open', 'contact_close')
ROOT_POLICIES = ('in_place', 'root_driven')
# The same allowlist as animation_workflow.OPEN_DATA; a test keeps them equal. It is
# repeated here so the Unreal importer can load this module without numpy.
OPEN_DATA = frozenset({'CC0-1.0', 'CC-BY-4.0', 'CC-BY-SA-4.0'})
FORMATS = {
    'fbx': {'length_unit': 'cm', 'up_axis': 'Z', 'space': 'unreal'},
    'glb': {'length_unit': 'm', 'up_axis': 'Y', 'space': 'gltf'},
}
TOP_FIELDS = {'schema', 'package_id', 'created', 'producer', 'formats', 'rig', 'clips', 'receipts', 'license'}
RIG_FIELDS = {'skeleton_profile', 'bone_count', 'hierarchy_sha256', 'rest_pose_sha256', 'files'}
RIG_FILES = {'skeleton', 'rest_pose', 'fbx'}
CLIP_FIELDS = {'id', 'name', 'revision', 'frames', 'fps', 'duration_s', 'root_motion', 'root_travel_cm',
               'files', 'events', 'contacts', 'curves'}
EVENT_FIELDS = {'name', 'kind', 'time', 'frame', 'time_s'}
CONTACT_FIELDS = {'effector', 'anchor_id', 'opens_event', 'closes_event', 'opens_frame', 'closes_frame',
                  'chain', 'effector_offset_cm', 'anchor_cm', 'weight_curve'}
CURVE_FIELDS = {'name', 'path', 'sha256', 'bytes'}
ID_PATTERN = re.compile(r'^[a-z0-9][a-z0-9._-]{0,63}$')
NAME_PATTERN = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,63}$')
EVENT_NAME_PATTERN = re.compile(r'^[A-Za-z][A-Za-z0-9_.-]{0,63}$')
BONE_PATTERN = re.compile(r'^[A-Za-z0-9_.\- ]{1,64}$')
PATH_SEGMENT = re.compile(r'^[A-Za-z0-9_.-]{1,96}$')
CREATED_PATTERN = re.compile(r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$')
DIGEST = re.compile(r'^[0-9a-f]{64}$')
PRIVATE = re.compile(r'(^[A-Za-z]:[\\/])|(^\\\\)|([\\/](Users|home|Documents and Settings)[\\/])', re.IGNORECASE)
TOLERANCE = 1e-9


class PackageRefused(ValueError):
    """The package cannot be imported. ``code`` names the rule; nothing was imported."""

    def __init__(self, code: str, message: str):
        super().__init__(f'{code}: {message}')
        self.code = code


def _refuse(code, message):
    raise PackageRefused(code, message)


def canonical_sha256(value: Any) -> str:
    """sha256 of a value's canonical JSON (sorted keys, no spaces, UTF-8)."""
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def hierarchy_sha256(bones: list[str], parents: list[int]) -> str:
    """Identity of a skeleton's ordered bone names and parent indices."""
    return canonical_sha256({'bones': list(bones), 'parents': list(parents)})


def rest_pose_sha256(rest: dict[str, list[float]], bones: list[str]) -> str:
    """Identity of a rest pose: local transforms in bone order, rounded to 10 um and 1e-6."""
    rows = []
    for name in bones:
        x, y, z, qx, qy, qz, qw = rest[name]
        if qw < 0:  # q and -q are the same rotation
            qx, qy, qz, qw = -qx, -qy, -qz, -qw
        rows.append([name, *(f'{v:.3f}' for v in (x, y, z)), *(f'{v:.6f}' for v in (qx, qy, qz, qw))])
    return canonical_sha256(rows)


def _quaternion_multiply(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def rest_component_cm(bones: list[str], parents: list[int], rest_local: dict[str, list[float]]) -> dict[str, list[float]]:
    """Rest positions in component space (UE-local cm), by chaining the local rest transforms (xyzw)."""
    world: dict[str, tuple] = {}
    for name, parent in zip(bones, parents):
        x, y, z, qx, qy, qz, qw = rest_local[name]
        if parent < 0:
            world[name] = ((x, y, z), (qx, qy, qz, qw))
            continue
        position, rotation = world[bones[parent]]
        rx, ry, rz, rw = rotation
        offset = _quaternion_multiply(_quaternion_multiply(rotation, (x, y, z, 0.0)), (-rx, -ry, -rz, rw))[:3]
        world[name] = (tuple(p + o for p, o in zip(position, offset)), _quaternion_multiply(rotation, (qx, qy, qz, qw)))
    return {name: [round(v, 6) for v in world[name][0]] for name in bones}


def unreal_bone_names(bones: list[str]) -> dict[str, str]:
    """The explicit map from package bone names to the names Unreal's FBX import gives them.

    Interchange replaces '.' and ' ' with '_'. Any other character outside letters,
    digits, '_' and '-' is refused rather than guessed, and the map must be one to one.
    """
    mapping = {}
    for name in bones:
        if not BONE_PATTERN.match(name):
            _refuse('rig.bone_name', f'bone {name!r} has characters this consumer does not map')
        mapping[name] = name.replace('.', '_').replace(' ', '_')
    if len(set(mapping.values())) != len(mapping):
        clash = sorted(v for v in mapping.values() if list(mapping.values()).count(v) > 1)
        _refuse('rig.bone_name', f'bones collide after Unreal renaming: {clash[:4]}')
    return mapping


def check_engine_skeleton(bones: list[str], parents: list[int], engine_bones: list[str],
                          engine_parents: list[int]) -> dict[str, str]:
    """Compare a package skeleton with an engine skeleton through the explicit name map.

    Same bones in the same order, each with the mapped parent. Returns the map.
    """
    mapping = unreal_bone_names(bones)
    expected = [mapping[b] for b in bones]
    if list(engine_bones) != expected:
        missing = [b for b in expected if b not in engine_bones]
        extra = [b for b in engine_bones if b not in expected]
        _refuse('rig.mismatch', f'engine skeleton differs: missing {missing[:4]}, extra {extra[:4]}, '
                f'{len(engine_bones)} bones against {len(expected)}')
    if list(engine_parents) != list(parents):
        bad = [expected[i] for i, (a, b) in enumerate(zip(parents, engine_parents)) if a != b]
        _refuse('rig.mismatch', f'engine hierarchy differs at {bad[:4]}')
    return mapping


# What an engine import must reproduce. The Unreal consumer reads the engine's values and
# hands them to these, so the comparisons are tested here, outside the engine.
REST_TOLERANCE_CM = 0.1
ENGINE_TRIGGER_TOLERANCE_S = 1e-5


def compare_reference_pose(mapping: dict[str, str], engine_cm: dict[str, list[float]],
                           component_cm: dict[str, list[float]],
                           tolerance_cm: float = REST_TOLERANCE_CM) -> dict[str, Any]:
    """Each bone's engine reference position against the package rest, in component centimetres."""
    worst, worst_bone, per_bone = 0.0, None, {}
    for source, engine in mapping.items():
        if engine not in engine_cm:
            _refuse('rig.rest', f'the engine reports no reference position for {engine}')
        error = math.dist(engine_cm[engine], component_cm[source])
        per_bone[engine] = round(error * 10.0, 6)
        if error > worst:
            worst, worst_bone = error, engine
    if worst > tolerance_cm:
        _refuse('rig.rest', f'reference pose is {worst * 10:.3f} mm from the package rest at {worst_bone}')
    return {'reference_pose_worst_mm': round(worst * 10.0, 6), 'reference_pose_worst_bone': worst_bone,
            'reference_pose_mm_per_bone': per_bone, 'tolerance_mm': tolerance_cm * 10.0}


def compare_engine_frames(clip: dict[str, Any], intervals: int, length_s: float) -> None:
    """An engine counts frame intervals; the package counts frames."""
    if intervals != clip['frames'] - 1:
        _refuse('clip.frames', f'{clip["id"]}: the engine counts {intervals} frame intervals, '
                f'the package {clip["frames"] - 1}')
    if abs(length_s - clip['duration_s']) > 1e-4:
        _refuse('clip.duration', f'{clip["id"]}: engine length {length_s} s, the package {clip["duration_s"]} s')


def compare_engine_events(clip: dict[str, Any], engine_events: list[dict[str, Any]]) -> None:
    """The events an engine stored: the same names, exact times, kinds and clip revision, each once.

    ``engine_events`` items carry ``name``, ``kind`` (one of :data:`EVENT_KINDS`), ``time``
    (numerator and denominator), ``clip_id``, ``revision`` and ``engine_trigger_s``, the
    float time the engine itself triggers at.
    """
    expected = {e['name']: e for e in clip['events']}
    names = sorted(e['name'] for e in engine_events)
    if names != sorted(expected):
        _refuse('clip.events', f'{clip["id"]}: events {names} against the package {sorted(expected)}')
    for event in engine_events:
        want = expected[event['name']]
        exact = Fraction(event['time']['numerator'], event['time']['denominator'])
        if exact != event_time(want) or event['kind'] != want['kind']:
            _refuse('clip.events', f'{clip["id"]}: event {event["name"]} lost its exact time or kind')
        if event['clip_id'] != clip['id'] or event['revision'] != clip['revision']:
            _refuse('clip.events', f'{clip["id"]}: event {event["name"]} names another clip revision')
        if abs(event['engine_trigger_s'] - float(exact)) > ENGINE_TRIGGER_TOLERANCE_S:
            _refuse('clip.events', f'{clip["id"]}: event {event["name"]} sits at {event["engine_trigger_s"]} s')


def _strings(value, path='$'):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k, path + '.<key>')
            yield from _strings(v, f'{path}.{k}')
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from _strings(v, f'{path}[{i}]')


def _fields(value, required, label, optional=()):
    if not isinstance(value, dict):
        _refuse('shape', f'{label} must be an object')
    unknown = sorted(set(value) - set(required) - set(optional))
    if unknown:
        _refuse('shape', f'{label} has unknown fields: {", ".join(unknown)}')
    missing = sorted(set(required) - set(value))
    if missing:
        _refuse('shape', f'{label} is missing: {", ".join(missing)}')
    return value


def relative_path(value, label) -> str:
    """A package-relative POSIX path: no drive, no root, no backslash, no '..' or '.'."""
    if not isinstance(value, str) or not value:
        _refuse('path', f'{label} must be a non-empty package-relative path')
    if value.startswith('/') or '\\' in value or ':' in value:
        _refuse('path.absolute', f'{label} {value!r} is not package-relative')
    parts = value.split('/')
    if any(p in ('', '.', '..') for p in parts):
        _refuse('path.escape', f'{label} {value!r} must not contain empty, "." or ".." segments')
    if not all(PATH_SEGMENT.match(p) for p in parts) or len(value) > 240:
        _refuse('path', f'{label} {value!r} uses characters outside [A-Za-z0-9_.-]')
    return value


def _digest(value, label):
    if not isinstance(value, str) or not DIGEST.match(value):
        _refuse('shape', f'{label} must be 64 lower-case hexadecimal characters')
    return value


def _binding(value, label, prefix=None):
    _fields(value, {'path', 'sha256', 'bytes'}, label)
    relative_path(value['path'], f'{label}.path')
    if prefix and not value['path'].startswith(prefix):
        _refuse('path', f'{label}.path must lie under {prefix}')
    _digest(value['sha256'], f'{label}.sha256')
    if not isinstance(value['bytes'], int) or isinstance(value['bytes'], bool) or value['bytes'] < 0:
        _refuse('shape', f'{label}.bytes must be a non-negative integer')
    return value


def _int(value, label, minimum):
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        _refuse('shape', f'{label} must be an integer >= {minimum}')
    return value


def rational(value, label, positive=True) -> Fraction:
    _fields(value, {'numerator', 'denominator'}, label)
    _int(value['numerator'], f'{label}.numerator', 1 if positive else 0)
    _int(value['denominator'], f'{label}.denominator', 1)
    return Fraction(value['numerator'], value['denominator'])


def _close(a, b):
    return isinstance(a, (int, float)) and not isinstance(a, bool) and math.isfinite(a) and abs(a - b) <= TOLERANCE


def _vector(value, label, size=3):
    if (not isinstance(value, list) or len(value) != size
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        _refuse('shape', f'{label} must be {size} finite numbers')
    return value


def _events(clip, label, fps, duration):
    events = clip['events']
    if not isinstance(events, list):
        _refuse('shape', f'{label}.events must be a list')
    seen = set()
    for i, event in enumerate(events):
        where = f'{label}.events[{i}]'
        _fields(event, EVENT_FIELDS, where)
        if not isinstance(event['name'], str) or not EVENT_NAME_PATTERN.match(event['name']):
            _refuse('event.name', f'{where}.name must be a plain event name')
        if event['name'] in seen:
            _refuse('event.name', f'{where}: event {event["name"]!r} is declared twice')
        seen.add(event['name'])
        if event['kind'] not in EVENT_KINDS:
            _refuse('event.kind', f'{where}.kind must be one of {", ".join(EVENT_KINDS)}')
        time = rational(event['time'], f'{where}.time', positive=False)
        if time > duration:
            _refuse('event.range', f'{where} at {float(time)} s lies after the clip ends ({float(duration)} s)')
        if not _close(event['frame'], float(time * fps)):
            _refuse('event.frame', f'{where}.frame {event["frame"]} is not time x fps = {float(time * fps)}')
        if not _close(event['time_s'], float(time)):
            _refuse('event.time', f'{where}.time_s {event["time_s"]} disagrees with the exact time {time}')
    return {e['name']: e for e in events}


def _contacts(clip, label, events):
    contacts = clip['contacts']
    if not isinstance(contacts, list):
        _refuse('shape', f'{label}.contacts must be a list')
    used = set()
    for i, contact in enumerate(contacts):
        where = f'{label}.contacts[{i}]'
        _fields(contact, CONTACT_FIELDS, where)
        for key in ('effector', 'anchor_id'):
            if not isinstance(contact[key], str) or not EVENT_NAME_PATTERN.match(contact[key]):
                _refuse('contact', f'{where}.{key} must be a plain name')
        opens, closes = events.get(contact['opens_event']), events.get(contact['closes_event'])
        if opens is None or closes is None:
            _refuse('contact.event', f'{where} names events this clip does not declare')
        if opens['kind'] != 'contact_open' or closes['kind'] != 'contact_close':
            _refuse('contact.event', f'{where} opens on a contact_open event and closes on a contact_close event')
        if Fraction(opens['time']['numerator'], opens['time']['denominator']) >= \
                Fraction(closes['time']['numerator'], closes['time']['denominator']):
            _refuse('contact.order', f'{where} must open before it closes')
        if not (_close(contact['opens_frame'], opens['frame']) and _close(contact['closes_frame'], closes['frame'])):
            _refuse('contact.frame', f'{where} frames disagree with its events')
        chain = contact['chain']
        if (not isinstance(chain, list) or len(chain) != 3 or len(set(map(str, chain))) != 3
                or not all(isinstance(b, str) and BONE_PATTERN.match(b) for b in chain)):
            _refuse('contact.chain', f'{where}.chain must name three distinct bones: upper, lower, end')
        _vector(contact['effector_offset_cm'], f'{where}.effector_offset_cm')
        _vector(contact['anchor_cm'], f'{where}.anchor_cm')
        curves = clip['curves'] if isinstance(clip['curves'], list) else []
        if contact['weight_curve'] not in [c.get('name') for c in curves if isinstance(c, dict)]:
            _refuse('contact.curve', f'{where}.weight_curve must name one of the clip\'s curves')
        used |= {opens['name'], closes['name']}
    dangling = sorted(n for n, e in events.items() if e['kind'] in ('contact_open', 'contact_close') and n not in used)
    if dangling:
        _refuse('contact.event', f'{label}: contact events without a contact: {", ".join(dangling)}')


def validate_manifest(manifest: Any) -> dict[str, Any]:
    """Refuse a malformed manifest before any file is read. Returns it unchanged."""
    if not isinstance(manifest, dict):
        _refuse('shape', 'the manifest must be a JSON object')
    if manifest.get('schema') != SCHEMA:
        _refuse('schema', f'unsupported manifest {manifest.get("schema")!r}; this consumer reads {SCHEMA}')
    _fields(manifest, TOP_FIELDS, 'manifest')
    for where, text in _strings(manifest):
        if PRIVATE.search(text):
            _refuse('private', f'{where} looks like a local path; a package carries package-relative paths only')
    if not isinstance(manifest['package_id'], str) or not ID_PATTERN.match(manifest['package_id']):
        _refuse('shape', 'package_id must be a lower-case slug')
    if not isinstance(manifest['created'], str) or not CREATED_PATTERN.match(manifest['created']):
        _refuse('shape', 'created must be a UTC time such as 2026-12-18T07:00:00Z')
    producer = _fields(manifest['producer'], {'name', 'version'}, 'producer')
    if not all(isinstance(producer[k], str) and producer[k].strip() for k in producer):
        _refuse('shape', 'producer.name and producer.version must be words')
    formats = _fields(manifest['formats'], set(FORMATS), 'formats')
    for fmt, expected in FORMATS.items():
        if formats[fmt] != expected:
            _refuse('units', f'formats.{fmt} must state {expected}; got {formats[fmt]}')
    rig = _fields(manifest['rig'], RIG_FIELDS, 'rig')
    if not isinstance(rig['skeleton_profile'], str) or not ID_PATTERN.match(rig['skeleton_profile']):
        _refuse('shape', 'rig.skeleton_profile must be a lower-case slug')
    _int(rig['bone_count'], 'rig.bone_count', 1)
    _digest(rig['hierarchy_sha256'], 'rig.hierarchy_sha256')
    _digest(rig['rest_pose_sha256'], 'rig.rest_pose_sha256')
    files = _fields(rig['files'], RIG_FILES, 'rig.files')
    for key in RIG_FILES:
        _binding(files[key], f'rig.files.{key}', 'rig/')
    if not files['fbx']['path'].lower().endswith('.fbx'):
        _refuse('shape', 'rig.files.fbx must be an .fbx file')
    clips = manifest['clips']
    if not isinstance(clips, list) or not clips:
        _refuse('shape', 'clips must list at least one clip')
    ids, names = set(), set()
    for index, clip in enumerate(clips):
        label = f'clips[{index}]'
        _fields(clip, CLIP_FIELDS, label)
        if not isinstance(clip['id'], str) or not ID_PATTERN.match(clip['id']):
            _refuse('clip.id', f'{label}.id must be a lower-case slug')
        if not isinstance(clip['name'], str) or not NAME_PATTERN.match(clip['name']):
            _refuse('clip.name', f'{label}.name must be an asset-safe name')
        if clip['id'] in ids or clip['name'] in names:
            _refuse('clip.duplicate', f'{label} repeats clip id or name {clip["id"]!r}/{clip["name"]!r}')
        ids.add(clip['id'])
        names.add(clip['name'])
        _int(clip['revision'], f'{label}.revision', 1)
        frames = _int(clip['frames'], f'{label}.frames', 2)
        fps = rational(clip['fps'], f'{label}.fps')
        duration = (frames - 1) / fps
        if not _close(clip['duration_s'], float(duration)):
            _refuse('clip.duration', f'{label}.duration_s must be (frames - 1) / fps = {float(duration)}')
        if clip['root_motion'] not in ROOT_POLICIES:
            _refuse('clip.root_motion', f'{label}.root_motion must be one of {", ".join(ROOT_POLICIES)}')
        travel = _vector(clip['root_travel_cm'], f'{label}.root_travel_cm')
        if clip['root_motion'] == 'in_place' and math.hypot(*travel) > 0.1:
            _refuse('clip.root_motion', f'{label} is in_place but its root travels {math.hypot(*travel):.2f} cm')
        clip_files = _fields(clip['files'], {'fbx', 'glb'}, f'{label}.files')
        for fmt in ('fbx', 'glb'):
            _binding(clip_files[fmt], f'{label}.files.{fmt}', 'clips/')
            if not clip_files[fmt]['path'].lower().endswith('.' + fmt):
                _refuse('shape', f'{label}.files.{fmt} must be a .{fmt} file')
        events = _events(clip, label, fps, duration)
        _contacts(clip, label, events)
        if not isinstance(clip['curves'], list):
            _refuse('shape', f'{label}.curves must be a list')
        curve_names = set()
        for i, curve in enumerate(clip['curves']):
            where = f'{label}.curves[{i}]'
            _fields(curve, CURVE_FIELDS, where)
            if not isinstance(curve['name'], str) or not NAME_PATTERN.match(curve['name']) or curve['name'] in curve_names:
                _refuse('curve.name', f'{where}.name must be a unique asset-safe name')
            curve_names.add(curve['name'])
            _binding({k: curve[k] for k in ('path', 'sha256', 'bytes')}, where, 'curves/')
    receipts = manifest['receipts']
    if not isinstance(receipts, list) or not receipts:
        _refuse('shape', 'receipts must list the compiler receipts')
    for i, receipt in enumerate(receipts):
        _binding(receipt, f'receipts[{i}]', 'receipts/')
    license_ = _fields(manifest['license'], {'id', 'evidence'}, 'license')
    if license_['id'] not in OPEN_DATA:
        _refuse('license', f'license {license_["id"]!r} is not admitted; admitted: {", ".join(sorted(OPEN_DATA))}')
    _binding(license_['evidence'], 'license.evidence', 'license/')
    paths = [b['path'] for b in bindings(manifest)]
    if len({p.lower() for p in paths}) != len(paths):
        _refuse('path.duplicate', 'two entries name the same file')
    return manifest


def bindings(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    """Every file the manifest binds, in a fixed order."""
    out = [manifest['rig']['files'][k] for k in ('skeleton', 'rest_pose', 'fbx')]
    for clip in manifest['clips']:
        out += [clip['files']['fbx'], clip['files']['glb']]
        out += [{k: c[k] for k in ('path', 'sha256', 'bytes')} for c in clip['curves']]
    out += list(manifest['receipts'])
    out.append(manifest['license']['evidence'])
    return out


def _resolve(root: Path, relative: str) -> Path:
    target = (root / PurePosixPath(relative)).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        _refuse('path.escape', f'{relative} resolves outside the package')
    return target


def _load_json(path: Path, label: str):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        _refuse('file.content', f'{label} is not readable JSON: {error}')


def verify_package(root: Path | str) -> dict[str, Any]:
    """Validate the manifest, then every bound file and the skeleton, rest pose and curves."""
    root = Path(root).resolve()
    manifest_path = root / MANIFEST
    if not manifest_path.is_file():
        _refuse('file.missing', f'{MANIFEST} is absent')
    manifest = validate_manifest(_load_json(manifest_path, MANIFEST))
    for binding in bindings(manifest):
        target = _resolve(root, binding['path'])
        if target.is_symlink() or not target.is_file():
            _refuse('file.missing', f'{binding["path"]} is absent')
        size = target.stat().st_size
        if size != binding['bytes']:
            _refuse('file.size', f'{binding["path"]} is {size} bytes, the manifest says {binding["bytes"]}')
        if file_sha256(target) != binding['sha256']:
            _refuse('file.hash', f'{binding["path"]} does not match its sha256')
    rig = manifest['rig']
    skeleton = _load_json(_resolve(root, rig['files']['skeleton']['path']), 'rig skeleton')
    if not isinstance(skeleton, dict) or skeleton.get('schema') != SKELETON_SCHEMA:
        _refuse('rig.skeleton', f'the rig skeleton must be {SKELETON_SCHEMA}')
    bones, parents = skeleton.get('bones'), skeleton.get('parents')
    if (not isinstance(bones, list) or not isinstance(parents, list) or len(bones) != len(parents)
            or len(bones) != rig['bone_count'] or len(set(bones)) != len(bones)):
        _refuse('rig.skeleton', f'the skeleton must list {rig["bone_count"]} unique bones with one parent each')
    if any(not isinstance(p, int) or p >= i or p < -1 for i, p in enumerate(parents)) or parents.count(-1) != 1:
        _refuse('rig.skeleton', 'parents must precede their children and the skeleton must have one root')
    unreal_bone_names(bones)
    if hierarchy_sha256(bones, parents) != rig['hierarchy_sha256']:
        _refuse('rig.identity', 'rig.hierarchy_sha256 does not describe the skeleton file')
    if skeleton.get('units') != 'cm' or skeleton.get('up_axis') != 'Z' or skeleton.get('rotation') != 'xyzw':
        _refuse('units', 'the skeleton must be in UE-local centimetres, Z up, xyzw quaternions')
    rest = _load_json(_resolve(root, rig['files']['rest_pose']['path']), 'rig rest pose')
    if not isinstance(rest, dict) or rest.get('schema') != REST_SCHEMA or rest.get('bones') != bones:
        _refuse('rig.rest', f'the rest pose must be {REST_SCHEMA} over the same bones')
    local, component = rest.get('rest_local'), rest.get('component_cm')
    if not isinstance(local, dict) or not isinstance(component, dict) or set(local) != set(bones) \
            or set(component) != set(bones):
        _refuse('rig.rest', 'the rest pose must give a local transform and a component position for every bone')
    for name in bones:
        _vector(local[name], f'rest_local[{name}]', 7)
        _vector(component[name], f'component_cm[{name}]', 3)
    if rest_pose_sha256(local, bones) != rig['rest_pose_sha256']:
        _refuse('rig.identity', 'rig.rest_pose_sha256 does not describe the rest pose file')
    chained = rest_component_cm(bones, parents, local)
    for name in bones:
        if math.dist(chained[name], component[name]) > 1e-3:
            _refuse('rig.rest', f'component_cm[{name}] is not where the local rest transforms put it')
    skeleton_rest = skeleton.get('rest_local')
    if not isinstance(skeleton_rest, dict) or set(skeleton_rest) != set(bones):
        _refuse('rig.identity', 'the skeleton file must give a local rest transform for every bone')
    for name in bones:
        _vector(skeleton_rest[name], f'skeleton rest_local[{name}]', 7)
    if rest_pose_sha256(skeleton_rest, bones) != rig['rest_pose_sha256']:
        _refuse('rig.identity', 'the skeleton and rest pose files disagree about the rest pose')
    for clip in manifest['clips']:
        for contact in clip['contacts']:
            chain = contact['chain']
            if not set(chain) <= set(bones):
                _refuse('contact.chain', f'clip {clip["id"]}: contact chain {chain} names bones the rig does not have')
            if parents[bones.index(chain[1])] != bones.index(chain[0]) or \
                    parents[bones.index(chain[2])] != bones.index(chain[1]):
                _refuse('contact.chain', f'clip {clip["id"]}: contact chain {chain} is not one parent-to-child limb')
        for curve in clip['curves']:
            data = _load_json(_resolve(root, curve['path']), f'curve {curve["name"]}')
            if (not isinstance(data, dict) or data.get('schema') != CURVE_SCHEMA or data.get('name') != curve['name']
                    or data.get('clip_id') != clip['id']):
                _refuse('curve.content', f'curve {curve["name"]} must be {CURVE_SCHEMA} for clip {clip["id"]}')
            values = data.get('values')
            if data.get('fps') != clip['fps'] or not isinstance(values, list) or len(values) != clip['frames']:
                _refuse('curve.content', f'curve {curve["name"]} needs one value per frame at the clip rate')
            if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values):
                _refuse('curve.content', f'curve {curve["name"]} has a non-finite value')
    return manifest


def stage_package(source: Path | str, staging_root: Path | str) -> tuple[Path, dict[str, Any]]:
    """Verify ``source``, copy it to a fresh folder under ``staging_root`` and verify the copy.

    Only the manifest and the files it binds are copied. A failure removes the copy.
    """
    source = Path(source).resolve()
    manifest = verify_package(source)
    staging_root = Path(staging_root)
    staging_root.mkdir(parents=True, exist_ok=True)
    final = staging_root / f'{manifest["package_id"]}-{uuid.uuid4().hex[:12]}'
    temporary = Path(tempfile.mkdtemp(prefix='.staging-', dir=staging_root))
    try:
        for relative in [MANIFEST] + [b['path'] for b in bindings(manifest)]:
            target = temporary / PurePosixPath(relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / PurePosixPath(relative), target)
        staged = verify_package(temporary)
        if canonical_sha256(staged) != canonical_sha256(manifest):
            _refuse('stage', 'the staged manifest differs from the source')
        os.replace(temporary, final)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return final, manifest


def clip_content_sha256(clip: dict[str, Any]) -> str:
    """Identity of a clip's content: every hash and timing fact, not its paths."""
    return canonical_sha256({
        'id': clip['id'], 'name': clip['name'], 'frames': clip['frames'], 'fps': clip['fps'],
        'root_motion': clip['root_motion'], 'fbx': clip['files']['fbx']['sha256'], 'glb': clip['files']['glb']['sha256'],
        'events': sorted([e['name'], e['kind'], e['time']['numerator'], e['time']['denominator']] for e in clip['events']),
        'contacts': sorted(canonical_sha256(c) for c in clip['contacts']),
        'curves': sorted([c['name'], c['sha256']] for c in clip['curves']),
    })


def empty_registry() -> dict[str, Any]:
    return {'schema': REGISTRY_SCHEMA, 'rig': None, 'clips': {}}


def plan_import(manifest: dict[str, Any], registry: dict[str, Any]) -> dict[str, Any]:
    """Decide what a (re)import does. Refuses the whole package on any unrelated replacement.

    Returns ``{'rig': 'establish' | 'same', 'clips': [{'id', 'action', 'revision', 'reason'}]}``
    where action is ``skip`` (identical content already imported), ``new`` (a clip id the
    target has never seen) or ``candidate`` (a changed clip, imported next to the old one).
    """
    if not isinstance(registry, dict) or registry.get('schema') != REGISTRY_SCHEMA:
        _refuse('registry', f'the target registry must be {REGISTRY_SCHEMA}')
    rig = manifest['rig']
    identity = {'hierarchy_sha256': rig['hierarchy_sha256'], 'rest_pose_sha256': rig['rest_pose_sha256']}
    known = registry.get('rig')
    if known is None:
        rig_action = 'establish'
    elif {k: known.get(k) for k in identity} == identity:
        rig_action = 'same'
    else:
        changed = 'hierarchy' if known.get('hierarchy_sha256') != identity['hierarchy_sha256'] else 'rest pose'
        _refuse('reimport.rig', f'the package rig differs from the target rig ({changed}); '
                'a different rig is an unrelated replacement')
    names = {entry['name']: clip_id for clip_id, entry in registry['clips'].items()}
    plan = []
    for clip in manifest['clips']:
        content = clip_content_sha256(clip)
        entry = registry['clips'].get(clip['id'])
        owner = names.get(clip['name'])
        if owner is not None and owner != clip['id']:
            _refuse('reimport.name', f'clip name {clip["name"]!r} belongs to clip id {owner!r}; '
                    f'{clip["id"]!r} under the same name is an unrelated replacement')
        if entry is None:
            plan.append({'id': clip['id'], 'action': 'new', 'revision': clip['revision'], 'content_sha256': content,
                         'reason': 'a clip id the target has not seen'})
            continue
        if entry['name'] != clip['name']:
            _refuse('reimport.name', f'clip id {clip["id"]!r} was imported as {entry["name"]!r}, '
                    f'not {clip["name"]!r}')
        revisions = entry['revisions']
        same = [r for r in revisions if r['content_sha256'] == content]
        if same:
            plan.append({'id': clip['id'], 'action': 'skip', 'revision': same[0]['revision'], 'content_sha256': content,
                         'reason': f'identical to revision {same[0]["revision"]}'})
            continue
        latest = max(r['revision'] for r in revisions)
        if clip['revision'] <= latest:
            _refuse('reimport.revision', f'clip {clip["id"]!r} revision {clip["revision"]} has different content '
                    f'from what is imported (latest revision {latest}); a change needs a new revision')
        plan.append({'id': clip['id'], 'action': 'candidate', 'revision': clip['revision'], 'content_sha256': content,
                     'reason': f'changed since revision {latest}; imported beside it as a candidate'})
    return {'rig': rig_action, 'clips': plan}


def record_import(registry: dict[str, Any], manifest: dict[str, Any], plan: dict[str, Any],
                  assets: dict[str, str], rig_asset: str | None) -> dict[str, Any]:
    """The registry after a successful import. ``assets`` maps clip id to its engine asset."""
    updated = json.loads(json.dumps(registry))
    if plan['rig'] == 'establish':
        updated['rig'] = {'hierarchy_sha256': manifest['rig']['hierarchy_sha256'],
                          'rest_pose_sha256': manifest['rig']['rest_pose_sha256'],
                          'skeleton_profile': manifest['rig']['skeleton_profile'], 'asset': rig_asset,
                          'package_id': manifest['package_id']}
    by_id = {c['id']: c for c in manifest['clips']}
    for step in plan['clips']:
        if step['action'] == 'skip':
            continue
        clip = by_id[step['id']]
        entry = updated['clips'].setdefault(clip['id'], {'name': clip['name'], 'revisions': []})
        entry['revisions'].append({'revision': clip['revision'], 'content_sha256': step['content_sha256'],
                                   'asset': assets[clip['id']], 'package_id': manifest['package_id'],
                                   'fbx_sha256': clip['files']['fbx']['sha256']})
    return updated


def write_json_atomic(path: Path | str, value: Any) -> None:
    """Write JSON beside the target and replace it in one step."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(handle, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, indent=1, allow_nan=False)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


# --- The event firing rule ---------------------------------------------------------

def event_time(event: dict[str, Any]) -> Fraction:
    return Fraction(event['time']['numerator'], event['time']['denominator'])


def fire_tick(time: Fraction, tick_hz: int, start_tick: int = 0) -> int:
    """The tick an event fires on: the first fixed tick at or after its exact time.

    A playback that starts on tick ``s`` is at ``(k - s) / tick_hz`` seconds on tick
    ``k``; the event fires on ``s + ceil(time * tick_hz)``. Integer arithmetic only, so
    an event that falls exactly on a tick fires on that tick, never the next.
    """
    if not isinstance(time, Fraction) or time < 0:
        raise ValueError('event time must be a non-negative Fraction')
    if not isinstance(tick_hz, int) or tick_hz <= 0:
        raise ValueError('tick rate must be a positive integer')
    scaled = time * tick_hz
    return start_tick + -(-scaled.numerator // scaled.denominator)


def cancel_tick(time: Fraction, tick_hz: int, start_tick: int = 0) -> int:
    """The tick a cancellation requested at ``time`` takes effect on (also the first at or after it)."""
    return fire_tick(time, tick_hz, start_tick)


def dispatch(events: Iterable[dict[str, Any]], tick_hz: int, duration: Fraction, start_tick: int = 0,
             cancel_at: Fraction | None = None, contact: tuple[str, str] | None = None) -> dict[str, Any]:
    """Replay one playback at a fixed tick: which events fire on which tick, once each.

    An event fires on its :func:`fire_tick` while the playback is active. A cancellation
    takes effect on its own tick and wins over an event on the same tick; nothing fires
    after it. An open contact is released exactly once: by its closing event, or by the
    cancellation, or by the end of the clip.
    """
    end = fire_tick(duration, tick_hz, start_tick)
    stop = cancel_tick(cancel_at, tick_hz, start_tick) if cancel_at is not None else None
    if stop is not None and stop > end:
        stop = None  # the playback had already ended; there is nothing to cancel
    schedule = sorted(((fire_tick(event_time(e), tick_hz, start_tick), e['name']) for e in events))
    fired, released = [], []
    open_contact = False
    for tick, name in schedule:
        if stop is not None and tick >= stop:
            break
        if tick > end:
            break
        fired.append({'name': name, 'tick': tick})
        if contact and name == contact[0]:
            open_contact = True
        elif contact and name == contact[1] and open_contact:
            open_contact = False
            released.append({'by': name, 'tick': tick})
    if open_contact:
        released.append({'by': 'cancel' if stop is not None else 'end', 'tick': stop if stop is not None else end})
    return {'tick_hz': tick_hz, 'start_tick': start_tick, 'end_tick': end, 'cancel_tick': stop,
            'fired': fired, 'contact_released': released}
