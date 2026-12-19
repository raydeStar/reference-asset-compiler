# SPDX-License-Identifier: MIT
"""Build or verify a ``framewright.motion-package/1`` from RAC exports.

    python scripts/anim/motion_package.py build --spec build.json --output <package-dir> --blender <exe>
    python scripts/anim/motion_package.py verify <package-dir>
    python scripts/anim/motion_package.py plan <package-dir> --registry registry.json

``build`` reads a build spec (``reference-asset-compiler.motion-package-build.v1``)
naming, per clip, a RAC export directory made by ``animation_pipeline.py export``
(one clip each) and the packet it baked. It checks each export passed and kept
the library skeleton exactly, runs ``scripts/blender/unreal_target_export.py``
for the rest-pose rig FBX and one FBX per clip, copies each export's GLB, writes
the rig skeleton, the rest pose, the curves, path-free copies of every compiler
receipt and the licence evidence, then writes the manifest last and verifies the
whole folder. Nothing is written into an existing folder.

``verify`` runs the consumer's checks on a folder. ``plan`` prints what a
(re)import into a target with the given registry would do, or the refusal.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from reference_asset_compiler import __version__  # noqa: E402
from reference_asset_compiler import motion_package as mp  # noqa: E402
from reference_asset_compiler.io import read_json  # noqa: E402

BUILD_SCHEMA = 'reference-asset-compiler.motion-package-build.v1'
LOCAL = re.compile(r'([A-Za-z]:[\\/]|\\\\|/Users/|/home/)')


class BuildRefused(ValueError):
    pass


def redact(value):
    """A receipt with every local path reduced to ``<local>/<file name>``."""
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str) and LOCAL.search(value):
        return '<local>/' + re.split(r'[\\/]', value.rstrip('\\/'))[-1]
    return value


def component_positions(skeleton):
    """Rest positions in component space (UE-local cm) by chaining the local rest transforms."""
    transform = skeleton.get('armature_transform', [0, 0, 0, 0, 0, 0, 1])
    if any(abs(a - b) > 1e-9 for a, b in zip(transform, [0, 0, 0, 0, 0, 0, 1])):
        raise BuildRefused('the native rig object is not at the identity; component space would differ')
    return mp.rest_component_cm(skeleton['bones'], skeleton['parents'], skeleton['rest_local'])


def contact_alpha(frames, fps, interval, blend):
    """The weight the compiler's contact solver used at each source frame (animation_motion)."""
    start, end = interval
    values = []
    for frame in range(frames):
        t = frame / fps
        if t < start or t > end:
            values.append(0.0)
            continue
        weight = min(1.0, (t - start) / blend, (end - t) / blend) if blend else 1.0
        values.append(round(weight * weight * (3 - 2 * weight), 9))
    return values


def bind(path: Path, root: Path):
    return {'path': path.relative_to(root).as_posix(), 'sha256': mp.file_sha256(path), 'bytes': path.stat().st_size}


def write_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(value, stream, indent=1, allow_nan=False)
        stream.write('\n')


def blender_export(blender, mode, source, skeleton, out, report, clip=None, fps=30):
    command = [blender, '-b', '--factory-startup', '--python-exit-code', '1', '--python',
               str(ROOT / 'scripts/blender/unreal_target_export.py'), '--', mode, '--source', str(source),
               '--skeleton', str(skeleton), '--out', str(out), '--report', str(report), '--fps', str(fps)]
    if clip:
        command += ['--clip', clip]
    with report.with_suffix('.log').open('x', encoding='utf-8') as log:
        code = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, timeout=900, stdin=subprocess.DEVNULL,
                              cwd=ROOT).returncode
    if code or not report.is_file():
        raise BuildRefused(f'the Unreal-target {mode} export failed; see {report.with_suffix(".log")}')
    result = read_json(report)
    if not result.get('technical_passed'):
        raise BuildRefused(f'the Unreal-target {mode} export did not reopen within tolerance')
    return result


def checked_export(clip):
    export = Path(clip['export'])
    receipt = read_json(export / 'receipt.json')
    if not receipt.get('technical_passed'):
        raise BuildRefused(f'clip {clip["id"]}: its export did not pass its round trips')
    if receipt.get('armature_object_keyed') is not False or receipt.get('glb_animated_non_joints') != []:
        raise BuildRefused(f'clip {clip["id"]}: its GLB animates a node that is not a joint')
    rest = receipt.get('glb_rest_pose') or {}
    if (rest.get('identity') or {}).get('equal') is not True:
        raise BuildRefused(f'clip {clip["id"]}: its GLB does not keep the library skeleton exactly')
    packet = read_json(Path(clip['packet']))
    if mp.file_sha256(Path(clip['packet'])) != receipt.get('packet_sha256'):
        raise BuildRefused(f'clip {clip["id"]}: the packet named is not the one the export baked')
    source = packet['clips'][clip['action']]
    return export, receipt, read_json(export / 'skeleton.json'), source


