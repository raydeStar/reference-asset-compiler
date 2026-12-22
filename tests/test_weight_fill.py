"""weight_fill.refill: what a bind pass took away stays away while the rest is refilled and smoothed.

Ennix (2026-12-19, attempt11): the limb pass took the hands' weight off his coat, but 27 coat vertices folded round
his left thumb tip kept the thumb's weight, and the refill and smoothing spread it to 1,490 more across the coat's
back, up to 30 cm away. The back panel swung through his body with his arm.
"""
import numpy as np

from reference_asset_compiler.weight_fill import points_of_the_hand, points_to_refill, refill

PELVIS, THUMB = 0, 1


def strip(n=12):
    """A row of points joined edge to edge, 1 cm apart."""
    pairs = np.array([(k, k + 1) for k in range(n - 1)])
    positions = np.array([(0.01 * k, 0.0, 0.0) for k in range(n)])
    return pairs, positions


def test_a_weight_taken_away_is_not_brought_back_by_the_refill_or_the_smoothing():
    pairs, positions = strip()
    w = np.zeros((12, 2))
    w[0] = (0.6, 0.4)                     # held: the fold round the thumb, which keeps the thumb's weight
    w[11] = (1.0, 0.0)                    # held: coat on the pelvis
    w[5] = (0.3, 0.0)                     # changed, with some pelvis left; the rest changed and left with nothing
    free = np.zeros(12, bool)
    free[1:11] = True
    allow = np.ones((12, 2), bool)
    allow[1:11, THUMB] = False            # the thumb's weight was taken from all of them
    out, from_neighbours, from_nearest = refill(w, pairs, free, allow, positions)
    assert np.allclose(out[1:11, THUMB], 0.0)
    assert np.allclose(out[1:11].sum(axis=1), 1.0)
    assert from_neighbours == 9 and from_nearest == 0
    assert np.allclose(out[0], (0.6, 0.4)) and np.allclose(out[11], (1.0, 0.0))     # held points are not touched


def test_without_the_rule_the_thumb_spreads_down_the_strip():
    """The same strip with everything allowed: the fault the rule prevents, shown on the fixture."""
    pairs, positions = strip()
    w = np.zeros((12, 2))
    w[0], w[11], w[5] = (0.6, 0.4), (1.0, 0.0), (0.3, 0.0)
    free = np.zeros(12, bool)
    free[1:11] = True
    out, _, _ = refill(w, pairs, free, np.ones((12, 2), bool), positions)
    assert out[1:6, THUMB].min() > 0.01


def test_a_point_keeps_what_it_kept_itself():
    """A sleeve vertex that still wraps the forearm keeps its forearm weight through the smoothing, beside held
    sleeve that has it too, while its neighbour that lost it gets none back."""
    pairs, positions = strip(4)
    w = np.array([(0.5, 0.5), (0.5, 0.5), (0.0, 0.0), (1.0, 0.0)])
    free = np.array([False, True, True, False])
    allow = np.ones((4, 2), bool)
    allow[2, THUMB] = False               # point 1 kept its thumb weight; point 2 lost it
    out, _, _ = refill(w, pairs, free, allow, positions)
    assert out[1, THUMB] > 0.1
    assert out[2, THUMB] == 0.0 and out[2].sum() == 1.0


def test_a_point_whose_only_neighbour_offers_a_taken_weight_fills_from_farther_along():
    """Between the thumb's fold and the rest of the coat, filling passes the fold by instead of stopping."""
    pairs, positions = strip(5)
    w = np.zeros((5, 2))
    w[0] = (0.0, 1.0)                     # held, all thumb
    w[4] = (1.0, 0.0)                     # held, all pelvis
    free = np.array([False, True, True, True, False])
    allow = np.ones((5, 2), bool)
    allow[1:4, THUMB] = False
    out, from_neighbours, _ = refill(w, pairs, free, allow, positions)
    assert from_neighbours == 3
    assert np.allclose(out[1:4], (1.0, 0.0))


