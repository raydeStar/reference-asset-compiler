"""Lids for a cartoon's eyes. A person's blink borrows skin from between the eye and the brow; a big drawn eye under a low brow has
none to lend, and the strip that is there smears over the whole ball. So these eyes get what an animator would build: an upper and a
lower shell that wait behind the skin round the eye and slide over the ball to meet. Plain numpy."""
import numpy as np

BIG = .28                       # an eye taller than this share of the distance between the two is a cartoon's; a person's is about .17
ROOM = .0026                    # how far the skin round such an eye stands off the ball, so that a lid fits between
MEET = .64                      # how far down the opening the two meet: a big eye closed by its upper lid alone would cut through its ball
COLS, ROWS = 36, 12
ASIDE = 1.                      # metres above the head where shut lids wait to be unwrapped and painted


def is_big(eyes):
    """`eyes`: the outlines of the two drawn eyes, (n, 2) each."""
    a, b = (np.asarray(e, float) for e in eyes)
    mid = [(e.min(0) + e.max(0)) / 2 for e in (a, b)]
    return max(np.ptp(a[:, 1]), np.ptp(b[:, 1])) > BIG * np.linalg.norm(mid[0] - mid[1])


def _unit(v):
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _turn(a, b, t):
    """Along the great circle from a to b; t may run past 1. Where the two are one, there they stay."""
    w = np.arccos(np.clip((a * b).sum(-1, keepdims=True), -1, 1))
    s = np.sin(w)
    out = np.where(s > 1e-6, (np.sin((1 - t) * w) * a + np.sin(t * w) * b) / np.maximum(s, 1e-9), a)
    return _unit(out)


def _along(line, t):
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    return np.stack([np.interp(t, s / s[-1], line[:, k]) for k in range(3)], -1)


def clear_of_ball(A, B, C, r, top, hide, spare=.0003):
    """An expression moves points in a straight line, and a straight line between two places on a ball runs through it.
    The shut lid stands off far enough that the way there does not, from where it comes out from under the skin: `hide` from `top`."""
    a, v = A - C, _unit(B - C)
    far = np.linalg.norm(B - C, axis=-1, keepdims=True)
    t = np.linspace(.05, .95, 19).reshape(-1, *[1] * A.ndim)
    for _ in range(80):
        X = (1 - t) * a + t * far * v
        d = np.linalg.norm(X, axis=-1, keepdims=True)
        out = (X * top).sum(-1, keepdims=True) < d * np.cos(hide)
        low = np.where(out, d, np.inf).min(0) < r + spare
        if not low.any():
            break
        far = far + .0002 * low
    return C + far * v


def under(X, C, r, V, T, spare=.0006):
    """Points of a lid pulled in until the skin (V, T) covers them, seen from the middle of the ball, but never into the ball."""
    d = X - C
    f = np.linalg.norm(d, axis=1)
    a, e1, e2 = V[T[:, 0]] - C, V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]]
    far = np.empty(len(X))
    for i, u in enumerate(d / f[:, None]):
        p = np.cross(u, e2)
        det = (p * e1).sum(1)
        det = np.where(np.abs(det) < 1e-14, 1e-14, det)
        q = np.cross(-a, e1)
        s, w, t = -(p * a).sum(1) / det, q @ u / det, (q * e2).sum(1) / det
        t = t[(s >= -1e-6) & (w >= -1e-6) & (s + w <= 1 + 1e-6) & (t > .5 * r)]
        far[i] = t.min() if len(t) else np.inf
    return C + d * (np.maximum(np.minimum(f, far - spare), np.minimum(f, r + .0002)) / f)[:, None]


def shell(rim, other, C, r, meet, thick, start, behind=np.radians(-3), hide=np.radians(11)):
    """One lid; open, it shows a hair's breadth all round, a clean edge to the eye. `rim`, `other`: this side of the opening and the one across, corner to corner. -> open, triangles, shut, column of each point"""
    u = np.linspace(0, 1, COLS + 1)
    U, L = (_unit(_along(q, u) - C) for q in (rim, other))
    mid = _unit((U + L).mean(0))
    # away from the middle of the opening, all the way round and past the corners
    out = _unit(U - (U @ mid)[:, None] * mid)
    out = _unit(out - (out * U).sum(1, keepdims=True) * U)
    past = lambda a: np.cos(a) * U + np.sin(a) * out  # noqa: E731
    top, edge, to = past(hide), past(behind), _turn(U, L, meet)
    s = np.linspace(0, 1, ROWS)[:, None, None]
    rest, shut = _turn(top[None], edge[None], s), _turn(top[None], to[None], s)
    span = np.arccos(np.clip((U * L).sum(1), -1, 1))
    full = (np.minimum(span / span.max() * 1.6, 1) ** .7)[None, :, None]
    ease = np.clip(s / .3, 0, 1)
    ease = ease * ease * (3 - 2 * ease)
    a = r + start * np.clip(s / .5, 0, 1) - .001 * (1 - np.clip(s / .5, 0, 1))
    b = r + start * ease + (thick - start) * ease * full - .001 * (1 - ease)
    A, B = C + rest * a, C + shut * b
    B = clear_of_ball(A, B, C, r, top, hide)
    # the edge turns in, so that a lid half way down is no sheet of paper
    A, B = np.concatenate([A, C + rest[-1:] * (r + .0003)]), np.concatenate([B, C + shut[-1:] * (r + .0003)])
    n, m = A.shape[:2]
    i = np.arange((n - 1) * m).reshape(n - 1, m)[:, :-1].ravel()
    T = np.concatenate([np.c_[i, i + 1, i + m], np.c_[i + 1, i + m + 1, i + m]])
    X = B[:-1].reshape(-1, 3)
    t = T[: (n - 2) * (m - 1)]
    if (np.cross(X[t[:, 1]] - X[t[:, 0]], X[t[:, 2]] - X[t[:, 0]]) * (X[t[:, 0]] - C)).sum() < 0:
        T = T[:, ::-1]
    return A.reshape(-1, 3), T, B.reshape(-1, 3), np.tile(np.arange(m), n)


def lids(upper, lower, C, r):
    """Both lids of one eye: [(points when open, triangles, points when shut, share along the rim), ...], the upper one first."""
    u = np.linspace(0, 1, COLS + 1)
    out = []
    for rim, other, meet, thick, start in ((upper, lower, MEET + .02, .0050, .0018), (lower, upper, 1 - MEET, .0034, .0013)):
        A, T, B, k = shell(rim, other, C, r, meet, thick, start)
        out.append((A, T, B, u[k]))
    return out


def follow(A, C, share, line, moved):
    """How open lids go along when an expression moves the skin's rim `line` by `moved`: over the ball, never into it."""
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(line, axis=0), axis=1))]
    d = np.stack([np.interp(share, s / s[-1], moved[:, k]) for k in range(3)], -1)
    far = np.linalg.norm(A - C, axis=1, keepdims=True)
    return C + _unit(A + d - C) * far - A
