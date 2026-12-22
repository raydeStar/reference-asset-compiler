"""retarget_calibration.nearest_reach: where a held object goes so both hands reach it (pure maths, stub Unreal)."""
import importlib.util
import math
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load():
    saved = sys.modules.get("unreal")
    sys.modules["unreal"] = MagicMock()
    try:
        spec = importlib.util.spec_from_file_location("rc", ROOT / "scripts/ue5/retarget_calibration.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        if saved is None:
            sys.modules.pop("unreal")
        else:
            sys.modules["unreal"] = saved


def left_over(arms, at):
    return max(math.dist((0, 0, 0), [a[i] + at[i] for i in range(3)]) - a[3] for a in arms)


def test_a_reachable_object_stays_where_it_is():
    assert load().nearest_reach([(20, 0, 40, 50), (-20, 0, 40, 50)]) == (0, 0, 0)


def test_an_object_out_of_reach_comes_to_both_hands():
    arms = [(25, 5, 48, 47), (-25, 5, 48, 47)]
    at = load().nearest_reach(arms)
    assert left_over(arms, at) < 0.1 and abs(at[0]) < 1.5 and at[2] < 0


def test_uneven_arms_share_what_cannot_be_reached():
    arms = [(50, 0, 0, 47), (-54, 0, 0, 47)]        # 104 cm apart on 94 cm of arms: 5 cm each is the best there is
    assert left_over(arms, load().nearest_reach(arms)) < 5.4


def test_the_bar_is_found_beside_its_upright():
    """The Sailwing's T-bar, seen from the reference's fist: off its centre and tilted, an upright in the middle."""
    bar = [(x, -1.5 + 0.1 * x + 1.4 * math.cos(a), 1.0 - 0.2 * x + 1.4 * math.sin(a))
           for x in (-6, 0, 6.5) for a in (0, 1.57, 3.14, 4.71, 5.5)]
    upright = [(x, y, 0.5) for x in (-1.5, 1.5) for y in range(0, 12, 2)]
    strut = [(5, 9, 0), (6, 11, 0), (-5, 10, 1)]
    a, b = load().bar_in_fist(bar + upright + strut)
    assert math.dist(a, (-6, -2.1, 2.2)) < 0.3 and math.dist(b, (6.5, -0.85, -0.3)) < 0.3


def test_no_bar_is_made_up_where_none_runs_through_the_fist():
    assert load().bar_in_fist([(x, 0, 0) for x in (4, 5, 6, 7, 8)]) is None
    assert load().bar_in_fist([]) is None


def test_twist_leaves_out_the_swing():
    half = math.radians(40) / 2
    axis = SimpleNamespace(x=1.0, y=0.0, z=0.0)
    q = SimpleNamespace(x=math.sin(half), y=0.0, z=0.0, w=math.cos(half))
    assert load().twist_about(q, axis) == pytest.approx(40)
    assert load().twist_about(SimpleNamespace(x=-q.x, y=0.0, z=0.0, w=-q.w), axis) == pytest.approx(40)
    assert load().twist_about(SimpleNamespace(x=0.0, y=q.x, z=0.0, w=q.w), axis) == pytest.approx(0)
