"""Draw single-sided materials in Cycles the way a game engine does.

glTF's ``doubleSided: false`` (Blender: ``Material.use_backface_culling``) asks
the renderer to skip a face seen from behind. EEVEE, Unreal and every browser
viewer do; Cycles draws both sides whatever the flag says. For most surfaces
nobody can tell, because a closed model hides its own back faces. An
inverted-hull ink outline (``rac portrait-finish``) is the exception: it is
wound inward so that only its far side draws, a rim past the silhouette, and in
Cycles its near side draws as well and covers the whole character in ink.

``cull_back_faces`` gives each such material a clear surface wherever Cycles
sees a back face, so a CPU review render shows what the game will.
"""

from __future__ import annotations

MARK = "rac_back_faces_culled"


def single_sided(materials):
    """The materials the importer marked single-sided (glTF doubleSided false)."""
    return [m for m in materials if m is not None and m.use_backface_culling]


def cull_back_faces(materials):
    """Make each material clear where a back face meets the camera; returns the names changed.

    The material's own surface is kept for front faces and mixed out on back faces through the Geometry node's
    Backfacing output. A material already changed, or with no active output, is left alone.
    """
    changed = []
    for material in materials:
        if material is None or not material.use_nodes or material.get(MARK):
            continue
        tree = material.node_tree
        output = next((n for n in tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
        if output is None or not output.inputs["Surface"].links:
            continue
        surface = output.inputs["Surface"].links[0].from_socket
        mix = tree.nodes.new("ShaderNodeMixShader")
        clear = tree.nodes.new("ShaderNodeBsdfTransparent")
        geometry = tree.nodes.new("ShaderNodeNewGeometry")
        tree.links.new(geometry.outputs["Backfacing"], mix.inputs["Fac"])
        tree.links.new(surface, mix.inputs[1])
        tree.links.new(clear.outputs["BSDF"], mix.inputs[2])
        tree.links.new(mix.outputs["Shader"], output.inputs["Surface"])
        material[MARK] = True
        changed.append(material.name)
    return changed
