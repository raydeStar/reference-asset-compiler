"""Terrain briefs, fixture height, planted support and impact phase checks."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from reference_asset_compiler import terrain_motion as ground
from reference_asset_compiler.glb_rest_pose import read_chunks, document_of, binary_of

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/anim"))
import running_take as director  # noqa: E402

sys.path.pop(0)

STAIRS = dict(terrain="stairs", pace="walk", travel="baked")
JUMP = dict(terrain="jump", pace="jog", travel="baked")


@pytest.mark.parametrize(
    "change",
    [
        {"terrain": "roof"},
        {"pace": "jog"},
        {"travel": "slide"},
        {"height": 9},
        {"events": []},
        {"human_approved": True},
        {"terrain": "drop"},
        {"terrain": "jump"},
    ],
)
def test_only_reviewed_combinations(change):
    with pytest.raises(ValueError):
        director.parse(json.dumps(STAIRS | change).encode())


def test_brief_disagreement_does_not_change_the_performance():
    assert director.brief("Walk up the stairs and stop.") == STAIRS
    assert director.brief("Jog and jump.") == JUMP
    assert director.brief("Jog off a ledge.") == dict(JUMP, terrain="drop")
    assert director.parse(json.dumps(JUMP).encode()) == JUMP
    assert director.brief("Walk stairs. Centered travel.") == STAIRS | {"travel": "centered"}
    for answer in (b'{"terrain":"drop"}', b'{"terrain":"stairs","pace":"jog"}', b"{}"):
        request, audit = director.interpret("Walk stairs and stop.", lambda _: answer)
        assert request == STAIRS and audit["source"] == "explicit_brief"
    assert director.interpret("Jog jump", lambda _: b'{"terrain":"jump"}')[1]["source"] == "model"
    with pytest.raises(ValueError):
        director.brief("Walk stairs then jump")
    with pytest.raises(ValueError):
        director.parse(b'{"terrain":"drop","terrain":"jump","pace":"jog","travel":"baked"}')


@pytest.mark.parametrize("route", ground.ROUTES)
def test_video_set_matches_every_collision_plane(tmp_path, route):
    request = dict(STAIRS, terrain=route, pace="jog" if route in ("jump", "drop") else "walk")
    stage = tmp_path / "set.glb"
    stage.write_bytes(ground.ground_glb(request))
    chunks = read_chunks(stage)
    doc = document_of(chunks)
    assert len(doc["nodes"]) == len(ground.course(request)["boxes"])
    assert doc["buffers"][0]["byteLength"] == len(binary_of(chunks))
    for node in doc["nodes"]:
        rotation = Rotation.from_quat(node["rotation"])
        for point in ((0.25, 0.5, 0.33), (-0.25, 0.5, -0.33)):
            x, z, y = (
                rotation.apply(np.multiply(node["scale"], point)) + node["translation"]
            ) * 100
            assert z == pytest.approx(ground.height(route, x, y), abs=1e-6)
    with pytest.raises(ValueError):
        ground.ground_glb(dict(request, travel="centered"))


def test_riser_edges_use_each_vertex_not_the_ankle():
    assert ground.height("stairs", 0, [99, 100, 189, 190, 400]).tolist() == [0, 10, 10, 20, 40]
    assert ground.height("drop", 0, [294, 295]).tolist() == [0, -75]


def flight():
    result = []
    for i in range(361):
        y = min(1246, max(0, (i - 31) * 500 / 60))
        air = 67 <= i < 122
        result.append(
            dict(
                t=i / 60,
                p=[0, y, 150 if air else 0],
                v=[0, 500 if 31 <= i < 181 else 0, -690 if air else 0],
                mode="MOVE_FALLING" if air else "MOVE_WALKING",
                pose={"pelvis": [0, 0, 90 - min(22, max(0, 22 - abs(i - 127) * 4.4))]},
                ball_l=[0, 0, 0],
                ball_r=[0, 0, 0],
            )
        )
    return result


def test_landing_requires_weight_then_recovery_and_loaded_boot():
    rows = flight()
    report = ground.evaluate(JUMP, rows)
    assert report["landing"]["frame"] == 122
    report.update(l_clearance_cm=[0.4] * 361, r_clearance_cm=[0.5] * 361)
    ground.check_contacts(rows, report)
    rows[123]["ball_l"][0] = 2
    with pytest.raises(ValueError, match="take weight"):
        ground.check_contacts(rows, report)
    report["l_clearance_cm"] = [8] * 361
    with pytest.raises(ValueError, match="stance"):
        ground.check_contacts(rows, report)


@pytest.mark.parametrize(
    "failure", ["freeze", "wrong_time", "double", "glide", "teleport", "no_impact"]
)
def test_broken_capture_is_rejected(failure):
    rows = flight()
    if failure == "freeze":
        for r in rows:
            r["pose"]["pelvis"][2] = 80
    elif failure == "double":
        rows[100]["mode"] = "MOVE_WALKING"
    elif failure == "glide":
        rows[98]["glide"] = True
    elif failure == "teleport":
        rows[100]["p"][1] += 80
    elif failure == "wrong_time":
        rows[99]["t"] += 0.01
    else:
        for r in rows:
            r["v"][2] = 0
    with pytest.raises(ValueError):
        ground.evaluate(JUMP, rows)


def test_glb_reskin_includes_calf_dominant_vertices(tmp_path):
    from reference_asset_compiler.polish_glb import write_glb

    binary = bytearray()
    views = []
    accessors = []

    def add(data, shape):
        dtype = "<u2" if shape == "JOINTS" else "<f4"
        block = np.asarray(data, dtype=dtype).tobytes()
        views.append(dict(buffer=0, byteOffset=len(binary), byteLength=len(block)))
        accessors.append(
            dict(
                bufferView=len(views) - 1,
                count=len(data),
                componentType=5123 if shape == "JOINTS" else 5126,
                type="VEC4" if shape == "JOINTS" else shape,
            )
        )
        binary.extend(block)
        return len(views) - 1

    attributes = dict(
        POSITION=add([[0, 0.002, 0]], "VEC3"),
        JOINTS_0=add([[0, 1, 0, 0]], "JOINTS"),
        WEIGHTS_0=add([[0.4, 0.6, 0, 0]], "VEC4"),
    )
    skin = dict(joints=[0, 1], inverseBindMatrices=add([np.eye(4)] * 2, "MAT4"))
    channel = dict(sampler=0, target=dict(node=1, path="translation"))
    sampler = dict(
        input=add([0, 1, 2], "SCALAR"), output=add([[0, 0, 0], [0, -0.02, 0], [0, 0, 0]], "VEC3")
    )
    clip = dict(name="walk", channels=[channel], samplers=[sampler])
    doc = dict(
        asset=dict(version="2.0"),
        nodes=[dict(name="foot_l"), dict(name="calf_l"), dict(mesh=0, skin=0)],
        animations=[clip],
        skins=[skin],
        meshes=[dict(primitives=[dict(attributes=attributes)])],
        buffers=[dict(byteLength=len(binary))],
        bufferViews=views,
        accessors=accessors,
    )
    report = dict(travel="baked", clip="walk", frames=3, fps=1, terrain="level")
    path = tmp_path / "boot.glb"
    path.write_bytes(write_glb(doc, binary))
    with pytest.raises(ValueError, match="Video boot clearance"):
        ground.video_clearance(path, report)
    sampler["output"] = add([[0, 0, 0], [0, 0.02, 0], [0, 0, 0]], "VEC3")
    doc["buffers"][0]["byteLength"] = len(binary)
    path.write_bytes(write_glb(doc, binary))
    assert ground.video_clearance(path, report)["min_cm"] == pytest.approx(0.2)
    # A centered shot still needs the original horizontal path when checking the tread.
    report.update(
        travel="centered", terrain="stairs", actor_path_cm_xyzw=[[0, 0], [0, 100], [0, 100]]
    )
    with pytest.raises(ValueError, match="Video boot clearance"):
        ground.video_clearance(path, report)


@pytest.mark.parametrize("travel", ["centered", "baked"])
def test_reuse_exact_take_without_recapture(tmp_path, travel):
    library = director.terrain_library
    tools = director.tools
    req = dict(STAIRS, travel=travel)
    profile = tmp_path / "release.json"
    video = tmp_path / "Ennix-Terrain.glb"
    ground_file = tmp_path / "Ground-stairs.glb"
    profile.write_text("{}")
    video.write_bytes(b"exact take")
    ground_file.write_bytes(b"exact steps")
    name = library.clip_name(req)
    entry = dict(request=req, ground_sha256=tools.sha(ground_file), clearance=dict(min_cm=0.2))
    tools.write(
        tmp_path / "takes.json",
        dict(
            schema="rac.terrain-library.v1",
            profile_sha256=tools.sha(profile),
            video_sha256=tools.sha(video),
            takes={name: entry},
        ),
    )
    result = library.reuse(profile, req, {})
    assert result == library.reuse(profile, req, {})
    assert not result["human_approved"] and not result["production_ready"]
    assert result["playback"]["rootMotion"] == ("Offset" if travel == "baked" else "Hold")
    assert ("ground" in result) == (travel == "baked")
    with pytest.raises(ValueError):
        library.reuse(profile, JUMP, {})
    ground_file.write_bytes(b"wrong steps")
    if travel == "baked":
        with pytest.raises(ValueError, match="set"):
            library.reuse(profile, req, {})
    video.write_bytes(b"changed")
    with pytest.raises(ValueError, match="library"):
        library.reuse(profile, req, {})
