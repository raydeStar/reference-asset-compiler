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


def strip(V, a, b, N=None):
    """Triangles between two rings of vertices that run the same way: of all ways to walk round both, the one with the shortest
    stitches. With the skin's normals `N` at the second ring's vertices no stitch is folded over where another way exists."""
    a = np.roll(a, -np.linalg.norm(V[a] - V[b[0]], axis=1).argmin())
    n, m = len(a), len(b)
    A, B = V[np.r_[a, a[0]]], V[np.r_[b, b[0]]]
    far = np.linalg.norm(A[:, None] - B[None], axis=2)
    unit = np.median(far.min(1)) + 1e-12
    base_go, base_on = far[1:] / unit, far[:, 1:] / unit         # the new stitch each step makes
    ways = [0.]
    if N is not None:
        M = np.concatenate([N[b], N[b[:1]]])
        M = M / (np.linalg.norm(M, axis=1, keepdims=True) + 1e-15)

        def lean(X, k):
            c = np.linalg.norm(X, axis=2) + 1e-15
            return (X * k).sum(2) / c
        go = lean(np.cross((A[1:] - A[:-1])[:, None], B[None] - A[:-1, None]), M[None])
        on = lean(np.cross(B[None, 1:] - A[:, None], B[None, :-1] - A[:, None]), M[None, :-1])
        ways = [1., -1.]
    best = None
    for w in ways:
        g, o = base_go.copy(), base_on.copy()
        if w:
            g, o = g + 40 * np.clip(.3 - w * go, 0, None), o + 40 * np.clip(.3 - w * on, 0, None)
        g, o = g.tolist(), o.tolist()
        cost, came = [0.] + [0.] * m, np.zeros((n + 1, m + 1), bool)
        for j in range(m):
            cost[j + 1] = cost[j] + o[0][j]
        for i in range(n):
            up, row = cost, [cost[0] + g[i][0]]
            came[i + 1, 0] = True
            gi, oi = g[i], o[i + 1]
            for j in range(m):
                x, y = up[j + 1] + gi[j + 1], row[j] + oi[j]
                came[i + 1, j + 1] = x < y
                row.append(min(x, y))
            cost = row
        if best is None or cost[-1] < best[0]:
            best = cost[-1], came
    i, j, T = n, m, []
    while i or j:
        if best[1][i, j]:
            i -= 1
            T.append((a[i], a[(i + 1) % n], b[j % m]))
        else:
            j -= 1
            T.append((a[i % n], b[(j + 1) % m], b[j]))
    return np.array(T[::-1])


def turned(V, T, new, rounds=6):
    """A sliver among the `new` faces that lies upside down darkens the skin round it. Its longest edge is turned to the other two
    corners of the two faces beside it, wherever both then lie the way the skin does."""
    T = np.array(T)
    new = set(np.asarray(new).tolist())
    done = 0

    def cross(t):
        return np.cross(V[t[..., 1]] - V[t[..., 0]], V[t[..., 2]] - V[t[..., 0]])

    def unit(x):
        return x / (np.linalg.norm(x, axis=-1, keepdims=True) + 1e-15)
    for _ in range(rounds):
        f = cross(T)
        N = np.zeros_like(V)
        for i in range(3):
            np.add.at(N, T[:, i], f)
        lies = (unit(f) * unit(N[T].sum(1))).sum(1)
        bad = [i for i in new if lies[i] < .2]
        if not bad:
            break
        by = {}
        for i, t in enumerate(T.tolist()):
            for j in range(3):
                by[t[j], t[(j + 1) % 3]] = i, t[(j + 2) % 3]
        touched, before = set(), done
        for i in sorted(bad, key=lambda i: lies[i]):
            t = T[i].tolist()
            best = None
            for j in range(3):
                a, b, c = t[j], t[(j + 1) % 3], t[(j + 2) % 3]
                k, d = by.get((b, a), (None, None))
                if k is None or {i, k} & touched or c == d or (c, d) in by or (d, c) in by:
                    continue
                pair = np.array([[a, d, c], [d, b, c]])
                way = unit(unit(N[[a, b, c, d]]).sum(0))
                good = (unit(cross(pair)) * way).sum(1).min()
                if good > .5 and (best is None or good > best[0]):
                    best = good, k, pair
            if best:
                T[i], T[best[1]] = best[2]
                touched |= {i, best[1]}
                done += 1
        if done == before:
            break
    return T, done


def ironed(V, T, new, rounds=30):
    """Where a point lies wrong, the skin round it is folded back on itself and glints: no edge can be turned to mend that. Such
    a point goes to the middle of its neighbours. Points on an open edge or of faces that are not `new` stay. Returns the points
    and how many moved."""
    V, T = np.array(V, float), np.asarray(T)
    new = np.asarray(new)
    held = np.ones(len(V), bool)
    held[T[new]] = False
    other = np.ones(len(T), bool)
    other[new] = False
    held[T[other]] = True
    E = np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])
    _, one, n = np.unique(np.sort(E, 1), axis=0, return_index=True, return_counts=True)
    held[E[one[n == 1]]] = True
    E = np.unique(np.sort(E, 1), axis=0)
    E = np.concatenate([E, E[:, ::-1]])
    moved = np.zeros(len(V), bool)
    for _ in range(rounds):
        f = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
        f /= np.linalg.norm(f, axis=1, keepdims=True) + 1e-15                 # each face counts alike, or one big folded face decides
        N = np.zeros_like(V)
        for i in range(3):
            np.add.at(N, T[:, i], f)
        mean = np.zeros_like(V)                                              # and the way the skin lies is asked a little wider round
        np.add.at(mean, E[:, 0], N[E[:, 1]])
        way = (N + mean)[T].sum(1)
        bad = np.zeros(len(T), bool)
        bad[new] = ((f * way).sum(1) < .1 * np.linalg.norm(way, axis=1))[new]
        go = np.zeros(len(V), bool)
        go[T[bad]] = True
        go &= ~held
        if not go.any():
            break
        mid, count = np.zeros_like(V), np.bincount(E[:, 0], minlength=len(V))
        np.add.at(mid, E[:, 0], V[E[:, 1]])
        V[go] = mid[go] / count[go, None]
        moved |= go
    return V, int(moved.sum())
