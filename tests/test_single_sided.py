"""Single-sided materials in a Cycles render, run for real in Blender. Skipped unless RAC_BLENDER is set.

A quad faces the camera and another quad behind it faces away, both single-sided and emitting. Cycles draws both;
the game draws only the one that faces the camera."""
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
from single_sided import cull_back_faces, single_sided

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device, scene.cycles.samples, scene.cycles.use_denoising = "CPU", 4, False
scene.render.resolution_x = scene.render.resolution_y = 16
scene.render.film_transparent = True
scene.view_settings.view_transform = "Standard"

def quad(name, y, towards_camera, colour, culled):
    me = bpy.data.meshes.new(name)
    corners = [(-1, y, -1), (1, y, -1), (1, y, 1), (-1, y, 1)]
    me.from_pydata(corners, [], [(0, 1, 2, 3) if towards_camera else (3, 2, 1, 0)])
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.use_backface_culling = culled
    tree = material.node_tree
    tree.nodes.clear()
    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = colour
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    tree.links.new(emission.outputs["Emission"], output.inputs["Surface"])
    me.materials.append(material)
    obj = bpy.data.objects.new(name, me)
    scene.collection.objects.link(obj)
    return material

# the camera looks along +y; the front quad is half the frame (x < 0), the hull quad fills it, nearer the camera
front = quad("front", 2.0, True, (0, 1, 0, 1), True)
bpy.data.objects["front"].location = (-1, 0, 0)
hull = quad("hull", 1.0, False, (1, 0, 0, 1), True)
plain = quad("plain", 3.0, False, (0, 0, 1, 1), False)       # double-sided, seen from behind: still drawn
camera = bpy.data.objects.new("camera", bpy.data.cameras.new("camera"))
camera.data.type, camera.data.ortho_scale = "ORTHO", 2.0
camera.location, camera.rotation_euler = (0, -5, 0), (1.5707963, 0, 0)
scene.collection.objects.link(camera)
scene.camera = camera

def render(path):
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(path)
    px = list(image.pixels)
    w = image.size[0]
    sample = lambda x, y: [round(v, 2) for v in px[(y * w + x) * 4:(y * w + x) * 4 + 4]]
    return {"left": sample(3, 8), "right": sample(12, 8)}

out_dir = sys.argv[sys.argv.index("--") + 2]
before = render(out_dir + "/before.png")
marked = sorted(m.name for m in single_sided(bpy.data.materials))
changed = sorted(cull_back_faces(single_sided(bpy.data.materials)))
again = cull_back_faces(single_sided(bpy.data.materials))
after = render(out_dir + "/after.png")
print("RESULT", json.dumps(dict(before=before, after=after, marked=marked, changed=changed, again=again)))
'''


@pytest.mark.skipif(not BLENDER, reason="Set RAC_BLENDER for real Blender checks")
def test_a_single_sided_face_seen_from_behind_is_clear_and_one_seen_from_the_front_is_not(tmp_path):
    script = tmp_path / "check.py"
    script.write_text(SCRIPT, encoding="utf-8")
    run = subprocess.run([BLENDER, "-b", "--factory-startup", "--python", str(script), "--",
                          str(ROOT / "scripts" / "blender"), str(tmp_path)], capture_output=True, text=True,
                         timeout=300)
    line = next((x for x in run.stdout.splitlines() if x.startswith("RESULT ")), None)
    assert line, run.stdout[-2000:] + run.stderr[-2000:]
    out = json.loads(line[len("RESULT "):])
    assert out["marked"] == ["front", "hull"] and out["changed"] == ["front", "hull"]
    assert out["again"] == []                                            # a second pass changes nothing
    # Before: the hull's back face covers the whole frame, as an ink outline's near side covers a character.
    assert out["before"]["left"][:3] == [1, 0, 0] and out["before"]["right"][:3] == [1, 0, 0]
    # After: the hull is clear; the single-sided front face still draws, and a double-sided back face still draws.
    assert out["after"]["left"][:3] == [0, 1, 0]
    assert out["after"]["right"][:3] == [0, 0, 1]
