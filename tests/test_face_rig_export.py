"""The face-rig export helpers, run for real in Blender on a three-vertex head. Skipped unless RAC_BLENDER is set."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
BLENDER = os.environ.get("RAC_BLENDER")

SCRIPT = r'''
import json, sys
import bpy
import numpy as np
sys.path.insert(0, sys.argv[sys.argv.index("--") + 1])
from face_rig_export import add_aliases, bake_rest

bpy.ops.wm.read_factory_settings(use_empty=True)
me = bpy.data.meshes.new("head")
smirk = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
me.from_pydata(smirk, [], [(0, 1, 2)])
obj = bpy.data.objects.new("head", me)
bpy.context.scene.collection.objects.link(obj)
obj.shape_key_add(name="Basis")
neutral = obj.shape_key_add(name="rest_neutral", from_mix=False)
neutral.data[1].co = (1, -0.2, 0)                     # the mouth corner back down
jaw = obj.shape_key_add(name="jaw_drop", from_mix=False)
jaw.data[2].co = (0, 1, -0.3)

def coords(name):
    out = np.empty(9)
    obj.data.shape_keys.key_blocks[name].data.foreach_get("co", out)
    return out.reshape(3, 3)

aliases = add_aliases(obj, {"Ennix signature smirk": {"rest_neutral": -1.0}}, {"rest_neutral", "jaw_drop"})
rest = bake_rest(obj, {"rest_neutral": 1.0})
basis = coords("Basis")
print("RESULT", json.dumps(dict(
    aliases=aliases, rest=rest, keys=[k.name for k in obj.data.shape_keys.key_blocks],
    basis=basis.tolist(), smirk_at_one=coords("Ennix signature smirk").tolist(),
    jaw_delta=(coords("jaw_drop") - basis).tolist(),
    vertices=[list(v.co) for v in obj.data.vertices])))
'''


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_the_smirk_becomes_the_games_control_over_a_neutral_rest(tmp_path):
    script = tmp_path / "check.py"
    script.write_text(SCRIPT, encoding="utf-8")
    run = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--",
                          str(ROOT / "scripts" / "blender")], capture_output=True, text=True, timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(line[len("RESULT "):])
    assert out["keys"] == ["Basis", "jaw_drop", "Ennix signature smirk"]          # the rest control is gone
    assert np.allclose(out["basis"], [[0, 0, 0], [1, -0.2, 0], [0, 1, 0]])        # Unreal rests neutral
    assert np.allclose(out["vertices"], out["basis"])
    assert np.allclose(out["smirk_at_one"], [[0, 0, 0], [1, 0, 0], [0, 1, 0]])     # the authored smirk, exactly
    assert np.allclose(out["jaw_delta"], [[0, 0, 0], [0, 0, 0], [0, 0, -0.3]])     # other morphs untouched
    assert out["rest"]["baked"]["rest_neutral"]["peak_mm"] == pytest.approx(200.0)


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER to test skin paint packing")
def test_vertex_skin_keeps_paint_and_scatter_separate(tmp_path):
    script = tmp_path / "skin.py"
    script.write_text(SCRIPT.split("obj.shape_key_add")[0] + """
from face_rig_export import carry_mouth_colour
me.materials.append(bpy.data.materials.new("skin"))
me.color_attributes.new(name="Color", type="FLOAT_COLOR", domain="POINT")
me.color_attributes.new(name="ScatterMask", type="BYTE_COLOR", domain="POINT")
for i in range(3):
    me.color_attributes["Color"].data[i].color = (.25, .5, .75, 1)
    me.color_attributes["ScatterMask"].data[i].color = (i/2, i/2, i/2, 1)
report = carry_mouth_colour(obj, [], skin_materials=["skin"])
assert report["skin_rgb_scatter_alpha_vertices"] == 3
colours = np.array([tuple(x.color) for x in me.color_attributes["ScatterMask"].data])
assert np.allclose(colours[:, :3], [.25, .5, .75], atol=.01), colours
assert np.allclose(colours[:, 3], [0, .5, 1], atol=.01), colours
""", encoding="utf-8")
    run = subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "--python", str(script),
                          "--", str(ROOT / "scripts" / "blender")], capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
