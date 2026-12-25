import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "drawn_character"))
import lids  # noqa: E402

C, R = np.array([.07, -.09, .98]), .049


def eye(up=30, down=30, wide=40, round_=False):
    """The two sides of an almond (or round) opening on a ball, corner to corner."""
    a = np.radians(np.linspace(-wide, wide, 41))
    k = np.cos(a / np.radians(wide) * np.pi / 2) if not round_ else np.sqrt(np.maximum(1 - (a / np.radians(wide)) ** 2, 0))
    line = lambda e: C + R * np.c_[np.sin(a) * np.cos(e), -np.cos(a) * np.cos(e), np.sin(e)]  # noqa: E731
    return line(np.radians(up) * k), line(-np.radians(down) * k)


def surface(P, T, n=5):
    k = np.array([(a, b, n - a - b) for a in range(n + 1) for b in range(n + 1 - a)]) / n
    return np.einsum("kj,tjd->tkd", k, P[T]).reshape(-1, 3)


def test_a_cartoon_eye_is_told_from_a_persons():
    ring = np.c_[np.cos(np.linspace(0, 6.28, 40)), np.sin(np.linspace(0, 6.28, 40))]
    assert not lids.is_big([ring * [15, 5.5], ring * [15, 5.5] + [63, 0]])
    assert lids.is_big([ring * [56, 48], ring * [54, 48] + [218, 0]])


@pytest.mark.parametrize("round_", [False, True])
@pytest.mark.parametrize("much", [.1, .25, .5, .75, 1])
def test_a_lid_never_sinks_into_its_ball_on_the_way_down(much, round_):
    for A, T, B, _ in lids.lids(*eye(round_=round_), C, R):
        front = (lids.ROWS - 1) * (lids.COLS + 1)                     # without the edge that turns in
        t = T[(T < front).all(1)]
        X = surface(A + much * (B - A), t)
        v = lids._unit(X - C)
        side, tall = np.arctan2(v[:, 0], -v[:, 1]), np.arcsin(v[:, 2])
        q = np.minimum(np.abs(side) / np.radians(40), 1)
        inside = np.radians(30) * (np.sqrt(1 - q ** 2) if round_ else np.cos(q * np.pi / 2))
        seen = np.abs(tall) < inside - 1e-3                          # the rest is behind the skin
        assert not seen.any() or np.linalg.norm(X[seen] - C, axis=1).min() > R


def test_shut_lids_cover_the_opening_and_open_ones_leave_it_free():
    up, low = eye()
    both = lids.lids(up, low, C, R)
    a, b = np.meshgrid(np.linspace(-36, 36, 60), np.linspace(-28, 28, 60))
    a, b = np.radians(a.ravel()), np.radians(b.ravel())
    inside = np.abs(b) < np.radians(30) * np.cos(a / np.radians(40) * np.pi / 2) - .02
    see = np.c_[np.sin(a) * np.cos(b), -np.cos(a) * np.cos(b), np.sin(b)][inside]
    from scipy.spatial import cKDTree
    gap = lambda k: cKDTree(np.concatenate([lids._unit(surface(q[k], q[1]) - C) for q in both])).query(see)[0]  # noqa: E731
    assert gap(2).max() < .03
    open_ = np.abs(b) < np.radians(30) * np.cos(a / np.radians(40) * np.pi / 2) - .12       # they show as a thin rim, no more
    assert gap(0)[open_[inside]].min() > .02


def test_an_open_lid_goes_with_the_skin_over_the_ball():
    up, low = eye()
    A, _, _, share = lids.lids(up, low, C, R)[0]
    d = lids.follow(A, C, share, up, np.tile([0, 0, .006], (len(up), 1)))
    assert np.allclose(np.linalg.norm(A + d - C, axis=1), np.linalg.norm(A - C, axis=1)) and d[:, 2].max() > .004


def test_a_waiting_lid_stays_under_thin_skin():
    a, b = np.meshgrid(np.linspace(-1.2, 1.2, 25), np.linspace(-1.2, 1.2, 25))
    skin = C + (R + .001) * np.c_[(np.sin(a) * np.cos(b)).ravel(), (-np.cos(a) * np.cos(b)).ravel(), np.sin(b).ravel()]
    i = (np.arange(24)[:, None] * 25 + np.arange(24)).ravel()
    T = np.concatenate([np.c_[i, i + 1, i + 25], np.c_[i + 1, i + 26, i + 25]])
    A = lids.lids(*eye(), C, R)[0][0]
    far = np.linalg.norm(lids.under(A, C, R, skin, T) - C, axis=1)
    assert np.linalg.norm(A - C, axis=1).max() > R + .0015 and far.max() < R + .0008
