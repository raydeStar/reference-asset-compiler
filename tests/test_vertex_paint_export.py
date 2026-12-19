"""The numpy core of scripts/blender/vertex_paint_export.py (game review step 5): vertex paint into a texture."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "blender"))
import vertex_paint_export as vp  # noqa: E402


def test_srgb_round_trip():
    c = np.linspace(0, 1, 11, dtype=np.float32)
    assert np.allclose(vp.linear_to_srgb(vp.srgb_to_linear(c)), c, atol=1e-5)
    assert abs(float(vp.srgb_to_linear(0.5)) - 0.2140) < 1e-3


def test_paint_map_interpolates_corner_colours_in_uv():
    # one triangle over the lower-left half of an 8x8 texture: red at (0,0), green at (1,0), blue at (0,1)
    uv = np.array([[[0, 0], [1, 0], [0, 1]]], np.float32)
    colour = np.array([[[1, 0, 0], [0, 1, 0], [0, 0, 1]]], np.float32)
    paint, covered, overlap = vp.paint_map(uv, colour, (8, 8))
    assert covered[0, 0] and not covered[7, 7] and overlap == 0
    # rows run up from v = 0 (Blender's pixel order): texel (row 0, col 7) is near (u=1, v=0), green
    assert paint[0, 7, 1] > 0.8 and paint[7, 0, 2] > 0.8 and paint[0, 0, 0] > 0.8
    assert np.allclose(paint[covered].sum(1), 1, atol=1e-4)      # barycentric weights sum to one
    assert (paint[~covered] == 1).all()                         # untouched texels paint nothing


def test_overlap_counts_a_second_triangle_not_a_shared_edge():
    square = np.array([[[0, 0], [1, 0], [1, 1]], [[0, 0], [1, 1], [0, 1]]], np.float32)
    grey = np.full((2, 3, 3), 0.5, np.float32)
    _, covered, overlap = vp.paint_map(square, grey, (16, 16))
    assert covered.all() and overlap == 0
    _, _, overlap = vp.paint_map(np.concatenate([square, square[:1]]), np.concatenate([grey, grey[:1]]), (16, 16))
    assert overlap > 100      # the first triangle painted twice


def test_grow_spreads_paint_past_the_island_edge():
    paint = np.ones((6, 6, 3), np.float32)
    covered = np.zeros((6, 6), bool)
    paint[2:4, 2:4] = 0.25
    covered[2:4, 2:4] = True
    grown, now = vp.grow(paint, covered, texels=1)
    assert now[1, 2] and now[2, 1] and not now[0, 0]
    assert np.allclose(grown[1, 2], 0.25) and np.allclose(grown[0, 0], 1)


def test_apply_paint_multiplies_in_linear_and_keeps_alpha():
    rgba = np.zeros((1, 2, 4), np.float32)
    rgba[0, :, :3] = 0.5
    rgba[0, :, 3] = [1.0, 0.25]
    paint = np.array([[[1, 1, 1], [0.5, 0.5, 0.5]]], np.float32)
    out = vp.apply_paint(rgba, paint, encoded=True)
    assert np.allclose(out[0, 0, :3], 0.5, atol=1e-5)       # white paint leaves the texture alone
    expected = vp.linear_to_srgb(vp.srgb_to_linear(0.5) * 0.5)
    assert np.allclose(out[0, 1, :3], expected, atol=1e-5) and out[0, 1, 3] == 0.25
    linear = vp.apply_paint(rgba, paint, encoded=False)
    assert np.allclose(linear[0, 1, :3], 0.25)
