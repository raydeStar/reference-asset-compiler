"""Optional real-Blender check: the game review's voxel-heat bind and its limb pass (game_review_bind.py).

Ennix (2026-12-19) wears a knee-length coat with his hands resting on its skirt. The bind's voxel stand-in welded
each hand to the skirt, so the heat weights flowed both ways: the skirt and trousers took weight from the hands and
forearms, the hands took weight from the thighs, and every stride swung the coat out with the arms. The fixture is a
small figure built the same way: a coat hanging from a waistband, sleeves from the upper arms over the elbows, and
hands that touch the skirt. The bind runs once with the limb pass and once without it, so the test also shows the fixture
reproduces the fault.

The left thumb is pressed into the skirt, with a fold of the skirt round its tip, one piece with the skirt (Ennix,
attempt11: the fold kept the thumb's weight and the refill spread it over the coat's back).

A second figure is built as Ennix's arms and chest are: each forearm and hand is one skin tube, cut lengthwise into two pieces at
its UV seams (unwelded, as an export leaves them: Ennix's hand skin is 342 pieces before welding) and open at the elbow
inside a loose rolled cuff, and a single-layer cape patch hangs behind the torso. A shirt wears an ink outline under a
vest (every piece of Ennix wears one, and the layer search stopped at it: his shirt broke through the coat's front). The remesh lost the open tubes,
and the skin copied the weights of the sleeve and skirt beside it (attempt12: half the upper arm's all down the
forearm, the wrist on the thumb tip, and every bent elbow squeezed the forearm into a string).
"""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BLENDER = os.environ.get('RAC_BLENDER')
pytestmark = pytest.mark.skipif(not BLENDER, reason='Set RAC_BLENDER for real Blender checks')

