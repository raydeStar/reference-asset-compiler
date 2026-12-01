"""Build the detail-layer material for finished RAC models, headless.

A model's sheet stops at about a millimetre a texel. This imports each GLB,
builds one master material -- the GLB's own maps plus a world-aligned tiling
detail normal and roughness, switched on for one surface class by the
compiler's surface mask -- makes a plain and a detailed instance for each
model, and stands them side by side in a level of its own under one light, so
`capture_close_ups.py` can photograph them from the same cameras.

It makes everything under a content root of its own and touches nothing else:
it refuses to start in a folder that exists, never deletes or clears, and will
not spawn or save unless the open level is the one it has just made.

Run it through `scripts/run_detail_layer.py`, which writes the job and checks
the project's other levels before and after. By hand:

    UnrealEditor-Cmd.exe <project> -ExecutePythonScript=<this file> -nullrhi -unattended -nop4 -nosplash -stdout

with RAC_DETAIL_JOB naming the job file. (`-run=pythonscript` has no editor
world and cannot build the level.)
"""

import json
import os
import sys
import traceback

import unreal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detail_layer_plan as plan  # noqa: E402

job = json.load(open(os.environ["RAC_DETAIL_JOB"], encoding="utf-8"))
ROOT = job["content_root"]
mel = unreal.MaterialEditingLibrary
eal = unreal.EditorAssetLibrary
tools = unreal.AssetToolsHelpers.get_asset_tools()
report = {"schema": "reference-asset-compiler.detail-layer-build.v1", "engine": unreal.SystemLibrary.get_engine_version(),
          "content_root": ROOT, "models": {}, "problems": []}


def bring_in(path, destination):
    task = unreal.AssetImportTask()
    for key, value in (("filename", path), ("destination_path", destination), ("automated", True), ("save", False),
                       ("replace_existing", False)):
        task.set_editor_property(key, value)
    tools.import_asset_tasks([task])
    return [str(item) for item in task.get_editor_property("imported_object_paths")]


def texture_at(paths):
    for path in paths:
        asset = eal.load_asset(path)
        if isinstance(asset, unreal.Texture2D):
            return asset
    raise RuntimeError("no texture came in from " + str(paths))


def settle(texture, **properties):
    for key, value in properties.items():
        texture.set_editor_property(key, value)
    # Judge the maps at full size, not at whatever the streamer chose for a scene of one wall.
    texture.set_editor_property("never_stream", True)
    return texture


