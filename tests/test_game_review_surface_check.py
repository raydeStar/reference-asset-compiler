"""The review's surface check, run for real in Blender. Skipped unless RAC_BLENDER is set.

A plate stands for a shirt front: a patch of it is turned round, so a game that draws it from one side shows the ink
plate behind. In front of a row of teeth hangs a sheet of ink."""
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
scripts, out, shirt_one_sided, ink_in_mouth, forced = sys.argv[sys.argv.index("--") + 1:]
sys.path.insert(0, scripts)
import game_review_surface_check as check

bpy.ops.wm.read_factory_settings(use_empty=True)
points, faces, slots = [], [], []
def quad(x0, x1, z0, z1, y, slot, front=True):
    first = len(points)
    points.extend([(x0, y, z0), (x1, y, z0), (x1, y, z1), (x0, y, z1)])      # seen from -Y this winding faces front
    faces.append(tuple(range(first, first + 4)) if front else tuple(range(first + 3, first - 1, -1)))
    slots.append(slot)
quad(-.10, 0, 1.0, 1.2, 0, 0)
quad(0, .10, 1.0, 1.1, 0, 0)
quad(0, .10, 1.1, 1.2, 0, 0, front=False)                 # 100 cm2 turned round
quad(-.10, .10, 1.0, 1.2, .01, 1)                         # ink behind the shirt, facing the viewer
quad(-.025, .025, 1.50, 1.51, 0, 2)                       # teeth
if ink_in_mouth == "1":
    quad(-.03, .03, 1.49, 1.52, -.005, 1)
quad(-.3, .3, .9, 1.6, .02, 3)                             # her back, drawn from both sides
me = bpy.data.meshes.new("hero")
me.from_pydata(points, [], faces)
for name, one_sided in (("Shirt", shirt_one_sided == "1"), ("Comic ink outline", True), ("Upper teeth", True),
                        ("Back", False)):
    material = bpy.data.materials.new(name)
    material.use_backface_culling = one_sided
    me.materials.append(material)
for polygon, slot in zip(me.polygons, slots):
    polygon.material_index = slot
obj = bpy.data.objects.new("hero", me)
bpy.context.scene.collection.objects.link(obj)
obj.shape_key_add(name="Basis")
obj.shape_key_add(name="jaw_drop", from_mix=False)
job = {"face_rig": {"teeth_materials": ["Upper teeth"]}, "two_sided_materials": [forced] if forced != "-" else []}
print("RESULT", json.dumps(check.check(job, Path(out))))
'''


def run(tmp_path, *, one_sided, mouth, forced="-"):
    script = tmp_path / "check.py"
    script.write_text(SCRIPT, encoding="utf-8")
    done = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(script), "--",
                           str(ROOT / "scripts" / "blender"), "found", str(int(one_sided)), str(int(mouth)), forced],
                          capture_output=True, text=True, timeout=300, cwd=tmp_path)
    line = next((x for x in done.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, done.stdout[-2000:] + done.stderr[-2000:]
    return json.loads(line[len("RESULT "):])


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_a_turned_patch_and_ink_over_the_teeth_are_found_with_their_fix(tmp_path):
    report = run(tmp_path, one_sided=True, mouth=True)
    shirt, mouth = report["look_at"]
    assert shirt["fault"] == "holes" and shirt["material"] == "Shirt" and shirt["view"] == "front"
    assert 90 < shirt["cm2"] < 110 and "two_sided_materials" in shirt["fix"]
    assert mouth["fault"] == "mouth_ink" and mouth["covered"] == 1.0
    assert all(Path(item["picture"]).is_file() for item in report["look_at"])
    assert json.loads((tmp_path / "found" / "surface-check.json").read_text(encoding="utf-8")) == report


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_cloth_drawn_from_both_sides_and_a_clear_mouth_pass(tmp_path):
    for settings in (dict(one_sided=False), dict(one_sided=True, forced="Shirt")):
        report = run(tmp_path, mouth=False, **settings)
        assert report["look_at"] == [] and report["mouth_ink"]["covered"] == 0.0