MAKE = r'''
import bpy, math, sys
import numpy as np
from mathutils import Vector
out = sys.argv[sys.argv.index('--') + 1]
variant = sys.argv[sys.argv.index('--') + 2]
twist = variant.endswith('+twist')              # upper-arm twist bones, as Manny's skeleton has (upperarm_twist_01_l)
variant = variant.split('+')[0]
bpy.ops.wm.read_factory_settings(use_empty=True)
verts, faces, mats = [], [], []
MATERIALS = ['Body skin', 'Hand skin', 'Coat', 'Cape', 'Shirt', 'Vest', 'Comic ink outline']


def frame(axis):
    axis = axis / np.linalg.norm(axis)
    u = np.cross(axis, [0, 1, 0] if abs(axis[1]) < 0.9 else [1, 0, 0])
    u /= np.linalg.norm(u)
    return axis, u, np.cross(axis, u)


def ring(centre, u, v, r, around):
    return [tuple(centre + r * (math.cos(2 * math.pi * k / around) * u + math.sin(2 * math.pi * k / around) * v))
            for k in range(around)]


def tube(start, end, r, material, around=16, step=0.02, inward=False, caps=True, open_start=False, islands=1):
    """A closed cylinder (its normals outward, or inward for a shell's inner wall). open_start leaves the start end
    open; islands > 1 cuts it lengthwise into that many pieces, as an export splits a mesh at its UV seams (coincident,
    unwelded vertices along each cut)."""
    start, end = np.array(start, float), np.array(end, float)
    axis, u, v = frame(end - start)
    rings = max(2, int(np.linalg.norm(end - start) / step) + 1)
    first_vertex = len(verts)
    span = around // islands
    n = around if islands == 1 else span + 1                      # vertices in each ring of one piece
    for j in range(islands):
        base = len(verts)
        for i in range(rings):
            points = ring(start + (end - start) * i / (rings - 1), u, v, r, around)
            verts.extend(points if islands == 1 else [points[(j * span + k) % around] for k in range(n)])
        for i in range(rings - 1):
            for k in range(around if islands == 1 else span):
                a, b = base + i * n + k, base + i * n + (k + 1) % n
                quad = (a, b, b + n, a + n)
                faces.append(quad[::-1] if inward else quad)
                mats.append(material)
        if caps:
            ends = ((start, base, True), (end, base + (rings - 1) * n, False))
            for centre, first, flip in ends[1:] if open_start else ends:
                c = len(verts)
                verts.append(tuple(centre))
                for k in range(around if islands == 1 else span):
                    tri = (c, first + k, first + (k + 1) % n)
                    faces.append(tri[::-1] if flip else tri)
                    mats.append(material)
    return first_vertex


def shell(start, end, r_in, r_out, material, around=32):
    """A garment of some thickness: outer and inner walls joined at both ends. Returns its outer wall's vertices."""
    outer = tube(start, end, r_out, material, around, caps=False)
    inner = tube(start, end, r_in, material, around, inward=True, caps=False)
    rings = (len(verts) - inner) // around
    for o, i, flip in ((outer, inner, False), (outer + (rings - 1) * around, inner + (rings - 1) * around, True)):
        for k in range(around):
            quad = (o + k, i + k, i + (k + 1) % around, o + (k + 1) % around)
            faces.append(quad[::-1] if flip else quad)
            mats.append(material)
    return outer, inner


tube((0, 0, 0.85), (0, 0, 1.45), 0.15, 0)                         # torso
tube((0, 0, 1.45), (0, 0, 1.78), 0.09, 0)                         # head
skirt_outer, skirt_inner = shell((0, 0, 0.50), (0, 0, 0.95), 0.235, 0.25, 2)   # coat skirt round the legs
shell((0, 0, 0.93), (0, 0, 0.95), 0.15, 0.25, 2)                  # its waistband, on the torso
for s in (1, -1):
    tube((s * 0.10, 0, 0.0), (s * 0.10, 0, 0.92), 0.06, 0)       # legs, inside the skirt
    tube((s * 0.15, 0, 1.42), (s * 0.25, 0, 1.13), 0.045, 0)     # upper arms
    if variant == 'open':                                         # forearm and hand one open skin tube, as Ennix's
        tube((s * 0.2526, 0, 1.10), (s * 0.28, 0, 0.78), 0.032, 1, open_start=True, islands=2)
    else:
        tube((s * 0.25, 0, 1.13), (s * 0.28, 0, 0.90), 0.035, 0)     # forearms
        tube((s * 0.28, 0, 0.91), (s * 0.28, 0, 0.78), 0.03, 1)      # hands, touching the skirt (0.28 - 0.03 = 0.25)
    if variant == 'open':                                         # a loose rolled cuff round the elbow, as Ennix's:
        shell((s * 0.2328, 0, 1.18), (s * 0.265, 0, 1.015), 0.07, 0.079, 2)   # the tube's open end meets the air
    elif variant == 'short':                                      # sleeves that end 2 cm past the elbow, as the Raider's
        shell((s * 0.17, 0, 1.36), (s * 0.2527, 0, 1.11), 0.047, 0.056, 2)
    else:
        shell((s * 0.17, 0, 1.36), (s * 0.265, 0, 1.015), 0.047, 0.056, 2)  # sleeves from the upper arm over the elbow
THUMB = [(0.27, -0.025, 0.88), (0.26, -0.03, 0.855), (0.252, -0.03, 0.835), (0.243, -0.03, 0.81)]
tube(THUMB[0], THUMB[-1], 0.008, 1)                               # left thumb, its tip 5 mm into the skirt
fold = tube(THUMB[2], THUMB[3], 0.012, 2, around=16, step=0.01, caps=False)   # skirt folded round the tip
near = min(range(skirt_outer, skirt_inner), key=lambda k: sum((a - b) ** 2 for a, b in zip(verts[k], verts[fold])))
edges = [(fold, near)]                                            # one piece with the skirt
if variant == 'onepiece':                                         # the left hand is one piece with the arm and torso
    def nearest(a, b):
        i, j = min(((i, j) for i in a for j in b), key=lambda p: sum((x - y) ** 2 for x, y in zip(verts[p[0]], verts[p[1]])))
        edges.append((i, j))
    used = {}
    for f, m in zip(faces, mats):
        for k in f:
            used[k] = m
    flesh = [k for k, m in used.items() if m in (0, 1) and verts[k][0] > 0.12 and verts[k][2] > 0.77
             and math.hypot(verts[k][0], verts[k][1]) > 0.151]    # not the torso's own
    pieces = [[k for k in flesh if lo <= verts[k][2] <= hi and used[k] == m]
              for lo, hi, m in ((0.77, 0.92, 1), (0.89, 1.128, 0), (1.135, 1.44, 0))]
    nearest([k for k in pieces[0] if verts[k][0] > 0.285], pieces[1])      # the hand, not the thumb beside it
    nearest(pieces[1], pieces[2])
    nearest(pieces[2], [k for k, m in used.items() if m == 0 and math.hypot(verts[k][0], verts[k][1]) < 0.151 and 1.2 < verts[k][2] < 1.44])
if variant == 'open':                                             # a shirt, its ink outline, and a vest over them
    shell((0, 0, 1.00), (0, 0, 1.40), 0.152, 0.158, 4)
    tube((0, 0, 1.00), (0, 0, 1.40), 0.161, 6, around=32, inward=True)
    shell((0, 0, 1.05), (0, 0, 1.35), 0.165, 0.172, 5)
if variant == 'open':                                             # a single-layer cape patch behind the torso
    cape = len(verts)
    for i in range(11):
        for k in range(11):
            angle = math.radians(40 + 10 * k)
            verts.append((0.19 * math.cos(angle), 0.19 * math.sin(angle), 1.40 - 0.04 * i))
    for i in range(10):
        for k in range(10):
            a = cape + i * 11 + k
            faces.append((a, a + 11, a + 12, a + 1))
            mats.append(3)
mesh = bpy.data.meshes.new('Figure')
mesh.from_pydata(verts, edges, faces)
for name in MATERIALS:
    mesh.materials.append(bpy.data.materials.new(name))
mesh.polygons.foreach_set('material_index', mats)
mesh.update()
body = bpy.data.objects.new('Figure', mesh)
bpy.context.scene.collection.objects.link(body)

arm = bpy.data.armatures.new('Rig')
rig = bpy.data.objects.new('Rig', arm)
bpy.context.scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode='EDIT')
bones = {}


def bone(name, head, tail, parent=None):
    b = arm.edit_bones.new(name)
    b.head, b.tail = Vector(head), Vector(tail)
    b.parent = bones.get(parent)
    bones[name] = b


bone('pelvis', (0, 0, 0.92), (0, 0, 1.05))
bone('spine_01', (0, 0, 1.05), (0, 0, 1.25), 'pelvis')
bone('spine_02', (0, 0, 1.25), (0, 0, 1.45), 'spine_01')
bone('head', (0, 0, 1.45), (0, 0, 1.75), 'spine_02')
for s, side in ((1, 'l'), (-1, 'r')):
    bone('thigh_' + side, (s * 0.10, 0, 0.92), (s * 0.10, 0, 0.50), 'pelvis')
    bone('calf_' + side, (s * 0.10, 0, 0.50), (s * 0.10, 0, 0.06), 'thigh_' + side)
    bone('clavicle_' + side, (s * 0.03, 0, 1.42), (s * 0.15, 0, 1.42), 'spine_02')
    bone('upperarm_' + side, (s * 0.15, 0, 1.42), (s * 0.25, 0, 1.13), 'clavicle_' + side)
    bone('lowerarm_' + side, (s * 0.25, 0, 1.13), (s * 0.28, 0, 0.91), 'upperarm_' + side)
    if twist:      # a third and two thirds down the upper arm, pointing along it
        for k, f in ((1, 1 / 3), (2, 2 / 3)):
            head = (s * (0.15 + 0.10 * f), 0, 1.42 - 0.29 * f)
            bone(f'upperarm_twist_0{k}_{side}', head, (head[0] + s * 0.03, 0, head[2] - 0.087), 'upperarm_' + side)
    bone('hand_' + side, (s * 0.28, 0, 0.91), (s * 0.28, 0, 0.79), 'lowerarm_' + side)
for k in range(3):
    bone(f'thumb_0{k + 1}_l', THUMB[k], THUMB[k + 1], 'hand_l' if k == 0 else f'thumb_0{k}_l')
bpy.ops.object.mode_set(mode='OBJECT')
body.parent = rig
body.modifiers.new('Armature', 'ARMATURE').object = rig
bpy.ops.wm.save_as_mainfile(filepath=out)
'''

