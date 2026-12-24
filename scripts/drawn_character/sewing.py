"""Sewing one mesh into a hole in another. Plain numpy, so that Blender and the tests can both use it."""
import numpy as np


def loops(T):
    """The open edges as closed chains of vertices, in the direction their own faces run."""
    e = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    there = {(int(a), int(b)) for a, b in e}
    after = {}
    for a, b in there:
        if (b, a) not in there:
            after.setdefault(a, []).append(b)
    out = []
    while after:
        a = next(iter(after))
        line = [a]
        while line[-1] in after:
            q = after[line[-1]]
            b = q.pop()
            if not q:
                del after[line[-1]]
            if b in line:                              # a pinch: what lies between is a loop of its own
                i = line.index(b)
                out.append(np.array(line[i:]))
                line = line[:i + 1]
                if i == 0:
                    break
            else:
                line.append(b)
    return out


def strip(V, a, b):
    """Triangles between two rings of vertices that run the same way, always taking the shorter next step."""
    a = np.roll(a, -np.linalg.norm(V[a] - V[b[0]], axis=1).argmin())
    n, m = len(a), len(b)
    la, lb = (np.r_[0, np.cumsum(np.linalg.norm(np.roll(V[q], -1, 0) - V[q], axis=1))] for q in (a, b))
    la, lb = la / la[-1], lb / lb[-1]
    i = j = 0
    T = []
    while i < n or j < m:
        p, q, p1, q1 = a[i % n], b[j % m], a[(i + 1) % n], b[(j + 1) % m]
        go = j >= m or (i < n and np.linalg.norm(V[p1] - V[q]) + .02 * max(la[i + 1] - lb[j], 0) < np.linalg.norm(V[q1] - V[p]) + .02 * max(lb[j + 1] - la[i], 0))
        T.append((p, p1, q) if go else (p, q1, q))
        i, j = i + go, j + (not go)
    return np.array(T)
