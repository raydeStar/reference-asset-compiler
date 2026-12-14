import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from find_section_streaks import streak_candidates


def test_only_new_horizontal_streaks_on_the_target_surface_are_suggested():
    height, width = 384, 512
    y, x = np.indices((height, width))
    grain = np.random.default_rng(54).integers(-12, 13, (height, width))
    base = np.repeat((100 + 30 * (y % 17 == 0) + grain)[:, :, None], 3, axis=2).astype("B")
    paint = base.copy()
    paint[(y % 13 == 0) & (x < 256)] += 32
    paint[(x % 13 == 0) & (x >= 256)] += 32
    surface = y < 300
    result = streak_candidates(base, paint, surface)
    assert result[30:240, 30:220].mean() > 0.9
    assert not result[30:240, 290:460].any()
    assert not result[300:].any()
    columns = streak_candidates(base, paint, surface, "vertical")
    assert columns[30:240, 290:460].mean() > 0.9
    assert not columns[30:240, 30:220].any()
    assert not columns[300:].any()
    np.testing.assert_array_equal(streak_candidates(base, paint, surface, "both"), result | columns)
    assert not streak_candidates(base, base, surface).any()


def test_background_change_does_not_bleed_onto_an_unchanged_surface():
    base = np.full((160, 160, 3), 100, dtype="B")
    paint = base.copy()
    paint[::2, :80] = 250
    inside = np.indices(base.shape[:2])[1] >= 80
    assert not streak_candidates(base, paint, inside).any()


def test_rejects_unmatched_views_and_empty_or_mismatched_surface():
    base = np.zeros((40, 40, 3), dtype="B")
    inside = np.ones(base.shape[:2], bool)
    with pytest.raises(ValueError, match="matching"):
        streak_candidates(base, base[:, :-1], inside)
    for wrong in (~inside, inside[:-1, :], inside.astype("B")):
        with pytest.raises(ValueError, match="surface mask"):
            streak_candidates(base, base, wrong)
