"""A tusk as it was drawn. Cut out of the scan it is a pebble with a flat tip and a ragged foot; so the drawing gives its foot,
its tip, where it is widest and how straight its sides run, and one clean tooth is made of that, its root sunk into the lip.

Metres, x across, z up, the face looks to -y."""
import numpy as np

ROUND, UP, DOWN, ROOT = 40, 30, 12, 7


def outline(Q, dot):
    """The drawn tooth (its points as x, z, each `dot` metres square) in few numbers. The end nearer the widest place is the foot."""
    Q = np.asarray(Q, float)
    c = Q.mean(0)
    w, v = np.linalg.eigh(np.cov((Q - c).T))
    long = v[:, 1] * np.sign(v[1, 1] or 1)
    lean = np.clip((w[1] / max(w[0], 1e-12) - 1) / .5, 0, 1)                # nearly round: which way it points says nothing
    long = lean * long + (1 - lean) * np.array([0, 1.])
    long /= np.linalg.norm(long)
    h, s = (Q - c) @ long, (Q - c) @ [long[1], -long[0]]
    at = np.linspace(h.min() - dot / 2, h.max() + dot / 2, 25)
    k = np.clip(np.digitize(h, at) - 1, 0, 23)
    n = np.bincount(k, minlength=24)
    wide = n * dot ** 2 / (at[1] - at[0])
    wide = np.convolve(np.pad(wide, 2, 'edge'), [.1, .2, .4, .2, .1], 'valid')
    mid = np.bincount(k, s, minlength=24) / np.maximum(n, 1)
    hs = (at[1:] + at[:-1]) / 2
    side = np.polyfit(hs, mid, 1, w=np.sqrt(n))
    top, across = hs[wide > .93 * wide.max()].mean(), np.array([long[1], -long[0]])
    if top - at[0] > at[-1] - top:                                         # it hangs: foot above, tip below
        long, hs, at, side, top, wide = -long, -hs[::-1], -at[::-1], side * [-1, 1], -top, wide[::-1]
    foot, tip, half = at[0], at[-1] + .10 * (at[-1] - at[0]), wide.max() / 2
    u = np.clip((hs - top) / (tip - top), 0, 1)
    ps = np.linspace(1.1, 1.45, 15)                                        # drawn small, any tip looks blunter than it was meant
    fit = [np.abs(half * taper(u, p) - wide / 2)[u > 0].sum() for p in ps]
    return {'at': c, 'long': long, 'across': across, 'foot': foot, 'tip': tip, 'widest': top, 'half': half, 'side': side, 'sharp': ps[int(np.argmin(fit))]}


def taper(u, p):
    """From the widest place (0) to the tip (1): straight sides to a small round tip, never a blunt end."""
    return (1 - u ** p) ** .6


def build(o, surface, bend=.10):
    """The tooth as a closed skin: V, T, and its foot and tip. `surface(xz)` says how far forward (y) the face is there."""
    foot, tip, top, W = o['foot'], o['tip'], o['widest'], o['half']
    on = lambda h: o['at'] + np.outer(h, o['long']) + np.outer(np.polyval(o['side'], h), o['across'])  # noqa: E731
    lay = lambda h, x: np.stack([h, x, 0 * h + 1], -1)  # noqa: E731    # the slope the face has there, up and across
    h, x = (q.ravel() for q in np.meshgrid(np.linspace(foot - .3 * W, tip, 24), np.linspace(-1.2 * W, 1.2 * W, 13)))
    y = surface(on(h) + np.outer(x, o['across']))
    good = np.isfinite(y)
    if good.sum() < 40:
        return None
    face = np.linalg.lstsq(lay(h, x)[good], y[good], rcond=None)[0]
    face[2] -= np.clip(np.percentile(lay(h, x)[good] @ face - y[good], 75), 0, .4 * W)       # before the lips' bulge, not in it
    front, back = .8 * W, .55 * W
    u = 1 - (1 - np.linspace(0, 1, UP)) ** 1.6                             # close rows at the tip
    v = np.linspace(1, 0, DOWN, endpoint=False)
    r = np.linspace(1, 0, ROOT, endpoint=False)                            # the root goes on past the foot, deep into the lip
    h = np.r_[foot - .35 * W * r, top + (foot - top) * v, top + (tip - top) * u]
    a = np.r_[W * (.65 - .25 * r), W * (1 - .35 * v ** 2), W * taper(u, o['sharp'])]
    sunk = np.r_[1 + 1.6 * r, 1 - np.sqrt(1 - v ** 2), 0 * u]              # it dives in along a round line, no edge anywhere
    lift = np.r_[0 * r, 0 * v, .7 * back * (u * u * (3 - 2 * u))]          # and higher up it stands clear of the other lip
    lean = np.r_[0 * r, 0 * v, bend * (tip - foot) * u ** 2]               # and leans out a little, as tusks do
    C, c = on(h), np.linspace(0, 2 * np.pi, ROUND, endpoint=False)
    V = []
    for i in range(len(h)):
        x = a[i] * np.cos(c)
        out = np.where(np.sin(c) > 0, front, back) * a[i] / W * np.sin(c)
        q = C[i] + np.outer(x, o['across'])
        V.append(np.c_[q[:, 0], lay(0 * x + h[i], x) @ face + sunk[i] * front - lift[i] - lean[i] - out, q[:, 1]])
    ends = np.array([V[0].mean(0), V[-1].mean(0)])
    rows = len(V) - 1                                                      # the last row has no width: it is the tip
    V = np.concatenate([*V[:-1], ends])
    i, j = np.meshgrid(np.arange(rows - 1), np.arange(ROUND), indexing='ij')
    p, q = (i * ROUND + j).ravel(), (i * ROUND + (j + 1) % ROUND).ravel()
    T = np.concatenate([np.c_[p, q, p + ROUND], np.c_[q, q + ROUND, p + ROUND]])
    j, k = np.arange(ROUND), (np.arange(ROUND) + 1) % ROUND
    T = np.concatenate([T, np.c_[k, j, 0 * j + len(V) - 2], np.c_[j + (rows - 1) * ROUND, k + (rows - 1) * ROUND, 0 * j + len(V) - 1]])
    x = V[T]
    if np.einsum('ij,ij->', x[:, 0], np.cross(x[:, 1], x[:, 2])) < 0:       # outside out, whichever way it points
        T = T[:, ::-1]
    ends = on(np.array([foot, tip]))
    return V, T, np.c_[ends[:, 0], lay(np.array([foot, tip]), np.zeros(2)) @ face, ends[:, 1]]
