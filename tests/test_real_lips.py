"""A drawn mouth line turned into two lips, and a face bent onto a wide smile without folding over."""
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
import face_marks  # noqa: E402
import lips  # noqa: E402
import materials  # noqa: E402
import paint  # noqa: E402

AROUND, RINGS = 48, 9


def mouth():
    """A flat mouth of closed rows like GNM's: two rows of lining behind, the touching row, and the lips and skin round it."""
    a = np.linspace(0, 2 * np.pi, AROUND, endpoint=False)
    out, deep = [], [.011, .007, .003, .001, 0, 0, 0, 0, 0]
    for k in range(RINGS):
        gap = .0002 + .0011 * max(k - 2, 0) if k >= 2 else .0004
        wide = .025 + .0011 * max(k - 2, 0)
        out.append(np.c_[-wide * np.cos(a), np.full(AROUND, deep[k]), gap * np.sin(a)])
    F = []
    for k in range(RINGS - 1):
        for i in range(AROUND):
            p, q, r, s = k * AROUND + i, k * AROUND + (i + 1) % AROUND, (k + 1) * AROUND + i, (k + 1) * AROUND + (i + 1) % AROUND
            F += [(p, r, q), (q, r, s)]
    return np.concatenate(out), np.array(F), [np.arange(AROUND) + k * AROUND for k in range(RINGS)]


def laid(radius=.004):
    X, F, loops = mouth()
    loops = loops[:7]
    ups = [X[q, 2] >= 0 for q in loops]
    x = np.linspace(-.08, .08, 120)
    line = np.c_[x, 3 * x ** 2 + .9]                                        # a wide smile
    P = lips.lay(X, X, loops, ups, line, lambda xz: np.zeros(len(xz)), radius)
    return P, line, loops, ups, F, X


def test_the_row_where_the_lips_touch_lies_on_the_drawn_line():
    P, line, loops, *_ = laid()
    q = loops[lips.MEET]
    t = lips.nearest(line, P[q][:, [0, 2]])
    middle = (t[1] > .15) & (t[1] < .85)
    assert middle.sum() > 20 and t[2][middle].max() < .0005


def test_the_lips_climb_off_the_line_and_the_lining_lies_behind():
    P, line, loops, ups, *_ = laid()
    off, deep = [], []
    for q in loops:
        _, t, d = lips.nearest(line, P[q][:, [0, 2]])
        m = (t > .3) & (t < .7)
        off.append(d[m].mean())
        deep.append(P[q][m, 1].mean())
    assert all(a < b for a, b in zip(off[2:], off[3:]))                      # every row further out than the last
    assert deep[0] > deep[1] > deep[2] > deep[4]                             # forwards is negative
    q = loops[5]
    high = np.interp(P[q, 0], *line.T)
    m = np.abs(P[q, 0]) < .05
    assert (P[q, 2] > high)[m & ups[5]].all() and (P[q, 2] < high)[m & ~ups[5]].all()


def test_the_rows_are_found_from_the_lining_outwards():
    X, F, loops = mouth()
    lining = np.zeros(len(X), bool)
    lining[loops[0]] = lining[loops[1]] = True
    F = np.concatenate([F, [(AROUND, AROUND + 1, AROUND + 2)]])
    got = lips.rows(F, lining, face.chain, upto=3)
    for q, want in zip(got, loops[1:]):
        assert set(q) == set(want)


def test_a_drawn_dimple_is_not_mouth():
    x = np.linspace(0, 280, 281)
    line = np.c_[x, 60 - .003 * (x - 140) ** 2]
    end = line[-1] + np.c_[np.linspace(.2, 3, 12), np.linspace(1, 14, 12)]   # a tick down across the end of the smile
    cut = face_marks.without_ticks(np.concatenate([line, end]))
    assert abs(cut[-1, 0] - 280) < 8 and cut[-1, 1] < line[-1, 1] + 3
    same = face_marks.without_ticks(line)
    assert len(same) == len(line)


def sheet(n=30):
    x, y = np.meshgrid(np.linspace(-1, 1, n), np.linspace(-1, 1, n))
    i = np.arange(n * n).reshape(n, n)
    a, b, c, d = (q.ravel() for q in (i[:-1, :-1], i[:-1, 1:], i[1:, :-1], i[1:, 1:]))
    return np.c_[x.ravel(), 0 * x.ravel(), y.ravel()], np.concatenate([np.c_[a, b, c], np.c_[b, d, c]])


def turned(P, Q, T):
    n = [np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]) for X in (P, Q)]
    return int(((n[0] * n[1]).sum(1) <= 0).sum())


