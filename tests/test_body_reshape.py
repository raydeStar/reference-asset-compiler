"""The game review's head, neck and shoulder reshape (body_reshape.py), run before the voxel_heat bind's weights.

Ennix's numbers (2026-12-19): the artist found his neck long, his shoulders hunched and his head small."""
import numpy as np
import pytest

from reference_asset_compiler import body_reshape as br

ENNIX = {
    "head": {"scale": 1.14, "centre_z_m": 1.62, "lower_m": 0.012, "chin_z_m": 1.53, "from_z_m": 1.44},
    "neck": {"scale": 1.14, "from_z_m": 1.46, "to_z_m": 1.50, "radius_m": 0.065, "half_width_m": [0.10, 0.16],
             "half_depth_m": [0.16, 0.26]},
    "shoulders": {"drop_m": 0.05, "narrow_m": 0.025, "slope_x_m": [0.05, 0.24], "narrow_x_m": [0.17, 0.28],
                  "z_m": [1.20, 1.40], "top_z_m": 1.53},
}
ANCHORS = {"midline_x": 0.0122, "neck_y": 0.0543, "head_y": 0.0199}      # Ennix's rig
MX, NY, HY = ANCHORS["midline_x"], ANCHORS["neck_y"], ANCHORS["head_y"]


def test_neck_probe_reports_overlapping_head_and_neck_scale():
    profile = br.neck_profile(ENNIX, ANCHORS)
    assert profile["wider_than_both_settings"]
    assert profile["peak_width_scale"] == pytest.approx(1.28)
    assert profile["min_vertical_scale"] < 0.6
    assert br.neck_profile({"shoulders": ENNIX["shoulders"]}, ANCHORS) is None
    slimmer = {**ENNIX, "neck": {**ENNIX["neck"], "scale": 0.91}}
    assert not br.neck_profile(slimmer, ANCHORS)["wider_than_both_settings"]


def spec(**parts):
    return br.validate({**ENNIX, **parts})


def moved(points, s=None):
    return br.warp(np.array(points, dtype=float), s or spec(), ANCHORS)


def test_ennix_reshape_squeezes_but_never_folds_space():
    assert br.check(spec(), ANCHORS) > br.FOLD_LIMIT


def test_a_reshape_that_would_fold_a_layer_through_another_is_refused():
    folding = spec(shoulders={**ENNIX["shoulders"], "drop_m": 0.1, "z_m": [1.30, 1.33]})
    with pytest.raises(br.ReshapeError, match="squeezes space"):
        br.check(folding, ANCHORS)


def test_the_legs_hips_hands_and_lower_coat_stay_where_they_were():
    still = [(0.1, 0.0, 0.05), (-0.1, 0.0, 0.5), (MX, 0.03, 0.95), (0.31, 0.04, 0.9), (-0.3, 0.05, 1.1),
             (0.2, -0.2, 0.6), (0.0, 0.17, 1.15)]
    assert np.abs(moved(still) - np.array(still)).max() < 1e-9


def test_the_head_grows_about_its_centre_and_sits_lower():
    point = np.array([MX + 0.06, HY - 0.05, 1.70])
    centre = np.array([MX, HY, 1.62])
    expected = centre + 1.14 * (point - centre) - [0, 0, 0.012]
    assert moved([point])[0] == pytest.approx(expected, abs=1e-9)


def test_a_face_morph_grows_with_the_head():
    basis = np.array([0.03, -0.06, 1.57])            # a mouth corner
    smile = basis + [0.004, -0.002, 0.003]
    a, b = moved([basis, smile])
    assert b - a == pytest.approx(1.14 * (smile - basis), rel=1e-6)


def test_the_head_and_neck_leave_the_shoulders_alone():
    head_only = br.validate({"head": ENNIX["head"], "neck": ENNIX["neck"]})
    shoulder = [(0.27, 0.05, 1.47), (-0.2, 0.0, 1.48), (0.24, -0.1, 1.42)]
    assert np.abs(moved(shoulder, head_only) - np.array(shoulder)).max() < 1e-9


