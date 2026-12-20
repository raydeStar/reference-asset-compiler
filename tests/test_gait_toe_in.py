"""The gait style's foot turn (toe_in_l / toe_in_r): its direction on either side, and the measurements its own
check stands on. scripts/ue5/retarget_calibration.py runs inside Unreal; here it gets a stand-in for the two Unreal
types its geometry uses (Vector, Quat), with Unreal's conventions: q1 * q2 applies q2 first."""
import importlib.util
import math
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return Vector(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return Vector(self.x - o.x, self.y - o.y, self.z - o.z)


class Quat:
    def __init__(self, x=0.0, y=0.0, z=0.0, w=1.0):
        self.x, self.y, self.z, self.w = float(x), float(y), float(z), float(w)

    def __mul__(self, o):
        return Quat(self.w * o.x + self.x * o.w + self.y * o.z - self.z * o.y,
                    self.w * o.y - self.x * o.z + self.y * o.w + self.z * o.x,
                    self.w * o.z + self.x * o.y - self.y * o.x + self.z * o.w,
                    self.w * o.w - self.x * o.x - self.y * o.y - self.z * o.z)

    def inversed(self):
        return Quat(-self.x, -self.y, -self.z, self.w)

    def rotate_vector(self, v):
        r = self * Quat(v.x, v.y, v.z, 0.0) * self.inversed()
        return Vector(r.x, r.y, r.z)

    def unrotate_vector(self, v):
        return self.inversed().rotate_vector(v)


@pytest.fixture()
def rc(monkeypatch):
    stand_in = types.SimpleNamespace(Vector=Vector, Quat=Quat,       # and the one enum read at import
                                     RetargetSourceOrTarget=types.SimpleNamespace(TARGET="target"))
    monkeypatch.setitem(sys.modules, "unreal", stand_in)
    spec = importlib.util.spec_from_file_location("retarget_calibration_stand_in",
                                                  ROOT / "scripts" / "ue5" / "retarget_calibration.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _axes(rc, right_x):
    """Body axes from a rest pose whose right hip is on +x (right_x=1) or on -x (-1): both hands of the same body."""
    pose = {"thigh_r": (10 * right_x, 0, 90), "thigh_l": (-10 * right_x, 0, 90), "foot_l": (-10 * right_x, 0, 10),
            "ball_l": (-10 * right_x, 15, 2)}
    return rc.body_axes({b: types.SimpleNamespace(translation=Vector(*p)) for b, p in pose.items()})


def _leg(rc, axes, side, toe_out_deg, knee_forward):
    """One frame of a planted leg in component space: hip over ankle, the knee bent forward (and 3 cm out), the
    ball 15 cm from the ankle, turned toe_out_deg away from the midline."""
    fwd, lat, up = axes
    out = lat if side == "r" else rc.scale(lat, -1)
    hip = rc.scale(out, 10) + rc.scale(up, 90)
    ankle = rc.scale(out, 10) + rc.scale(up, 10)
    knee = rc.scale(out, 13) + rc.scale(up, 50) + rc.scale(fwd, knee_forward)
    a = math.radians(toe_out_deg)
    ball = ankle + rc.scale(fwd, 15 * math.cos(a)) + rc.scale(out, 15 * math.sin(a)) - rc.scale(up, 8)
    return {f"{b}_{side}": rc.Xf(p, Quat()) for b, p in (("thigh", hip), ("calf", knee), ("foot", ankle), ("ball", ball))}


def _turned(rc, axes, frame, side, degrees):
    """The leg as style_clip turns it: the thigh about the hip-ankle line and the foot about up, by the same angle."""
    up = axes[2]
    hip, knee, ankle, ball = (frame[f"{b}_{side}"].pos for b in ("thigh", "calf", "foot", "ball"))
    turn = rc.inward_turn(axes, side, degrees)
    leg = rc.deg_axis(rc.unit(hip - ankle), turn)
    foot = rc.deg_axis(up, turn)
    return {**frame, f"calf_{side}": rc.Xf(hip + leg.rotate_vector(knee - hip), Quat()),
            f"ball_{side}": rc.Xf(ankle + foot.rotate_vector(ball - ankle), Quat())}


@pytest.mark.parametrize("right_x", [1, -1])
@pytest.mark.parametrize("side", ["l", "r"])
def test_toe_in_turns_either_foot_toward_the_midline_and_the_knee_with_it(rc, right_x, side):
    axes = _axes(rc, right_x)
    before = [_leg(rc, axes, side, 30.0, knee_forward=k) for k in (4.0, 6.0, 8.0)]
    assert rc.planted_toe_out(before, axes, side) == pytest.approx(30.0, abs=1e-6)
    after = [_turned(rc, axes, f, side, 25.0) for f in before]
    assert rc.planted_toe_out(after, axes, side) == pytest.approx(5.0, abs=1e-6)          # 25 degrees in
    assert rc.knee_turn(before, after, side) == pytest.approx(rc.inward_turn(axes, side, 25.0), abs=1e-6)
    outward = [_turned(rc, axes, f, side, -10.0) for f in before]                         # a negative turn: out
    assert rc.planted_toe_out(outward, axes, side) == pytest.approx(40.0, abs=1e-6)


def test_a_knee_that_turns_against_the_toes_is_told_apart(rc):
    axes = _axes(rc, 1)
    before = [_leg(rc, axes, "r", 30.0, knee_forward=6.0)]
    with_toes = [_turned(rc, axes, f, "r", 25.0) for f in before]
    against = [{**w, "calf_r": _turned(rc, axes, f, "r", -25.0)["calf_r"]} for w, f in zip(with_toes, before)]
    assert rc.knee_turn(before, with_toes, "r") == pytest.approx(rc.inward_turn(axes, "r", 25.0), abs=1e-6)
    assert rc.knee_turn(before, against, "r") == pytest.approx(-rc.inward_turn(axes, "r", 25.0), abs=1e-6)


def test_a_straight_leg_gives_the_knee_no_direction(rc):
    axes = _axes(rc, 1)
    frame = _leg(rc, axes, "r", 10.0, knee_forward=0.0)
    hip, ankle = frame["thigh_r"].pos, frame["foot_r"].pos
    frame["calf_r"] = rc.Xf(rc.scale(hip + ankle, 0.5), Quat())                            # on the line
    assert rc.knee_turn([frame], [frame], "r") is None