READ = r'''
import bpy, json, sys
import numpy as np
body = next(o for o in bpy.data.objects if o.type == 'MESH')
me = body.data
names = {g.index: g.name for g in body.vertex_groups}
material = np.zeros(len(me.vertices), int)
for p in me.polygons:
    material[list(p.vertices)] = p.material_index
out = {}
for v in me.vertices:
    co = body.matrix_world @ v.co
    w = {names[g.group]: g.weight for g in v.groups}
    hand = w.get('hand_l', 0.0) + w.get('hand_r', 0.0)
    arm = sum(x for k, x in w.items() if k.split('_')[0] in ('lowerarm', 'hand', 'thumb'))
    thumb = sum(x for k, x in w.items() if k.startswith('thumb'))
    legs = sum(x for k, x in w.items() if k.split('_')[0] in ('thigh', 'calf', 'pelvis'))
    thigh = sum(x for k, x in w.items() if k.startswith('thigh'))
    m = me.materials[material[v.index]].name
    if m == 'Coat':
        key = 'sleeve' if co.z > 0.97 else ('skirt' if co.z < 0.92 else 'waistband')
    elif m == 'Hand skin' and co.z > 0.93:                 # the open figure's forearm (the closed one's hand is lower)
        key = 'forearm skin'
    else:
        key = m
    part = out.setdefault(key, {'vertices': 0, 'arm_max': 0.0, 'arm_sum': 0.0, 'legs_max': 0.0, 'lowerarm_mean': 0.0,
                                'thumb_max': 0.0, 'thigh_max': 0.0, 'thumb_vertices': 0, 'hand_mean': 0.0})
    part['hand_mean'] += hand
    part['vertices'] += 1
    part['thumb_max'] = max(part['thumb_max'], thumb)
    part['thigh_max'] = max(part['thigh_max'], thigh)
    part['thumb_vertices'] += thumb > 0.001
    part['arm_max'] = max(part['arm_max'], arm)
    part['arm_sum'] += arm
    part['legs_max'] = max(part['legs_max'], legs)
    part['lowerarm_mean'] += sum(x for k, x in w.items() if k.startswith('lowerarm'))
for part in out.values():
    part['lowerarm_mean'] /= part['vertices']
    part['hand_mean'] /= part['vertices']
print('WEIGHTS ' + json.dumps(out))
'''


