"""A generator's thin, two-walled, sometimes torn shell -> one closed solid.

TRELLIS.2 draws the skin of a thing: an outer wall, an inner wall a hair's breadth behind it, nothing between, and now and
then a hole through both. A game character is cut from a solid. Here space is a grid, filled from outside and from within
at once, the widest places first: so the two meet in the narrowest one, which is the hole, and it is closed there. The gap
between two legs is no such place: it is never much wider than the way into it. The new surface is drawn a cell outside the
old one, where distances are still even, and moved part of the way back. Torch only, so it runs on whatever card made
the shell.
"""
import torch

EPS, BACK = 1., .4                                      # in cells. Nearer than one, a node beyond the wall would count as before it: ripples.
                                                        # Further back, creases come out ragged; on the wall itself, a thin collar is lost


def flood(free, reached):
    """Everything in `free` that `reached` can walk to, in straight sweeps along each axis until nothing changes."""
    reached, count = reached & free, -1
    while (now := int(reached.sum())) != count:
        count = now
        for ax in range(3):
            f, r = free.movedim(ax, 0), reached.movedim(ax, 0)
            n = torch.arange(f.shape[0], dtype=torch.int16, device=f.device)[:, None, None]
            for flip in (False, True):
                for a in range(0, f.shape[1], 64):       # the sweep's scratch is many times the slab's own size
                    x, y = f[:, a:a + 64], r[:, a:a + 64]
                    if flip:
                        x, y = x.flip(0), y.flip(0)
                    last = torch.where(y, n, -1).cummax(0)[0] > torch.where(x, -1, n).cummax(0)[0]
                    r[:, a:a + 64] |= (last & x).flip(0) if flip else last & x
    return reached


def step(m, free):
    q = m.clone()
    for ax in range(3):
        a, b = q.movedim(ax, 0), m.movedim(ax, 0)
        a[1:] |= b[:-1]
        a[:-1] |= b[1:]
    return q & free


def meet(d, out, body, widths, seed):
    """Outside and inside spread through ever narrower places. With `seed`, a pocket nobody has reached yet, at least twice
    as wide as any way into it, is a new inside."""
    for t in widths:
        free = d > t
        for _ in range(3):                              # side by side where both arrive at once
            out, body = step(out, free & ~body) | out, step(body, free & ~out) | body
        body &= ~out
        out |= flood(free & ~body, out)
        body |= flood(free & ~out, body)
        if seed:
            new = (d > 2 * t) & ~out & ~body
            if new.any():
                body |= flood(free & ~out, new)
    return out, body


def inside(d, widest=.1):
    """Distances to the shell, in cells, at every node of a grid -> the solid, and which of it had to be closed off."""
    n = d.shape[0]
    half = d[::2, ::2, ::2] / 2                         # most of it is settled on every other node, eight times faster
    out = torch.zeros_like(half, dtype=torch.bool)
    out[0], out[-1], out[:, 0], out[:, -1], out[:, :, 0], out[:, :, -1] = (True,) * 6
    widths, t = [], min(widest * n / 2, float(half.max()) / 2)
    while t > 1.5:
        widths.append(t)
        t *= .85
    out, body = meet(half, out, torch.zeros_like(out), widths, True)
    fine = []
    for m in (out, body):
        fine.append(torch.zeros_like(d, dtype=torch.bool))
        fine[-1][::2, ::2, ::2] = m
    out, body = meet(d, *fine, (3, 2.2, 1.5, EPS), False)
    edge = torch.zeros_like(out)
    edge[0], edge[-1], edge[:, 0], edge[:, -1], edge[:, :, 0], edge[:, :, -1] = (True,) * 6
    out = flood((d > EPS) & ~body, out | edge)
    return ~out, body & flood(d > EPS, edge)