def test_the_neck_thickens_about_its_axis_without_rising():
    neck_only = br.validate({"head": {**ENNIX["head"], "scale": 1.0, "lower_m": 0.0}, "neck": ENNIX["neck"]})
    neck = np.array([MX + 0.058, NY, 1.51])
    after = moved([neck], neck_only)[0]
    assert after[0] - MX == pytest.approx(1.14 * 0.058, rel=1e-6)
    assert after[1:] == pytest.approx(neck[1:])
    assert moved([neck])[0][2] < neck[2]          # with the head lowered, the neck under it shortens


def test_the_head_keeps_its_shape_when_the_shoulders_drop():
    """The shoulders' drop grows with distance from the midline: reaching the head, it sank the sides of Ennix's hair
    7 mm against its middle (the prototype, 2026-12-19)."""
    ear, crown, hair_side = (MX + 0.09, 0.03, 1.60), (MX, 0.02, 1.74), (MX - 0.11, 0.05, 1.66)
    alone = br.validate({"head": ENNIX["head"], "neck": ENNIX["neck"]})
    assert moved([ear, crown, hair_side]) == pytest.approx(moved([ear, crown, hair_side], alone), abs=1e-9)


def test_the_shoulders_slope_down_from_the_neck():
    tip, near_neck, collar_back = (MX + 0.29, 0.05, 1.48), (MX + 0.04, 0.12, 1.48), (MX, 0.15, 1.48)
    after = moved([tip, near_neck, collar_back], br.validate({"shoulders": ENNIX["shoulders"]}))
    assert after[0][2] == pytest.approx(1.48 - 0.05)
    assert after[1][2] == pytest.approx(1.48) and after[2][2] == pytest.approx(1.48)
    assert after[0][0] == pytest.approx(MX + 0.29 - 0.025)


def test_both_sides_move_alike():
    left, right = (MX + 0.22, 0.03, 1.45), (MX - 0.22, 0.03, 1.45)
    a, b = moved([left, right])
    assert a[2] == pytest.approx(b[2]) and a[0] - MX == pytest.approx(MX - b[0])


@pytest.mark.parametrize("raw, message", [
    ({}, "head, neck or shoulders"),
    ({"hips": {}}, "unknown part 'hips'"),
    ({**ENNIX, "head": {**ENNIX["head"], "tilt": 1}}, "unknown setting 'tilt'"),
    ({**ENNIX, "head": {k: v for k, v in ENNIX["head"].items() if k != "chin_z_m"}}, "needs chin_z_m"),
    ({**ENNIX, "head": {**ENNIX["head"], "scale": 2}}, "head.scale"),
    ({**ENNIX, "head": {**ENNIX["head"], "scale": True}}, "head.scale"),
    ({**ENNIX, "head": {**ENNIX["head"], "from_z_m": 1.52}}, "3 cm below chin_z_m"),
    ({**ENNIX, "neck": {**ENNIX["neck"], "to_z_m": 1.6}}, "not be above"),
    ({**ENNIX, "neck": {**ENNIX["neck"], "half_width_m": [0.16, 0.10]}}, "must rise"),
    ({**ENNIX, "shoulders": {**ENNIX["shoulders"], "z_m": [1.2]}}, r"\[low, high\]"),
    ({**ENNIX, "shoulders": {**ENNIX["shoulders"], "top_z_m": 1.3}}, "top_z_m must not be below"),
    ({"head": ENNIX["head"]}, "needs reshape.neck"),
    ({"neck": ENNIX["neck"]}, "needs reshape.head"),
])
def test_refuses(raw, message):
    with pytest.raises(br.ReshapeError, match=message):
        br.validate(raw)


def test_no_reshape_is_none():
    assert br.validate(None) is None


def test_the_collar_makes_room_for_a_thicker_neck_and_no_more():
    """Past the neck's radius a point moves as far as the neck's surface: scaled about the axis instead, Ennix's
    lapels moved 1.4 cm forward with his neck (2026-12-19)."""
    neck_only = br.validate({"head": {**ENNIX["head"], "scale": 1.0, "lower_m": 0.0}, "neck": ENNIX["neck"]})
    collar = np.array([[MX + 0.09, NY, 1.51], [MX, NY - 0.12, 1.51], [MX, NY + 0.10, 1.51]])
    out = moved(collar, neck_only) - collar
    assert np.linalg.norm(out[:, :2], axis=1) == pytest.approx([0.14 * 0.065] * 3, rel=1e-6)
