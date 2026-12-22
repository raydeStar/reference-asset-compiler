"""Ink shells follow what they outline, run for real in Blender. Skipped unless RAC_BLENDER is set.

A skin quad and its ink shell 2 mm out. The shell was bound on its own (to the spine); the skin was then reweighted
to the neck and head, and a shape key moves the skin. After follow_outlined the shell carries the skin's weights and
moves with its shape key; the skin itself is untouched."""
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
import bpy
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
from ink_shells import follow_outlined

bpy.ops.wm.read_factory_settings(use_empty=True)
skin = [(0, 0, 0), (0.1, 0, 0), (0.1, 0, 0.1), (0, 0, 0.1)]
shell = [(x, y - 0.002, z) for x, y, z in skin]
me = bpy.data.meshes.new("body")
me.from_pydata(skin + shell, [], [(0, 1, 2, 3), (7, 6, 5, 4)])
for name in ("skin", "Comic ink outline"):
    me.materials.append(bpy.data.materials.new(name))
me.polygons[1].material_index = 1
obj = bpy.data.objects.new("body", me)
bpy.context.scene.collection.objects.link(obj)
neck, head, spine = (obj.vertex_groups.new(name=n) for n in ("neck_01", "head", "spine_05"))
neck.add([0, 1], 0.7, "REPLACE"); head.add([0, 1], 0.3, "REPLACE")
head.add([2, 3], 1.0, "REPLACE")
spine.add([4, 5, 6, 7], 1.0, "REPLACE")                     # the shell's own binding, now stale
obj.shape_key_add(name="Basis")
jaw = obj.shape_key_add(name="jaw_drop", from_mix=False)
jaw.data[0].co = (0, 0, -0.01)                               # the skin moves; the shell was never given the move

report = follow_outlined(obj, {1})
weights = {v.index: {obj.vertex_groups[g.group].name: round(g.weight, 4) for g in v.groups} for v in me.vertices}
key = [list(map(lambda c: round(c, 6), jaw.data[i].co)) for i in range(8)]
print("RESULT", json.dumps(dict(report=report, weights=weights, key=key,
                                vertices=[[round(c, 6) for c in v.co] for v in me.vertices])))
'''


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_a_shell_takes_the_weights_and_shape_keys_of_the_surface_it_outlines(tmp_path):
    script = tmp_path / "check.py"
    script.write_text(SCRIPT, encoding="utf-8")
    run = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--",
                          str(ROOT / "scripts" / "blender")], capture_output=True, text=True, timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(line[len("RESULT "):])
    weights = {int(k): v for k, v in out["weights"].items()}
    for shell_vertex, skin_vertex in ((4, 0), (5, 1), (6, 2), (7, 3)):
        assert weights[shell_vertex] == weights[skin_vertex]               # no spine left on the shell
    assert weights[0] == {"neck_01": 0.7, "head": 0.3}                   # the skin is untouched
    assert out["key"][4] == [0, -0.002, -0.01]                           # the shell moves with the jaw
    assert out["key"][5] == [0.1, -0.002, 0]
    assert out["vertices"][4] == [0, -0.002, 0]                          # the rest shape is not moved
    report = out["report"]
    assert report["shell_vertices"] == 4 and report["materials"] == ["Comic ink outline"]
    assert report["gap_mm"]["max"] == 2.0 and report["shape_keys_followed"] == 1


MOUTH = r'''
import json, sys
import bpy
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
from ink_shells import clear_mouth

bpy.ops.wm.read_factory_settings(use_empty=True)
def quad(x, y, z, half, up):
    return [(x - half, y, z - up), (x + half, y, z - up), (x + half, y, z + up), (x - half, y, z + up)]
# teeth 5 cm wide; ink hanging across the mouth just in front of them; ink round the jaw and at the brow
parts = [quad(0, 0, 1.5, 0.025, 0.006), quad(0, -0.006, 1.5, 0.012, 0.004), quad(0.05, -0.006, 1.5, 0.005, 0.02),
         quad(0, -0.02, 1.58, 0.03, 0.003)]
me = bpy.data.meshes.new("head")
me.from_pydata([v for p in parts for v in p], [], [tuple(range(4 * i, 4 * i + 4)) for i in range(4)])
for name in ("Upper teeth", "Comic ink outline"):
    me.materials.append(bpy.data.materials.new(name))
for i in (1, 2, 3):
    me.polygons[i].material_index = 1
obj = bpy.data.objects.new("head", me)
bpy.context.scene.collection.objects.link(obj)
obj.shape_key_add(name="Basis")
jaw = obj.shape_key_add(name="jaw_drop", from_mix=False)
jaw.data[8].co.z -= 0.01                                      # a corner of the jaw's outline, renumbered by the trim
none = clear_mouth(obj, {1}, set())
report = clear_mouth(obj, {1}, {0})
left = sorted((p.material_index, round(p.center.x, 3), round(p.center.z, 3)) for p in me.polygons)
moved = [[round(c, 3) for c in b.co] for a, b in zip(me.shape_keys.key_blocks[0].data, me.shape_keys.key_blocks[1].data)
         if (a.co - b.co).length > 1e-6]
print("RESULT", json.dumps(dict(none=none, report=report, left=left, moved=moved, vertices=len(me.vertices))))
'''


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_ink_across_the_mouth_goes_and_the_outline_round_it_stays(tmp_path):
    script = tmp_path / "mouth.py"
    script.write_text(MOUTH, encoding="utf-8")
    run = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--",
                          str(ROOT / "scripts" / "blender")], capture_output=True, text=True, timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(line[len("RESULT "):])
    assert out["none"] is None                                            # no teeth, nothing to measure from
    assert out["report"]["ink_faces_removed"] == 1
    assert out["left"] == [[0, 0.0, 1.5], [1, 0.0, 1.58], [1, 0.05, 1.5]]   # teeth, brow and jaw line
    assert out["vertices"] == 12 and out["moved"] == [[0.045, -0.006, 1.47]]  # the shape key follows the renumbering
