"""The fit must recover moving parts, not merely bestow impressive names on empty bones."""
import numpy as np
import pytest

from reference_asset_compiler.face_bones import eye_fit, jaw_fit


def rotate(points, centre, axes, degrees):
    a = np.deg2rad(degrees)
    c, s = np.cos(a), np.sin(a)
    result = points.copy()
    result[:, axes] = (points - centre)[:, axes] @ np.array([[c, s], [-s, c]]) + centre[axes]
    return result


def test_gaze_locates_pivot_from_two_turns():
    centre = np.array([.034, -.02, 1.62])
    rest = centre + np.random.default_rng(14).normal(size=(64, 3)) * .008
    left = rotate(rest, centre, [0, 1], 17)
    up = rotate(rest, centre, [1, 2], -11)
    found, report = eye_fit(rest, left, up)
    assert found == pytest.approx(centre)
    assert report["pitch"]["degrees"] == pytest.approx(-11)
    with pytest.raises(ValueError, match="disagree"):
        eye_fit(rest, left, rotate(rest, centre + [0, .02, 0], [1, 2], -11))


def test_gaze_pivot_when_part_of_the_ball_stays_narrow():
    centre = np.array([.034, -.02, 1.62])
    d = np.random.default_rng(3).normal(size=(600, 3))
    rest = centre + d / np.linalg.norm(d, axis=1, keepdims=True) * .049
    left, up = rotate(rest, centre, [0, 1], 16), rotate(rest, centre, [1, 2], -12)
    side = rest[:, 0] > centre[0] + .035
    for moved in (left, up):
        moved[side] = centre + (moved[side] - centre) * .85
    found, report = eye_fit(rest, left, up)
    assert found == pytest.approx(centre, abs=2e-4)
    assert report["yaw"]["degrees"] == pytest.approx(16, abs=.3)


def test_gaze_pivot_of_a_narrow_eye_of_which_less_than_half_turns():
    centre = np.array([.034, -.02, 1.62])
    d = np.random.default_rng(5).normal(size=(900, 3))
    rest = centre + d / np.linalg.norm(d, axis=1, keepdims=True) * .0125
    left, up = rotate(rest, centre, [0, 1], 16), rotate(rest, centre, [1, 2], -12)
    stays = np.clip((np.abs(rest[:, 2] - centre[2]) / .0125 - .38) / .5, 0, 1)[:, None]   # over and under the lids it is held back
    for moved in (left, up):
        moved += (rest - moved) * stays * .8
    found, report = eye_fit(rest, left, up)
    assert found == pytest.approx(centre, abs=4e-4)
    assert report["pitch"]["degrees"] == pytest.approx(-12, abs=.5)


def test_jaw_recovers_partial_influence_and_refuses_translation():
    centre = np.array([.01, .03, 1.55])
    rest = centre + np.random.default_rng(8).normal(size=(60, 3)) * .015 - [0, .05, .01]
    teeth = np.arange(30)
    rest[teeth, 0] += centre[0] - rest[teeth, 0].mean()
    moved = rotate(rest, centre, [1, 2], 16)
    moved[30:45] = rest[30:45]
    moved[45:] = (moved[45:] + rest[45:]) / 2
    pivot, weights, _ = jaw_fit(rest, moved, teeth)
    assert pivot == pytest.approx(centre)
    assert weights == pytest.approx(np.repeat([1, 0, .5], [30, 15, 15]))
    with pytest.raises(ValueError, match="rotation"):
        jaw_fit(rest, rest + [0, 0, .01], teeth)
    with pytest.raises(ValueError, match="samples"):
        jaw_fit(rest, moved, [])

def test_short_neck_anchors_the_chest_and_preserves_the_skull():
    from reference_asset_compiler.face_bones import neck_drop
    chain = dict(keep_below=1.42, head=1.51)
    z = np.linspace(1.3, 1.8, 1001)
    drop = neck_drop(z, chain, .022)
    assert np.all(drop[z <= 1.42] == 0)
    assert drop[z >= 1.51] == pytest.approx(.022)
    assert np.min(np.diff(z - drop) / np.diff(z)) > .5
    with pytest.raises(ValueError, match="compress"):
        neck_drop(z, chain, .031)


def test_rim_falloff_leaves_the_centre_still():
    from reference_asset_compiler.face_bones import rim_weight
    points = np.zeros((9, 3))
    points[:, 0] = np.linspace(.01, .04, 9)
    assert rim_weight(points) == pytest.approx([1, .5, 0, 0, 0, 0, 0, .5, 1])
    with pytest.raises(ValueError, match="measurable"):
        rim_weight(points[:1])