def blender(*args):
    result = subprocess.run([BLENDER, '-b', '--factory-startup', '--python-exit-code', '1', *map(str, args)],
                            capture_output=True, text=True, timeout=900)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]
    return result.stdout


def make(folder, variant):
    (folder / 'make.py').write_text(MAKE, encoding='utf-8')
    blender('--python', folder / 'make.py', '--', folder / 'rigged.blend', variant)
    return folder


@pytest.fixture(scope='module')
def rigged(tmp_path_factory):
    return make(tmp_path_factory.mktemp('bind'), 'closed')


@pytest.fixture(scope='module')
def rigged_open(tmp_path_factory):
    return make(tmp_path_factory.mktemp('bind-open'), 'open')


def bind(folder, name, **settings):
    job = {'repo_root': str(ROOT), 'skin_materials': ['Body skin', 'Hand skin'], 'rigid_head_materials': ['eyes'],
           'bind': {'method': 'voxel_heat', 'voxel_m': 0.01, 'hip_release_cm': 20.0, 'hip_release_take': 0.75,
                    'layer_follow_mm': 20.0, 'armhole_hold_cm': 0.0, **settings}}
    (folder / f'{name}.json').write_text(json.dumps(job), encoding='utf-8')
    blender(folder / 'rigged.blend', '--python', ROOT / 'scripts/blender/game_review_bind.py', '--',
            folder / f'{name}.json', folder / f'{name}.blend')
    (folder / 'read.py').write_text(READ, encoding='utf-8')
    log = blender(folder / f'{name}.blend', '--python', folder / 'read.py')
    weights = json.loads(next(line for line in log.splitlines() if line.startswith('WEIGHTS '))[8:])
    report = json.loads((folder / f'{name}.blend.json').read_text(encoding='utf-8'))
    return weights, report


@pytest.fixture(scope='module')
def without_the_pass(rigged):
    return bind(rigged, 'off', limb_enclosure_cm=0.0)


@pytest.fixture(scope='module')
def with_the_pass(rigged):
    return bind(rigged, 'on', limb_enclosure_cm=15.0)


def test_a_hand_that_is_one_piece_with_the_body_keeps_its_own_bone(tmp_path_factory):
    """No part of such a figure is mostly hand, so the hand is told by its own vertices (Remora, 2026-12-21; the
    smoothing that emptied her palm is in test_weight_fill.py)."""
    folder = make(tmp_path_factory.mktemp('bind-onepiece'), 'onepiece')
    before, _ = bind(folder, 'off', limb_enclosure_cm=0.0)
    after, report = bind(folder, 'on', limb_enclosure_cm=15.0)
    assert report['limb_enclosure']['l']['hand_parts'] == 1          # the thumb: the hand is the body's piece
    assert not {'hand_l', 'hand_r'} & set(report['deform_bones_without_vertices'])
    assert after['Hand skin']['hand_mean'] > 0.95 * before['Hand skin']['hand_mean']
    assert after['Hand skin']['legs_max'] < 0.01
    # and what is still the hand's keeps its share of the thumb: scaling up the rest tore Remora's wrist on the glider
    assert after['Hand skin']['thumb_max'] == pytest.approx(before['Hand skin']['thumb_max'], abs=0.02)
    assert report['limb_enclosure']['kept_whole_in_the_hand'] > 0


def test_the_waistband_stays_with_the_pelvis_when_a_leg_lifts(rigged):
    """Remora's belt pouch (2026-12-21) took half its weight from the thigh and crumpled when her knee came up."""
    loose, _ = bind(rigged, 'waist-off', limb_enclosure_cm=15.0, waist_hold_cm=0.0)
    held, report = bind(rigged, 'waist-on', limb_enclosure_cm=15.0, waist_hold_cm=6.0)
    assert report['waist_hold']['vertices'] > 0
    assert held['waistband']['thigh_max'] < 0.75 * loose['waistband']['thigh_max']
    assert held['Body skin']['thigh_max'] > 0.9                      # the legs themselves are still the thighs'


def test_the_fixture_welds_the_hands_to_the_skirt_without_the_pass(without_the_pass):
    weights, report = without_the_pass
    assert 'limb_enclosure' not in report
    assert weights['skirt']['arm_max'] > 0.3              # the skirt beside each hand follows that hand
    assert weights['skirt']['thumb_max'] > 0.3            # and the fold round the thumb tip follows the thumb
    assert weights['Hand skin']['legs_max'] > 0.05        # and the hands take weight from the legs


