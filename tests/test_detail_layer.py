"""The detail layer's job, coordinates and guards, tested with no Unreal in the room.

The guards matter most. On 30 November 2026 a build script whose own level
failed to open cleared and saved the validation project's startup map. Two
locks came out of that: the script will not spawn or save unless the open
level is its own, and the launcher hashes every other level around each run.
"""

import json
import struct
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "scripts" / "ue5"))
import detail_layer_plan as plan
import run_detail_layer as launcher

TILES = {"schema": "rac.detail-tiles.v1", "size": 512, "tile_m": 0.125, "classes": {
    "dry_cream_limestone": {"files": {"normal": "tiles/stone-normal.png", "roughness_srgb": "tiles/stone-rough.png",
                                      "height": "tiles/stone-height.png"}}}}
ASSIGNMENTS = {"schema": "rac.surface-assignments.v1", "materials": {"Material.001": {
    "mask": "surface-ids.png", "labels": {"1": "dry_cream_limestone", "2": "pale_dry_oak"}}}}


def tiny_glb(path, low, high, node=None):
    document = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
                           "nodes": [dict({"mesh": 0}, **(node or {}))],
                           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
                           "accessors": [{"min": list(low), "max": list(high), "type": "VEC3", "count": 3}]}).encode()
    document += b" " * (-len(document) % 4)
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 20 + len(document)) + struct.pack("<I", len(document)) + b"JSON" + document)
    return path


def test_a_gltf_point_lands_where_the_import_put_the_wall():
    # CT-08.1-B: the GLB's corners, and the bounds Unreal 5.8 reported for the imported mesh.
    expected = plan.unreal_bounds([0.0, 0.0, -3.3333], [3.3333, 3.1546, 0.2998])
    measured = ([-0.0284, -333.3337, 0.0046], [333.3323, 29.9758, 315.4653])
    assert plan.bounds_agree(expected, measured)
    assert plan.gltf_to_unreal([1.72, 2.56, 0.60]) == [172.0, 60.0, 256.0]
    mirrored = ([-333.3323, -333.3337, 0.0046], [0.0284, 29.9758, 315.4653])
    assert not plan.bounds_agree(expected, mirrored), "an import that mirrors the model must not be photographed blind"


def test_a_glbs_size_is_read_from_its_own_accessors(tmp_path):
    low, high = plan.glb_bounds(tiny_glb(tmp_path / "wall.glb", [0, 0, -3.3], [3.3, 3.1, 0.3]))
    assert low == [0, 0, -3.3] and high == [3.3, 3.1, 0.3]
    shots = plan.default_shots(low, high)
    assert shots["2-arm-length"]["eye"] == pytest.approx([1.65, 1.55, 0.3 + plan.ARM_LENGTH_M])
    assert shots["1-three-metres"]["target"] == pytest.approx([1.65, 1.55, 0.3])
    # The compiler's payloads keep the mesh a quarter-turn about x under its node, as CT-08.1-B does: the bare
    # accessor says the wall lies on its back, and cameras placed by that photograph the floor.
    turned = tiny_glb(tmp_path / "turned.glb", [0.0, -3.3333, -3.1546], [3.3333, 0.2998, 0.0],
                      node={"rotation": [0.7071068, 0.0, 0.0, 0.7071068]})
    low, high = plan.glb_bounds(turned)
    assert low == pytest.approx([0.0, 0.0, -3.3333], abs=1e-4) and high == pytest.approx([3.3333, 3.1546, 0.2998], abs=1e-4)
    moved = tiny_glb(tmp_path / "moved.glb", [0, 0, 0], [1, 1, 1], node={"translation": [10, 0, 0], "scale": [2, 2, 2]})
    assert plan.glb_bounds(moved) == ([10.0, 0.0, 0.0], [12.0, 2.0, 2.0])
    (tmp_path / "not.glb").write_bytes(b"nope")
    with pytest.raises(ValueError, match="Not a GLB"):
        plan.glb_bounds(tmp_path / "not.glb")