def surface(f):
    """The zero surface of a field (negative inside) as triangles, one vertex to a cell. In node units, facing out."""
    s, n = f < 0, f.shape[0] - 1
    c = torch.zeros((n, n, n), dtype=torch.uint8, device=f.device)
    corner = [(i, j, k) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
    cut = lambda g, o: g[o[0]:o[0] + n, o[1]:o[1] + n, o[2]:o[2] + n]  # noqa: E731
    for o in corner:
        c += cut(s, o)
    cell = ((c > 0) & (c < 8)).nonzero()
    del c
    key = (cell[:, 0] * n + cell[:, 1]) * n + cell[:, 2]
    o = torch.tensor(corner, device=f.device)
    at = cell[:, None] + o
    v = f[at[..., 0], at[..., 1], at[..., 2]].float()
    P, w = torch.zeros((len(cell), 3), device=f.device), torch.zeros((len(cell), 1), device=f.device)
    for i in range(8):
        for j in range(i + 1, 8):
            if int((o[i] != o[j]).sum()) == 1:
                x = (v[:, i] < 0) != (v[:, j] < 0)
                t = torch.where(x, v[:, i] / torch.where(x, v[:, i] - v[:, j], 1.), 0.)[:, None]
                P += x[:, None] * (o[i] + t * (o[j] - o[i]))
                w += x[:, None]
    P = cell + P / w
    T = []
    for ax in range(3):
        a, b = s.movedim(ax, 0)[:-1], s.movedim(ax, 0)[1:]
        e = (a != b).nonzero()
        e = e[(e[:, 1:] > 0).all(1) & (e[:, 1:] < n).all(1)]
        out = a[e[:, 0], e[:, 1], e[:, 2]]              # solid behind, air ahead: faces along the axis
        q = []
        for du, dv in ((-1, -1), (0, -1), (0, 0), (-1, 0)):
            g = torch.empty_like(e)
            g[:, ax], (u, w_) = e[:, 0], [k for k in range(3) if k != ax]
            g[:, u], g[:, w_] = e[:, 1] + du, e[:, 2] + dv
            q.append(torch.searchsorted(key, (g[:, 0] * n + g[:, 1]) * n + g[:, 2]))
        q = torch.stack(q, 1)
        q = torch.where((out == (ax != 1))[:, None], q, q.flip(1))
        T += [q[:, [0, 1, 2]], q[:, [0, 2, 3]]]
    return P, torch.cat(T)


def neighbours(P, T, m=None):
    """A function that averages values over each vertex's neighbours; with `m`, right only for the vertices in it."""
    E = torch.cat([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]])      # facing pairs of triangles name each edge once each way
    if m is not None:
        E = E[m[E[:, 0]]]
    n = torch.zeros(len(P), device=P.device).index_add_(0, E[:, 0], torch.ones(len(E), device=P.device)).clamp_min(1)[:, None]
    return lambda x: torch.zeros_like(x).index_add_(0, E[:, 0], x[E[:, 1]]) / n


def move_back(P, T):
    """The surface goes back by BACK, along directions evened out a little."""
    a, b, c = P[T].unbind(1)
    n, N = torch.linalg.cross(b - a, c - a), torch.zeros_like(P)
    for k in range(3):
        N.index_add_(0, T[:, k], n)
    mean, unit = neighbours(P, T), lambda x: x / x.norm(dim=1, keepdim=True).clamp_min(1e-9)
    N = unit(N)
    for _ in range(4):
        N = unit(N + mean(N))
    P = P - BACK * N
    for k in (.5, -.53) * 4:                            # smooths what is smaller than a cell, shrinks nothing
        P = P + k * (mean(P) - P)
    return P


def solid(distance, lo, hi, resolution=640, device='cuda'):
    """`distance(points)` to the shell, the box it lies in -> vertices, triangles, and what was done, for the record."""
    lo, hi = (torch.as_tensor(x, dtype=torch.float32, device=device) for x in (lo, hi))
    cell = float((hi - lo).max()) / (resolution - 21)    # ten cells of air all round
    start = (lo + hi) / 2 - cell * (resolution - 1) / 2
    g = torch.arange(resolution, device=device) * cell
    d = torch.empty((resolution,) * 3, dtype=torch.float16 if device != 'cpu' else torch.float32, device=device)
    yz = torch.stack(torch.meshgrid(g, g, indexing='ij'), -1).reshape(-1, 2)
    for i in range(resolution):
        p = torch.cat([g[i].expand(len(yz), 1), yz], 1) + start
        d[i] = (distance(p) / cell).view(resolution, resolution)
    body, closed = inside(d)
    P, T = surface(torch.where(body, torch.where(d < EPS, d - EPS, -EPS), (d - EPS).clamp_min(1e-3)))
    i = P.round().long()
    patch = d[i[:, 0], i[:, 1], i[:, 2]] > 2.2           # no shell here: a closed hole, still in steps
    if patch.any():
        for _ in range(3):
            near = torch.zeros(len(P), dtype=torch.int32, device=device)
            for a, b in ((0, 1), (1, 2), (2, 0), (1, 0), (2, 1), (0, 2)):
                near.index_add_(0, T[:, a], patch[T[:, b]].int())
            patch |= near > 0
        mean = neighbours(P, T, patch)
        for _ in range(60):
            P = torch.where(patch[:, None], mean(P), P)
    P = move_back(P, T)
    a, b, c = P[T].double().unbind(1)
    volume, area = float((a * torch.linalg.cross(b, c)).sum() / 6), float(torch.linalg.cross(b - a, c - a).norm(dim=1).sum() / 2)
    done = {'resolution': resolution, 'cell': cell, 'volume_cells': volume, 'thickness_cells': 2 * volume / area,
            'closed_off_cells': int(closed.sum()), 'patched_vertices': int(patch.sum())}
    return P * cell + start, T, done
