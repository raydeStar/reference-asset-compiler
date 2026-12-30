"""The review's bend check, run for real in Blender. Skipped unless RAC_BLENDER is set.

One leg (a square tube) behind an apron, and one arm in a sleeve whose lower half is a piece of its own. Each fault is
made by giving one of them the wrong bone; with the right bones nothing is found."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
BLENDER = os.environ.get("RAC_BLENDER")

SCRIPT = r'''
import json, sys
from pathlib import Path
import bpy
scripts, out, fault = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, scripts)
import game_review_bend_check as check

bpy.ops.wm.read_factory_settings(use_empty=True)
bones = bpy.data.armatures.new("rig")
rig = bpy.data.objects.new("rig", bones)
bpy.context.scene.collection.objects.link(rig)
bpy.context.view_layer.objects.active = rig
bpy.ops.object.mode_set(mode="EDIT")
for name, head, tail, parent in (("pelvis", (0, 0, 1), (0, 0, 1.1), None),
                                 ("thigh_l", (.1, 0, 1), (.1, 0, .5), "pelvis"), ("calf_l", (.1, 0, .5), (.1, 0, .1), "thigh_l"),
                                 ("foot_l", (.1, 0, .1), (.1, -.1, .1), "calf_l"),
                                 ("upperarm_l", (.3, 0, 1.4), (.55, 0, 1.4), "pelvis"),
                                 ("lowerarm_l", (.55, 0, 1.4), (.8, 0, 1.4), "upperarm_l"), ("hand_l", (.8, 0, 1.4), (.9, 0, 1.4), "lowerarm_l")):
    bone = bones.edit_bones.new(name)
    bone.head, bone.tail, bone.parent = head, tail, bones.edit_bones.get(parent) if parent else None
bpy.ops.object.mode_set(mode="OBJECT")

points, faces, slots, owner = [], [], [], []
def add(p, bone):
    points.append(p)
    owner.append(bone)
    return len(points) - 1
def tube(rings, slot):                                        # rings of four corners, each with its bone, seen from outside
    ids = [[add(p, bone) for p in ring] for ring, bone in rings]
    for a, b in zip(ids, ids[1:]):
        for i in range(4):
            faces.append((a[i], a[(i + 1) % 4], b[(i + 1) % 4], b[i]))
            slots.append(slot)
def leg(z, bone):
    return [(.04, -.06, z), (.04, .06, z), (.16, .06, z), (.16, -.06, z)], bone
def arm(x, r, bone):
    return [(x, -r, 1.4 - r), (x, -r, 1.4 + r), (x, r, 1.4 + r), (x, r, 1.4 - r)], bone
tube([leg(1.0 - i * .05, "thigh_l" if i < 10 else "calf_l") for i in range(18)], 0)
apron = "pelvis" if fault == "poke_through" else "thigh_l"
grid = [[add((x, -.075, 1.0 - j * .05), apron) for x in (0, .05, .1, .15, .2)] for j in range(10)]
for a, b in zip(grid, grid[1:]):
    for i in range(4):
        faces.append((b[i], b[i + 1], a[i + 1], a[i]))
        slots.append(1)
side = "pelvis" if fault == "torn" else "upperarm_l"          # torn: a ring of the sleeve is held by the body
tube([arm(.3 + i * .025, .05, side if i == 5 else "upperarm_l") for i in range(10)], 1)
cuff = .05 if fault != "opened_beside" else .052                # sharing the sleeve's last points, or lying 2 mm outside it
tube([arm(.525 + i * .025, cuff, "lowerarm_l" if fault.startswith("opened") else "upperarm_l") for i in range(2)], 1)
me = bpy.data.meshes.new("hero")
me.from_pydata(points, [], faces)
for name in ("Leg", "Cloth"):
    me.materials.append(bpy.data.materials.new(name))
me.polygons.foreach_set("material_index", slots)
hero = bpy.data.objects.new("hero", me)
bpy.context.scene.collection.objects.link(hero)
for name in bones.bones.keys():
    hero.vertex_groups.new(name=name).add([i for i, o in enumerate(owner) if o == name], 1.0, "REPLACE")
hero.modifiers.new("rig", "ARMATURE").object = rig
check.OPENED_POINTS = 4                                        # the square cuff has four corners
print("RESULT", json.dumps(check.check({}, Path(out))))
'''


def run(tmp_path, fault):
    script = tmp_path / "check.py"
    script.write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run([BLENDER, "-b", "-t", "2", "--factory-startup", "--python-exit-code", "1", "--python", str(script), "--",
                           str(ROOT / "scripts" / "blender"), "found", fault], capture_output=True, text=True, timeout=300, cwd=tmp_path)
    line = next((x for x in done.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, done.stdout[-2000:] + done.stderr[-2000:]
    return json.loads(line[len("RESULT "):])


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
@pytest.mark.parametrize("fault, bend, fix", [("poke_through", "stride, left leg", "leg_split_cm"), ("torn", "arms", "sleeve_hold_cm"),
                                              ("opened", "elbows bent", "ReuseFrom"), ("opened_beside", "elbows bent", "ReuseFrom")])
def test_each_fault_is_found_in_its_bend_with_its_fix(tmp_path, fault, bend, fix):
    report = run(tmp_path, fault)
    assert {item["fault"] for item in report["look_at"]} == {fault.removesuffix("_beside")}, report["look_at"]
    first = report["look_at"][0]
    assert first["material"] == ("Leg" if fault == "poke_through" else "Cloth")
    assert (first["bend"].startswith(bend) or first["bend"] == "sitting") and fix in first["fix"]
    assert Path(first["picture"]).is_file() and Path(report["sheet"]).is_file()
    assert json.loads((tmp_path / "found" / "bend-check.json").read_text(encoding="utf-8")) == report


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_a_sound_character_passes_and_absent_bones_are_named(tmp_path):
    report = run(tmp_path, "none")
    assert report["look_at"] == []
    assert "thigh_r" in report["bends"]["sitting"]["bones_missing"] and Path(report["sheet"]).is_file()
