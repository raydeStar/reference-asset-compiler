"""Skin propped off the scan is laid down on it, and a cartoon's expressions are as large as its features."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("cv2")
pytest.importorskip("numba")                              # these steps need it; CI has no use for it
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/drawn_character"))

import face  # noqa: E402
import lips  # noqa: E402
from common import averaging, graph  # noqa: E402
from scipy.spatial import cKDTree  # noqa: E402


def sheet(n=41, wide=.1):
    x, z = np.meshgrid(np.linspace(-wide / 2, wide / 2, n), np.linspace(-wide / 2, wide / 2, n))
    P = np.c_[x.ravel(), 0 * x.ravel(), z.ravel()]
    i = np.arange(n * n).reshape(n, n)
    a, b, c, d = (q.ravel() for q in (i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]))
    return P, np.concatenate([np.c_[a, b, c], np.c_[b, d, c]])


def settle(loose_at):
    P, F = sheet()
    M = averaging(graph(F, len(P)))
    S, _ = sheet(161)
    Sn = np.tile([0., -1, 0], (len(S), 1))
    ridge = P.copy()
    ridge[:, 1] = -.006 * np.exp(-(P[:, 2] / .006) ** 2)            # a crease of 6 mm across the cheek
    loose = loose_at(P)
    return P, ridge, face.Fit.lay_down(SimpleNamespace(), ridge, M, np.ones(len(P), bool), loose, cKDTree(S), S, Sn)


def test_a_ridge_beside_the_nose_is_laid_on_the_scan():
    P, ridge, out = settle(lambda P: np.ones(len(P)))
    assert np.abs(ridge[:, 1]).max() > .0055 and np.abs(out[:, 1]).max() < .0005
    far = np.abs(P[:, 2]) > .035
    assert np.allclose(out[far], ridge[far], atol=1e-6)             # the rest of the cheek stays


def test_the_lips_keep_their_own_shape():
    P, ridge, out = settle(lambda P: np.clip((P[:, 0] + .03) / .02, 0, 1))
    lip = P[:, 0] < -.035
    assert np.allclose(out[lip], ridge[lip], atol=1.5e-4)
    assert np.abs(out[P[:, 0] > .01, 1]).max() < .0005


def features(eye, mouth):
    """A sheet of skin with two eyeballs; the character's eyes and mouth so many times a person's."""
    P, F = sheet()
    d = np.random.default_rng(0).normal(size=(200, 3))
    ball = d / np.linalg.norm(d, axis=1, keepdims=True) * .012
    n = len(P)
    B = np.concatenate([P, ball + [.03, 0, .02], ball + [-.03, 0, .02]])
    ring = np.flatnonzero((np.abs(P[:, 2]) < 1e-9) & (np.abs(P[:, 0]) < .0251))
    names = ['outer_brow_raiser_l', 'lip_corner_depressor_l', 'cheek_puff_l', 'lip_corner_puller_l']
    D = np.zeros((4, len(B), 3))
    D[:, :n, 2] = .004 * np.exp(-((P[:, 0] - .02) ** 2 + P[:, 2] ** 2) / .0002)
    half = np.ptp(P[ring, 0]) * mouth / 2
    me = SimpleNamespace(names=names, B=B, D=D, G={'eyes': np.arange(n, len(B))}, rows=[ring] * (lips.MEET + 1), marks={'mouth': np.array([[-half, 0], [half, 0]])},
                         eyes={s: (np.zeros(3), .012 * eye) for s in 'rl'}, inset=lambda *k: np.arange(len(B)) < n, c=SimpleNamespace(head_metres=lambda p: p))
    M = averaging(graph(F, len(B)))
    return D, face.Fit.as_large_as_the_features(me, D, M, np.ones(len(B)))


def test_big_eyes_and_a_wide_mouth_get_big_expressions():
    D, out = features(eye=2.5, mouth=2.)
    top = lambda X: np.linalg.norm(X, axis=1).max()  # noqa: E731
    assert top(out[0]) == pytest.approx(2 * top(D[0]), rel=.05)      # brows by the eyes
    assert top(out[1]) == pytest.approx(2 * top(D[1]), rel=.05)      # a frown by the mouth
    assert np.allclose(out[3], 1.4 * D[3])                          # a smile was held back in the fit
    assert np.allclose(D[0], features(1, 1)[0][0])                  # and nothing is changed in place


def test_a_persons_expressions_stay():
    D, out = features(eye=1., mouth=1.)
    assert np.allclose(out[[0, 1, 3]], D[[0, 1, 3]])


def drawn(wide, grin):
    """A flat face with a mouth `wide` from corner to corner, its corners `grin` higher than its middle, seen from the front."""
    P, F = sheet(121, .3)
    x = np.linspace(-wide / 2, wide / 2, 21)
    mouth = np.c_[x, grin * (2 * x / wide) ** 2]
    on = np.flatnonzero(np.hypot(*(P[:, [0, 2]] - mouth[np.abs(P[:, 0, None] - mouth[:, 0]).argmin(1)]).T) < .002)
    names = ["lip_corner_depressor_l", "lip_corner_depressor_r", "lip_pucker_l", "lip_pucker_r", "jaw_drop"]
    B = P * .05 / wide                                            # a person's mouth is 5 cm wide
    me = SimpleNamespace(names=names, B=B, V=P, Z=np.full((1024, 1024), .01), rims={"mouth": on}, rows=[on] * (lips.MEET + 1),
                         marks={"mouth": mouth}, eyes={s: (np.array([x, 0, .12]), .012) for s, x in (("r", -.05), ("l", .05))},
                         G={"eyes": np.arange(len(P))}, view=SimpleNamespace(pixels=lambda X: np.full((len(X), 2), 5.)),
                         inset=lambda *k: np.ones(len(P), bool), c=SimpleNamespace(f=lambda p: p, head_metres=lambda p: p))
    return me, P, mouth


@pytest.fixture(autouse=True)
def no_pictures(monkeypatch):
    monkeypatch.setattr(face.cv2, "imread", lambda *k: np.ones((64, 64), np.uint8))


def test_a_frown_takes_a_drawn_grin_out_and_lifts_no_lid():
    me, P, mouth = drawn(.14, .03)
    D = np.zeros((5, len(P), 3))
    out = face.Fit.against_the_drawing(me, P, D)
    corner, middle = (np.hypot(*(P[:, [0, 2]] - at).T).argmin() for at in (mouth[-1], mouth[10]))
    frown = out[0] + out[1]
    assert P[corner, 2] + frown[corner, 2] < P[middle, 2] + frown[middle, 2]        # the corners end below the middle
    pucker = out[2] + out[3]
    assert P[corner, 0] + pucker[corner, 0] < .7 * P[corner, 0]
    lids = np.min([np.linalg.norm(P - C, axis=1) for C, _ in me.eyes.values()], 0) < .0125
    assert np.allclose(frown[lids], 0) and np.allclose(out[4], 0)
    assert np.abs(out[0][P[:, 0] < -.04]).max() < 1e-9                              # one side at a time


def test_a_persons_mouth_is_not_bent():
    me, P, _ = drawn(.05, .003)
    D = np.random.default_rng(0).normal(size=(5, len(P), 3)) * .001
    assert np.array_equal(face.Fit.against_the_drawing(me, P, D), D)
