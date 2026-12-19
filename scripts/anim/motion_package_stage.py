# SPDX-License-Identifier: MIT
"""The motion-package stage: one approved interaction candidate, packaged for a game engine.

    rac run-stage motion-package --source request.json --output <package-folder>
        --report receipt.json --blender <blender.exe>

The request (reference-asset-compiler.motion-package-request.v1) binds, by hash,
the receipt an ``interaction-candidate`` run wrote, and says what the caller
decided: the package and clip identity, the revision, each event's kind and exact
time as a fraction, the licence evidence and a path-free provenance record. The
stage checks every one of those against its own receipt and attempt files, then
builds a ``framewright.motion-package/1`` folder with ``motion_package.build_spec``:
a rest-pose rig FBX, the clip as an Unreal-target FBX and as the candidate's GLB,
the contact with its limb, offset and anchor, its weight curve one value a frame,
and path-free copies of every receipt. The folder is verified before it is handed
over, and nothing is ever written into an existing folder.

A refusal prints "[MOTION-PACKAGE] FAILED: <reason>", leaves no package and exits 1.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts/anim'))
from reference_asset_compiler import motion_package as mp  # noqa: E402
from reference_asset_compiler.io import read_json, write_retained_json  # noqa: E402
import motion_package as builder  # noqa: E402

REQUEST_SCHEMA = 'reference-asset-compiler.motion-package-request.v1'
RECEIPT_SCHEMA = 'reference-asset-compiler.motion-package-receipt.v1'
INTERACTION_RECEIPT = 'reference-asset-compiler.interaction-receipt.v1'
OPERATION = 'motion-package'
CONTRACT_VERSION = 1
EVENT_TOLERANCE_S = 1e-6
REQUEST_FIELDS = {'schema', 'request_id', 'package_id', 'created', 'skeleton_profile', 'interaction', 'clip',
                  'license', 'provenance'}
CLIP_FIELDS = {'id', 'name', 'revision', 'events', 'weight_curve'}


class PackageStageRefused(ValueError):
    pass


def refuse(message):
    raise PackageStageRefused(message)


def file_binding(value, label):
    if not isinstance(value, dict) or set(value) != {'path', 'sha256'}:
        refuse(f'{label} must be {{path, sha256}}')
    path = Path(value['path'])
    if not path.is_file():
        refuse(f'{label} names a file that does not exist')
    if mp.file_sha256(path) != str(value['sha256']).lower():
        refuse(f'{label} does not match the sha256 the request names')
    return path


def fraction(value, label):
    if not isinstance(value, dict) or set(value) != {'numerator', 'denominator'} \
            or not all(isinstance(value[k], int) and not isinstance(value[k], bool) for k in value) \
            or value['denominator'] < 1 or value['numerator'] < 0:
        refuse(f'{label} must be a fraction of whole numbers, such as {{"numerator": 15, "denominator": 24}}')
    return Fraction(value['numerator'], value['denominator'])


def validate_request(request):
    """Refuse a malformed request before any file is read."""
    if not isinstance(request, dict) or request.get('schema') != REQUEST_SCHEMA:
        refuse(f'expected a {REQUEST_SCHEMA}')
    missing, extra = REQUEST_FIELDS - set(request), set(request) - REQUEST_FIELDS
    if missing or extra:
        refuse(f'the request is missing {sorted(missing)} or has unknown fields {sorted(extra)}')
    if not isinstance(request['request_id'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{7,127}',
                                                                       request['request_id']):
        refuse('request_id must be 8 to 128 letters, digits, dots, dashes or underscores')
    if not isinstance(request['package_id'], str) or not mp.ID_PATTERN.match(request['package_id']):
        refuse('package_id must be a lower-case slug')
    if not isinstance(request['created'], str) or not mp.CREATED_PATTERN.match(request['created']):
        refuse('created must be a UTC time such as 2026-12-18T07:00:00Z')
    if not isinstance(request['skeleton_profile'], str) or not mp.ID_PATTERN.match(request['skeleton_profile']):
        refuse('skeleton_profile must be a lower-case slug')
    if not isinstance(request['interaction'], dict) or set(request['interaction']) != {'receipt'}:
        refuse('interaction must name only the receipt of the interaction-candidate run')
    clip = request['clip']
    if not isinstance(clip, dict) or set(clip) != CLIP_FIELDS:
        refuse(f'clip must give exactly {sorted(CLIP_FIELDS)}')
    if not isinstance(clip['id'], str) or not mp.ID_PATTERN.match(clip['id']):
        refuse('clip.id must be a lower-case slug')
    if not isinstance(clip['name'], str) or not mp.NAME_PATTERN.match(clip['name']):
        refuse('clip.name must be an asset-safe name')
    if not isinstance(clip['revision'], int) or isinstance(clip['revision'], bool) or clip['revision'] < 1:
        refuse('clip.revision must be a whole number from 1')
    if not isinstance(clip['weight_curve'], str) or not mp.NAME_PATTERN.match(clip['weight_curve']):
        refuse('clip.weight_curve must be an asset-safe curve name')
    if not isinstance(clip['events'], list) or not clip['events']:
        refuse('clip.events must list the events the candidate covers')
    names = set()
    for index, event in enumerate(clip['events']):
        label = f'clip.events[{index}]'
        if not isinstance(event, dict) or set(event) != {'name', 'kind', 'time'}:
            refuse(f'{label} must be {{name, kind, time}}')
        if not isinstance(event['name'], str) or not mp.EVENT_NAME_PATTERN.match(event['name']) or event['name'] in names:
            refuse(f'{label}.name must be a unique event name')
        names.add(event['name'])
        if event['kind'] not in mp.EVENT_KINDS:
            refuse(f'{label}.kind must be one of {", ".join(mp.EVENT_KINDS)}')
        fraction(event['time'], f'{label}.time')
    license_ = request['license']
    if not isinstance(license_, dict) or set(license_) != {'id', 'evidence'} or license_['id'] not in mp.OPEN_DATA:
        refuse(f'license must be {{id, evidence}} with an admitted id ({", ".join(sorted(mp.OPEN_DATA))})')
    if not isinstance(request['provenance'], dict):
        refuse('provenance must be an object')
    for where, text in mp._strings(request['provenance'], 'provenance'):
        if mp.PRIVATE.search(text):
            refuse(f'{where} looks like a local path; provenance travels with the package')
    return request


def interaction_parts(receipt, receipt_path):
    """What the stage reads from its own interaction receipt, each part checked against its files."""
    if receipt.get('schema') != INTERACTION_RECEIPT:
        refuse(f'the interaction receipt must be {INTERACTION_RECEIPT}')
    if receipt.get('human_approved') is not False:
        refuse('the interaction receipt claims a human approval; approval is the studio\'s, never the compiler\'s')
    identity = receipt.get('skeleton_identity') or {}
    if identity.get('equal') is not True or identity.get('animated_non_joints') != []:
        refuse('this candidate was made before its export kept the library skeleton exactly; make the candidate '
               'again with this compiler')
    attempt = Path(str(receipt.get('attempt_directory') or ''))
    if not attempt.is_dir():
        refuse('the interaction attempt directory the receipt names is gone')
    exports = (receipt.get('exports') or {}).get('candidate') or {}
    for key in ('glb', 'blend'):
        bound = exports.get(key) or {}
        path = Path(str(bound.get('path') or ''))
        if not path.is_file() or mp.file_sha256(path) != bound.get('sha256'):
            refuse(f'the candidate {key} no longer matches the interaction receipt')
    output = receipt.get('output') or {}
    if output.get('sha256') != exports['glb']['sha256']:
        refuse('the interaction receipt hands over a different GLB than its candidate export')
    export = attempt / 'candidate-export'
    packet = attempt / 'candidate' / 'clips.json'
    if not (export / 'receipt.json').is_file() or not packet.is_file():
        refuse('the candidate export or its packet is missing from the attempt directory')
    motion = receipt.get('motion') or {}
    fps = motion.get('source_fps')
    if not isinstance(fps, int) or fps < 1 or motion.get('retimed') is not False:
        refuse('the interaction receipt must give a whole source rate and no retiming')
    return attempt, export, packet, fps


def checked_events(request_events, receipt):
    """The caller's events, each the compiler's own to within a microsecond, with the contact's edges named."""
    covered = {e['name']: e for e in receipt.get('events') or []}
    asked = {e['name'] for e in request_events}
    if asked != set(covered):
        refuse(f'the request must name exactly the events the candidate covers: {sorted(covered)}; '
               f'it names {sorted(asked)}')
    contact = receipt.get('contact') or {}
    edges = {contact.get('opens'): 'contact_open', contact.get('closes'): 'contact_close'}
    out = []
    for event in request_events:
        time = fraction(event['time'], f'event {event["name"]}.time')
        if abs(float(time) - float(covered[event['name']]['source_s'])) > EVENT_TOLERANCE_S:
            refuse(f'event {event["name"]} is at {float(time):.9f} s in the request but '
                   f'{covered[event["name"]]["source_s"]} s in the candidate')
        expected = edges.get(event['name'])
        if expected and event['kind'] != expected:
            refuse(f'event {event["name"]} is where the contact {expected.split("_")[1]}s, so its kind is {expected}')
        if not expected and event['kind'] in ('contact_open', 'contact_close'):
            refuse(f'event {event["name"]} is not an edge of the contact, so it cannot be {event["kind"]}')
        out.append({'name': event['name'], 'kind': event['kind'],
                    'time': {'numerator': time.numerator, 'denominator': time.denominator}})
    return sorted(out, key=lambda e: Fraction(e['time']['numerator'], e['time']['denominator']))