def test_the_tile_goes_on_the_class_the_mask_marks():
    assert plan.detail_surface(TILES, ASSIGNMENTS) == {"class": "dry_cream_limestone", "label": 1, "not_layered": []}
    two = json.loads(json.dumps(TILES))
    two["classes"]["pale_dry_oak"] = two["classes"]["dry_cream_limestone"]
    assert plan.detail_surface(two, ASSIGNMENTS)["not_layered"] == ["pale_dry_oak"], "a class left out is named"
    other = json.loads(json.dumps(TILES))
    other["classes"] = {"slate": {}}
    with pytest.raises(ValueError, match="None of the tiled classes"):
        plan.detail_surface(other, ASSIGNMENTS)
    with pytest.raises(ValueError, match="one material"):
        plan.detail_surface(TILES, {"schema": ASSIGNMENTS["schema"], "materials": {"a": {}, "b": {}}})


def test_a_content_root_is_a_plain_folder_under_game(tmp_path):
    project = tmp_path / "Proj" / "Proj.uproject"
    assert plan.content_folder(project, "/Game/DetailLayer/CT081B") == (tmp_path / "Proj" / "Content" / "DetailLayer" / "CT081B").resolve()
    for bad in ("/Game", "/Engine/DetailLayer", "/Game/Detail Layer", "/Game/../Compiled", "Game/X", "/Game/X/"):
        with pytest.raises(ValueError):
            plan.content_folder(project, bad)


def test_the_open_level_is_ours_or_it_is_not():
    assert plan.level_is("/Game/DetailLayer/A/L_DetailLayer.L_DetailLayer", "/Game/DetailLayer/A/L_DetailLayer")
    assert not plan.level_is("/Game/Compiled/L_RacGallery.L_RacGallery", "/Game/DetailLayer/A/L_DetailLayer")
    assert not plan.level_is("", "/Game/DetailLayer/A/L_DetailLayer") and not plan.level_is(None, "/Game/X/L")


def project_with_levels(tmp_path):
    project = tmp_path / "Proj" / "Proj.uproject"
    (tmp_path / "Proj" / "Content" / "Compiled").mkdir(parents=True)
    (tmp_path / "Proj" / "Content" / "DetailLayer" / "A").mkdir(parents=True)
    project.write_text("{}", encoding="utf-8")
    (tmp_path / "Proj" / "Content" / "Compiled" / "L_RacGallery.umap").write_bytes(b"the gallery")
    (tmp_path / "Proj" / "Content" / "DetailLayer" / "A" / "L_DetailLayer.umap").write_bytes(b"ours")
    return project, tmp_path / "Proj" / "Content" / "DetailLayer" / "A"


def test_every_other_level_is_hashed_and_a_change_is_named(tmp_path):
    project, ours = project_with_levels(tmp_path)
    before = plan.level_hashes(project, ours)
    assert list(before) == ["Compiled/L_RacGallery.umap"], "the run's own level is not part of the lock"
    (ours / "L_DetailLayer.umap").write_bytes(b"ours, saved again")
    assert plan.changed_levels(before, plan.level_hashes(project, ours)) == []
    (tmp_path / "Proj" / "Content" / "Compiled" / "L_RacGallery.umap").write_bytes(b"cleared and saved by mistake")
    (tmp_path / "Proj" / "Content" / "Compiled" / "L_New.umap").write_bytes(b"stray")
    assert plan.changed_levels(before, plan.level_hashes(project, ours)) == ["Compiled/L_New.umap", "Compiled/L_RacGallery.umap"]


def job_files(tmp_path):
    (tmp_path / "tiles").mkdir()
    for name in ("stone-normal.png", "stone-rough.png", "stone-height.png"):
        (tmp_path / "tiles" / name).write_bytes(b"png")
    (tmp_path / "tiles.json").write_text(json.dumps(TILES), encoding="utf-8")
    (tmp_path / "surface-assignments.json").write_text(json.dumps(ASSIGNMENTS), encoding="utf-8")
    (tmp_path / "surface-ids.png").write_bytes(b"png")
    tiny_glb(tmp_path / "wall.glb", [0, 0, -3.3], [3.3, 3.1, 0.3])
    return tmp_path


