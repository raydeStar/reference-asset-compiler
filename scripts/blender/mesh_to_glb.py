"""Copy an FBX's mesh into a GLB, nothing moved, for steps that read only GLB (rac body-fit).

blender -b --factory-startup --python mesh_to_glb.py -- <mesh.fbx> <out.glb>

The import matches derive_humanoid_landmarks.py, so its joints fit the copy. The FBX stays the mesh that is rigged.
"""
import sys
from pathlib import Path

import bpy

source, out = (Path(a) for a in sys.argv[sys.argv.index("--") + 1:])
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.fbx(filepath=str(source))
for thing in [o for o in bpy.data.objects if o.type == "MESH"]:
    for modifier in list(thing.modifiers):
        thing.modifiers.remove(modifier)
bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", export_yup=True, export_animations=False,
                          export_skins=False, export_morph=False, export_materials="NONE")
