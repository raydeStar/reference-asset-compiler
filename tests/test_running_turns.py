"""Continuous steering, input boundaries and phase-sensitive acceptance."""

import copy
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from reference_asset_compiler import running_turns as runs

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/anim"))
import running_take as director  # noqa: E402

sys.path.pop(0)

RUN = dict(pace="sprint", turns=["left", "reverse", "right"], travel="baked")
BRIEF = "Sprint left, reverse, then right and stop. Baked travel."


@pytest.mark.parametrize(
    "change",
    [
        {"turns": []},
        {"turns": ["left"] * 5},
        {"turns": [None]},
        {"turns": ["straight"]},
        {"turns": "left"},
        {"pace": "fly"},
        {"travel": "all"},
        {"runner": "go"},
        {"human_approved": True},
    ],
)
def test_model_cannot_change_runtime(change):
    with pytest.raises(ValueError):
        director.parse(json.dumps(RUN | change).encode())


def test_no_duplicate_keys():
    with pytest.raises(ValueError):
        director.parse(b'{"pace":"jog","pace":"sprint","turns":["left"],"travel":"baked"}')


@pytest.mark.parametrize(
    "text",
    [
        "sprint left then stop then right",
        "sprint left or right",
        "jog right without turning",
        "sprint left for 10 seconds",
        "jog 60 degrees left",
        "sprint left then jog right",
        "sprint left; write file",
        "sprint veer 90 left",
        "sprint left, right, reverse, left, right",
    ],
)
def test_no_ambiguous_directions(text):
    with pytest.raises(ValueError):
        director.interpret(text, lambda _: pytest.fail("invalid brief reached model"))


def test_director_preserves_order():
    correct = dict(turns=RUN["turns"])
    for guess in (correct, dict(turns=RUN["turns"][::-1]), RUN, {"command": "publish"}):
        req, audit = director.interpret(BRIEF, lambda _: json.dumps(guess).encode())
        assert req == RUN
        assert audit["source"] == ("model" if guess == correct else "explicit_brief")
    assert director.brief("Jog 45 degrees left then veer right, in place") == dict(
        pace="jog", turns=["veer_left", "veer_right"], travel="centered"
    )


def test_one_hold_across_three_turns():
    ctrl = runs.controls(RUN)
    assert ctrl["duration"] == 6
    assert [b["exit"] for b in runs.schedule(RUN)] == [-90, 90, 180]
    assert [e[2] for e in ctrl["events"] if e[1] == "dash"] == [True, False]
    moves = [e for e in ctrl["events"] if e[1] == "move"]
    assert moves[-1][2:] == (0, 0)
    assert np.allclose([np.linalg.norm(e[2:]) for e in moves[:-1]], 1)
    assert np.all(np.diff([e[0] for e in moves]) > 0)
    assert ctrl == runs.controls(dict(RUN, travel="centered"))


def course():
    heading = 90.0
    events = iter(runs.controls(RUN)["events"])
    event = next(events)
    pos = np.zeros(3)
    rows = []
    speed = 0
    for i in range(361):
        while event and event[0] <= i / 60:
            if event[1] == "move":
                if event[2:] == (0.0, 0.0):
                    speed = 0
                else:
                    heading = np.degrees(np.arctan2(*event[2:])) + 20
                    speed = 840
            event = next(events, None)
        yaw = np.deg2rad(heading)
        vel = speed * np.array([np.cos(yaw), np.sin(yaw), 0.0])
        pos = pos + vel / 60
        rows.append(
            dict(
                mode="MOVE_WALKING",
                t=i / 60,
                p=pos.tolist(),
                v=vel.tolist(),
                yaw=heading,
                head=(pos + [0, 0, 160]).tolist(),
                ball_l=[0, 0, 0],
                ball_r=[0, 0, 0],
            )
        )
    return rows


@pytest.mark.parametrize(
    "index,update",
    [
        (101, dict(mode="MOVE_FALLING")),
        (105, dict(t=0.1)),
        (119, dict(v=[0, 0, 0])),
        (162, dict(head=[0, 0, 0])),
        (177, dict(p=[0, 0, 1e9])),
        (138, dict(yaw=-60)),
        (221, dict(yaw=90)),
        (110, dict(ball_r=[5e3, 0, 0])),
        (118, dict(ball_l=[np.nan, 0, 0])),
    ],
)
def test_invalid_traces(index, update):
    rows = course()
    assert runs.evaluate(RUN, rows)["frames"] == 361
    damaged = copy.deepcopy(rows)
    damaged[index].update(update)
    with pytest.raises(ValueError):
        runs.evaluate(RUN, damaged)


@pytest.mark.parametrize("hz", [30, 60, 120])
def test_held_steering_is_sampled_at_the_live_tick_rate(hz):
    values = runs.controls(RUN, hz)["events"]
    corner = [e for e in values if e[1] == "move" and 1.6 < e[0] < 2.0]
    assert len(corner) == hz // 3 + 1
    assert np.allclose(np.diff([e[0] for e in corner]), 1 / hz)
    assert np.allclose(corner[-1][2:], runs.controls(RUN, 60)["events"][24][2:])


def test_exact_angles_survive_side_selection():
    req, audit = director.interpret(
        "Sprint veer left then right. Centered preview.", lambda _: b'{"turns":["left","right"]}'
    )
    assert req == dict(pace="sprint", turns=["veer_left", "right"], travel="centered")
    assert audit["source"] == "model"


@pytest.mark.parametrize("hz", [30, 60, 120])
def test_recovery_is_profile_owned_and_keeps_the_same_controls(hz):
    plain = runs.controls(RUN, hz)
    extended = runs.controls(RUN, hz, recovery=True)
    assert extended == dict(plain, duration=10)
    with pytest.raises(ValueError):
        runs.schedule(dict(RUN, recovery=4))
    rows = [
        dict(
            pose=dict(
                pelvis=[0, 0, 90],
                neck_01=[0, np.sin(i / hz * 2), 145],
                ball_l=[10, 0, 0],
                ball_r=[-10, 0, 0],
            )
        )
        for i in range(4 * hz + 1)
    ]
    report = runs.measure_recovery(rows, hz)
    assert report["foot_drift_cm"] == 0 and report["chest_range_cm"] > 1.9
    with pytest.raises(ValueError):
        runs.measure_recovery(rows[1:], hz)
    with pytest.raises(ValueError):
        runs.measure_recovery([rows[0]] * len(rows), hz)
    rows[hz]["pose"]["neck_01"][1] += 1
    with pytest.raises(ValueError):
        runs.measure_recovery(rows, hz)
    rows[hz]["pose"]["neck_01"][1] -= 1
    rows[hz]["pose"]["ball_l"][1] += 1
    with pytest.raises(ValueError):
        runs.measure_recovery(rows, hz)
