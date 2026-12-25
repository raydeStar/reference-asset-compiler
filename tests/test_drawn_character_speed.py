"""The quick ways through the painting give what the plain ones give."""
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts" / "drawn_character")]

for needed in ("cv2", "numba", "scipy", "sklearn"):
    pytest.importorskip(needed)

import materials  # noqa: E402
import paint  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402


@pytest.mark.parametrize("least", [0, 1e-9])
def test_soft_mean_is_the_weighted_mean_of_every_point(least):
    rng = np.random.default_rng(0)
    X, P, C = rng.random((500, 3)) * .1, rng.random((300, 3)) * .1, rng.random((300, 3))
    d2 = ((X[:, None] - P) ** 2).sum(2)
    w = np.exp(-(d2 - (0 if least else d2.min(1, keepdims=True))) / .02 ** 2) + least
    assert np.abs(paint.soft_mean(X, P, C, .02, least) - w @ C / w.sum(1, keepdims=True)).max() < 1e-4
    far = paint.soft_mean(P[:1] + 5, P, C, .001)                 # metres away there is still a colour
    assert np.isfinite(far).all()


def test_a_shared_search_finds_the_same_neighbours():
    rng = np.random.default_rng(1)
    tree, Q = cKDTree(rng.random((5000, 3))), rng.random((25000, 3))
    for k in (1, 4):
        for a, b in zip(paint.shared(tree, Q, k, .1), tree.query(Q, k=k, distance_upper_bound=.1)):
            assert np.array_equal(a, b)


def plain_nearest(P, N, C, keep, tex, kind):
    """`Painter.nearest` for an outfit written out: twelve neighbours for every texel, then the soft mix over them."""
    seen, need = np.flatnonzero(keep >= 1), np.flatnonzero(keep < 1)
    s = np.random.default_rng(0).permutation(seen)
    few = s[:40000]
    key = lambda i: np.c_[P[i], N[i] * .004, kind[i] * 1.]  # noqa: E731
    d, j = cKDTree(key(s)).query(key(need), k=12, distance_upper_bound=.08)
    g = np.where(np.isfinite(d), 1 / (d + 2e-4), 0)
    near = (C[s[np.minimum(j, len(s) - 1)]] * g[..., None]).sum(1) / np.maximum(g.sum(1), 1e-9)[:, None]
    e, j = cKDTree(key(few)).query(key(need), k=60)
    g = 1 / (e + .004) ** 2 * (kind[few[j]] == kind[need][:, None])
    m = np.where(np.isfinite(d[:, 0]), np.clip((d[:, 0] - .004) / .012, 0, 1), 0)[:, None] * (g.sum(1) > 0)[:, None]
    near += m * ((C[few[j]] * g[..., None]).sum(1) / np.maximum(g.sum(1), 1e-9)[:, None] - near)
    t = (np.exp(-(np.minimum(d[:, 0], 1) / .05) ** 2) * np.isfinite(d[:, 0]))[:, None]
    out = tex.copy()
    out[need] = t * near + (1 - t) * tex[need]
    return out


def test_folds_no_picture_saw_are_filled_as_before():
    rng = np.random.default_rng(2)
    P = np.c_[rng.random((20000, 2)) * [.5, .5], np.zeros(20000)]
    N, kind = np.tile([0., 0, 1], (20000, 1)), (P[:, 0] > .25).astype(int)
    C = (.5 + .4 * np.sin(P[:, :1] * [40, 25, 60] + P[:, 1:2] * 30)).astype(np.float32)
    keep = (np.linalg.norm(P[:, :2] - .25, axis=1) > .12).astype(float)      # a hole 24 cm wide: its middle is out of reach
    tex = np.full_like(C, .2)
    me = SimpleNamespace(kind=kind, metal=[], calm=True, wet=[])
    got = paint.Painter.nearest(me, P, N, C, keep, tex)
    assert np.abs(got - plain_nearest(P, N, C, keep, tex, kind)).max() < .003


def test_a_button_is_found_without_searching_the_whole_coat(monkeypatch):
    asked = []

    class View:
        name, image = "left", np.zeros((400, 400, 3))
        metal = np.zeros((100, 100), np.uint8)

        def pixels(self, P):
            return P[:, :2] * 400

    View.metal[50:54, 50:54] = 1

    def look(v, P, N, want, tol):
        asked.append(len(P))
        return None, np.ones(len(P))

    monkeypatch.setattr(materials.cv2, "imread", lambda *a: np.zeros((400, 400), np.uint8))
    y, x = np.mgrid[:200, :200] / 200 + .0025
    sheet = SimpleNamespace(P=np.stack([x.ravel(), y.ravel(), 0 * x.ravel()], 1), N=np.zeros((40000, 3)))
    got = materials.dots(SimpleNamespace(c=SimpleNamespace(f=str), body={"left": View()}, look=look), sheet).reshape(200, 200)
    assert got[103, 103] > .9 and got[:90].max() == 0 and got[115:].max() == 0
    assert asked[0] < 2000
