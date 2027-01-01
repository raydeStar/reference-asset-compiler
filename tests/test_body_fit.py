"""The rig check without GNM: which side is out, where a body's joints go on a game skeleton, and what may be moved."""

import json
import subprocess
import sys

import numpy as np
import pytest

from reference_asset_compiler import body_fit, cli
from reference_asset_compiler.io import read_json, sha256_file
from reference_asset_compiler.polish_glb import append_accessor, write_glb


@pytest.fixture(autouse=True)
def no_gnm_here(monkeypatch):
    """These run without GNM, also on a machine that has it set up."""
    for name in ("RAC_GNM_PYTHON", "RAC_GNM_ROOT", "GNM_CACHE_DIR"):
        monkeypatch.delenv(name, raising=False)


def ball(centre, radius, n=24, inside_out=False):
    u, v = np.meshgrid(np.linspace(0, np.pi, n + 1), np.linspace(0, 2 * np.pi, 2 * n + 1), indexing="ij")
    p = np.stack([np.sin(u) * np.sin(v), np.cos(u), np.sin(u) * np.cos(v)], -1) * radius + centre
    a, b, c, d = p[:-1, :-1], p[1:, :-1], p[1:, 1:], p[:-1, 1:]
    tri = np.concatenate([np.stack([a, b, c], 2).reshape(-1, 3, 3), np.stack([a, c, d], 2).reshape(-1, 3, 3)])
    return tri[:, ::-1] if inside_out else tri


def average_body():
    """Joints of an upright figure 1.7083 m tall, by GNM's names."""
    at = {n: np.array([0., up * 1.7083, 0.]) for n, up in body_fit.GNM_CHAIN.items()}
    for side, x in (("left", 1), ("right", -1)):
        for name, p in {"shoulder": (.015, 1.38), "arm": (.18, 1.37), "elbow": (.35, 1.19), "hand": (.53, 1.02),
                        "leg": (.096, .87), "knee": (.13, .47), "foot": (.17, .08)}.items():
            at[f"{side}_{name}"] = np.array([x * p[0], p[1], 0.])
    return at


@pytest.fixture
def fitted():
    return body_fit.game_joints(average_body())


def test_normals_are_turned_to_face_the_air_and_hidden_parts_are_dropped():
    rng = np.random.default_rng(0)
    body, organ = ball([0, 1, 0], .5, inside_out=True), ball([0, 1, 0], .2)
    points, normals = body_fit.scatter(np.concatenate([body, organ]), 6000, rng)
    dense, _ = body_fit.scatter(np.concatenate([body, organ]), 400_000, rng)
    seen, turned, flipped = body_fit.outside(points, normals, dense, 1.5)
    out = points - [0, 1, 0]
    skin = np.linalg.norm(out, axis=1) > .4
    assert seen[skin].mean() > .99 and seen[~skin].mean() < .01
    assert ((turned * out).sum(1)[skin] > 0).mean() > .99 and flipped > .99


def test_a_sleeve_the_air_gets_into_still_knows_its_outside():
    """The whole shell is inside out and has a hole, so air is on both sides of it."""
    rng, shell = np.random.default_rng(0), ball([0, 1, 0], .5, inside_out=True)
    shell = shell[shell.mean(1)[:, 1] < 1.4]
    points, normals = body_fit.scatter(shell, 6000, rng)
    dense, _ = body_fit.scatter(shell, 400_000, rng)
    seen, turned, _ = body_fit.outside(points, normals, dense, 1.5)
    assert seen.mean() > .99
    side = points[:, 1] > .7               # straight under the hole both ways lead out, so nothing can tell
    assert ((turned * (points - [0, 1, 0])).sum(1) > 0)[side].mean() > .95


def test_the_centre_line_is_placed_by_height_along_the_spine(fitted):
    ups = [fitted[n][1] / 1.7083 for n in body_fit.CHAIN]
    assert ups == pytest.approx([body_fit.GAME_CHAIN[n] for n in body_fit.CHAIN])
    assert ups == sorted(ups)


def test_only_what_the_seeds_agree_on_is_judged(fitted):
    rig = {k: v.copy() for k, v in fitted.items()}
    rig["thigh_l"] = rig["thigh_l"] - [0, .14, 0]
    rig["calf_l"] = rig["calf_l"] - [0, .14, 0]
    rig["head"] = rig["head"] + [0, 0, .06]
    spread = dict.fromkeys(fitted, 0.) | {"calf_l": .05}
    verdict = {r["joint"]: r for r in body_fit.judge(rig, fitted, spread, 1.75)}
    assert verdict["thigh_l"]["verdict"] == "wrong" and verdict["thigh_l"]["up_cm"] == -14.
    assert verdict["calf_l"]["verdict"] == "unsure"
    assert verdict["head"]["verdict"] == "wrong"
    assert verdict["thigh_r"]["verdict"] == "ok"


