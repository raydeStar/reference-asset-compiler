"""The climbing settings worked out from a character's own hang and climb poses (measured in Unreal, 2026-12-21)."""
import pytest

from reference_asset_compiler.climb_reach import fit
from reference_asset_compiler.game_review import CLIMB_REACH


def pose(left, right, knee_l, knee_r):
    return {"middle_01_l": left, "middle_01_r": right, "calf_l": (knee_l, 70.0), "calf_r": (knee_r, 60.0)}


def test_the_body_the_clips_were_tuned_on_keeps_the_games_own_numbers():
    out = fit(pose((72.65, 206.73), (72.65, 206.73), 69.45, 55.74), pose((56.4, 177.5), (56.47, 163.3), 56.14, 44.25),
              CLIMB_REACH)
    assert out["settings"] == pytest.approx({"hang_feet_below_lip": 207, "hang_distance": 82, "wall_distance": 62}, abs=0.1)
    assert out["hands_forward_cm"] == 0


def test_remora_v25_comes_out_at_the_numbers_found_by_hand_in_the_game():
    out = fit(pose((65.94, 194.97), (66.47, 194.84), 67.3, 56.99), pose((48.97, 170.2), (50.3, 157.7), 52.42, 43.83),
              CLIMB_REACH)
    assert out["settings"] == pytest.approx({"hang_feet_below_lip": 195, "hang_distance": 75.5, "wall_distance": 56.5}, abs=0.7)
    assert out["hands_forward_cm"] == 0


def test_long_thighs_stand_off_the_wall_and_the_hands_reach_for_it():
    out = fit(pose((70.64, 196.33), (71.1, 196.34), 75.35, 60.8), pose((50.47, 170.6), (52.14, 157.8), 62.77, 50.08),
              CLIMB_REACH)
    assert out["settings"]["wall_distance"] == pytest.approx(66.3, abs=0.1)
    assert out["hands_forward_cm"] == pytest.approx(9.4, abs=0.1)


def test_a_setting_outside_the_components_range_is_held_and_said():
    tiny = pose((20.0, 100.0), (20.0, 100.0), 10.0, 10.0)
    out = fit(tiny, tiny, CLIMB_REACH)
    assert out["settings"]["hang_feet_below_lip"] == 150 and "hang_feet_below_lip" in out["held_to_limits"]
