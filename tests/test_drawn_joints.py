"""A creature's joints come from its drawing: scripts/blender/drawn_joints.py."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "blender"))
import drawn_joints  # noqa: E402

TEMPLATE = {"thigh_l": [0, 0, .518], "upperarm_l": [0, 0, .795]}


def points(tmp_path, schema=drawn_joints.SCHEMA):
    body = {}
    for mark, sign in (("l_", 1), ("r_", -1)):
        for joint, x, y in (("shoulder", 11, 58), ("elbow", 23, 72), ("wrist", 33, 84), ("knee", 13, 111), ("ankle", 13, 133)):
            body[mark + joint] = [50 + sign * x, y + (1 if sign > 0 else 0)]
    face = [[50, 49]] * 68
    path = tmp_path / "points.json"
    path.write_text(json.dumps(dict(schema=schema, px_per_m=100, centre_x=50, floor_y=148, body=body, face=face)), encoding="utf-8")
    return path


def test_the_drawing_gives_metres_from_the_floor_and_level_shoulders(tmp_path):
    got = drawn_joints.read(points(tmp_path))
    assert got["shoulder_l"][0] == pytest.approx(.11) and got["shoulder_r"][0] == pytest.approx(-.11)
    assert got["shoulder_l"][1] == got["shoulder_r"][1] == pytest.approx(.895)
    assert got["chin"] == pytest.approx(.99)


def test_another_file_is_refused(tmp_path):
    with pytest.raises(RuntimeError, match="points.json"):
        drawn_joints.read(points(tmp_path, schema="something else"))


def test_a_big_head_does_not_lift_the_shoulders():
    own = drawn_joints.own_heights(TEMPLATE, hip=.40, shoulder=.76, chin=.84, top=1.2)
    assert own(.795) == pytest.approx(.76) and own(.518) == pytest.approx(.40)
    assert .40 < own(.7) < .76 < own(.846) < .84 < own(.9) < 1.2


def test_points_out_of_order_are_named():
    with pytest.raises(RuntimeError, match="out of order"):
        drawn_joints.own_heights(TEMPLATE, hip=.40, shoulder=.90, chin=.84, top=1.2)


def test_the_fingertip_is_on_the_hand_and_not_on_the_knee_below_it():
    rng = np.random.default_rng(0)
    hand = np.array([.34, 0, .52]) + rng.normal(size=(300, 3)) * .012 + np.outer(rng.random(300), [.08, 0, -.12])
    knee = np.array([.13, 0, .32]) + rng.normal(size=(300, 3)) * .02
    tip = drawn_joints.fingertip(np.concatenate([hand, knee]), np.array([.33, 0, .54]), np.array([.23, 0, .66]))
    assert tip[0] > .36 and tip[2] < .45


def test_fingers_come_from_the_drawing_unless_the_hand_is_not_there(tmp_path):
    path = points(tmp_path)
    said = json.loads(path.read_text())
    said["hands"] = {"l": [[84 + k % 4, 90 + k] for k in range(21)]}
    path.write_text(json.dumps(said))
    drawn = drawn_joints.read(path)

    def cast(origin, way, reach):
        return np.array([origin[0], .02 if way[1] > 0 else .04, origin[2]]), None
    got = drawn_joints.fingers(cast, drawn, "l", np.array([.33, .1, .6]), 0., 2.)
    assert len(got) == 20 and got["index_01"][1] == pytest.approx(.03) and got["pinky_tip"][2] == pytest.approx(.38)
    assert drawn_joints.fingers(lambda *a: None, drawn, "l", np.zeros(3), 0., 2.) is None
    assert drawn_joints.fingers(cast, drawn, "r", np.zeros(3), 0., 2.) is None


def test_a_tall_boot_does_not_tip_the_foot():
    toe = drawn_joints.level_toe([.1, 0, .125], [.1, -.10, .006], [0, 0, .08], [0, -.15, .005])
    assert toe == pytest.approx([.1, -.10, .075])
