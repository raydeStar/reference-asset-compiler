"""Joints a person placed, over the ones a rig was built from.

What matters is what does not move: a dragged knee is a dragged knee, and the
hip and the ankle either side of it are where they were.
"""
import copy
import json

import pytest

from reference_asset_compiler.placed_joints import (
    REVIEW_STATUS,
    SCHEMA,
    SPACE,
    PlacedJointsRefused,
    main,
    place,
    read_request,
    sha256,
)
from reference_asset_compiler.stages import STAGES, StageError, describe_stages, prepare_rig

SPINE = [("pelvis", 0.95), ("spine_01", 1.0), ("spine_02", 1.05), ("spine_03", 1.15), ("spine_04", 1.22), ("spine_05", 1.3),
         ("neck_01", 1.45), ("neck_02", 1.5), ("head", 1.55)]


def figure():
    """A standing person in the compiler's own space: metres, +Z up, facing -Y."""
    joints = {name: [0.0, 0.0, z] for name, z in SPINE}
    joints.update(root=[0.0, 0.0, 0.0], head_end=[0.0, 0.0, 1.78])
    bones = {"root": ("root", "pelvis")}
    for (name, _), (child, _) in zip(SPINE, SPINE[1:] + [("head_end", 0)]):
        bones[name] = (name, child)
    for side, sign in (("l", 1.0), ("r", -1.0)):
        for name, point in {"thigh": (0.1, 0.0, 0.9), "calf": (0.1, -0.01, 0.5), "foot": (0.1, 0.0, 0.08), "ball": (0.1, -0.12, 0.02),
                            "toe_end": (0.1, -0.2, 0.02), "clavicle": (0.03, 0.0, 1.4), "upperarm": (0.18, 0.0, 1.4),
                            "lowerarm": (0.45, 0.0, 1.4), "hand": (0.7, 0.0, 1.4), "index_01": (0.8, -0.02, 1.4),
                            "index_02": (0.84, -0.02, 1.4), "index_03": (0.87, -0.02, 1.4)}.items():
            joints["{0}_{1}".format(name, side)] = [sign * point[0], point[1], point[2]]
        for top, bottom in (("thigh", "calf"), ("calf", "foot")):
            for n in (1, 2):
                a, b = joints["{0}_{1}".format(top, side)], joints["{0}_{1}".format(bottom, side)]
                joints["{0}_twist_0{1}_{2}".format(top, n, side)] = [a[i] + (b[i] - a[i]) * n / 3 for i in range(3)]
        for bone, tail in (("thigh", "calf"), ("calf", "foot"), ("foot", "ball"), ("ball", "toe_end"), ("upperarm", "lowerarm"), ("lowerarm", "hand")):
            bones["{0}_{1}".format(bone, side)] = ("{0}_{1}".format(bone, side), "{0}_{1}".format(tail, side))
    return {"schema": "reference-asset-compiler.humanoid-landmarks.v1", "height_m": 1.8, "midline_x": 0.0, "joints": joints, "notes": [],
            "bones": {name: {"head": head, "tail": tail, "parent": None, "deform": True} for name, (head, tail) in bones.items()}}


def gltf(point):
    x, y, z = point
    return [x, z, -y]


def asked(moved, **more):
    return {"schema": SCHEMA, "space": SPACE, "moved": moved, **more}


def test_a_dragged_knee_moves_alone_and_its_twist_bones_follow():
    before = figure()
    kept = copy.deepcopy(before)
    after = place(before, asked({"calf_l": [0.12, 0.56, 0.03]}))
    joints = after["joints"]
    assert joints["calf_l"] == pytest.approx([0.12, -0.03, 0.56])
    still = {name for name in kept["joints"] if "_l" not in name or name.split("_l")[0] in ("thigh", "foot", "ball", "upperarm", "hand", "toe_end")}
    for name in still - {"calf_l"}:
        assert joints[name] == kept["joints"][name], name
    # A third of the way down the new thigh, and a third down the new shin.
    assert joints["thigh_twist_01_l"] == pytest.approx([0.1 + 0.02 / 3, -0.01, 0.9 - 0.34 / 3])
    assert joints["calf_twist_01_l"] == pytest.approx([0.12 - 0.02 / 3, -0.02, 0.56 - 0.16], abs=1e-3)
    assert before == kept, "the file being corrected is evidence and is never changed"
    assert after["review_status"] == REVIEW_STATUS
    assert after["placed_joints"]["moved"]["calf_l"]["moved_cm"] == pytest.approx(6.63, abs=0.01)
    assert "left knee placed by hand" in after["notes"][-1]


def test_a_wrist_takes_its_fingers_and_a_chest_takes_the_back_with_it():
    before = figure()
    joints = place(before, asked({"hand_r": gltf([-0.65, 0.0, 1.38]), "spine_05": gltf([0.0, 0.0, 1.34])}))["joints"]
    assert joints["index_01_r"] == pytest.approx([-0.75, -0.02, 1.38])
    assert joints["index_tip_r"] == pytest.approx([-0.85, -0.02, 1.38])
    assert joints["index_01_l"] == before["joints"]["index_01_l"]
    assert joints["ik_hand_gun"] == joints["hand_r"]
    # The back keeps its spacing between hips that stayed and a chest that rose.
    assert joints["pelvis"] == before["joints"]["pelvis"]
    assert joints["spine_03"][2] == pytest.approx(1.15 + 0.04 * (0.2 / 0.35))
    assert joints["neck_01"] == before["joints"]["neck_01"]