def test_many_small_bends_fold_nothing_over():
    """Two rows pushed hard against each other, as the cheek between a big eye and a wide smile is."""
    X, T = sheet()
    x = np.linspace(-.8, .8, 9)
    hold = np.array([(a, d, b) for d in (0, .5) for a in (-1.5, 1.5) for b in (-1.5, 1.5)])
    src = np.concatenate([np.c_[x, 0 * x, 0 * x + .25], np.c_[x, 0 * x, 0 * x - .25], hold])
    dst = src.copy()
    dst[:9, 2] = .9 * x ** 2 + .02
    dst[9:18, 2] = .9 * x ** 2 - .02
    once, _ = face.in_steps(src, dst, X, steps=1)
    P, J = face.in_steps(src, dst, X, steps=20)
    assert turned(X, P, T) < turned(X, once, T) or turned(X, P, T) == 0
    assert np.abs(face.in_steps(src, dst, src, steps=20)[0] - dst).max() < .002
    assert J.shape == (len(X), 3, 3)


def test_a_step_that_would_fold_the_skin_is_held_back():
    X, T = sheet(12)
    go = np.zeros_like(X)
    go[70] = (.6, 0, .6)                                                    # one point pushed far over its neighbours
    assert turned(X, X + go, T) > 0
    P = face.no_folds(X, go, T)
    assert turned(X, P, T) == 0
    calm = np.zeros_like(X) + [0, .1, 0]
    assert np.allclose(face.no_folds(X, calm, T), X + calm)


def test_a_brace_is_no_wider_on_the_shoulder_than_drawn():
    rng = np.random.default_rng(0)
    top = np.c_[rng.uniform(-.2, .2, 6000), rng.uniform(-.04, .04, 6000), np.full(6000, 1.)]
    ahead = np.c_[rng.uniform(-.2, .2, 6000), np.full(6000, -.05), rng.uniform(.93, 1., 6000)]
    P, N = np.concatenate([top, ahead]), np.repeat([[0, 0, 1.], [0, -1., 0]], 6000, 0)
    brace = np.abs(np.abs(P[:, 0]) - .08) < .01
    seen = np.zeros((12000, 2))
    seen[6000:, 0], seen[6000:, 1] = ~brace[6000:], brace[6000:]
    votes = seen.copy()
    votes[:6000, 1] = .5                                                    # the side picture: brace all over the top
    kind = materials.over_the_shoulder(P, N, votes, seen, 1.).argmax(1)
    assert (kind[6000:] == brace[6000:]).all()
    assert (kind[:6000][brace[:6000]] == 1).all()
    wide = np.abs(np.abs(P[:6000, 0]) - .08) > .02
    assert (kind[:6000][wide] == 0).all()


def cloth(kind, wet=()):
    return SimpleNamespace(kind=kind, calm=False, metal=(), wet=np.array(wet, int))


def test_cloth_no_picture_sees_takes_a_soft_mix_of_its_own_garment():
    """A boot's toe: left brown, right light, painted all round; the shirt's orange lies nearer and must not run in."""
    x, z = (q.ravel() for q in np.meshgrid(np.linspace(-.098, .098, 29), np.linspace(-.098, .098, 29)))   # 7 mm apart, as on a body
    P = np.concatenate([np.c_[x, 0 * x, z], np.c_[x, 0 * x + .003, z]])
    N = np.repeat([[0, -1., 0]], len(P), 0)
    kind = np.repeat([0, 1], len(x))
    C = np.where((P[:, :1] < 0), [[.2, .1, .05]], [[.6, .5, .4]]).astype(np.float32)
    C[kind == 1] = (.9, .4, .1)
    hole = (kind == 0) & (np.hypot(P[:, 0], P[:, 2]) < .035)
    out = paint.Painter.nearest(cloth(kind), P, N, C, np.where(hole, 0, 1.), C.copy())
    row = np.flatnonzero(hole & (np.abs(P[:, 2]) < 1e-6))
    row = row[np.argsort(P[row, 0])]
    assert np.abs(np.diff(out[row, 0])).max() < .25                         # no hard edge down the middle, where the two are .4 apart
    assert out[row, 0].max() < .65 and (out[row, 0] - out[row, 2]).max() < .25


def test_the_inside_of_the_mouth_does_not_colour_the_jaw():
    x = np.linspace(-.02, .02, 400)
    P = np.concatenate([np.c_[x, 0 * x, 0 * x], np.c_[x, 0 * x + .002, 0 * x]])
    N = np.repeat([[0, -1., 0]], 800, 0)
    C = np.repeat([[.6, .6, .3], [.1, .02, .02]], 400, 0).astype(np.float32)
    keep = np.ones(800)
    keep[150:250] = 0                                                       # skin no picture sees, a dark lining 2 mm under it
    out = paint.Painter.nearest(cloth(None, np.arange(400, 800)), P, N, C, keep, C.copy())
    assert out[195:205, 0].min() > .55