def build(spec_path: Path, output: Path, blender: str):
    return build_spec(read_json(spec_path), output, blender)


def build_spec(spec: dict, output: Path, blender: str):
    """Build a package from a spec already read; the motion-package stage hands one over."""
    if spec.get('schema') != BUILD_SCHEMA:
        raise BuildRefused(f'the build spec must be {BUILD_SCHEMA}')
    if output.exists():
        raise BuildRefused('choose a fresh package folder; a package is never rewritten')
    work = output.with_name(output.name + '-work')
    if work.exists():
        raise BuildRefused(f'{work} exists; choose a fresh package folder')
    work.mkdir(parents=True)
    staging = work / 'package'
    exports = {c['id']: checked_export(c) for c in spec['clips']}
    skeletons = {cid: e[2] for cid, e in exports.items()}
    first = next(iter(skeletons.values()))
    identity = (mp.hierarchy_sha256(first['bones'], first['parents']), mp.rest_pose_sha256(first['rest_local'], first['bones']))
    for cid, skeleton in skeletons.items():
        if (mp.hierarchy_sha256(skeleton['bones'], skeleton['parents']),
                mp.rest_pose_sha256(skeleton['rest_local'], skeleton['bones'])) != identity:
            raise BuildRefused(f'clip {cid} was exported on another skeleton or rest pose')
    rig_export, _, rig_skeleton, _ = exports[spec['rig_from']]
    (staging / 'rig').mkdir(parents=True)
    write_json(staging / 'rig/skeleton.json', rig_skeleton)
    write_json(staging / 'rig/rest-pose.json', {
        'schema': mp.REST_SCHEMA, 'bones': rig_skeleton['bones'], 'units': 'cm', 'up_axis': 'Z',
        'rotation': 'xyzw', 'space': 'UE component space', 'rest_local': rig_skeleton['rest_local'],
        'component_cm': component_positions(rig_skeleton)})
    rig_report = blender_export(blender, 'rig', rig_export / 'animated.blend', rig_export / 'skeleton.json',
                                staging / 'rig/rig.fbx', work / 'rig-unreal.json')
    (staging / 'receipts').mkdir()
    write_json(staging / 'receipts/rig-unreal-export.json', redact(rig_report))
    clips = []
    for clip in spec['clips']:
        export, receipt, _, source = exports[clip['id']]
        fps = Fraction(clip['fps']['numerator'], clip['fps']['denominator'])
        if Fraction(source['fps']).limit_denominator(1000) != fps or source['frames'] < 2:
            raise BuildRefused(f'clip {clip["id"]}: its rate disagrees with the packet')
        (staging / 'clips').mkdir(exist_ok=True)
        fbx, glb = staging / f'clips/{clip["id"]}.fbx', staging / f'clips/{clip["id"]}.glb'
        report = blender_export(blender, 'clip', export / 'animated.blend', export / 'skeleton.json', fbx,
                                work / f'{clip["id"]}-unreal.json', clip=clip['action'], fps=int(fps))
        if report['frames'] != source['frames']:
            raise BuildRefused(f'clip {clip["id"]}: the FBX has {report["frames"]} frames, the packet {source["frames"]}')
        shutil.copyfile(export / 'animated.glb', glb)
        write_json(staging / f'receipts/{clip["id"]}-export.json', redact(receipt))
        write_json(staging / f'receipts/{clip["id"]}-unreal-export.json', redact(report))
        receipts = [f'receipts/{clip["id"]}-export.json', f'receipts/{clip["id"]}-unreal-export.json']
        for extra in clip.get('receipts', []):
            target = staging / 'receipts' / f'{clip["id"]}-{Path(extra).name}'
            write_json(target, redact(read_json(Path(extra))))
            receipts.append(target.relative_to(staging).as_posix())
        root = source['tracks'].get('root')
        travel = [round(root[-1][i] - root[0][i], 6) for i in range(3)] if root else [0.0, 0.0, 0.0]
        events = []
        for event in clip['events']:
            time = Fraction(event['time']['numerator'], event['time']['denominator'])
            events.append({'name': event['name'], 'kind': event['kind'], 'time': event['time'],
                           'frame': float(time * fps), 'time_s': float(time)})
        names = {e['name']: e for e in events}
        contacts = [dict(c, opens_frame=names[c['opens_event']]['frame'],
                         closes_frame=names[c['closes_event']]['frame']) for c in clip.get('contacts', [])]
        curves = []
        for curve in clip.get('curves', []):
            if curve['source'] != 'contact_alpha':
                raise BuildRefused(f'clip {clip["id"]}: unknown curve source {curve["source"]!r}')
            path = staging / f'curves/{clip["id"]}-{curve["name"]}.json'
            write_json(path, {'schema': mp.CURVE_SCHEMA, 'name': curve['name'], 'clip_id': clip['id'],
                              'fps': clip['fps'], 'meaning': curve['meaning'],
                              'values': contact_alpha(source['frames'], float(fps), curve['interval_s'],
                                                      curve['blend_s'])})
            curves.append({'name': curve['name'], **bind(path, staging)})
        clips.append({'id': clip['id'], 'name': clip['name'], 'revision': clip['revision'],
                      'frames': source['frames'], 'fps': clip['fps'],
                      'duration_s': float((source['frames'] - 1) / fps), 'root_motion': clip['root_motion'],
                      'root_travel_cm': travel, 'files': {'fbx': bind(fbx, staging), 'glb': bind(glb, staging)},
                      'events': events, 'contacts': contacts, 'curves': curves,
                      '_receipts': receipts})
    license_path = Path(spec['license']['evidence'])
    (staging / 'license').mkdir()
    shutil.copyfile(license_path, staging / 'license' / license_path.name)
    write_json(staging / 'receipts/build.json', {
        'schema': BUILD_SCHEMA, 'producer_script_sha256': mp.file_sha256(Path(__file__)),
        'spec': redact(spec), 'rig_from': spec['rig_from'], 'human_approved': False})
    receipt_paths = ['receipts/build.json', 'receipts/rig-unreal-export.json']
    for extra in spec.get('receipts', []):
        # Package-level records a caller adds, such as its own path-free provenance.
        if not re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,48}\.json', extra.get('name', '')) or \
                (staging / 'receipts' / extra['name']).exists():
            raise BuildRefused(f'a package receipt needs a fresh lower-case .json name, not {extra.get("name")!r}')
        write_json(staging / 'receipts' / extra['name'], redact(read_json(Path(extra['path']))))
        receipt_paths.append(f'receipts/{extra["name"]}')
    for clip in clips:
        receipt_paths += clip.pop('_receipts')
    manifest = {
        'schema': mp.SCHEMA, 'package_id': spec['package_id'], 'created': spec['created'],
        'producer': {'name': 'reference-asset-compiler', 'version': __version__},
        'formats': {k: dict(v) for k, v in mp.FORMATS.items()},
        'rig': {'skeleton_profile': spec['skeleton_profile'], 'bone_count': len(rig_skeleton['bones']),
                'hierarchy_sha256': identity[0], 'rest_pose_sha256': identity[1],
                'files': {'skeleton': bind(staging / 'rig/skeleton.json', staging),
                          'rest_pose': bind(staging / 'rig/rest-pose.json', staging),
                          'fbx': bind(staging / 'rig/rig.fbx', staging)}},
        'clips': clips,
        'receipts': [bind(staging / p, staging) for p in receipt_paths],
        'license': {'id': spec['license']['id'],
                    'evidence': bind(staging / 'license' / license_path.name, staging)}}
    mp.validate_manifest(manifest)
    write_json(staging / mp.MANIFEST, manifest)
    leaks = scan_local_paths(staging)
    if leaks:
        raise BuildRefused(f'package files carry local paths: {leaks[:4]}')
    mp.verify_package(staging)
    staging.rename(output)
    return manifest