def test_hands_do_not_move_the_skirt_and_sleeves_keep_their_forearms(with_the_pass, without_the_pass):
    weights, report = with_the_pass
    assert report['limb_enclosure']['l']['hand_parts'] >= 1 and report['limb_enclosure']['r']['hand_parts'] >= 1
    assert weights['skirt']['arm_max'] < 0.01             # nothing of a forearm, hand or thumb on the skirt
    assert weights['skirt']['thumb_vertices'] == 0        # the fold round the thumb tip included: it wears no hand
    assert weights['waistband']['arm_max'] < 0.01
    assert weights['Hand skin']['legs_max'] < 0.01        # a hand moves with its arm only
    assert weights['Hand skin']['arm_sum'] / weights['Hand skin']['vertices'] > 0.6
    # a sleeve wraps the forearm: it keeps what the bind gave it (mostly the upper arm's, so it is no limb piece and
    # is kept by the wrap test)
    assert weights['sleeve']['lowerarm_mean'] > 0.15
    assert weights['sleeve']['lowerarm_mean'] == pytest.approx(without_the_pass[0]['sleeve']['lowerarm_mean'], abs=0.05)


def test_a_sleeve_that_ends_at_the_elbow_bends_with_it(tmp_path_factory):
    """It hardly wraps the forearm, so it lost the forearm's weight and stood still while the Raider's rolled cuff bent
    away from it: his elbow opened (2026-12-23)."""
    folder = make(tmp_path_factory.mktemp('bind-short'), 'short')
    before, _ = bind(folder, 'off', limb_enclosure_cm=0.0)
    after, report = bind(folder, 'on', limb_enclosure_cm=15.0)
    assert before['sleeve']['lowerarm_mean'] > 0.03
    assert after['sleeve']['lowerarm_mean'] == pytest.approx(before['sleeve']['lowerarm_mean'], abs=0.01)
    assert report['limb_enclosure']['sleeve_ends_at_the_elbow'] > 0
    assert after['skirt']['arm_max'] < 0.01                          # the skirt beside the hands is still released


@pytest.fixture(scope='module')
def open_uncapped(rigged_open):
    return bind(rigged_open, 'uncapped', limb_enclosure_cm=15.0, hole_cap_ratio=0.0)


@pytest.fixture(scope='module')
def open_capped(rigged_open):
    return bind(rigged_open, 'capped', limb_enclosure_cm=15.0)


def test_the_open_figure_loses_its_forearms_without_caps(open_uncapped):
    weights, report = open_uncapped
    assert report['proxy_holes']['capped'] == 0
    assert report['stand_in_gaps']['Hand skin'] > 0.5      # and the report says so
    forearm, hand = weights['forearm skin'], weights['Hand skin']
    assert forearm['lowerarm_mean'] < 0.6                 # the forearm copies the cuff's and torso's weights
    assert forearm['thumb_max'] > 0.5                     # and its wrist follows the thumb tip
    assert hand['hand_mean'] < 0.45


def test_open_forearms_are_capped_and_take_their_own_bones(open_capped):
    weights, report = open_capped
    holes = report['proxy_holes']
    assert holes['capped'] == 4                           # both elbow ends, and both ends of the fold round the thumb
    assert holes['outlines_left_open'] == 1               # the cape: its outline is no hole
    assert 'Hand skin' not in report['stand_in_gaps']
    forearm, hand = weights['forearm skin'], weights['Hand skin']
    assert forearm['lowerarm_mean'] > 0.9
    assert forearm['arm_sum'] / forearm['vertices'] > 0.99
    assert forearm['thumb_max'] < 0.25
    assert hand['hand_mean'] > 0.55
    assert forearm['legs_max'] < 0.01 and hand['legs_max'] < 0.01


def test_layers_follow_their_cover_through_an_ink_outline(open_capped):
    weights, report = open_capped
    layers = report['layer_follow']['by_material']
    # the shirt's outer wall under the vest (15 rings of 32) takes the vest's weights: its search passes the shirt's
    # own outline on the way out
    assert layers.get('Shirt', 0) >= 400
    # the vest's inside (another 512) faces the shirt within it, which is no cover: only the vest's back, under the
    # cape, takes a cover's weights
    assert layers.get('Vest', 0) < 200


REACH = r'''
import bpy, json, re
import numpy as np
body = next(o for o in bpy.data.objects if o.type == 'MESH')
rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE')
names = {g.index: g.name for g in body.vertex_groups}
heads = {b.name: np.array(rig.matrix_world @ b.head_local) for b in rig.data.bones}
rows = []
for v in body.data.vertices:
    p = np.array(body.matrix_world @ v.co)
    w = {names[g.group]: g.weight for g in v.groups}
    row = {'total': sum(w.values())}
    for s in 'lr':
        a, b = heads[f'upperarm_{s}'], heads[f'lowerarm_{s}']
        t = min(1.0, max(0.0, float((p - a) @ (b - a) / ((b - a) @ (b - a)))))
        row['reach_' + s] = float(np.linalg.norm(p - (a + t * (b - a))))
        row['upper_' + s] = sum(x for k, x in w.items() if re.fullmatch(rf'upperarm(_twist_\d+)?_{s}', k))
        row['twist_' + s] = sum(x for k, x in w.items() if re.fullmatch(rf'upperarm_twist_\d+_{s}', k))
    rows.append(row)
print('REACH ' + json.dumps(rows))
'''


