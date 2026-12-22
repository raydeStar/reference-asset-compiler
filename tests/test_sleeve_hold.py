"""A coat whose sleeve hangs against its side: the side stays with the torso, the sleeve with the arm."""
import numpy as np
import pytest

from reference_asset_compiler import sleeve_hold

BONES = ["spine_03", "clavicle_l", "upperarm_l", "upperarm_twist_01_l", "lowerarm_l", "clavicle_r", "upperarm_r",
         "lowerarm_r"]
JOINTS = {"upperarm_l": (0.20, 0, 1.40), "lowerarm_l": (0.20, 0, 1.10), "upperarm_r": (-0.20, 0, 1.40),
          "lowerarm_r": (-0.20, 0, 1.10)}


def strip(xs, zs, points, edges):
    """A strip of cloth 5 points deep along the given outline."""
    first = len(points)
    for x, z in zip(xs, zs):
        points += [(x, y, z) for y in np.linspace(-0.04, 0.04, 5)]
    for i in range(len(xs)):
        for k in range(5):
            here = first + i * 5 + k
            if k < 4:
                edges.append((here, here + 1))
            if i < len(xs) - 1:
                edges.append((here, here + 5))


def coat(stray=False):
    """In section: from the breastbone out to the side, up it to the armpit, down the sleeve's inner face to the cuff
    and up its outer face to the shoulder. Side and inner sleeve are 1 cm apart; the heat gave the side the arm."""
    down, up = np.linspace(1.28, 1.08, 21), np.linspace(1.08, 1.28, 21)
    xs = np.r_[np.linspace(0.02, 0.14, 13), np.full(len(up), 0.15), np.full(len(down), 0.16), np.linspace(0.17, 0.24, 8),
               np.full(40, 0.25)]
    zs = np.r_[np.full(13, 1.08), up, down, np.full(8, 1.08), np.linspace(1.08, 1.42, 40)]
    points, edges = [], []
    strip(xs, zs, points, edges)
    points = np.array(points)
    share = np.zeros(len(points))
    kind = np.repeat(np.r_[np.zeros(13), np.ones(len(up)), np.full(len(down) + 8 + 40, 2)], 5).astype(int)
    share[kind == 1] = 0.6
    share[kind == 2] = 1.0
    if stray:                                           # a fingertip of the side that is all arm
        share[np.nonzero(kind == 1)[0][60:63]] = 1.0
    weights = np.zeros((len(points), len(BONES)))
    weights[:, 2], weights[:, 3] = share * 0.75, share * 0.25
    weights[:, 0] = 1 - share
    return points, np.array(edges), weights, kind, share


def arm(weights):
    return weights[:, [2, 3, 4]].sum(axis=1)


@pytest.mark.parametrize("stray", [False, True])
def test_the_side_goes_back_to_the_torso_and_the_sleeve_keeps_the_arm(stray):
    points, edges, weights, kind, _ = coat(stray)
    after, report = sleeve_hold.hold(points, edges, weights, BONES, JOINTS, 0.04, sides="l")
    low = points[:, 2] < 1.20                                       # clear of the armpit's band
    assert arm(after)[(kind == 1) & low].max() < 0.02
    assert arm(after)[(kind == 2) & low].min() > 0.98
    assert np.allclose(after.sum(axis=1), 1.0)
    assert report["l"]["arm_share_before"] > 0.5 > 0.2 > report["l"]["arm_share_after"]
    assert "r" not in report


def test_the_bend_is_shared_round_the_armpit():
    points, edges, weights, kind, _ = coat()
    after, _ = sleeve_hold.hold(points, edges, weights, BONES, JOINTS, 0.06, sides="l")
    a, b = edges.T
    assert np.abs(arm(after)[a] - arm(after)[b]).max() < 0.35       # no edge takes the whole step from torso to arm
    top = (points[:, 2] > 1.27) & (kind > 0) & (points[:, 0] < 0.2)
    assert 0.2 < arm(after)[top].mean() < 0.8


def test_what_it_does_not_change_is_left_exactly_as_it_was_and_the_input_is_not_written():
    points, edges, weights, kind, _ = coat()
    given = weights.copy()
    after, _ = sleeve_hold.hold(points, edges, weights, BONES, JOINTS, 0.04, sides="l")
    assert np.array_equal(weights, given)
    assert np.array_equal(after[kind == 0], given[kind == 0])
    sleeve = after[(kind == 2) & (points[:, 2] < 1.18)]
    assert np.allclose(sleeve[:, 3] / sleeve[:, 2], 1 / 3)          # the twist bone keeps its share of the arm


def test_a_side_the_other_way_round_and_an_arm_with_no_sleeve_to_tell():
    points, edges, weights, kind, _ = coat()
    mirrored = np.zeros_like(weights)
    mirrored[:, 0], mirrored[:, 6] = weights[:, 0], weights[:, 2] + weights[:, 3]
    after, report = sleeve_hold.hold(points * [-1, 1, 1], edges, mirrored, BONES, JOINTS, 0.04)
    assert after[(kind == 1) & (points[:, 2] < 1.20), 6].max() < 0.02
    assert "skipped" in report["l"]                                  # nothing there
    assert report["r"]["side_points"] > 0