def test_the_job_names_the_tile_the_label_and_where_reports_go(tmp_path):
    files = job_files(tmp_path)
    job = launcher.make_job("/Game/DetailLayer/A", {"shipped": files / "wall.glb"}, files / "surface-ids.png",
                            files / "surface-assignments.json", files / "tiles.json", files / "out")
    assert job["schema"] == plan.JOB_SCHEMA and job["models"]["shipped"]["detail_label"] == 1
    assert job["tiles"]["normal"] == str((files / "tiles" / "stone-normal.png").resolve()) and job["tiles"]["tile_m"] == 0.125
    assert job["tiles"]["class"] == "dry_cream_limestone" and job["classes_not_layered"] == []
    assert plan.check_job(job) == []
    with pytest.raises(ValueError, match="letters, digits and underscores"):
        launcher.make_job("/Game/DetailLayer/A", {"as shipped": files / "wall.glb"}, files / "surface-ids.png",
                          files / "surface-assignments.json", files / "tiles.json", files / "out")
    with pytest.raises(ValueError, match="no glb"):
        launcher.make_job("/Game/DetailLayer/A", {"shipped": files / "missing.glb"}, files / "surface-ids.png",
                          files / "surface-assignments.json", files / "tiles.json", files / "out")


def test_each_engine_run_gets_the_flags_it_needs_and_they_differ(tmp_path):
    build = launcher.build_command("UnrealEditor-Cmd.exe", tmp_path / "P.uproject")
    assert any(part.startswith("-ExecutePythonScript=") and part.endswith("build_detail_material.py") for part in build)
    assert "-nullrhi" in build and not any("pythonscript" == part.split("=")[0].lstrip("-").lower() for part in build), \
        "-run=pythonscript has no editor world, so the level could not be built"
    capture = launcher.capture_command("python", "UnrealEditor.exe", tmp_path / "P.uproject", tmp_path / "editor.log")
    assert capture[1].endswith("gpu_reservation.py") and capture[2] == str(launcher.CAPTURE_VRAM_MIB), "the capture waits its turn for the GPU"
    assert any(part.startswith("-ExecCmds=py ") and part.endswith("capture_close_ups.py") for part in capture)
    assert "-RenderOffscreen" in capture and "-nullrhi" not in capture
    assert not any(part.startswith("-ExecutePythonScript") for part in capture), "that flag closes the editor before a frame is drawn"


def test_a_run_that_touches_another_level_is_stopped_by_name(tmp_path):
    project, ours = project_with_levels(tmp_path)

    def clobber(command, **keywords):
        (tmp_path / "Proj" / "Content" / "Compiled" / "L_RacGallery.umap").write_bytes(b"cleared")
        return subprocess.CompletedProcess(command, 0)
    with pytest.raises(RuntimeError, match="Compiled/L_RacGallery.umap"):
        launcher.guarded(["engine"], project, ours, {}, tmp_path / "run.log", 10, run=clobber)

    def well_behaved(command, **keywords):
        (ours / "L_DetailLayer.umap").write_bytes(b"ours, built")
        return subprocess.CompletedProcess(command, 0)
    assert launcher.guarded(["engine"], project, ours, {}, tmp_path / "run2.log", 10, run=well_behaved) >= 0
    with pytest.raises(RuntimeError, match="exited 3"):
        launcher.guarded(["engine"], project, ours, {}, tmp_path / "run3.log", 10,
                         run=lambda command, **keywords: subprocess.CompletedProcess(command, 3))


def frames(folder, names, level, grain=12):
    folder.mkdir(parents=True)
    rng = np.random.default_rng(1)
    for name in names:
        image = np.clip(rng.normal(level, grain, (180, 320, 4)), 0, 255).astype(np.uint8)
        cv2.imwrite(str(folder / (name + ".png")), image)