def test_a_hand_that_did_not_lock_on_is_not_judged(fitted):
    run = {"off_mm": {"left_hand": 13., "right_hand": 5.}}
    loose = body_fit.loose_hands(run, 1.75)
    assert loose == {"hand_l"}
    rig = {k: v + [0, .1, 0] for k, v in fitted.items()}
    verdict = {r["joint"]: r["verdict"] for r in body_fit.judge(rig, fitted, dict.fromkeys(fitted, 0.), 1.75, loose)}
    assert (verdict["hand_l"], verdict["hand_r"]) == ("unsure", "wrong")


def test_a_thick_sleeve_costs_only_its_own_arm(fitted):
    parts = ("head", "hips", "spine_1", "spine_2", "spine_3", "left_arm", "left_elbow", "right_arm", "right_elbow",
             "left_leg", "left_knee", "right_leg", "right_knee")
    run = {"off_mm": dict.fromkeys(parts, 8.) | {"right_arm": 25.}}
    assert body_fit.believable(run, 1.75) == []
    assert body_fit.loose_arms(run, 1.75) == {"upperarm_r", "lowerarm_r", "hand_r"}
    run["off_mm"]["right_arm"] = 60.                                # no arm at all
    assert body_fit.believable(run, 1.75)


def landmarks(fitted, floor=0.):
    joints = {k: body_fit._to_blender(v, floor) for k, v in fitted.items()}
    joints["head_end"] = [0., 0., 1.7 + floor]
    for s in "lr":
        x = 1 if s == "l" else -1
        joints[f"index_01_{s}"] = [x * .6, 0., .95 + floor]
        joints[f"ik_foot_{s}"] = list(joints[f"foot_{s}"])
        joints[f"ik_foot_{s}_end"] = [*joints[f"foot_{s}"][:2], .2 + floor]
        for limb in ("upperarm", "lowerarm", "thigh", "calf"):
            for k in (1, 2):
                joints[f"{limb}_twist_0{k}_{s}"] = [0., 0., 0.]
    return {"schema": "reference-asset-compiler.humanoid-landmarks.v1", "height_m": 1.7083, "joints": joints,
            "notes": [], "reviewed_by": "someone", "review_status": "reviewed"}


def test_a_low_hip_is_moved_on_both_sides_and_a_good_arm_is_left_alone(fitted):
    marks = landmarks(fitted, floor=.02)
    marks["joints"]["thigh_l"][2] -= .14
    marks["joints"]["lowerarm_l"][2] -= .03
    before = json.dumps(marks)
    rig = {k: body_fit._from_blender(v, .02) for k, v in marks["joints"].items()}
    rows = body_fit.judge(rig, fitted, dict.fromkeys(fitted, 0.), 1.7083)
    out, moved = body_fit.correct_landmarks(marks, fitted, rows, .02)
    assert json.dumps(marks) == before
    assert {"thigh_l", "thigh_r", "head", "pelvis"} <= set(moved) and "lowerarm_l" not in moved
    j = out["joints"]
    assert j["thigh_l"] == pytest.approx(body_fit._to_blender(fitted["thigh_l"], .02))
    assert j["lowerarm_l"] == marks["joints"]["lowerarm_l"]
    a, b = np.array(j["thigh_l"]), np.array(j["calf_l"])
    assert j["thigh_twist_01_l"] == pytest.approx(a + (b - a) / 3)
    assert out["review_status"] == "derived_pending_overlay_review" and out["reviewed_by"] is None


def test_the_pelvis_never_goes_below_the_hip_joints(fitted):
    """Ennix: the fit put his pelvis 5 cm lower and his hips, near enough where they were, stayed."""
    marks = landmarks(fitted)
    for s in "lr":
        marks["joints"][f"thigh_{s}"][2] += .04
    rig = {k: body_fit._from_blender(v, 0.) for k, v in marks["joints"].items()}
    out, moved = body_fit.correct_landmarks(marks, fitted, body_fit.judge(rig, fitted, dict.fromkeys(fitted, 0.), 1.7083), 0.)
    up = [out["joints"][n][2] for n in body_fit.CHAIN]
    assert "thigh_l" not in moved and up[0] > out["joints"]["thigh_l"][2] + .01
    assert up == sorted(up) and up[5] == pytest.approx(fitted["spine_05"][1])


def test_fingers_go_along_with_a_wrist_that_moves(fitted):
    marks = landmarks(fitted)
    for s in "lr":
        marks["joints"][f"hand_{s}"][2] -= .2
    rig = {k: body_fit._from_blender(v, 0.) for k, v in marks["joints"].items()}
    out, moved = body_fit.correct_landmarks(marks, fitted, body_fit.judge(rig, fitted, dict.fromkeys(fitted, 0.), 1.7083), 0.)
    assert "hand_l" in moved
    assert out["joints"]["index_01_l"][2] == pytest.approx(.95 + .2)


