"""Optional real-Blender check: derive_humanoid_landmarks.py without its overlays.

A one-shot build of a new character derives its rig landmarks from the proxy it
has just exported. The overlays render with EEVEE, which needs a GPU, so a CPU
build passes --no-overlays. The fixture is a capsule humanoid in T-pose
(torso, head, legs, arms), 1.8 m tall, standing on z=0.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BLENDER = os.environ.get('RAC_BLENDER')
pytestmark = pytest.mark.skipif(not BLENDER, reason='Set RAC_BLENDER for real Blender checks')


def blender(*args):
    result = subprocess.run([BLENDER, '-b', '--factory-startup', '--python-exit-code', '1', *map(str, args)],
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def make_humanoid(folder, coat=False):
    mesh = folder / 'humanoid.fbx'
    script = folder / 'make.py'
    script.write_text(f'''
import bpy, math
import numpy as np
bpy.ops.wm.read_factory_settings(use_empty=True)
verts, faces = [], []

def tube(start, end, radius, step=0.01, around=12):
    """Closed-ring tube from start to end, a ring every `step` metres."""
    start, end = np.array(start, float), np.array(end, float)
    axis = (end - start) / np.linalg.norm(end - start)
    u = np.cross(axis, [0, 1, 0] if abs(axis[1]) < 0.9 else [1, 0, 0])
    u /= np.linalg.norm(u)
    v = np.cross(axis, u)
    rings = int(np.linalg.norm(end - start) / step) + 1
    base = len(verts)
    for r in range(rings):
        centre = start + (end - start) * r / (rings - 1)
        for k in range(around):
            a = 2 * math.pi * k / around
            verts.append(tuple(centre + radius * (math.cos(a) * u + math.sin(a) * v)))
    for r in range(rings - 1):
        for k in range(around):
            a, b = base + r * around + k, base + r * around + (k + 1) % around
            faces.append((a, b, b + around, a + around))

tube((0, 0, 0.80), (0, 0, 1.50), 0.15)          # torso
tube((0, 0, 1.50), (0, 0, 1.80), 0.09)          # neck and head
for x in (0.10, -0.10):
    tube((x, 0, 0.0), (x, 0, 0.85), 0.06)       # legs
    tube((x, -0.02, 0.03), (x, -0.20, 0.03), 0.03)  # feet on the floor, toes to -y (front)
for sign in (1, -1):
    tube((sign * 0.16, 0, 1.42), (sign * 0.85, 0, 1.42), 0.04)  # T-pose arms
if {coat!r}:
    # where the legs meet, closed underneath at z=0.80
    base = len(verts)
    verts.append((0.0, 0.0, 0.80))
    for k in range(24):
        a = 2 * math.pi * k / 24
        verts.append((0.15 * math.cos(a), 0.15 * math.sin(a), 0.80))
    for k in range(24):
        faces.append((base, base + 1 + (k + 1) % 24, base + 1 + k))
    # a knee-length coat: flared from the waist (0.95 m) to the hem (0.45 m), the back closed, the front open
    base = len(verts)
    angles = [math.radians(d) for d in range(-50, 231, 10)]          # the open front faces -y (270 degrees)
    levels = [0.95 - 0.02 * i for i in range(26)]
    for z in levels:
        r = 0.17 + (0.95 - z) * 0.2
        for a in angles:
            verts.append((r * math.cos(a), r * math.sin(a), z))
    n = len(angles)
    for i in range(len(levels) - 1):
        for k in range(n - 1):
            faces.append((base + i * n + k, base + i * n + k + 1, base + (i + 1) * n + k + 1, base + (i + 1) * n + k))
data = bpy.data.meshes.new('Humanoid')
data.from_pydata(verts, [], faces)
ob = bpy.data.objects.new('Humanoid', data)
bpy.context.scene.collection.objects.link(ob)
bpy.ops.export_scene.fbx(filepath={str(mesh)!r}, use_selection=False, add_leaf_bones=False)
''')
    blender('--python', script)
    return mesh


@pytest.fixture(scope='module')
def humanoid(tmp_path_factory):
    return make_humanoid(tmp_path_factory.mktemp('humanoid'))


SKELETON = ROOT / 'profiles/skeletons/ue5_manny.json'


@pytest.fixture(scope='module')
def derived(humanoid, tmp_path_factory):
    out = tmp_path_factory.mktemp('derive') / 'derived'
    log = blender('--python', ROOT / 'scripts/blender/derive_humanoid_landmarks.py', '--', humanoid, out,
                  '--profile', SKELETON, '--no-overlays')
    return out, log


def test_no_overlays_writes_the_landmarks_and_renders_nothing(humanoid, derived):
    out, log = derived
    assert 'overlays=skipped' in log
    assert sorted(p.name for p in out.iterdir()) == ['humanoid-landmarks.json']
    landmarks = json.loads((out / 'humanoid-landmarks.json').read_text(encoding='utf-8'))
    assert 'overlay_sha256' not in landmarks
    assert landmarks['skeleton_profile'] == 'ue5_manny'
    assert landmarks['payload_fbx'] == str(humanoid.resolve())
    assert landmarks['review_status'] == 'derived_pending_overlay_review'
    profile = json.loads(SKELETON.read_text(encoding='utf-8-sig'))
    assert set(profile['required_bones']) <= set(landmarks['bones'])
    assert landmarks['height_m'] == pytest.approx(1.8, abs=0.01)
    # Measured, not template: the legs stand at x = +-0.10 m and the hands reach out along the arms.
    assert landmarks['joints']['calf_l'][0] == pytest.approx(0.10, abs=0.01)
    assert landmarks['joints']['calf_r'][0] == pytest.approx(-0.10, abs=0.01)
    assert landmarks['joints']['hand_l'][0] > 0.6 and landmarks['joints']['hand_r'][0] < -0.6


def test_rig_from_landmarks_takes_the_derived_landmarks(humanoid, derived, tmp_path):
    """The rebuild runner's next stage, on the derived JSON as the runner passes it."""
    out, _ = derived
    blender('--python', ROOT / 'scripts/blender/rig_from_landmarks.py', '--', humanoid,
            out / 'humanoid-landmarks.json', SKELETON, tmp_path / 'rigged.fbx', tmp_path / 'rig-report.json')
    report = json.loads((tmp_path / 'rig-report.json').read_text(encoding='utf-8'))
    landmarks = json.loads((out / 'humanoid-landmarks.json').read_text(encoding='utf-8'))
    assert set(report['bones']) == set(landmarks['bones']) - {'root'}  # root is the armature object
    assert report['geometry_unchanged'] and (tmp_path / 'rigged.fbx').is_file()