def reach(folder, name, **settings):
    """Every vertex's distance from each upper arm's bone (shoulder to elbow) and the upper-arm weight it carries."""
    weights, report = bind(folder, name, limb_enclosure_cm=15.0, **settings)
    (folder / 'reach.py').write_text(REACH, encoding='utf-8')
    log = blender(folder / f'{name}.blend', '--python', folder / 'reach.py')
    rows = json.loads(next(line for line in log.splitlines() if line.startswith('REACH '))[6:])
    return rows, report


@pytest.fixture(scope='module')
def rigged_twist(tmp_path_factory):
    return make(tmp_path_factory.mktemp('bind-twist'), 'open+twist')


@pytest.fixture(scope='module')
def reach_off(rigged_twist):
    return reach(rigged_twist, 'reach-off')


@pytest.fixture(scope='module')
def reach_on(rigged_twist):
    return reach(rigged_twist, 'reach-on', upperarm_reach_cm=2.0)


def test_upper_arm_weight_stays_near_the_upper_arm(reach_on, reach_off):
    """Ennix's loose coat stood off his back and the stand-in's heat gave its back the upper arms (44-62% at the centre
    line, 2026-12-19): arms overhead on a climb, the coat folded in and the shirt came through. Upper-arm weight is kept
    within the reach of its bone, faded out over the next 6 cm, and handed to the vertex's other bones beyond."""
    on, report = reach_on
    off, _ = reach_off
    keep, beyond = 0.02, 0.08
    far_before = [r for r in off for s in 'lr' if r['reach_' + s] > beyond and r['upper_' + s] > 0.05]
    assert len(far_before) > 100                          # the fixture's heat puts upper arm well off the bone
    # and on its twist bones too: Ennix's coat kept 50% upperarm_twist_01 down its centre line, 24-30 cm from the arm,
    # because the cap took only the groups named upperarm_l and upperarm_r (2026-12-19; he jumped, his back ballooned)
    assert len([r for r in off for s in 'lr' if r['reach_' + s] > beyond and r['twist_' + s] > 0.05]) > 50
    assert report['upperarm_reach']['l']['vertices'] > 0 and report['upperarm_reach']['r']['vertices'] > 0
    for s in 'lr':
        assert max(r['upper_' + s] for r in on if r['reach_' + s] > beyond) < 1e-4
        near = [(a['upper_' + s], b['upper_' + s]) for a, b in zip(on, off) if a['reach_' + s] < keep]
        assert near and max(abs(a - b) for a, b in near) < 1e-3          # the arm itself keeps what it had
    weighted = [r['total'] for r in on if r['total'] > 0]
    assert len(weighted) == len([r for r in off if r['total'] > 0])      # nothing was left without a bone
    assert min(weighted) > 0.999 and max(weighted) < 1.001


KEYED = r'''
import bpy, sys, json
import numpy as np
body = next(o for o in bpy.data.objects if o.type == 'MESH')
n = len(body.data.vertices)
if not body.data.shape_keys:
    body.shape_key_add(name='Basis')
    smile = body.shape_key_add(name='smile')
    co = np.empty(n * 3)
    smile.data.foreach_get('co', co)
    co = co.reshape(-1, 3)
    co[co[:, 2] > 1.5] += [0.004, -0.002, 0.003]          # a face morph on the head
    smile.data.foreach_set('co', co.ravel())
    bpy.ops.wm.save_as_mainfile(filepath=sys.argv[sys.argv.index('--') + 1])
keys = body.data.shape_keys.key_blocks
out = {}
for kb in keys:
    co = np.empty(n * 3)
    kb.data.foreach_get('co', co)
    out[kb.name] = co.tolist()
co = np.empty(n * 3)
body.data.vertices.foreach_get('co', co)
out['mesh'] = co.tolist()
print('KEYED ' + json.dumps(out))
'''

RESHAPE = {"head": {"scale": 1.1, "centre_z_m": 1.6, "lower_m": 0.005, "chin_z_m": 1.45, "from_z_m": 1.32},
           "neck": {"scale": 1.1, "from_z_m": 1.36, "to_z_m": 1.42, "radius_m": 0.05, "half_width_m": [0.1, 0.18],
                    "half_depth_m": [0.14, 0.24]},
           "shoulders": {"drop_m": 0.02, "narrow_m": 0.01, "slope_x_m": [0.05, 0.2], "narrow_x_m": [0.15, 0.25],
                         "z_m": [1.15, 1.35], "top_z_m": 1.45}}