def scan_local_paths(root: Path):
    """Files under ``root`` whose bytes carry a user-profile path."""
    tokens = (b':\\Users\\', b':/Users/', b'\\\\Users\\\\', b'/home/', b'C:\\\\Users')
    return sorted(p.relative_to(root).as_posix() for p in root.rglob('*')
                  if p.is_file() and any(t in p.read_bytes() for t in tokens))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    b = sub.add_parser('build')
    b.add_argument('--spec', type=Path, required=True)
    b.add_argument('--output', type=Path, required=True)
    b.add_argument('--blender', required=True)
    v = sub.add_parser('verify')
    v.add_argument('package', type=Path)
    p = sub.add_parser('plan')
    p.add_argument('package', type=Path)
    p.add_argument('--registry', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'build':
            manifest = build(args.spec.resolve(), args.output.resolve(), args.blender)
            print(json.dumps({'package_id': manifest['package_id'], 'clips': [c['id'] for c in manifest['clips']]}))
            print('MOTION_PACKAGE_BUILT')
        elif args.command == 'verify':
            manifest = mp.verify_package(args.package)
            leaks = scan_local_paths(args.package.resolve())
            if leaks:
                raise mp.PackageRefused('private', f'files carry local paths: {leaks[:4]}')
            print(json.dumps({'package_id': manifest['package_id'], 'verified': True}))
        else:
            manifest = mp.verify_package(args.package)
            registry = read_json(args.registry) if args.registry else mp.empty_registry()
            print(json.dumps(mp.plan_import(manifest, registry), indent=1))
    except (BuildRefused, mp.PackageRefused) as refused:
        print(f'[MOTION-PACKAGE] REFUSED: {refused}')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