def test_the_rig_being_corrected_is_where_the_other_joints_stay():
    before = figure()
    base = {name: gltf([x, y, z + 0.01]) for name, (x, y, z) in before["joints"].items() if name in before["bones"] and name != "root"}
    base["some_helper"] = [0.0, 0.0, 0.0]
    after = place(before, asked({"thigh_l": gltf([0.1, 0.0, 0.95])}, base=base))
    assert after["joints"]["thigh_l"][2] == pytest.approx(0.95)
    assert after["joints"]["thigh_r"][2] == pytest.approx(0.91)
    assert after["joints"]["calf_l"][2] == pytest.approx(0.51)
    assert "some_helper" not in after["joints"]
    assert after["placed_joints"]["base"] == "supplied"
    # The toe tip has no name in a rig. It keeps its place by the ball, so a second correction does not turn the toes.
    assert after["joints"]["toe_end_l"] == pytest.approx([0.1, -0.2, 0.03])


@pytest.mark.parametrize("moved, reason", [
    ({"calf_l": gltf([0.1, 0.0, 0.05])}, "left knee is not above the left ankle"),
    ({"thigh_r": gltf([-0.1, 0.0, 0.3])}, "right hip is not above the right knee"),
    ({"calf_l": [5.0, 0.5, 0.0]}, "left knee was placed outside the character"),
    ({"lowerarm_l": gltf([0.18, 0.0, 1.4])}, "on top of the joint next to it"),
])
def test_a_joint_that_cannot_be_there_is_refused_in_words(moved, reason):
    with pytest.raises(PlacedJointsRefused, match=reason):
        place(figure(), asked(moved))


@pytest.mark.parametrize("change, reason", [
    ({"schema": "something.else"}, "are read as"),
    ({"space": "centimetres"}, "Placed joints are in"),
    ({"moved": {}}, "No joint was moved"),
    ({"moved": {"thigh_twist_01_l": [0, 0, 0]}}, "not a joint that can be placed by hand"),
    ({"moved": {"calf_l": [0, float("nan"), 0]}}, "left knee needs three numbers"),
    ({"moved": {"calf_l": [0, True, 0]}}, "left knee needs three numbers"),
    ({"source_sha256": "0" * 64}, "different mesh"),
])
def test_a_request_is_checked_before_a_mesh_is_opened(tmp_path, change, reason):
    path = tmp_path / "joints.json"
    path.write_text(json.dumps({**asked({"calf_l": [0.1, 0.5, 0.0]}, source_sha256="a" * 64), **change}), encoding="utf-8")
    with pytest.raises(PlacedJointsRefused, match=reason):
        read_request(path, "a" * 64)


def test_the_file_a_rig_is_built_from_is_bound_to_the_mesh_and_the_request(tmp_path, capsys):
    mesh = tmp_path / "hero.glb"
    mesh.write_bytes(b"glTF of a hero")
    landmarks = tmp_path / "humanoid-landmarks.json"
    landmarks.write_text(json.dumps({**figure(), "payload_fbx_sha256": sha256(mesh)}), encoding="utf-8")
    request = tmp_path / "joints.json"
    request.write_text(json.dumps(asked({"calf_l": [0.1, 0.55, 0.0]}, source_sha256=sha256(mesh))), encoding="utf-8")
    out = tmp_path / "placed.json"
    assert main([str(landmarks), str(request), str(mesh), str(out)]) == 0
    written = json.loads(out.read_text(encoding="utf-8"))
    assert written["placed_joints"]["request_sha256"] == sha256(request)
    assert written["payload_fbx_sha256"] == sha256(mesh)
    assert main([str(landmarks), str(request), str(mesh), str(out)]) == 1
    assert "Refusing to overwrite" in capsys.readouterr().out


def test_a_studio_is_told_the_stage_takes_placed_joints_and_the_launcher_is_given_them(tmp_path):
    described = {entry["stage"]: entry for entry in describe_stages()["stages"]}["rig"]
    assert described["accepts"] == [SCHEMA]
    assert "joints" in STAGES["rig"]["options"]
    mesh = tmp_path / "hero.glb"
    mesh.write_bytes(b"glTF")
    request = tmp_path / "joints.json"
    request.write_text(json.dumps(asked({"calf_l": [0.1, 0.55, 0.0]}, source_sha256=sha256(mesh))), encoding="utf-8")
    arguments = prepare_rig(mesh, tmp_path / "out.glb", "blender.exe", {"joints": request})["arguments"]
    assert arguments[-2:] == ["-Joints", str(request.resolve())]
    assert "-Joints" not in prepare_rig(mesh, tmp_path / "out.glb", "blender.exe", {"joints": None})["arguments"]
    mesh.write_bytes(b"another mesh")
    with pytest.raises(StageError, match="different mesh"):
        prepare_rig(mesh, tmp_path / "out.glb", "blender.exe", {"joints": request})