def build_spec(request, receipt_path, receipt, attempt, export, packet, fps, provenance_path):
    clip = request['clip']
    contact = receipt['contact']
    operation = receipt.get('operation') or {}
    effector = receipt.get('effector') or {}
    anchor = receipt.get('anchor') or {}
    interval, blend = operation.get('interval_s'), operation.get('blend_s')
    if not (isinstance(interval, list) and len(interval) == 2 and isinstance(blend, (int, float))):
        refuse('the interaction receipt does not say over which interval and blend the contact was solved')
    return {
        'schema': builder.BUILD_SCHEMA, 'created': request['created'],
        'skeleton_profile': request['skeleton_profile'],
        'license': {'id': request['license']['id'],
                    'evidence': str(file_binding(request['license']['evidence'], 'license.evidence'))},
        'rig_from': clip['id'], 'package_id': request['package_id'],
        'receipts': [{'name': 'provenance.json', 'path': str(provenance_path)}],
        'clips': [{
            'id': clip['id'], 'name': clip['name'], 'revision': clip['revision'], 'action': receipt['clip'],
            'export': str(export), 'packet': str(packet), 'fps': {'numerator': fps, 'denominator': 1},
            'root_motion': 'in_place', 'events': checked_events(clip['events'], receipt),
            'contacts': [{'effector': effector.get('name'), 'anchor_id': anchor.get('id'),
                          'opens_event': contact['opens'], 'closes_event': contact['closes'],
                          'chain': effector.get('chain'), 'effector_offset_cm': effector.get('offset_cm'),
                          'anchor_cm': anchor.get('position_cm'), 'weight_curve': clip['weight_curve']}],
            'curves': [{'name': clip['weight_curve'], 'source': 'contact_alpha', 'interval_s': interval,
                        'blend_s': blend, 'meaning': f'weight of the {effector.get("name")} hold on '
                                                     f'{anchor.get("id")}, as the compiler solved it'}],
            'receipts': [str(receipt_path)]}]}


