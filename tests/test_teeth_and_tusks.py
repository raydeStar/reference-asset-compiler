"""A drawn tusk made into one clean tooth, back teeth kept inside the cheeks, and a smile that dies away before the seam."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")
pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/drawn_character"))

import tusk  # noqa: E402

DOT = .0005


def drawn(hang=False):
    """White dots of a teardrop 20 mm high and 13 mm wide, its widest place 7 mm over its foot."""
    x, z = (q.ravel() for q in np.meshgrid(np.arange(-.01, .01, DOT), np.arange(0, .021, DOT)))
    half = np.where(z < .007, .0065 * np.sqrt(np.clip(1 - ((.007 - z) / .007) ** 2, 0, 1)), .0065 * np.clip(1 - (np.maximum(z - .007, 0) / .013) ** 1.3, 0, 1) ** .6)
    ok = (np.abs(x) < half) & (z < .02)
    return np.c_[x[ok] + .05, .9 - z[ok] if hang else .9 + z[ok]]


def made(hang=False):
    o = tusk.outline(drawn(hang), DOT)
    return o, tusk.build(o, lambda xz: np.full(len(xz), -.1))


@pytest.mark.parametrize('hang', [False, True])
def test_the_foot_and_the_tip_are_read_from_the_drawing(hang):
    o, (V, T, ends) = made(hang)
    way = -1 if hang else 1
    assert o['long'][1] * way > .95
    assert abs(ends[0][2] - .9) < .0015                                     # the foot where it was drawn
    assert .019 < (ends[1][2] - ends[0][2]) * way < .024                    # and as long as drawn, or a little longer
    assert abs(2 * o['half'] - .013) < .0015


def test_the_tooth_is_closed_and_comes_to_a_point():
    o, (V, T, ends) = made()
    e = np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1)
    assert (np.unique(e, axis=0, return_counts=True)[1] == 2).all()
    x = V[T]
    assert np.einsum('ij,ij->', x[:, 0], np.cross(x[:, 1], x[:, 2])) > 0     # its outside is outside
    top = V[:, 2].max()
    wide = [np.ptp(V[np.abs(V[:, 2] - h) < .0008, 0]) for h in (top - .001, top - .006, top - .012)]
    assert wide[0] < .5 * wide[2] and wide[0] < wide[1] < wide[2]


def test_its_root_goes_into_the_lip_and_its_front_has_no_edge():
    _, (V, T, ends) = made()
    foot = ends[0][2]
    assert V[V[:, 2] < foot - .001, 1].min() > -.1                          # below the drawn foot nothing stands out of the face
    assert V[np.abs(V[:, 2] - foot - .008) < .001, 1].min() < -.104          # and over it the tooth does
    front = V[:-2].reshape(-1, tusk.ROUND, 3)[:, tusk.ROUND // 4]             # straight down its front
    front = front[(front[:, 2] > foot + .001) & (front[:, 2] < .915)]
    step = np.diff(front, axis=0)
    turn = np.degrees(np.abs(np.diff(np.unwrap(np.arctan2(step[:, 1], step[:, 2])))))
    assert len(turn) > 15 and turn.max() < 20                                # one round line, no crease across it


def test_a_tusk_is_ivory_and_darker_at_its_root():
    pytest.importorskip('numba')                          # this step needs it; CI has no use for it
    import paint
    ends = np.array([[[0, 0, 0], [0, 0, .02]], [[.1, 0, 0], [.1, 0, .02]]])
    P = np.array([[0, 0, .001], [0, 0, .010], [0, 0, .019], [.1, 0, .001], [.1, 0, .019]])
    c = paint.ivory(P, ends, np.array([.9, .85, .75]))
    assert (c[0] < c[1]).all() and (c[1] <= c[2]).all()
    assert np.allclose(c[0], c[3]) and np.allclose(c[2], c[4])
    assert c[0, 2] / c[0, 0] < c[2, 2] / c[2, 0]                            # and warmer there


def cheek_and_teeth(room):
    """Half a tube of cheek and an arch of teeth in it; `room` between the two at the sides, in metres. The front has plenty."""
    a, z = np.meshgrid(np.linspace(-np.pi / 2, np.pi / 2, 61), np.linspace(-.03, .03, 21))
    skin = np.c_[(.04 * np.sin(a)).ravel(), (-.05 * np.cos(a)).ravel(), z.ravel()]
    i = np.arange(61 * 21).reshape(21, 61)
    p, q, r, s = (x.ravel() for x in (i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]))
    F = np.concatenate([np.c_[p, q, r], np.c_[q, s, r]])
    b, h = np.meshgrid(np.linspace(-np.pi / 2, np.pi / 2, 41), [-.004, .004])
    teeth = np.c_[((.04 - room) * np.sin(b)).ravel(), (-.035 * np.cos(b)).ravel(), h.ravel()]
    P = np.concatenate([skin, teeth, [[0, -.02, 0]]])
    n = len(skin)
    G = {'upper_teeth_and_gums': np.arange(n, n + 41), 'lower_teeth_and_gums': np.arange(n + 41, n + 82), 'tongue': np.array([n + 82])}
    marks = {'skin': np.arange(n), 'eye_sockets': [], 'mouth_sock': [], 'upper_lip': [], 'lower_lip': []}

    def inset(*names):
        m = np.zeros(len(P), bool)
        for k in names:
            m[np.asarray(marks[k], int)] = True
        return m
    N = np.c_[skin[:, 0] / .04 ** 2, skin[:, 1] / .05 ** 2, 0 * skin[:, 0]]
    N /= np.linalg.norm(N, axis=1, keepdims=True)
    D = np.zeros((3, len(P), 3))
    D[1, :n, 0] = -.004 * np.sign(skin[:, 0]) * (np.abs(skin[:, 0]) > .02)     # cheeks drawn in
    me = SimpleNamespace(G=G, F=F, names=['still', 'cheek_suck', 'jaw_drop'], V=skin, N=N, inset=inset, near_face=lambda X: np.ones(len(X), bool))
    return me, P, D


def test_back_teeth_stay_inside_the_cheeks_in_every_expression():
    pytest.importorskip('numba')                          # this step needs it; CI has no use for it
    import face
    me, P, D = cheek_and_teeth(room=.003)
    Q, E = face.Fit.teeth_in_cheeks(me, P.copy(), D)
    t = me.G['upper_teeth_and_gums']
    assert np.abs(P[t, 0]).max() > .036 and np.abs(Q[t, 0]).max() < .036      # the cheek comes in to 36 mm
    front = np.abs(P[t, 0]) < .008
    assert np.abs(Q[t] - P[t])[front].max() < .0012                          # and the front teeth stay
    assert np.array_equal(Q[me.inset('skin')], P[me.inset('skin')])


def test_teeth_with_room_enough_are_left_alone():
    pytest.importorskip('numba')                          # this step needs it; CI has no use for it
    import face
    me, P, D = cheek_and_teeth(room=.014)
    Q, E = face.Fit.teeth_in_cheeks(me, P.copy(), D)
    assert np.abs(Q - P).max() < 1e-9 and np.abs(E - D).max() < 1e-9


def test_a_smile_dies_away_at_the_side_but_a_jaw_does_not():
    pytest.importorskip('numba')                          # this step needs it; CI has no use for it
    import face
    me, P, D = cheek_and_teeth(room=.014)
    n = int(me.inset('skin').sum())
    me.names, me.G['mouth_sock'] = ['smile', 'cheek_suck', 'jaw_drop'], np.array([n])
    inset = me.inset
    me.inset = lambda *k: inset(*k) & (np.arange(len(P)) != n)
    keep = (np.abs(P[me.F][:, :, 0]) < .0395).all(1)
    side = np.flatnonzero((np.abs(np.abs(P[:, 0]) - .039) < .001) & me.inset('skin') & (np.abs(P[:, 2]) < .02))
    me.border = np.r_[side[P[side, 0] < 0], side[P[side, 0] > 0][::-1]]
    D = np.zeros((3, len(P), 3)) + [0, 0, .004]
    out = face.Fit.fade_to_the_side(me, P, D, keep)
    middle = np.abs(P[:n, 0]) < .01
    assert np.allclose(out[0, :n][middle], D[0, :n][middle])
    assert np.abs(out[0, me.border, 2]).max() < .002
    assert np.allclose(out[2], D[2])