def test_a_cut_off_piece_takes_the_nearest_weight_it_may_have():
    pairs = np.array([(0, 1), (2, 3)])               # two pieces, no edge between them
    positions = np.array([(0.0, 0, 0), (0.01, 0, 0), (0.05, 0, 0), (0.06, 0, 0)])
    w = np.array([(0.0, 1.0), (1.0, 0.0), (0.0, 0.0), (0.0, 0.0)])
    free = np.array([False, False, True, True])
    allow = np.ones((4, 2), bool)
    allow[2:, THUMB] = False
    out, from_neighbours, from_nearest = refill(w, pairs, free, allow, positions)
    assert from_nearest == 2
    assert np.allclose(out[2:], (1.0, 0.0))          # point 1 (pelvis), not the nearer-by-index thumb point


def test_a_point_beside_nothing_but_a_taken_weight_takes_the_nearest_it_may_have():
    """Its one neighbour is all thumb (a fold that keeps it): the smoothing alone could not clear the thumb again."""
    pairs = np.array([(0, 1)])
    positions = np.array([(0.0, 0, 0), (0.01, 0, 0), (0.2, 0, 0)])
    w = np.array([(0.0, 1.0), (0.0, 0.0), (1.0, 0.0)])     # 0: held, all thumb; 2: held pelvis, on its own
    free = np.array([False, True, False])
    allow = np.ones((3, 2), bool)
    allow[1, THUMB] = False
    out, _, from_nearest = refill(w, pairs, free, allow, positions)
    assert from_nearest == 1
    assert np.allclose(out[1], (1.0, 0.0))


def test_a_hand_that_shed_a_trace_keeps_its_palm():
    """Remora (2026-12-21): her whole left hand had lost a trace of thigh weight, so all of it was smoothed, and the
    palm's own bone, a small patch between forearm and fingers, was blurred away."""
    pairs, positions = strip(13)
    w = np.zeros((13, 3))                 # forearm, palm, finger
    w[:5, 0], w[5:8, 1], w[8:, 2] = 1.0, 0.97, 1.0
    changed, own = np.arange(1, 12), np.ones(13, bool)
    held = points_to_refill(np.arange(13), changed, own, 13)
    assert not held.any()
    out, _, _ = refill(w, pairs, held, np.ones((13, 3), bool), positions)
    assert np.allclose(out[5:8, 1], 1.0)                                   # renormalised, not smoothed
    smoothed, _, _ = refill(w, pairs, points_to_refill(np.arange(13), changed, ~own, 13), np.ones((13, 3), bool), positions)
    assert smoothed[5:8, 1].max() < 0.6                                    # the fault, shown on the fixture


def test_a_coat_that_lost_the_hand_is_still_refilled():
    own = np.array([True, False, False])
    assert points_to_refill(np.array([0, 1, 1]), np.array([0, 2]), own, 2).tolist() == [False, True]


def test_a_released_spot_in_the_middle_of_the_hand_is_given_back():
    """Remora (2026-12-21): twelve finger vertices went to the thigh and spiked from her hands to her hips."""
    pairs, _ = strip(12)
    own = np.zeros(12, bool)
    own[:6] = True                                # hand, then coat
    taken = np.zeros(12, bool)
    taken[[2, 3]] = True                          # a spot inside the hand
    taken[[8, 9]] = True                          # a fold of the coat round the thumb
    own[[2, 3]] = False
    assert np.nonzero(points_of_the_hand(pairs, taken, own))[0].tolist() == [2, 3]


def test_a_coat_flap_that_only_touches_the_hand_stays_released():
    pairs = np.array([(0, 1), (1, 2), (1, 3), (1, 4)])
    own, taken = np.array([True, False, False, False, False]), np.array([False, True, False, False, False])
    assert not points_of_the_hand(pairs, taken, own).any()
