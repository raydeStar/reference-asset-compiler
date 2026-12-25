"""Pointed teeth: every tooth of the set is found and drawn to a tip, and the gum it stands in stays."""
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/drawn_character"))

import teeth  # noqa: E402

TEETH, ACROSS, HIGH = 14, 8, 12


def jaw(up):
    """An arch of square teeth, 9 mm tall, on a 10 mm gum: one bent sheet with a notch between two teeth."""
    s, h = np.meshgrid(np.linspace(0, 1, TEETH * ACROSS + 1), np.linspace(0, 1, HIGH + 1))
    a = (s - .5) * np.radians(170)
    tooth = np.abs(np.sin(s * TEETH * np.pi)) ** .3                         # 0 between two teeth, about 1 across each
    z = np.where(h < .5, h * 2 * .010, .010 + (h - .5) * 2 * .009 * (.35 + .65 * tooth))
    V = np.stack([.03 * np.sin(a), -.04 * np.cos(a), .9 + z * up], -1).reshape(-1, 3)
    w = TEETH * ACROSS + 1
    T = [(i * w + j, i * w + j + 1, (i + 1) * w + j) for i in range(HIGH) for j in range(w - 1)]
    T += [(i * w + j + 1, (i + 1) * w + j + 1, (i + 1) * w + j) for i in range(HIGH) for j in range(w - 1)]
    return V, np.array(T), h.ravel()


@pytest.mark.parametrize("up", [1, -1])
def test_every_tooth_gets_a_point(up):
    V, T, h = jaw(up)
    P, n = teeth.pointed(V, T, up)
    assert n == TEETH and P.shape == V.shape
    row = np.arange(len(V)).reshape(HIGH + 1, -1)
    middle = row[:, 6 * ACROSS:7 * ACROSS + 1]                              # one of the front teeth
    width = lambda Q, k: np.linalg.norm(Q[middle[k, 1], :2] - Q[middle[k, -2], :2])  # noqa: E731
    assert width(P, -1) < .25 * width(V, -1)                                # a tip
    assert width(P, HIGH // 2) > .5 * width(V, HIGH // 2)                   # on a foot nearly as wide as before
    reach = ((P - V)[:, 2] * up)[middle[-1, ACROSS // 2]]
    assert 0 < reach < .005                                                 # longer, but not through the other lip


@pytest.mark.parametrize("up", [1, -1])
def test_the_gum_stays(up):
    V, T, h = jaw(up)
    P, _ = teeth.pointed(V, T, up)
    assert np.allclose(P[h < .25], V[h < .25])