def test_the_sheet_is_built_from_the_last_pass_and_a_black_capture_is_refused(tmp_path):
    names = ["shipped-plain-1-three-metres", "shipped-detail-1-three-metres"]
    for number in (1, 2, 3):
        frames(tmp_path / "captures" / "pass{0}".format(number), names, 120)
    result = launcher.write_sheets(tmp_path / "captures", tmp_path, ["shipped-plain", "shipped-detail"], ["1-three-metres"])
    assert Path(result["sheet"]).is_file() and result["passes"] == ["pass1", "pass2", "pass3"]
    assert set(result["frames"]) == set(names) and result["largest_difference_between_last_two_passes"] < 1.0
    assert result["largest_brightness_change_between_last_two_passes"] == 0.0
    for number in (1, 2):
        frames(tmp_path / "dark" / "pass{0}".format(number), names, 0, grain=0)
    with pytest.raises(RuntimeError, match="black"):
        launcher.write_sheets(tmp_path / "dark", tmp_path, ["shipped-plain", "shipped-detail"], ["1-three-metres"])


def test_the_engine_scripts_never_clear_delete_or_save_blind():
    build = (ROOT / "scripts" / "ue5" / "build_detail_material.py").read_text(encoding="utf-8")
    capture = (ROOT / "scripts" / "ue5" / "capture_close_ups.py").read_text(encoding="utf-8")
    for text in (build, capture):
        for forbidden in ("destroy_actors(", "delete_directory(", "delete_asset(", "destroy_actor("):
            assert forbidden not in text, "the scripts make things in a folder of their own; they remove nothing"
    assert "save_current_level" not in capture and "save_" not in capture.split("def setup")[1], "the capture saves nothing"
    spawn = build.index("spawn_actor_from_object")
    save = build.index("levels.save_current_level()")
    guard = build.index("if not made or not mine():")
    recheck = build.rindex("if not mine():")
    assert guard < spawn < recheck < save, "checked before the first spawn and again before the save"
    assert "already exists; give this run a new content root" in build
    assert build.index("plan.bounds_agree(expected, measured)") < build.index("tools.create_asset(plan.MATERIAL_NAME"), \
        "a model that did not land where its GLB says stops the build before anything is made to be saved"


def test_exposure_still_settling_is_told_from_a_texture_still_arriving(tmp_path):
    names = ["shipped-plain-1-three-metres", "shipped-detail-1-three-metres"]
    columns, shots = ["shipped-plain", "shipped-detail"], ["1-three-metres"]
    frames(tmp_path / "brighter" / "pass1", names, 100)
    frames(tmp_path / "brighter" / "pass2", names, 100)
    for name in names:                                   # the whole frame three per cent brighter: exposure, not content
        path = tmp_path / "brighter" / "pass2" / (name + ".png")
        cv2.imwrite(str(path), np.clip(cv2.imread(str(path), cv2.IMREAD_UNCHANGED).astype(np.float32) * 1.03, 0, 255).astype(np.uint8))
    result = launcher.write_sheets(tmp_path / "brighter", tmp_path, columns, shots)
    assert result["largest_brightness_change_between_last_two_passes"] == pytest.approx(0.03, abs=0.005)
    assert result["largest_difference_between_last_two_passes"] < 1.0, "a uniform brightening is not a change in the picture"

    # A texture that came in late changes the picture and can leave its brightness alone: the same two
    # halves, swapped. Only the check on what is left after brightness is taken out can see it.
    for number, halves in ((1, (60, 140)), (2, (140, 60))):
        folder = tmp_path / "arriving" / "pass{0}".format(number)
        folder.mkdir(parents=True)
        for name in names:
            picture = np.full((180, 320, 4), 255, np.uint8)
            picture[:, :160, :3], picture[:, 160:, :3] = halves[0], halves[1]
            cv2.imwrite(str(folder / (name + ".png")), picture)
    with pytest.raises(RuntimeError, match="still changing"):
        launcher.write_sheets(tmp_path / "arriving", tmp_path, columns, shots)

    # And a frame that is the same picture a third brighter is not exposure settling either.
    frames(tmp_path / "jump" / "pass1", names, 90, grain=0)
    frames(tmp_path / "jump" / "pass2", names, 120, grain=0)
    with pytest.raises(RuntimeError, match="still changing"):
        launcher.write_sheets(tmp_path / "jump", tmp_path, columns, shots)
