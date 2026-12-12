"""The oak should remain the oak, however industriously we polish its neighbours."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "blender"))
from paint_relief import class_relief


def wall():
    labels = np.ones((64, 64), 'B')
    y, x = np.mgrid[:64, :64]
    labels[x > 30 + y // 6] = 2
    labels[:4] = 0
    paint = np.random.default_rng(32).uniform(.3, .5, (64, 64, 3)).astype('f')
    return paint, labels > 0, labels, {1: 'oak', 2: 'stone'}


def test_class_detail_reaches_individual_targets_without_crossing_a_sloping_edge():
    rgb, coverage, labels, names = wall()
    before, _, stats = class_relief(rgb, coverage, labels, names, 4, {'stone': 7})
    rgb[labels == 2] = rgb[labels == 2] ** 5
    after, _, new = class_relief(rgb, coverage, labels, names, 4, {'stone': 7})
    np.testing.assert_array_equal(before[labels != 2], after[labels != 2])
    assert stats['classes']['oak'] == new['classes']['oak']
    assert stats['classes']['stone']['gain'] != new['classes']['stone']['gain']
    assert new['classes']['oak']['tilt_degrees']['p90'] == pytest.approx(4, abs=.002)
    assert new['classes']['stone']['tilt_degrees']['p90'] == pytest.approx(7, abs=.002)


def test_steps_are_not_relief_and_labels_resample_as_ids():
    rgb, coverage, labels, names = wall()
    paint = np.repeat(np.repeat(labels, 2, 0), 2, 1)
    color = np.repeat(paint[..., None], 3, 2) / 2.
    normal, local, stats = class_relief(color, coverage, labels, names, 3)
    assert local == 0
    assert np.all(normal == [.5, .5, 1, 1])
    assert stats['classes']['oak']['texels'] == 4 * int((labels == 1).sum())
    assert stats['classes']['stone']['gain'] == 0


@pytest.mark.parametrize("bad", [0, 3, 255])
def test_unlabelled_or_unknown_class_fails_even_for_one_texel(bad):
    rgb, coverage, labels, names = wall()
    labels[12, 12] = bad
    with pytest.raises(ValueError):
        class_relief(rgb, coverage, labels, names, 4)


@pytest.mark.parametrize("bad", [{"oak": float("nan")}, {"unknown": 4}, {"oak": True}, []])
def test_invalid_targets_cannot_silently_fall_back(bad):
    with pytest.raises(ValueError):
        class_relief(*wall(), 3, bad)