def test_a_reshape_moves_the_mesh_and_its_face_morphs_before_the_weights(rigged, tmp_path):
    """The bind's reshape (body_reshape.py) moves the basis and every shape key by the same warp, so a morph grows
    with the head, and reports what it moved. The fixture's world matrix is the identity, so local is world."""
    import numpy as np
    from reference_asset_compiler import body_reshape
    (tmp_path / 'keyed.py').write_text(KEYED, encoding='utf-8')
    before = json.loads(next(line for line in blender(rigged / 'rigged.blend', '--python', tmp_path / 'keyed.py', '--',
                                                       tmp_path / 'rigged.blend').splitlines()
                             if line.startswith('KEYED '))[6:])
    job = {'repo_root': str(ROOT), 'skin_materials': ['Body skin', 'Hand skin'], 'rigid_head_materials': ['eyes'],
           'bind': {'method': 'voxel_heat', 'voxel_m': 0.01, 'hip_release_cm': 20.0, 'hip_release_take': 0.75,
                    'layer_follow_mm': 20.0, 'armhole_hold_cm': 0.0}, 'reshape': body_reshape.validate(RESHAPE)}
    (tmp_path / 'job.json').write_text(json.dumps(job), encoding='utf-8')
    blender(tmp_path / 'rigged.blend', '--python', ROOT / 'scripts/blender/game_review_bind.py', '--',
            tmp_path / 'job.json', tmp_path / 'reshaped.blend')
    after = json.loads(next(line for line in blender(tmp_path / 'reshaped.blend', '--python', tmp_path / 'keyed.py', '--',
                                                      tmp_path / 'unused.blend').splitlines()
                            if line.startswith('KEYED '))[6:])
    report = json.loads((tmp_path / 'reshaped.blend.json').read_text(encoding='utf-8'))['reshape']
    anchors = {'midline_x': 0.0, 'neck_y': 0.0, 'head_y': 0.0}           # the fixture's head bone: no neck_01
    assert report['anchors_m'] == anchors
    for name in ('Basis', 'smile', 'mesh'):
        expected = body_reshape.warp(np.array(before[name]).reshape(-1, 3), job['reshape'], anchors)
        assert np.array(after[name]).reshape(-1, 3) == pytest.approx(expected, abs=1e-5), name
    moved = np.linalg.norm(np.array(after['mesh']) - np.array(before['mesh']))
    assert moved > 0.05 and report['moved_vertices'] > 0 and report['shape_keys'] == 2


def test_the_sleeve_hold_runs_last_and_leaves_sleeves_hands_and_legs_alone(rigged, with_the_pass):
    """The cloth itself is judged in test_sleeve_hold.py; here the pass reads and writes a real rigged mesh."""
    before, _ = with_the_pass
    after, report = bind(rigged, 'sleeves', limb_enclosure_cm=15.0, sleeve_hold_cm=6.0)
    assert set(report['sleeve_hold']) >= {'band_cm', 'l', 'r'}
    assert after['skirt']['arm_max'] < 0.01
    for part in ('sleeve', 'Hand skin'):
        assert after[part]['lowerarm_mean'] == pytest.approx(before[part]['lowerarm_mean'], abs=0.02)
    assert after['Hand skin']['hand_mean'] == pytest.approx(before['Hand skin']['hand_mean'], abs=0.01)
    assert after['Body skin']['thigh_max'] == pytest.approx(before['Body skin']['thigh_max'], abs=0.01)


PILLAR = r'''
import bpy, bmesh, sys
from mathutils import Vector
bpy.ops.wm.read_factory_settings(use_empty=True)
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=1.0)
bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=9, use_grid_fill=True)
for v in bm.verts:
    v.co = Vector((v.co.x * 0.3, v.co.y * 0.3, (v.co.z + 0.5) * 1.6))
mesh = bpy.data.meshes.new('body')
bm.to_mesh(mesh)
body = bpy.data.objects.new('body', mesh)
bpy.context.scene.collection.objects.link(body)
arm = bpy.data.armatures.new('rig')
rig = bpy.data.objects.new('rig', arm)
bpy.context.scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode='EDIT')
for name, a, b in (('pelvis', 0.8, 1.1), ('head', 1.1, 1.5), ('thigh_l', 0.75, 0.4), ('calf_l', 0.4, 0.1)):
    bone = arm.edit_bones.new(name)
    bone.head, bone.tail = (0, 0, a), (0, 0, b)
if sys.argv[-1] == 'dead':                         # a limb far outside the mesh moves none of it
    bone = arm.edit_bones.new('upperarm_l')
    bone.head, bone.tail = (3, 0, 1.2), (3.3, 0, 1.2)
bpy.ops.object.mode_set(mode='OBJECT')
body.parent = rig
body.modifiers.new('Armature', 'ARMATURE').object = rig
bpy.ops.wm.save_as_mainfile(filepath=sys.argv[-2])
'''