def run(source: Path, output: Path, report: Path, blender: str):
    started = time.monotonic()
    request = validate_request(read_json(source))
    if output.exists() or report.exists():
        refuse('choose a fresh package folder and report; a package is never rewritten')
    receipt_path = file_binding(request['interaction']['receipt'], 'interaction.receipt')
    receipt = read_json(receipt_path)
    attempt, export, packet, fps = interaction_parts(receipt, receipt_path)
    with tempfile.TemporaryDirectory(prefix='rac-motion-package-') as scratch:
        provenance = Path(scratch) / 'provenance.json'
        provenance.write_text(json.dumps(request['provenance'], indent=1) + '\n', encoding='utf-8')
        spec = build_spec(request, receipt_path, receipt, attempt, export, packet, fps, provenance)
        try:
            manifest = builder.build_spec(spec, output, blender)
        except builder.BuildRefused as refused:
            refuse(str(refused))
    work = output.with_name(output.name + '-work')
    manifest_path = output / mp.MANIFEST
    clip = manifest['clips'][0]
    result = {
        'schema': RECEIPT_SCHEMA, 'operation': OPERATION, 'contract_version': CONTRACT_VERSION,
        'request_id': request['request_id'], 'request': {'path': str(source), 'sha256': mp.file_sha256(source)},
        'interaction': {'path': str(receipt_path), 'sha256': mp.file_sha256(receipt_path),
                        'request_id': receipt.get('request_id'), 'contact_passed': receipt.get('contact_passed')},
        'package': {'path': str(output), 'package_id': manifest['package_id'], 'schema': manifest['schema'],
                    'manifest': mp.MANIFEST, 'manifest_sha256': mp.file_sha256(manifest_path),
                    'files': len(mp.bindings(manifest)),
                    'bytes': sum(b['bytes'] for b in mp.bindings(manifest)) + manifest_path.stat().st_size,
                    'verified': True},
        'clip': {'id': clip['id'], 'name': clip['name'], 'revision': clip['revision'], 'frames': clip['frames'],
                 'fps': clip['fps'], 'root_motion': clip['root_motion'],
                 'content_sha256': mp.clip_content_sha256(clip), 'events': clip['events']},
        'rig': {k: manifest['rig'][k] for k in ('skeleton_profile', 'bone_count', 'hierarchy_sha256',
                                                 'rest_pose_sha256')},
        'work_directory': str(work), 'elapsed_seconds': round(time.monotonic() - started, 3),
        'human_approved': False, 'production_ready': False, 'gameplay_tested': False}
    write_retained_json(report, result)
    return result


def main(argv=None):
    argv = sys.argv[sys.argv.index('--') + 1:] if argv is None and '--' in sys.argv else (argv or sys.argv[1:])
    if len(argv) < 3:
        print('[MOTION-PACKAGE] FAILED: expected SOURCE OUTPUT REPORT [--blender PATH]')
        return 2
    source, output, report = (Path(a).resolve() for a in argv[:3])
    rest = argv[3:]
    blender = rest[rest.index('--blender') + 1] if '--blender' in rest else None
    try:
        if not blender:
            refuse('this stage needs Blender to write the Unreal-target FBX files')
        result = run(source, output, report, blender)
    except (PackageStageRefused, mp.PackageRefused) as refused:
        # Nothing to clean up: the builder only moves a finished, verified folder into place.
        print(f'[MOTION-PACKAGE] FAILED: {refused}')
        return 1
    except (ValueError, OSError, KeyError) as error:
        print(f'[MOTION-PACKAGE] FAILED: {error}')
        return 1
    print(json.dumps({'package_id': result['package']['package_id'],
                      'manifest_sha256': result['package']['manifest_sha256']}))
    print('MOTION_PACKAGE_COMPLETE')
    return 0


if __name__ == '__main__':
    sys.exit(main())