def character(path, facing=1):
    """A standing figure of balls: head, trunk, legs and feet that point along +Z."""
    parts = [ball([0, 1.6, 0], .12, 12), ball([0, 1.2, 0], .3, 16)]
    for x in (-.12, .12):
        parts += [ball([x, y, 0], .1, 10) for y in np.arange(.1, 1, .1)]
        parts += [ball([x, .04, facing * z], .04, 8) for z in (.05, .1, .15, .2)]
    p = np.concatenate(parts).reshape(-1, 3)
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 0}], "bufferViews": [], "accessors": [],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
    buffer = bytearray()
    doc["meshes"] = [{"primitives": [{"attributes": {"POSITION": append_accessor(doc, buffer, p, "VEC3")}}]}]
    doc["buffers"][0]["byteLength"] = len(buffer)
    path.write_bytes(write_glb(doc, buffer))
    return path


def fake_worker(off):
    def run(cmd, *, env, **kwargs):
        from pathlib import Path
        assert env["JAX_PLATFORMS"] == "cpu" and env["CUDA_VISIBLE_DEVICES"] == "-1" and "PYTHONPATH" not in env
        out, joints = Path(cmd[4]), average_body()
        np.savez(out / "fit.npz", joint_names=np.array(list(joints)), joints=np.stack([list(joints.values())] * 2))
        names = [n for n in joints]
        (out / "runs.json").write_text(json.dumps([dict(
            seed=s, start={"chosen": {}}, loss=1. + s, unexplained=.1, off_mm=dict.fromkeys(names, off)) for s in (0, 1)]))
        return subprocess.CompletedProcess(cmd, 0)
    return run


def test_the_command_reports_corrects_and_never_approves(monkeypatch, tmp_path, fitted, capsys):
    glb, marks = character(tmp_path / "someone.glb"), landmarks(fitted)
    marks["joints"]["thigh_l"][2] -= .14
    (tmp_path / "marks.json").write_text(json.dumps(marks))
    monkeypatch.setattr(body_fit.subprocess, "run", fake_worker(8.))
    out = tmp_path / "check"
    assert cli.main(["body-fit", str(glb), str(out), "--landmarks", str(tmp_path / "marks.json")]) == 0
    shown, report = json.loads(capsys.readouterr().out), read_json(out / "body-fit.json")
    assert shown["usable"] and shown["flags"] == ["thigh_l is 14.0 cm from where a body has it (14.0 cm too low)"]
    assert report["source_sha256"] == sha256_file(glb) and not report["approved"]
    assert report["status"] == "pending_visual_review" and (out / "body-fit.png").stat().st_size > 1000
    fixed = read_json(out / "humanoid-landmarks-body.json")
    assert fixed["joints"]["thigh_l"][2] == pytest.approx(fitted["thigh_l"][1])
    monkeypatch.setattr(body_fit.subprocess, "run", lambda *a, **k: pytest.fail("an earlier fit was given"))
    assert cli.main(["body-fit", str(glb), str(tmp_path / "again"), "--reuse", str(out)]) == 0
    assert cli.main(["body-fit", str(glb), str(out)]) != 0       # never over an earlier check


def test_something_that_is_not_a_person_is_refused_and_nothing_is_corrected(monkeypatch, tmp_path, fitted, capsys):
    glb = character(tmp_path / "fox.glb")
    (tmp_path / "marks.json").write_text(json.dumps(landmarks(fitted)))
    monkeypatch.setattr(body_fit.subprocess, "run", fake_worker(60.))
    out = tmp_path / "check"
    assert cli.main(["body-fit", str(glb), str(out), "--landmarks", str(tmp_path / "marks.json")]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert not shown["usable"] and shown["status"] == "not_applicable" and shown["landmarks"] is None
    assert not (out / "humanoid-landmarks-body.json").exists()


def test_a_character_facing_away_is_named_before_the_long_fit(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(body_fit.subprocess, "run", lambda *a, **k: pytest.fail("the fit must not start"))
    assert cli.main(["body-fit", str(character(tmp_path / "back.glb", facing=-1)), str(tmp_path / "check")]) != 0
    assert "faces -Z" in capsys.readouterr().err


def test_it_says_what_is_missing_before_a_route_uses_it(monkeypatch, tmp_path, capsys):
    from reference_asset_compiler.cli import main
    assert main(["body-fit", "--check"]) == 1 and "RAC_GNM_PYTHON" in capsys.readouterr().out
    monkeypatch.setenv("RAC_GNM_PYTHON", sys.executable)
    monkeypatch.setenv("RAC_GNM_ROOT", str(tmp_path))
    assert main(["body-fit", "--check"]) == 1 and "GNM Body" in capsys.readouterr().out
    (tmp_path / "gnm/shape").mkdir(parents=True)
    (tmp_path / "gnm/shape/README_BODY.md").write_text("body", encoding="utf-8")
    assert main(["body-fit", "--check"]) == 0
