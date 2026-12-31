"""Round buttons where the sculpt has them, for the setting `buttons`. Used by materials.py; nothing to run by hand.

A drawn button is a few pixels across. Seen by two pictures it is painted twice, and on a surface that turns away it is drawn out
into a smear with its highlight broken. Here every button is one round, domed piece: laid flat on the cloth at its place,
the same size all over, its shine from the light and not painted on. What was painted for it before goes back to cloth.
"""
import cv2
import numpy as np


def lab(rgb):
    return cv2.cvtColor(np.asarray(rgb, np.float32).reshape(1, -1, 3), cv2.COLOR_RGB2LAB)[0]


def rgb(q):
    return cv2.cvtColor(np.asarray(q, np.float32).reshape(1, -1, 3), cv2.COLOR_LAB2RGB)[0].clip(0, 1)


def place(P, N, i, px, d, cos, at, r):
    """(middle, way out, the points round it) of the button a picture shows at `at`: on the nearest cloth among `i` that faces it."""
    i = i[(np.abs(px[i] - at) < 2.5).all(1) & (cos[i] > .08)]
    if not len(i):
        return None
    i = i[d[i] < d[i].min() + .006]
    mid, n = P[i].mean(0), N[i].mean(0)
    box = np.flatnonzero((np.abs(P - mid) < 2.6 * r).all(1))
    close = box[np.linalg.norm(P[box] - mid, axis=1) < 1.2 * r]
    for _ in range(3):
        n = N[close[N[close] @ n > .2]].mean(0)
        n /= np.linalg.norm(n) + 1e-9
    return mid, n, box[N[box] @ n > .2]


def shape(rho, mm):
    """Height in metres over the cloth at `rho` radii from the middle: a dome inside a raised rim."""
    dome = .78 * np.sqrt(np.clip(1 - (rho / .80) ** 2, 0, 1))
    rim = .55 * np.sqrt(np.clip(1 - ((rho - .88) / .12) ** 2, 0, 1))
    return np.maximum(dome, rim) * mm / 1000


def press(P, N, colour, found, r, brass, high=2.2, clean=2.):
    """Lay the buttons on. Returns the colours, how much of each point is button, the height there, and what else was cleaned."""
    out, on, tall, wiped = colour.copy(), np.zeros(len(P), np.float32), np.zeros(len(P), np.float32), np.zeros(len(P), np.float32)
    own = lab(brass)[0]
    spots = []
    for mid, n, near in found:
        q = P[near] - mid
        up = q @ n
        near, q, up = near[np.abs(up) < 1.2 * r], q[np.abs(up) < 1.2 * r], up[np.abs(up) < 1.2 * r]
        spots.append((near, np.linalg.norm(q - up[:, None] * n, axis=1) / r))
    for near, rho in spots:                                        # first all the wiping, or one would wipe its neighbour
        L = lab(out[near])
        ring = (rho > 1.35) & (rho < 2.4)
        if ring.sum() < 20:
            continue
        dark = ring & (np.abs(L[:, 0] - np.median(L[ring, 0])) < 8)
        cloth = np.median(L[dark if dark.sum() > 20 else ring], 0)
        odd = np.clip((np.linalg.norm((L - cloth)[:, 1:], axis=1) - 5) / 5, 0, 1)       # brass is far from any cloth's hue
        w = np.clip((clean - rho) / .15, 0, 1) * np.where(rho < 1.45, 1, odd)
        plain = cloth + np.c_[3 * np.tanh((L[:, 0] - cloth[0]) / 3), np.clip(L[:, 1:] - cloth[1:], -1.5, 1.5)]
        out[near] += (rgb(plain) - out[near]) * w[:, None]
        wiped[near] = np.maximum(wiped[near], w)
    for near, rho in spots:
        cover = np.clip((1 - rho) / .05 + .5, 0, 1)
        line = np.clip(1 - np.abs(rho - 1.04) / .10, 0, 1)          # the dark line the drawing puts round it
        groove = np.clip(1 - np.abs(rho - .78) / .07, 0, 1)
        q = np.tile(own, (len(near), 1))
        q[:, 0] += 5 * np.clip(1 - rho / .7, 0, 1) - 24 * groove
        out[near] = out[near] * (1 - .6 * line * (1 - cover))[:, None]
        out[near] += (rgb(q) - out[near]) * cover[:, None]
        on[near], tall[near] = np.maximum(on[near], cover), np.maximum(tall[near], shape(rho, high))
    return out.astype(np.float32), on, tall, np.maximum(wiped, on)


def drawn_brass(colour, bright, default=(.72, .46, .16)):
    """The colour of the metal in the paint: its middle tones, without glints and shadows."""
    q = colour[bright > .8]
    if len(q) < 200:
        return np.array(default)
    L = lab(q)
    k = L[(L[:, 2] > 18) & (L[:, 0] > np.quantile(L[:, 0], .35)) & (L[:, 0] < np.quantile(L[:, 0], .9))]
    return rgb(np.median(k, 0))[0] if len(k) > 100 else np.array(default)
