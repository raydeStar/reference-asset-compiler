"""A nose in its own colour wears it to the cheek; the bridge, the cheek and the nostrils stay as drawn."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
for needed in ("scipy", "cv2", "numba"):                  # the paint step needs them; CI has no use for numba
    pytest.importorskip(needed)
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/drawn_character"))

import paint  # noqa: E402

PINK, GREEN, DARK = np.float32([.80, .47, .36]), np.float32([.72, .75, .35]), np.float32([.20, .11, .08])


def test_the_drawn_nose_is_carried_to_the_edge_of_the_ball():
    painter = next(c for c in vars(paint).values() if isinstance(c, type) and hasattr(c, "whole_nose"))
    r, n = .03, 90
    down = np.linspace(0, np.pi / 2, 31)                  # half a ball standing on a flat face, ring by ring
    rho = np.r_[r * np.sin(down[1:]), np.linspace(r, .13, 40)[1:]]
    deep = np.r_[-r * np.cos(down[1:]), np.zeros(39)]
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    V = np.concatenate([[[0, -r, 0]], np.stack([np.outer(rho, np.cos(a)), np.repeat(deep[:, None], n, 1), np.outer(rho, np.sin(a))], -1).reshape(-1, 3)])
    k, j = np.meshgrid(np.arange(len(rho) - 1), np.arange(n), indexing="ij")
    at = lambda k, j: 1 + k * n + j % n  # noqa: E731
    p, q, s, t = (x.ravel() for x in (at(k, j), at(k, j + 1), at(k + 1, j), at(k + 1, j + 1)))
    T = np.concatenate([np.c_[np.zeros(n, int), at(0, np.arange(n) + 1), at(0, np.arange(n))], np.c_[p, q, s], np.c_[q, t, s]])[:, ::-1]
    tri = np.random.default_rng(0).integers(len(T), size=60000)
    b = np.random.default_rng(1).dirichlet([1, 1, 1], len(tri))
    P = np.einsum("nk,nkj->nj", b, V[T[tri]])
    from_middle = np.hypot(P[:, 0], P[:, 2])
    drawn = from_middle < .8 * r                          # the drawing's nose is a fifth smaller
    hole = np.hypot(P[:, 0] - .012, P[:, 2] + .012) < .003
    col = np.where(drawn[:, None], PINK, GREEN)
    col[hole] = DARK
    own, skin = (paint.lab(c[None, None])[0, 0, 1:] for c in (PINK, GREEN))
    me = SimpleNamespace(nose=SimpleNamespace(colour=own, skin=skin, r=.8 * r, box=[-.8 * r, .8 * r, .8 * r, -.8 * r]),
                         low={"Skin_V": V, "Skin_T": T})
    me.nose_ball = lambda: painter.nose_ball(me)
    new = col.copy()
    painter.whole_nose(me, P, new, np.ones(len(P)))
    side = (from_middle > .82 * r) & (P[:, 1] < -.2 * r)
    assert side.sum() > 200 and np.abs(new[side] - PINK).max() < .03
    cheek = from_middle > 1.06 * r
    assert np.allclose(new[cheek], col[cheek]) and np.allclose(new[hole], col[hole])
    plain = col.copy()
    painter.whole_nose(SimpleNamespace(), P, plain, np.ones(len(P)))
    assert np.array_equal(plain, col)                     # a nose of the skin's own colour is left alone
