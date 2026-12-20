"""Run the review contact maths without an editor. Real clip and skin checks remain separate."""
import importlib
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest


@pytest.fixture
def calibration(monkeypatch):
    class Vector:
        def __init__(self, x, y, z):
            self.x, self.y, self.z = x, y, z

        def __add__(self, other):
            return Vector(self.x + other.x, self.y + other.y, self.z + other.z)

        def __sub__(self, other):
            return Vector(self.x - other.x, self.y - other.y, self.z - other.z)

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / 'scripts/ue5'))
    monkeypatch.setitem(sys.modules, 'unreal', SimpleNamespace(
        Vector=Vector, RetargetSourceOrTarget=SimpleNamespace(TARGET=None)))
    for key in ('locomotion_fit', 'retarget_calibration'):
        monkeypatch.delitem(sys.modules, key, raising=False)
    try:
        yield importlib.import_module('locomotion_fit'), Vector
    finally:
        for key in ('locomotion_fit', 'retarget_calibration'):
            sys.modules.pop(key, None)


def test_plant_across_loop_uses_displacement_not_world_origin(calibration):
    fit, vec = calibration
    axes = [vec(*axis) for axis in np.eye(3)]
    # A 40 cm stride, with the same support phase wrapping through the seam.
    frames = [
        {'root': SimpleNamespace(pos=vec(i*5, 0, 0)),
         'ball_l': SimpleNamespace(pos=vec(x, 0, z))}
        for i, (x, z) in enumerate([(1, 0), (0, 0), (6, 4), (14, 7), (22, 8),
                                   (32, 7), (38, 4), (39, 0), (41, 0)])]
    delta = fit._contact_offsets(frames, axes, 'l', 3)
    assert [v.x for v in delta] == pytest.approx([-1, 0, 0, 0, 0, .25, .7, 1, -1])
    assert all(v.y == -3 and v.z == 0 for v in delta)
    for frame in frames:
        frame['ball_l'].pos.z = 0
    with pytest.raises(ValueError, match='swing'):
        fit._contact_offsets(frames, axes, 'l', 3)


def test_contact_corrections_cannot_lengthen_a_step_by_more_than_3cm(calibration):
    fit, vec = calibration
    axes = [vec(*axis) for axis in np.eye(3)]
    frames = [
        {'root': SimpleNamespace(pos=vec(0, 0, 0)), 'ball_r': SimpleNamespace(pos=vec(x, 0, z))}
        for x, z in [(0, 0), (40, 0), (0, 4), (0, 5), (0, 4), (0, 0)]]
    delta = fit._contact_offsets(frames, axes, 'r', 2)
    assert max(abs(p.x) for p in delta) == pytest.approx(3.)
    assert all(p.y == 2 and p.z == 0 for p in delta)


def test_reject_bad_calibration_before_review_writes(calibration):
    import json
    path = Path(__file__).resolve().parents[1] / 'profiles/animation/locomotion/ennix-v10.json'
    profile = json.loads(path.read_text(encoding='utf-8'))
    try:
        runner = importlib.import_module('fit_review_locomotion')
        runner.validate(profile)
        with pytest.raises(ValueError, match='versioned'):
            runner.apply({'unreal': {'dest': '/Game/EnnixHero'}}, profile, False)
        with pytest.raises(ValueError, match='walk_cm_s'):
            runner.validate(dict(profile, walk_cm_s=500))
        with pytest.raises(ValueError, match='three joint'):
            runner.validate(dict(profile, finger_curl_deg={'Walk': [0, 1]}))
        with pytest.raises(ValueError, match='width_cm'):
            runner.validate(dict(profile, stance=dict(profile['stance'], width_cm=float('nan'))))
    finally:
        sys.modules.pop('fit_review_locomotion', None)


def test_idle_needs_motion_between_identical_endpoints(calibration):
    fit, vec = calibration
    rest = {key: SimpleNamespace(pos=vec(0, 0, 0)) for key in ('head', 'pelvis', 'hand_l', 'hand_r')}
    assert not fit.has_idle_motion([rest, rest])
    rise = dict(rest, head=SimpleNamespace(pos=vec(0, 0, 2)))
    assert fit.has_idle_motion([rest, rise, rest])