def pillar(folder, kind):
    (folder / 'pillar.py').write_text(PILLAR, encoding='utf-8')
    subprocess.run([BLENDER, '--background', '--factory-startup', '--python-exit-code', '1', '--python',
                    str(folder / 'pillar.py'), '--', str(folder / 'rigged.blend'), kind], check=True, capture_output=True)
    (folder / 'job.json').write_text(json.dumps({'repo_root': str(ROOT), 'skin_materials': [], 'rigid_head_materials': [],
                                                    'bind': {'voxel_m': 0.01}}), encoding='utf-8')
    done = subprocess.run([BLENDER, '--background', '--python-exit-code', '1', str(folder / 'rigged.blend'), '--python',
                           str(ROOT / 'scripts/blender/game_review_bind.py'), '--', str(folder / 'job.json'),
                           str(folder / 'bound.blend')], capture_output=True, text=True, errors='replace')
    return done, json.loads((folder / 'bound.blend.json').read_text(encoding='utf-8'))


def test_a_figure_whose_limbs_all_move_something_passes(tmp_path):
    done, report = pillar(tmp_path, 'alive')
    assert done.returncode == 0, done.stdout[-2000:]
    assert report['deform_bones_without_vertices'] == [] and 'missed_closed' not in report['proxy_holes']


def test_a_limb_that_moves_nothing_is_refused(tmp_path):
    done, _ = pillar(tmp_path, 'dead')
    assert done.returncode != 0 and 'upperarm_l' in done.stdout + done.stderr


CLOSE = r'''
import ast, math, sys
import bmesh
from mathutils import Vector
path = sys.argv[-1]
tree = ast.parse(open(path, encoding='utf-8').read())
exec(compile(ast.Module([n for n in tree.body if getattr(n, 'name', '') == 'close_missed_holes'], []), path, 'exec'))
bm = bmesh.new()
n = 124
low, high = ([bm.verts.new((r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n), z)) for k in range(n)]
             for r, z in ((0.3, 0.0), (0.1, 1.0)))
for k in range(n):
    bm.faces.new((low[k], low[(k + 1) % n], high[(k + 1) % n], high[k]))
owner = {e: 'body' for e in bm.edges}
area = {'body': sum(f.calc_area() for f in bm.faces)}
hem = {e for e in bm.edges if e.is_boundary and e.verts[0].co.z == 0}
assert close_missed_holes(bm, hem, owner, area, 0.5) == 1                    # the neck, not the hem kept open
assert {e for e in bm.edges if e.is_boundary} == hem
assert close_missed_holes(bm, set(), owner, area, 0.01) == 0                 # too wide for a hole: an outline
assert close_missed_holes(bm, set(), owner, area, 0.5) == 1
bm.normal_update()
assert all(e.is_contiguous for e in bm.edges)                                # one closed skin, wound one way
print('CLOSED')
'''


def test_a_hole_the_filler_skips_is_closed(tmp_path):
    """The Field Scout, 2026-12-23: Blender's hole filler skipped his open neck (124 edges), the remesh lost him and no
    limb had weights. What makes it skip that ring is not known, so the function that closes it is tested by itself."""
    (tmp_path / 'close.py').write_text(CLOSE, encoding='utf-8')
    done = subprocess.run([BLENDER, '--background', '--factory-startup', '--python-exit-code', '1', '--python',
                           str(tmp_path / 'close.py'), '--', str(ROOT / 'scripts/blender/game_review_bind.py')],
                          capture_output=True, text=True, errors='replace')
    assert 'CLOSED' in done.stdout, done.stdout[-2000:] + done.stderr[-2000:]


SPLIT = r'''
import bpy, json
body = next(o for o in bpy.data.objects if o.type == 'MESH')
coat = body.data.materials.find('Coat')
names = {g.index: g.name for g in body.vertex_groups}
out = []
for i in sorted({i for p in body.data.polygons if p.material_index == coat for i in p.vertices}):
    v = body.data.vertices[i]
    w = {names[g.group]: g.weight for g in v.groups}
    out.append([(body.matrix_world @ v.co).x, w.get('thigh_l', 0), w.get('thigh_r', 0), sum(w.values())])
print('SPLIT ' + json.dumps(out))
'''


def test_each_half_of_a_skirt_rides_its_own_leg(rigged):
    """The Frastown porter, 2026-12-24: his knee came through the middle of his apron in every stride."""
    def coat(name, **settings):
        _, report = bind(rigged, name, **settings)
        (rigged / 'split.py').write_text(SPLIT, encoding='utf-8')
        log = blender(rigged / f'{name}.blend', '--python', rigged / 'split.py')
        return report, json.loads(next(line for line in log.splitlines() if line.startswith('SPLIT '))[6:])

    def far_leg(rows):
        return max(r if x > 0 else left for x, left, r, _ in rows if abs(x) > 0.071)
    before, off = coat('split-off')
    after, on = coat('split-on', leg_split_cm=7)
    assert 'leg_split' not in before and after['leg_split']['vertices'] > 0
    assert far_leg(off) > 0.1                               # the fixture shows the fault
    assert far_leg(on) < 0.03                               # what is left is under the 2% the pass ignores
    assert all(abs(total - 1) < 1e-3 for *_, total in on)
    assert any(min(left, r) > 0.05 for x, left, r, _ in on if abs(x) < 0.05)      # still blended in the middle
