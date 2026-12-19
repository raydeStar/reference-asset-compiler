"""An inspected animation recipe, built from one licensed library GLB.

A studio asks for this through ``rac run-stage animation-recipe``. The request
names the library file and its license evidence by hash, the clips to keep and the
rate to sample them at, and any declared events. The compiler binds the library as
a native authority (a .blend and a UE-local packet of the named clips), writes an
``animation-recipe.v1`` for it and inspects that recipe in Blender, which adds the
skeleton. The inspected recipe is what ``interaction-candidate`` reads.

The studio sends no native file, no packet and no license record of its own: the
compiler makes and binds all of them. Nothing here edits a clip or approves one.
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

from .animation_workflow import OPEN_DATA, SCHEMA, binding

OPERATION = 'animation-recipe'
REQUEST_SCHEMA = 'reference-asset-compiler.animation-recipe-request.v1'
RECEIPT_SCHEMA = 'reference-asset-compiler.animation-recipe-receipt.v1'
SUPPORTED_REQUESTS = (REQUEST_SCHEMA,)
FIELDS = {'schema', 'request_id', 'library', 'license', 'clips', 'rate', 'events', 'asset'}
EVENTS_SCHEMA = 'reference-asset-compiler.declared-events.v1'
COORDINATES = {'units': 'cm', 'up': 'Z', 'rotation': 'xyzw', 'space': 'UE-local'}
BASELINE_INTENT = 'Baseline only: preserve the library clips exactly as authored; no edit, no artistic claim.'


class RecipeRefused(ValueError):
    """The request cannot become an inspected recipe."""


def _binding(value, label):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        raise RecipeRefused(f'{label} must be a {{path, sha256}} binding')
    if not isinstance(value['path'], str) or not value['path'].strip():
        raise RecipeRefused(f'{label}.path must name a file')
    digest = value['sha256']
    if not isinstance(digest, str) or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
        raise RecipeRefused(f'{label}.sha256 must be 64 lower-case hexadecimal characters')
    return value


def validate_request(request: dict[str, Any]) -> dict[str, Any]:
    """Check the request's shape before anything is read from disk."""
    if not isinstance(request, dict):
        raise RecipeRefused('the request must be a JSON object')
    schema = request.get('schema')
    if schema not in SUPPORTED_REQUESTS:
        raise RecipeRefused(f'unsupported request {schema!r}; this compiler accepts {", ".join(SUPPORTED_REQUESTS)}')
    unknown = sorted(set(request) - FIELDS)
    if unknown:
        raise RecipeRefused(f'unknown request fields: {", ".join(unknown)}')
    if 'license' not in request or request['license'] in (None, {}):
        raise RecipeRefused('the library needs license evidence: give license.id and license.evidence')
    missing = sorted(FIELDS - {'events'} - set(request))
    if missing:
        raise RecipeRefused(f'missing request fields: {", ".join(missing)}')
    if not isinstance(request['request_id'], str) or not request['request_id'].strip():
        raise RecipeRefused("request_id must name the caller's attempt")
    if not isinstance(request['asset'], str) or not request['asset'].strip():
        raise RecipeRefused('asset must label the character in words')
    library = _binding(request['library'], 'library')
    if not library['path'].lower().endswith('.glb'):
        raise RecipeRefused('library must be a .glb file; this route binds a GLB library')
    license_ = request['license']
    if not isinstance(license_, dict) or set(license_) != {'id', 'evidence'}:
        raise RecipeRefused('license must give id and evidence, nothing else')
    if license_['id'] not in OPEN_DATA:
        raise RecipeRefused(f"license {license_['id']!r} is not admitted for library motion; "
                            f"admitted: {', '.join(sorted(OPEN_DATA))}")
    _binding(license_['evidence'], 'license.evidence')
    clips = request['clips']
    if not isinstance(clips, list) or not clips or not all(isinstance(c, str) and c.strip() for c in clips):
        raise RecipeRefused('clips must list one or more clip names')
    if len(set(clips)) != len(clips):
        raise RecipeRefused('clips must not repeat a name')
    if any(',' in c for c in clips):
        raise RecipeRefused('a clip name may not contain a comma')
    rate = request['rate']
    if not isinstance(rate, dict) or set(rate) != {'numerator', 'denominator'} or not all(
            isinstance(rate[k], int) and not isinstance(rate[k], bool) and rate[k] > 0 for k in rate):
        raise RecipeRefused('rate needs positive integer numerator and denominator')
    if rate['numerator'] % rate['denominator']:
        raise RecipeRefused(f"rate {rate['numerator']}/{rate['denominator']} is not a whole number of frames per "
                            'second; the native route samples whole frames')
    fps = rate['numerator'] // rate['denominator']
    if not 1 <= fps <= 240:
        raise RecipeRefused('rate must be between 1 and 240 frames per second')
    events = request.get('events', {})
    if not isinstance(events, dict):
        raise RecipeRefused('events must map clip names to their declared events')
    for clip, items in events.items():
        if clip not in clips:
            raise RecipeRefused(f'events name clip {clip!r}, which is not requested')
        if not isinstance(items, list):
            raise RecipeRefused(f'events for {clip} must be a list')
        names = []
        for item in items:
            if not isinstance(item, dict) or set(item) != {'name', 'source_s'}:
                raise RecipeRefused(f'each event for {clip} gives name and source_s only')
            if not isinstance(item['name'], str) or not item['name'].strip():
                raise RecipeRefused(f'an event for {clip} has no name')
            value = item['source_s']
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise RecipeRefused(f"event {item['name']} on {clip} needs a non-negative source_s")
            names.append(item['name'])
        if len(set(names)) != len(names):
            raise RecipeRefused(f'events for {clip} must have unique names')
    return request


