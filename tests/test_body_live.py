"""rac body-live: bones found by name, what the page is served, and errors that say what to do. No camera or browser."""

import argparse
from functools import partial
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
from threading import Thread
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen

import pytest

from reference_asset_compiler import body_live, face_rig
from reference_asset_compiler.polish_glb import write_glb

SIDED = ("clavicle", "upperarm", "lowerarm", "hand", "thigh", "calf", "foot", "ball")
MANNY = ["root", "pelvis", "neck_01", "head"] + [f"{n}_{s}" for s in "lr" for n in SIDED] + [
    f"{f}_0{k}_{s}" for s in "lr" for f in ("thumb", "index", "middle", "ring", "pinky") for k in (1, 2, 3)]
MIXAMO = ["mixamorig:Hips", "mixamorig:Neck", "mixamorig:Head"] + [
    f"mixamorig:{s}{n}" for s in ("Left", "Right") for n in
    ("Shoulder", "Arm", "ForeArm", "Hand", "UpLeg", "Leg", "Foot", "ToeBase", "HandThumb1", "HandIndex2", "HandPinky3")]
VRM = ["J_Bip_C_Hips", "J_Bip_C_Neck", "J_Bip_C_Head"] + [
    f"J_Bip_{s}_{n}" for s in "LR" for n in
    ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "ToeBase", "Little1")]


def _doc(names, shapes=()):
    return {"asset": {"version": "2.0"}, "nodes": [{"name": n} for n in names], "buffers": [{"byteLength": 4}],
            "meshes": [{"primitives": [], "extras": {"targetNames": list(shapes)}}] if shapes else [],
            "skins": [{"joints": list(range(len(names)))}]}


@pytest.mark.parametrize("names, left_arm, left_knee", [
    (MANNY, "upperarm_l", "calf_l"),
    (MIXAMO, "mixamorig:LeftArm", "mixamorig:LeftLeg"),
    (VRM, "J_Bip_L_UpperArm", "J_Bip_L_LowerLeg"),
])
def test_common_skeletons_need_no_setup(names, left_arm, left_knee):
    bones = body_live.bone_map(_doc(names))
    assert set(body_live.NEEDED) <= set(bones)
    assert names[bones["upperarm_l"]] == left_arm and names[bones["calf_l"]] == left_knee
    assert len(set(bones.values())) == len(bones)          # no bone is used for two parts


def test_fingers_are_found():
    assert len([b for b in body_live.bone_map(_doc(MANNY)) if "_0" in b and b != "neck_01"]) == 30
    mixamo = body_live.bone_map(_doc(MIXAMO))
    assert MIXAMO[mixamo["index_02_r"]] == "mixamorig:RightHandIndex2"
    assert "pinky_01_l" in body_live.bone_map(_doc(VRM))


def test_unknown_names_say_what_to_type():
    names = ["ArmL" if n == "lowerarm_l" else n for n in MANNY]
    with pytest.raises(ValueError, match=r"lowerarm_l.*--bone lowerarm_l="):
        body_live.bone_map(_doc(names))
    with pytest.raises(ValueError, match="no skeleton"):
        body_live.bone_map({"nodes": []})
    with pytest.raises(ValueError, match="no bone named 'Nope'"):
        body_live.rig_info(_doc(MANNY), "x", ["head=Nope"])


def test_one_named_bone_completes_the_rest():
    names = ["ElbowL" if n == "lowerarm_l" else n for n in MANNY]
    info = body_live.rig_info(_doc(names, ["jaw_drop"]), "Test", ["lowerarm_l=ElbowL"])
    assert names[info["bones"]["lowerarm_l"]] == "ElbowL" and info["bones"]["hand_r"] == names.index("hand_r")
    assert info["face_shapes"] == 1


def _args(tmp_path, *extra):
    parser = argparse.ArgumentParser()
    body_live.add_cli(parser.add_subparsers())
    glb = tmp_path / "Hero-live.glb"
    glb.write_bytes(write_glb(_doc(MANNY, ["jaw_drop"]), b"\0" * 4))
    return parser.parse_args(["body-live", str(glb), "--no-browser", *extra])


@pytest.fixture
def libraries(monkeypatch):
    monkeypatch.setattr(body_live, "page_files", lambda page: {})
    for _, variable in body_live.MODELS.values():
        monkeypatch.delenv(variable, raising=False)


def test_serves_only_its_own_files(tmp_path, libraries):
    for name in ("face", "pose"):
        (tmp_path / f"{name}.task").write_bytes(name.encode())
    args = _args(tmp_path, "--face-model", str(tmp_path / "face.task"), "--pose-model", str(tmp_path / "pose.task"))
    report = body_live.live(args, serve=False)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(
        face_rig._handler(args.glb, tmp_path / "face.task", face_rig.PAGE, files=report["files"])))
    Thread(target=server.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % server.server_port
    try:
        rig = json.loads(urlopen(base + "/rig.json").read())
        assert rig["character"] == "Hero" and rig["hands"] is False and rig["face_shapes"] == 1
        assert urlopen(base + "/model/pose_landmarker.task").read() == b"pose"
        assert b"body.js" in urlopen(base + "/").read()
        assert urlopen(base + "/solve.js").headers["Content-Type"].startswith("text/javascript")
        for private in ("/live.js", "/model/hand_landmarker.task", "/../pyproject.toml", "/%2e%2e/%2e%2e/pyproject.toml"):
            with pytest.raises(HTTPError) as error:
                urlopen(base + private)
            assert error.value.code == 404
    finally:
        server.shutdown()
        server.server_close()


def test_missing_model_says_where_to_look(tmp_path, libraries):
    with pytest.raises(ValueError, match="--face-model.*RAC_FACE_LANDMARKER.*BODY_LIVE"):
        body_live.live(_args(tmp_path), serve=False)


def test_the_character_takes_the_pose():
    """Limbs point where yours do, and a planted foot lets go when yours moves (it once held the legs apart)."""
    node = shutil.which("node")
    if not node or not (face_rig.PAGE / "node_modules" / "three").is_dir():
        pytest.skip("needs node and: npm ci --prefix scripts/face_live")
    script = Path(__file__).with_name("body_live_solve.mjs")
    three = (face_rig.PAGE / "node_modules/three/build/three.module.js").as_uri()
    hook = ("import{register}from'node:module';register('data:text/javascript,'+encodeURIComponent("
            "`export const resolve=(s,c,n)=>s==='three'?{url:'%s',shortCircuit:true}:n(s,c)`))" % three)
    run = subprocess.run([node, "--import", "data:text/javascript," + quote(hook), "--experimental-default-type=module",
                          str(script)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    result = json.loads(run.stdout)
    assert max(result["limbs"].values()) < 4, result
    assert result["wide"] > .6 and result["closed"] < .3, result
    assert -.005 < result["sole"] < .06, result
