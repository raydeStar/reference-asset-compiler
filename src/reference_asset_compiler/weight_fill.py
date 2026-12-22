"""Refill a mesh's skin weights after a bind pass has taken some away, in plain numpy (no Blender), so it can be
tested on its own. Used by scripts/blender/game_review_bind.py's limb pass."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np


def _nearest_brute(donors: np.ndarray, positions: np.ndarray, queries: np.ndarray) -> np.ndarray:
    """For each query point, the donor point nearest to it."""
    out = np.empty(len(queries), np.int64)
    for k, j in enumerate(queries.tolist()):
        out[k] = donors[int(np.argmin(((positions[donors] - positions[j]) ** 2).sum(axis=1)))]
    return out


def points_to_refill(point: np.ndarray, changed: np.ndarray, own: np.ndarray, count: int) -> np.ndarray:
    """Which of `count` points refill may change: those of the changed vertices that are not a forearm's or hand's own.

    A hand that only shed what it touched is renormalised and held. Remora's left hand, one piece with her arm, lost a
    trace of thigh weight all over, and smoothing it blurred the hand bone away into forearm and fingers (2026-12-21).
    point: each vertex's point. changed: vertex indices. own: per vertex, True where only that arm moves it."""
    free = np.zeros(count, bool)
    free[point[changed[~own[changed]]]] = True
    return free


def points_of_the_hand(pairs: np.ndarray, taken: np.ndarray, own: np.ndarray) -> np.ndarray:
    """Which points that lost a hand's weight are really the hand's: joined groups of them whose surroundings along
    the mesh are mostly the hand's own.

    At the root of Remora's thumb and on two fingertips (2026-12-21, one piece with her body) the rays missed the
    wrap by a little. Those points lost the fingers' weight, could not take it back from the fingers round them, and
    took the thigh's instead: a spike from each hand to the hip whenever she lifted an arm. A coat's fold round a
    thumb is surrounded by coat, and stays released.
    pairs: (k, 2) the mesh's edges. taken, own: per point."""
    taken, own = np.asarray(taken, bool), np.asarray(own, bool)
    keep = np.zeros(len(taken), bool)
    around: dict[int, list[int]] = {j: [] for j in np.nonzero(taken)[0].tolist()}
    for x, y in np.asarray(pairs, np.int64).reshape(-1, 2).tolist():
        if x in around:
            around[x].append(y)
        if y in around:
            around[y].append(x)
    seen: set[int] = set()
    for start in around:
        if start in seen:
            continue
        seen.add(start)
        group, border, stack = [start], set(), [start]
        while stack:
            for j in around[stack.pop()]:
                if j not in around:
                    border.add(j)
                elif j not in seen:
                    seen.add(j)
                    group.append(j)
                    stack.append(j)
        if 2 * sum(1 for j in border if own[j]) > len(border):
            keep[group] = True
    return keep


def refill(weights: np.ndarray, pairs: np.ndarray, free: np.ndarray, allow: np.ndarray, positions: np.ndarray,
           passes: int = 40,
           nearest: Callable[[np.ndarray, np.ndarray, np.ndarray], np.ndarray] | None = None,
           ) -> tuple[np.ndarray, int, int]:
    """Weights per point after a pass has taken some away.

    weights: (points, bones), what each point has left. pairs: (k, 2) the mesh's edges between points. free: the
    points whose weights the pass changed; the rest are held. allow: (points, bones), False where a point must not
    take that bone's weight from anything around it: a weight taken away stays away. positions: (points, 3).

    Each free point's remaining weights are renormalised. A free point left with none takes its neighbours' along
    the mesh, outward from what is known, never across a gap; one with no such neighbour takes the nearest point's.
    Then the free points are smoothed among their neighbours `passes` times, the rest held, so no edge shows. A bone
    a point is not allowed never reaches it by any of these. On Ennix (2026-12-19) without that rule, 27 coat
    vertices folded round his thumb tip kept the thumb's weight and the refill and smoothing spread it to 1,490 more
    of the coat's back, up to 30 cm away, so the back panel swung through his body with his left arm.

    Returns the weights and how many free points were filled from neighbours and from the nearest point."""
    allow = np.asarray(allow, bool)
    free = np.asarray(free, bool)
    w = np.array(weights, np.float64)
    w[free] *= allow[free]
    total = w.sum(axis=1)
    known = total > 1e-4
    w[known] /= total[known][:, None]
    w[~known] = 0.0
    pairs = np.asarray(pairs, np.int64).reshape(-1, 2)
    both = np.vstack([pairs, pairs[:, ::-1]])
    from_neighbours = int((~known & free).sum())
    while True:
        e = both[~known[both[:, 0]] & known[both[:, 1]]]
        if not len(e):
            break
        acc = np.zeros_like(w)
        np.add.at(acc, e[:, 0], w[e[:, 1]])
        acc *= allow
        s = acc.sum(axis=1)
        got = (s > 1e-9) & ~known
        if not got.any():
            break
        w[got] = acc[got] / s[got][:, None]
        known |= got
    stranded = np.nonzero(~known & free)[0]
    if len(stranded):
        find = nearest or _nearest_brute
        patterns, which = np.unique(allow[stranded], axis=0, return_inverse=True)
        for k, pattern in enumerate(patterns):
            donors = np.nonzero(known & ((w * pattern).sum(axis=1) > 1e-9))[0]
            group = stranded[np.asarray(which).reshape(-1) == k]
            if not len(donors):
                continue                          # nothing anywhere it may take: left empty for the caller
            for j, d in zip(group.tolist(), find(donors, positions, group).tolist(), strict=True):
                take = w[d] * pattern
                w[j] = take / take.sum()
    e = both[free[both[:, 0]]]
    if len(e):
        order = np.argsort(e[:, 0], kind='stable')
        src, dst = e[order, 0], e[order, 1]
        starts = np.r_[0, np.nonzero(np.diff(src))[0] + 1]
        rows, deg = src[starts], np.diff(np.r_[starts, len(src)])
        mask = allow[rows]
        for _ in range(passes):
            new = (0.5 * w[rows] + 0.5 * np.add.reduceat(w[dst], starts, axis=0) / deg[:, None]) * mask
            s = new.sum(axis=1)
            ok = s > 1e-9
            new[ok] /= s[ok][:, None]
            new[~ok] = w[rows][~ok]
            w[rows] = new
    return w, from_neighbours, int(len(stranded))
