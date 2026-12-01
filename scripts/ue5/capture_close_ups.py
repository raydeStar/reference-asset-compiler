"""Fixed close-ups of the level `build_detail_material.py` made, from a running editor.

A commandlet has no render thread, so this runs in the full editor, off screen:
it opens the level, waits for shaders and textures, photographs every shot in
several passes so a half-compiled frame can be told from a settled one, and
quits. It saves nothing.

    UnrealEditor.exe <project> -ExecCmds="py <this file>" -RenderOffscreen -unattended -nosplash -nop4

with RAC_DETAIL_JOB naming the job. Not `-ExecutePythonScript`: that flag
closes the editor the moment this file returns, before a frame is drawn. Run
it through `scripts/run_detail_layer.py`, which also takes the GPU's turn.
"""

import json
import os
import sys
import traceback

import unreal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detail_layer_plan as plan  # noqa: E402

job = json.load(open(os.environ["RAC_DETAIL_JOB"], encoding="utf-8"))
build = json.load(open(job["build_report"], encoding="utf-8"))
out_dir = job["capture_dir"]
SIZE = (3200, 1800)                      # twice the sheet's frame; shrunk afterwards, which is the anti-aliasing
WAITS = [50.0, 25.0, 25.0]               # seconds before each pass
state = {"clock": 0.0, "pass": 0, "ready": False, "log": [], "handle": None}


def note(text):
    state["log"].append(text)
    unreal.log("RAC_DETAIL_LAYER_CAPTURE " + text)


def finish(ok):
    with open(os.path.join(out_dir, "capture-report.json"), "w", encoding="utf-8") as handle:
        json.dump({"schema": "reference-asset-compiler.detail-layer-capture.v1", "ok": ok, "level": build["level"],
                   "size": SIZE, "passes": state["pass"], "shots": sorted(build["shots"]), "log": state["log"],
                   "light": "one sun and a sky light, Lumen off, default exposure, streaming off on these textures"},
                  handle, indent=2)
    if state["handle"] is not None:
        unreal.unregister_slate_post_tick_callback(state["handle"])
    unreal.SystemLibrary.quit_editor()


def setup():
    levels = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    if not levels.load_level(build["level"]):
        raise RuntimeError("could not open " + build["level"])
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    if not plan.level_is(world.get_path_name(), build["level"]):
        raise RuntimeError("the open level is not " + build["level"])
    target = unreal.RenderingLibrary.create_render_target2d(world, SIZE[0], SIZE[1], unreal.TextureRenderTargetFormat.RTF_RGBA8)
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    camera = actors.spawn_actor_from_class(unreal.SceneCapture2D, unreal.Vector(0, 0, 0), unreal.Rotator())
    component = camera.get_editor_property("capture_component2d")
    component.set_editor_property("texture_target", target)
    component.set_editor_property("capture_source", unreal.SceneCaptureSource.SCS_FINAL_COLOR_LDR)
    component.set_editor_property("capture_every_frame", False)
    component.set_editor_property("capture_on_movement", False)
    component.set_editor_property("always_persist_rendering_state", True)
    flags = []
    for name in ("AntiAliasing", "MotionBlur", "Bloom"):
        flag = unreal.EngineShowFlagsSetting()
        flag.set_editor_property("show_flag_name", name)
        flag.set_editor_property("enabled", False)
        flags.append(flag)
    component.set_editor_property("show_flag_settings", flags)
    # Lumen needs frames of history a single capture does not have: direct light and sky only, the same in every shot.
    settings = component.get_editor_property("post_process_settings")
    settings.set_editor_property("override_dynamic_global_illumination_method", True)
    settings.set_editor_property("dynamic_global_illumination_method", unreal.DynamicGlobalIlluminationMethod.NONE)
    settings.set_editor_property("override_reflection_method", True)
    settings.set_editor_property("reflection_method", unreal.ReflectionMethod.NONE)
    component.set_editor_property("post_process_settings", settings)
    component.set_editor_property("post_process_blend_weight", 1.0)
    state.update(world=world, target=target, camera=camera, component=component)
    note("level open, {0} shots".format(len(build["shots"])))


def capture_pass(number):
    folder = os.path.join(out_dir, "pass{0}".format(number))
    os.makedirs(folder, exist_ok=True)
    for name, shot in build["shots"].items():
        eye, target = unreal.Vector(*shot["eye"]), unreal.Vector(*shot["target"])
        state["camera"].set_actor_location_and_rotation(eye, unreal.MathLibrary.find_look_at_rotation(eye, target), False, True)
        state["component"].set_editor_property("fov_angle", float(shot["fov"]))
        for _ in range(6):                       # lets exposure and shadows settle on this view
            state["component"].capture_scene()
        unreal.RenderingLibrary.export_render_target(state["world"], state["target"], folder, name + ".png")
    note("pass {0} written".format(number))


def tick(delta):
    try:
        state["clock"] += delta
        if not state["ready"]:
            setup()
            state["ready"] = True
            state["clock"] = 0.0
            return
        if state["pass"] < len(WAITS) and state["clock"] >= WAITS[state["pass"]]:
            state["pass"] += 1
            capture_pass(state["pass"])
            state["clock"] = 0.0
            if state["pass"] == len(WAITS):
                finish(True)
    except Exception:  # noqa: BLE001 -- say what stopped it, then close the editor
        note(traceback.format_exc())
        finish(False)


os.makedirs(out_dir, exist_ok=True)
state["handle"] = unreal.register_slate_post_tick_callback(tick)