def test_a_knee_length_coat_does_not_move_the_crotch_or_the_legs(tmp_path):
    """Ennix (2026-12-19): the coat's closed back filled the middle column down to its vent and the skirt flared round
    the legs, so the crotch came out 27 cm low and the legs 12 cm out at the skirt. The legs and crotch are measured
    from inside now; the same capsule humanoid in a coat keeps them where they are."""
    mesh = make_humanoid(tmp_path, coat=True)
    out = tmp_path / 'derived'
    blender('--python', ROOT / 'scripts/blender/derive_humanoid_landmarks.py', '--', mesh, out,
            '--profile', SKELETON, '--no-overlays')
    landmarks = json.loads((out / 'humanoid-landmarks.json').read_text(encoding='utf-8'))
    assert landmarks['crotch_z'] == pytest.approx(0.80, abs=0.01)
    assert landmarks['legs']['crotch_from_below_m'] == pytest.approx(0.80, abs=0.01)
    for side, x in (('l', 0.10), ('r', -0.10)):
        for joint in ('thigh_', 'calf_'):
            assert landmarks['joints'][joint + side][0] == pytest.approx(x, abs=0.01), joint + side
    assert landmarks['legs']['l']['centreline'] == landmarks['legs']['r']['centreline'] == 'from inside'
    assert landmarks['joints']['thigh_l'][2] == pytest.approx(0.80 + 0.04 * landmarks['height_m'], abs=0.01)
