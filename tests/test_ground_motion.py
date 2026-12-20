"""Portable routes, local model boundary and live replay checks."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from reference_asset_compiler import ground_motion as m

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/anim"))
import ground_take  # noqa: E402

sys.path.pop(0)

ACTION = {"pace": "jog", "turn": "left"}
REQ = dict(actions=[ACTION, dict(pace="sprint", turn="right")], travel="baked")


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"human_approved": True},
        {"actions": []},
        {"actions": [ACTION] * 4},
        {"actions": [dict(ACTION, path="some.blend")]},
        {"travel": "both"},
        {"actions": [dict(ACTION, turn=90)]},
        {"actions": [dict(ACTION, pace="fly")]},
        {"actions": [dict(ACTION, turn="right; echo")]},
        {"speed": 500},
        {"actions": [None]},
        {"travel": True},
    ],
)
def test_closed_director_request(tmp_path, bad):
    raw = json.dumps(REQ | bad).encode() if bad else b"{}"
    verdict = ground_take.run(tmp_path / "absent", raw)
    assert verdict["status"] == "blocked" and verdict["next_action"] == "inspect_request"
    assert not verdict["production_ready"] and not list(tmp_path.iterdir())


def test_duplicate_keys_and_large_outputs():
    for raw in [
        b'{"actions":[],"actions":[{"pace":"jog","turn":"right"}],"travel":"baked"}',
        b" " * 1025,
    ]:
        with pytest.raises(ValueError):
            ground_take.parse(raw)


def test_directed_orientation():
    game = m.controls(REQ, camera=0)
    assert game["duration"] == 7.75
    moves = [e for e in game["events"] if e[1] == "move"]
    np.testing.assert_allclose(
        [e[2:] for e in moves], [[0, 1], [-1, 0], [0, 0], [-1, 0], [0, 1], [0, 0]], atol=1e-6
    )
    assert [(e[0], e[2]) for e in game["events"] if e[1] == "dash"] == [(4.63, True), (6.07, False)]


def test_neutral_eye_roundoff_and_intentional_gaze():
    skel = dict(
        bones=["head", "eye_l", "eye_r"],
        parents=[-1, 0, 0],
        rest_local={n: [0, 0, 0, 0, 0, 0, 1] for n in ["eye_l", "eye_r"]},
    )
    poses = np.tile(np.eye(4), (3, 3, 1, 1))
    poses[:, 1, :3, :3] = Rotation.from_euler("x", 0.02, degrees=True).as_matrix()
    poses[2, 2, :3, :3] = Rotation.from_euler("y", 5, degrees=True).as_matrix()
    right = poses[:, 2].copy()
    report = m.stabilize_neutral_eyes(poses, skel)
    assert report == pytest.approx(dict(eye_l=0.02))
    np.testing.assert_allclose(poses[:, 1], poses[:, 0])
    np.testing.assert_allclose(poses[:, 2], right)


def test_must_check_full_path_and_stop():
    rows = [
        dict(t=i / 60, p=[0, 0, 90], yaw=0 if i < 240 else 90, v=[0] * 3, mode="MOVE_WALKING")
        for i in range(466)
    ]
    path = [[0, 0, 0, 0, 0, 0, 1]] * 466
    assert m.check_replay(REQ, rows, path)["peak_path_error_cm"] == 0
    rows[233]["p"][0] = 25
    with pytest.raises(ValueError, match="path"):
        m.check_replay(REQ, rows, path)
    rows[233]["p"][0] = 0
    rows[235]["v"][1] = 66
    with pytest.raises(ValueError, match="stop"):
        m.check_replay(REQ, rows, path)


def test_chaining_at_rest_rotates_incoming_path_and_does_not_double_travel(monkeypatch):
    def section(rows, spec, skel, boots, prov):
        deg = m.TURNS[spec["turn"]]
        x = np.clip((np.arange(241) - 22) / 180, 0, 1)
        path = np.zeros((241, 7))
        path[:, 1] = 100 * x
        path[:, 3:] = Rotation.from_euler("z", deg * x[:, None], degrees=True).as_quat()
        top = path.copy()
        if spec["travel"] == "centered":
            top[:, 1] = 0
        tracks = dict(
            pelvis=top.tolist(),
            ball_l=[[10, 0, 0, 0, 0, 0, 1]] * 241,
            ball_r=[[-10, 0, 0, 0, 0, 0, 1]] * 241,
        )

        return {"clips": {"x": dict(frames=241, tracks=tracks)}}, {"windows": {}}, path

    monkeypatch.setattr(m, "compile_route", section)
    b = dict(bones=["pelvis", "ball_l", "ball_r"], parents=[-1, 0, 0])
    data = dict(scenarios={n: {"rows": []} for n in ("jog_left", "sprint_right")})
    for mode in ("centered", "baked"):
        result, report = m.compile_plan(dict(REQ, travel=mode), data, b, None, {})
        clip = result["clips"][report["clip"]]
        assert clip["frames"] == 466
        np.testing.assert_allclose(report["actor_path_cm_xyzw"][-1][:2], [100, 100])
        np.testing.assert_allclose(
            clip["tracks"]["pelvis"][-1][:2], [0, 0] if mode == "centered" else [100, 100]
        )
        assert report["sections"][1]["start_frame"] == 225


def test_brief_rejects_wrong_model_directions():
    request, audit = ground_take.interpret(
        "First jog left and stop. Then sprint right and stop. Use baked travel.",
        lambda _: b"straight",
    )
    assert request == REQ
    assert audit == [{"proposed": "straight", "source": "explicit_brief"}] * 2


@pytest.mark.parametrize(
    "brief",
    [
        "sprint left or right",
        "walk forward",
        "sprint 30 degrees",
        "jog without stopping",
        "jog left then jump",
        "sprint",
        "jog 90 degrees",
        "sprint reverse baked centered",
    ],
)
def test_unsupported_brief_is_blocked(brief):
    with pytest.raises(ValueError):
        ground_take.interpret(brief, lambda _: pytest.fail("Ambiguous direction reached model"))


def test_local_direction_matches_and_controls_travel():
    request, audit = ground_take.interpret(
        "Sprint and veer 45 degrees right then brake, in place.", lambda _: b"veer_right"
    )
    assert request == dict(actions=[dict(pace="sprint", turn="veer_right")], travel="centered")
    assert audit == [dict(proposed="veer_right", source="model")]