def frames_per_second(request: dict[str, Any]) -> int:
    rate = request['rate']
    return rate['numerator'] // rate['denominator']


def declared_events(request: dict[str, Any]) -> dict[str, Any]:
    """The request's events in the declared-events form the native binder reads."""
    return {'schema': EVENTS_SCHEMA,
            'note': 'Declared by the requesting studio and carried beside the clip; not detected.',
            'clips': {clip: [{'name': e['name'], 'time_s': float(e['source_s'])} for e in items]
                      for clip, items in (request.get('events') or {}).items() if items}}


def read_glb_json(path: Path) -> dict[str, Any]:
    """The JSON chunk of a binary glTF, read without Blender."""
    with Path(path).open('rb') as stream:
        header = stream.read(12)
        if len(header) != 12:
            raise RecipeRefused(f'{Path(path).name} is not a binary glTF file')
        magic, version, _ = struct.unpack('<4sII', header)
        if magic != b'glTF' or version != 2:
            raise RecipeRefused(f'{Path(path).name} is not a glTF 2 binary file')
        chunk = stream.read(8)
        if len(chunk) != 8:
            raise RecipeRefused(f'{Path(path).name} has no JSON chunk')
        length, kind = struct.unpack('<II', chunk)
        if kind != 0x4E4F534A:
            raise RecipeRefused(f'{Path(path).name} does not start with a JSON chunk')
        try:
            return json.loads(stream.read(length).decode('utf-8'))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RecipeRefused(f'{Path(path).name} has an unreadable JSON chunk: {error}') from error


def armature_count(document: dict[str, Any]) -> int:
    """How many armatures the skins make: skins that share a joint are one armature."""
    groups: list[set[int]] = []
    for skin in document.get('skins', []):
        joints = set(skin.get('joints', []))
        touching = [g for g in groups if g & joints]
        for group in touching:
            groups.remove(group)
            joints |= group
        groups.append(joints)
    return len(groups)


def check_library(document: dict[str, Any], clips: list[str], name: str) -> None:
    """Refuse before Blender starts: a clip the file does not hold, or more than one armature."""
    armatures = armature_count(document)
    if armatures != 1:
        raise RecipeRefused(f'{name} holds {armatures} armatures; one is required')
    held = [a.get('name') for a in document.get('animations', [])]
    # Blender names an imported action after the glTF animation, sometimes with an object prefix.
    absent = [c for c in clips if not any(h == c or (isinstance(h, str) and h.endswith('|' + c)) for h in held)]
    if absent:
        shown = ', '.join(sorted(h for h in held if isinstance(h, str))[:40])
        raise RecipeRefused(f'clip {", ".join(absent)} is not in {name}; it holds: {shown}')


def native_command(blender: str, trace_script: Path, library: Path, clips: list[str], fps: int,
                   events: Path | None, out: Path) -> list[str]:
    """Blender binding the library as the native authority: native.blend, clips.json, trace-native.json."""
    command = [blender, '-b', '--factory-startup', '--python-exit-code', '1', '--python', str(trace_script), '--',
               'native', '--library', str(library), '--clips', ','.join(clips), '--fps', str(fps)]
    if events is not None:
        command += ['--events', str(events)]
    return command + ['--out', str(out)]


def library_recipe(asset: str, native: Path, library: Path, license_id: str, license_evidence: Path,
                   clips: list[str], binder: Path, code_license: Path, pose_intent: str = BASELINE_INTENT):
    """The animation-recipe.v1 for a library bound by the native binder, before inspection."""
    return {'schema': SCHEMA, 'asset': asset,
            'packet': binding(native / 'clips.json'), 'character': binding(native / 'native.blend'),
            'coordinates': dict(COORDINATES), 'pose_intent': pose_intent,
            'provider': {'kind': 'licensed-library', 'dependencies_complete': True, 'components': [
                {'name': 'library', 'role': 'motion', 'license': license_id,
                 'artifact': binding(library), 'license_evidence': binding(license_evidence)},
                {'name': binder.name, 'role': 'code', 'license': 'MIT',
                 'artifact': binding(binder), 'license_evidence': binding(code_license)}]},
            'mapping': [], 'skeleton': None, 'operations': [],
            'benchmark': {name: {'contacts': []} for name in clips},
            'review': {'status': 'pending', 'gameplay_tested': False}}


def describe_inspected(recipe: dict[str, Any], packet: dict[str, Any], skeleton: dict[str, Any],
                       clips: list[str]) -> dict[str, Any]:
    """The skeleton and clip facts a studio checks before it asks for a candidate."""
    described = {}
    for name in clips:
        clip = packet['clips'][name]
        described[name] = {'duration_s': (clip['frames'] - 1) / clip['fps'], 'frame_count': clip['frames'],
                           'rate': {'numerator': int(clip['fps']), 'denominator': 1},
                           'root_motion': bool(clip['root_motion']), 'in_place': not clip['root_motion'],
                           'loop': bool(clip['loop']),
                           'events': [{'name': e['name'], 'source_s': float(e['time_s'])}
                                      for e in clip.get('events', [])]}
    return {'skeleton': {'bone_count': len(skeleton['bones']), 'bones': list(skeleton['bones']),
                         'parents': list(skeleton['parents']), 'units': skeleton['units'],
                         'up_axis': skeleton['up_axis'], 'rotation': skeleton['rotation'],
                         'coordinates': dict(recipe['coordinates'])},
            'clips': described}