def build():
    problems = plan.check_job(job)
    if problems:
        raise RuntimeError("; ".join(problems))
    # A run gets a content root of its own or it stops. Nothing is reused and nothing is deleted.
    if eal.does_directory_exist(ROOT):
        raise RuntimeError(ROOT + " already exists; give this run a new content root")

    compression = unreal.TextureCompressionSettings
    detail_normal = settle(texture_at(bring_in(job["tiles"]["normal"], ROOT + "/Detail")),
                           compression_settings=compression.TC_NORMALMAP, srgb=False)
    # WorldAlignedTexture samples as colour, so the tile is stored sRGB-encoded and comes back linear.
    detail_rough = settle(texture_at(bring_in(job["tiles"]["roughness_srgb"], ROOT + "/Detail")),
                          compression_settings=compression.TC_DEFAULT, srgb=True)

    for label, model in job["models"].items():
        paths = bring_in(model["glb"], ROOT + "/" + label)
        found = {"mesh": None, "colour": None, "normal": None, "response": None, "occlusion": None}
        for path in eal.list_assets(ROOT + "/" + label, recursive=True, include_folder=False):
            asset = eal.load_asset(path)
            name = str(path).rsplit("/", 1)[1].lower()
            if isinstance(asset, unreal.StaticMesh):
                found["mesh"] = asset
            elif isinstance(asset, unreal.Texture2D):
                settle(asset)
                if asset.get_editor_property("compression_settings") == compression.TC_NORMALMAP:
                    found["normal"] = asset
                elif "occlusion" in name:
                    found["occlusion"] = asset
                elif "response" in name:
                    # The response map arrives twice; the copy flagged sRGB is the wrong one to read roughness from.
                    if not asset.get_editor_property("srgb"):
                        found["response"] = asset
                else:
                    found["colour"] = asset
        missing = [key for key, value in found.items() if value is None]
        if missing:
            raise RuntimeError("{0}: the import has no {1}".format(label, ", ".join(missing)))
        found["mask"] = settle(texture_at(bring_in(model["mask"], ROOT + "/" + label + "/Mask")),
                               compression_settings=compression.TC_GRAYSCALE, srgb=False,
                               filter=unreal.TextureFilter.TF_NEAREST,
                               mip_gen_settings=unreal.TextureMipGenSettings.TMGS_NO_MIPMAPS)
        box = found["mesh"].get_bounding_box()
        measured = ([box.min.x, box.min.y, box.min.z], [box.max.x, box.max.y, box.max.z])
        expected = plan.unreal_bounds(*plan.glb_bounds(model["glb"]))
        if not plan.bounds_agree(expected, measured):
            # Stop before anything is saved: cameras placed by a wrong mapping photograph the wrong side, or nothing.
            raise RuntimeError("{0}: the import stands at {1}, not where the GLB puts it, {2}; nothing was saved".format(
                label, measured, expected))
        report["models"][label] = {"imported": paths, "found": {key: value.get_path_name() for key, value in found.items()},
                                   "bounds_cm": measured}
        model["found"] = found

    first = next(iter(job["models"].values()))["found"]
    material = tools.create_asset(plan.MATERIAL_NAME, ROOT, unreal.Material, unreal.MaterialFactoryNew())

    def node(kind, x, y, **properties):
        made = mel.create_material_expression(material, kind, x, y)
        for key, value in properties.items():
            made.set_editor_property(key, value)
        return made

    def link(source, output, target, pin):
        if not mel.connect_material_expressions(source, output, target, pin):
            report["problems"].append("could not connect {0}.{1} -> {2}.{3}".format(source.get_name(), output, target.get_name(), pin))

    def out(source, output, material_property):
        if not mel.connect_material_property(source, output, material_property):
            report["problems"].append("could not connect {0}.{1} to {2}".format(source.get_name(), output, material_property))

    def sample(name, texture, kind, x, y):
        return node(unreal.MaterialExpressionTextureSampleParameter2D, x, y, parameter_name=name, texture=texture, sampler_type=kind)

    def scalar(name, value, x, y):
        return node(unreal.MaterialExpressionScalarParameter, x, y, parameter_name=name, default_value=value)

    def constant(value, x, y):
        return node(unreal.MaterialExpressionConstant, x, y, r=value)

    def call(path, x, y):
        # unreal.load_asset, not the asset library: a headless editor's registry has not found the engine's functions yet.
        function = unreal.load_asset(path)
        if function is None:
            raise RuntimeError("engine function not found: " + path)
        made = node(unreal.MaterialExpressionMaterialFunctionCall, x, y)
        made.set_material_function(function)
        return made

    kinds = unreal.MaterialSamplerType
    colour = sample("BaseColor", first["colour"], kinds.SAMPLERTYPE_COLOR, -1400, -600)
    normal = sample("Normal", first["normal"], kinds.SAMPLERTYPE_NORMAL, -1400, -300)
    response = sample("Response", first["response"], kinds.SAMPLERTYPE_LINEAR_COLOR, -1400, 0)
    occlusion = sample("Occlusion", first["occlusion"], kinds.SAMPLERTYPE_LINEAR_COLOR, -1400, 300)
    mask = sample("SurfaceMask", first["mask"], kinds.SAMPLERTYPE_LINEAR_GRAYSCALE, -1400, 600)

    # Where the detailed class is: the mask holds each class as a small whole number out of 255.
    scaled = node(unreal.MaterialExpressionMultiply, -1100, 600)
    link(mask, "R", scaled, "A")
    link(constant(255.0, -1300, 760), "", scaled, "B")
    apart = node(unreal.MaterialExpressionSubtract, -950, 600)
    link(scaled, "", apart, "A")
    link(scalar("DetailSurfaceClass", 1.0, -1100, 760), "", apart, "B")
    distance = node(unreal.MaterialExpressionAbs, -800, 600)
    link(apart, "", distance, "")
    inverse = node(unreal.MaterialExpressionOneMinus, -650, 600)
    link(distance, "", inverse, "")
    there = node(unreal.MaterialExpressionSaturate, -500, 600)
    link(inverse, "", there, "")

    tile = scalar("DetailTileCm", float(job["tiles"]["tile_m"]) * 100.0, -1400, 950)
    # The detail normal, laid by world position: it needs no UVs and never stretches.
    normal_object = node(unreal.MaterialExpressionTextureObjectParameter, -1400, 1100, parameter_name="DetailNormal",
                         texture=detail_normal, sampler_type=kinds.SAMPLERTYPE_NORMAL)
    aligned_normal = call("/Engine/Functions/Engine_MaterialFunctions01/Texturing/WorldAlignedNormal", -1000, 1000)
    link(normal_object, "", aligned_normal, "TextureObject")
    link(tile, "", aligned_normal, "TextureSize")
    flat = node(unreal.MaterialExpressionConstant3Vector, -800, 1250, constant=unreal.LinearColor(0.0, 0.0, 1.0, 0.0))
    strength = node(unreal.MaterialExpressionMultiply, -350, 800)
    link(there, "", strength, "A")
    link(scalar("DetailNormalStrength", 1.0, -500, 900), "", strength, "B")
    faded = node(unreal.MaterialExpressionLinearInterpolate, -550, 1050)
    link(flat, "", faded, "A")
    link(aligned_normal, "XYZ Texture", faded, "B")
    link(strength, "", faded, "Alpha")
    blended = call("/Engine/Functions/Engine_MaterialFunctions02/Utility/BlendAngleCorrectedNormals", -250, 300)
    link(normal, "RGB", blended, "BaseNormal")
    link(faded, "", blended, "AdditionalNormal")
    out(blended, "", unreal.MaterialProperty.MP_NORMAL)

    # The detail roughness: the sheet's own roughness times a factor the tile moves either side of one.
    rough_object = node(unreal.MaterialExpressionTextureObjectParameter, -1400, 1400, parameter_name="DetailRoughness",
                        texture=detail_rough, sampler_type=kinds.SAMPLERTYPE_COLOR)
    aligned_rough = call("/Engine/Functions/Engine_MaterialFunctions01/Texturing/WorldAlignedTexture", -1000, 1400)
    link(rough_object, "", aligned_rough, "TextureObject")
    link(tile, "", aligned_rough, "TextureSize")
    red = node(unreal.MaterialExpressionComponentMask, -750, 1400, r=True, g=False, b=False, a=False)
    link(aligned_rough, "XYZ Texture", red, "")
    centred = node(unreal.MaterialExpressionSubtract, -600, 1400)
    link(red, "", centred, "A")
    link(constant(0.5, -750, 1520), "", centred, "B")
    gained = node(unreal.MaterialExpressionMultiply, -450, 1400)
    link(centred, "", gained, "A")
    link(scalar("DetailRoughnessStrength", 0.5, -600, 1520), "", gained, "B")
    masked = node(unreal.MaterialExpressionMultiply, -300, 1400)
    link(gained, "", masked, "A")
    link(there, "", masked, "B")
    factor = node(unreal.MaterialExpressionAdd, -150, 1400)
    link(masked, "", factor, "A")
    link(constant(1.0, -300, 1520), "", factor, "B")
    rough = node(unreal.MaterialExpressionMultiply, 0, 100)
    link(response, "G", rough, "A")
    link(factor, "", rough, "B")
    rough_safe = node(unreal.MaterialExpressionSaturate, 150, 100)
    link(rough, "", rough_safe, "")
    out(rough_safe, "", unreal.MaterialProperty.MP_ROUGHNESS)

    out(colour, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    out(response, "B", unreal.MaterialProperty.MP_METALLIC)
    out(response, "A", unreal.MaterialProperty.MP_SPECULAR)
    out(occlusion, "R", unreal.MaterialProperty.MP_AMBIENT_OCCLUSION)
    mel.recompile_material(material)

    levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    level_path = ROOT + "/" + plan.LEVEL_NAME
    made = levels.new_level(level_path)

    def mine():
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return world is not None and plan.level_is(world.get_path_name(), level_path)

    # If new_level fails the project's startup map stays open. Nothing below runs unless the open level is ours.
    if not made or not mine():
        raise RuntimeError("the open level is not " + level_path + "; nothing was spawned or saved")

    placed, shots = {}, {}
    slot = 0
    for label, model in job["models"].items():
        found = model["found"]
        low, high = plan.glb_bounds(model["glb"])
        views = job.get("shots") or plan.default_shots(low, high)
        step = (high[0] - low[0]) * 100.0 + 2000.0          # side by side along x, well clear of each other's shadow
        for variant, strengths in (("plain", (0.0, 0.0)), ("detail", (1.0, 0.5))):
            name = "MI_{0}_{1}".format(label, variant)
            instance = tools.create_asset(name, ROOT + "/" + label, unreal.MaterialInstanceConstant,
                                          unreal.MaterialInstanceConstantFactoryNew())
            mel.set_material_instance_parent(instance, material)
            for parameter, key in (("BaseColor", "colour"), ("Normal", "normal"), ("Response", "response"),
                                   ("Occlusion", "occlusion"), ("SurfaceMask", "mask")):
                mel.set_material_instance_texture_parameter_value(instance, parameter, found[key])
            mel.set_material_instance_scalar_parameter_value(instance, "DetailSurfaceClass", float(model["detail_label"]))
            mel.set_material_instance_scalar_parameter_value(instance, "DetailNormalStrength", strengths[0])
            mel.set_material_instance_scalar_parameter_value(instance, "DetailRoughnessStrength", strengths[1])
            mel.update_material_instance(instance)
            origin = unreal.Vector(step * slot, 0.0, 0.0)
            actor = actors.spawn_actor_from_object(found["mesh"], origin, unreal.Rotator(roll=0.0, pitch=0.0, yaw=0.0))
            actor.set_actor_label("{0}_{1}".format(label, variant))
            actor.static_mesh_component.set_material(0, instance)
            key = "{0}-{1}".format(label, variant)
            placed[key] = [origin.x, origin.y, origin.z]
            for shot, view in views.items():
                eye, target = plan.gltf_to_unreal(view["eye"]), plan.gltf_to_unreal(view["target"])
                shots["{0}-{1}".format(key, shot)] = {"eye": [eye[0] + origin.x, eye[1], eye[2]],
                                                      "target": [target[0] + origin.x, target[1], target[2]],
                                                      "fov": float(view.get("fov", plan.FIELD_OF_VIEW))}
            slot += 1

    toward = unreal.Vector(*plan.gltf_to_unreal(job.get("light_travels_gltf") or plan.LIGHT_TRAVELS))
    sun = actors.spawn_actor_from_class(unreal.DirectionalLight, unreal.Vector(0, 0, 800), unreal.MathLibrary.make_rot_from_x(toward))
    sun.get_component_by_class(unreal.DirectionalLightComponent).set_intensity(6.0)
    # A sky light with no sky captures black; the atmosphere gives it something to capture.
    actors.spawn_actor_from_class(unreal.SkyAtmosphere, unreal.Vector(0, 0, 0), unreal.Rotator())
    sky = actors.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(0, 0, 800), unreal.Rotator())
    sky_component = sky.get_component_by_class(unreal.SkyLightComponent)
    sky_component.set_editor_property("real_time_capture", True)
    sky_component.set_intensity(1.0)

    report["placed"] = placed
    report["shots"] = shots
    if not mine():
        raise RuntimeError("the open level changed under the script; nothing was saved")
    levels.save_current_level()
    eal.save_directory(ROOT, only_if_is_dirty=False, recursive=True)
    report["level"] = level_path
    report["material"] = material.get_path_name()
    report["parameters"] = ["DetailSurfaceClass", "DetailTileCm", "DetailNormalStrength", "DetailRoughnessStrength"]


try:
    build()
    report["ok"] = not report["problems"]
except Exception:  # noqa: BLE001 -- whatever stopped it is the report
    report["ok"] = False
    report["problems"].append(traceback.format_exc())
with open(job["build_report"], "w", encoding="utf-8") as handle:
    json.dump(report, handle, indent=2)
unreal.log("RAC_DETAIL_LAYER_BUILD ok={0} problems={1}".format(report["ok"], len(report["problems"])))
