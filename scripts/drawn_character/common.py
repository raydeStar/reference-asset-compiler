"""Shared by the drawn-character steps: the character's own frame, pictures, meshes and labels.

Everything is in metres in the front drawing's frame: feet at z = 0, facing -y, x = 0 at the figure's middle.
Head sizes scale by the eyes-to-chin distance (`r`, 1.0 for the character the numbers were set on), so a child's or a
broad man's head gets its own limits instead of hers.
"""
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np
from numba import njit
from scipy import ndimage, sparse
from scipy.interpolate import RBFInterpolator
from scipy.sparse import csgraph

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts')]
from reference_asset_compiler import view_projection as vp  # noqa: E402

SKIN, HAIR, CLOTH = 1, 2, 3          # labels on the head and in its pictures
CORES = max(1, min(8, (os.cpu_count() or 2) // 2))   # for searches and shared-out work: on a big search 32 threads took 2.5 times as long as 8
EYES_TO_CHIN_M, CHIN_Z_M = .1065, 1.432   # the head the limits below were set on


# what `materials` in a character file may say:
#            pattern   pitch mm  relief mm  roughness  metal
SURFACES = {'linen': ('plain', 1.25, .16, .86, 0), 'cotton': ('plain', 1.0, .10, .82, 0), 'canvas': ('plain', 1.7, .24, .80, 0),
            'burlap': ('plain', 2.6, .5, .95, 0), 'denim': ('twill', 1.4, .18, .78, 0), 'wool': ('twill', 2.0, .28, .94, 0),
            'knit': ('knit', 3.6, .7, .92, 0), 'silk': ('twill', .9, .03, .38, 0), 'felt': ('fuzz', 2.2, .15, .97, 0),
            'leather': ('grain', 2.2, .16, .50, 0), 'suede': ('fuzz', 1.4, .1, .92, 0), 'wood': ('fuzz', 1.5, .05, .62, 0),
            'metal': ('fuzz', 1.0, .02, .34, 1)}


def drawn_shape(r, shape, to, k):
    """A mask of one shape from the settings: a `line`, a `ring` (x, y, radius) or an `area`. `to` takes its points to the mask's
    pixels, k of them to one of the points' own; `half` is half its width."""
    m, half, at = np.zeros(shape, np.uint8), r.get('half', 1.5), lambda q: np.round(to(np.array(q, float)) * 16).astype(np.int32)  # noqa: E731
    if 'area' in r:
        cv2.fillPoly(m, [at(r['area'])], 1, cv2.LINE_8, 4)
    elif 'ring' in r:
        cv2.ellipse(m, tuple(int(v) for v in at(r['ring'][:2])), tuple(int(v * k * 16) for v in (r['ring'][2], r['ring'][-1])), 0, 0, 360, 1, max(int(2 * half * k), 1), cv2.LINE_8, 4)
    else:
        cv2.polylines(m, [at(r['line'])], False, 1, max(int(2 * half * k), 1), cv2.LINE_8, 4)
    return m


def move(im, pts, reach, k, nearest=False, what='pins', smooth=100.):
    """The picture with what is drawn at (x, y) moved to (X, Y), for rows x, y, X, Y; `k` picture pixels to one of theirs."""
    src, dst = pts[:, :2], pts[:, 2:]
    x0, y0 = np.floor(dst.min(0) - reach - 2).astype(int)
    x1, y1 = np.ceil(dst.max(0) + reach + 2).astype(int)
    gx, gy = np.meshgrid(np.arange(x0, x1 + 1), np.arange(y0, y1 + 1))
    q = np.c_[gx.ravel(), gy.ravel()].astype(float)
    ring = cv2.convexHull(dst.astype(np.float32)).reshape(-1, 2).astype(float)
    out = np.array([-cv2.pointPolygonTest(ring.astype(np.float32), (float(a), float(b)), True) for a, b in q])
    A, E = ring, np.roll(ring, -1, 0) - ring                       # outside them, a place moves as the nearest place on their outline does
    f = np.clip(((q[:, None] - A) * E).sum(2) / np.maximum((E * E).sum(1), 1e-9), 0, 1)
    on = A + f[..., None] * E
    on = on[np.arange(len(q)), np.linalg.norm(on - q[:, None], axis=2).argmin(1)]
    on = np.where(out[:, None] > 0, on, q)
    if len(pts) < 4:
        d = np.tile((src - dst).mean(0), (len(q), 1))
    else:
        d = RBFInterpolator(dst, src - dst, kernel='thin_plate_spline', smoothing=smooth)(on)
    t = np.clip(1 - out / reach, 0, 1)
    d = (d * t[:, None]).reshape(*gx.shape, 2)
    (dxy, dxx), (dyy, dyx) = np.gradient(d[..., 0]), np.gradient(d[..., 1])
    area = (1 + dxx) * (1 + dyy) - dxy * dyx
    if area.min() < .02:                                           # below 0 it folds; near 0 one pixel is smeared over fifty
        y, x = np.unravel_index(area.argmin(), area.shape)
        raise SystemExit(f'PINS ({what}): the picture would fold over itself at {x + x0}, {y + y0}. Longer reach, or points that agree better there.')
    h, w = im.shape[:2]
    X0, Y0, X1, Y1 = (int(v) for v in (max(x0 * k, 0), max(y0 * k, 0), min(x1 * k, w), min(y1 * k, h)))
    x, y = np.meshgrid(np.arange(X0, X1, dtype=np.float32), np.arange(Y0, Y1, dtype=np.float32))
    a, b = ((x + .5) / k - x0).astype(np.float32), ((y + .5) / k - y0).astype(np.float32)
    D = cv2.remap(d.astype(np.float32), a, b, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) * k
    im = im.copy()
    im[Y0:Y1, X0:X1] = cv2.remap(im, x + D[..., 0], y + D[..., 1], cv2.INTER_NEAREST if nearest else cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return im.clip(0, 1) if im.dtype.kind == 'f' else im


class Character:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.work = self.path.parent
        self.spec = json.loads(self.path.read_text(encoding='utf-8'))
        bad = {k: v for k, v in (self.spec.get('materials') or {}).items() if v not in SURFACES}
        if bad:
            raise SystemExit(f'{self.path.name}, materials: {bad} is not one of {", ".join(SURFACES)}')
        p = self.points = json.loads((self.work / 'points.json').read_text())
        self.S, self.cx, self.floor = p['px_per_m'], p['centre_x'], p['floor_y']
        self.face = np.array(p['face'])
        self.chin_z = (self.floor - self.face[8, 1]) / self.S
        self.r = (self.face[8, 1] - self.face[36:48, 1].mean()) / self.S / EYES_TO_CHIN_M
        self.k = self.spec['height_m'] / 1.657
        self.head_box = p['head_box']
        for d in ('head', 'body', 'tex', 'scratch'):
            (self.work / d).mkdir(exist_ok=True)

    def f(self, name):
        return str(self.work / name)

    @property
    def creature(self):
        """No human face, by the character file's `face_points`: the scan keeps its own ears and hands, nothing is measured by a person's proportions."""
        return bool(self.spec.get('face_points'))

    def opt(self, name, default):
        return (self.spec.get('settings') or {}).get(name, default)

    def pinned(self, name, im, wide, nearest=False):
        """A drawing (or its map) with the details in the `pins` setting moved onto the sculpted ones; `wide`: the picture's width in the pins' pixels.

        A redrawn ear, a nostril, a clasp never lies quite where the scan has it, and no registration of the whole picture moves
        one without the others. Each group moves by its own points and leaves the picture alone `reach` pixels outside them."""
        for g in self.opt('pins', {}).get(name, []):
            im = move(im, np.array(g['points'], float), g.get('reach', 20), im.shape[1] / wide, nearest, f"{name}, {g.get('what', 'pins')}", g.get('smooth', 100.))
        return im

    def hz(self, z):
        """A height on the reference head -> on this one."""
        return self.chin_z + (z - CHIN_Z_M) * self.r

    def metres(self, px):
        """Drawing pixels -> (x, z)."""
        px = np.asarray(px, float)
        return np.stack([(px[..., 0] - self.cx) / self.S, (self.floor - px[..., 1]) / self.S], -1)

    def head_metres(self, px):
        """Head close-up pixels -> (x, z)."""
        x0, y0, side = self.head_box
        return self.metres(np.asarray(px, float) * side / 1024 + [x0, y0])

    def joint(self, name):
        return self.metres(self.points['body'][name])

    def front_view(self, img, k=1.):
        return vp.View('front', img, self.S * k, np.eye(2), np.array([self.cx * k, self.floor * k]))

    def head_view(self, img, k=1.):
        x0, y0, side = self.head_box
        z = 1024 / side * k
        return vp.View('front', img, self.S * z, np.eye(2), np.array([(self.cx - x0) * z, (self.floor - y0) * z]))

    def save(self, name, **arrays):
        np.savez(self.f(name), **arrays)


def at_neckline(c, P):
    """The drawn neckline at points of the model, seen from the front: metres from it (above 0 is skin) and trust."""
    d = np.load(c.f('body/neckline.npz'))
    x0, y0, up = d['at']
    q = ((np.c_[c.cx + P[:, 0] * c.S, c.floor - P[:, 2] * c.S] - [x0, y0]) * up - .5).astype(np.float32)
    get = lambda im, out: np.concatenate([cv2.remap(im, a[:, 0:1], a[:, 1:2], cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=out)[:, 0] for a in np.array_split(q, len(q) // 30000 + 1)])  # noqa: E731
    return get(d['far'], -1.), get(d['trust'], 0.)


def on_the_neck(P, N, neck, z_chin, r):
    """1 where a surface faces away from the middle of the neck, as skin does, 0 where it faces in, as the inside of a collar does.
    `neck`: points of the close-up's skin."""
    ring = neck[(neck[:, 2] < z_chin - .02 * r) & (neck[:, 2] > z_chin - .06 * r) & (np.abs(neck[:, 0]) < .08 * r)]
    y = (ring[:, 1].min() + ring[:, 1].max()) / 2
    away = np.c_[P[:, 0], P[:, 1] - y]
    dot = (away * N[:, :2]).sum(1) / np.maximum(np.linalg.norm(away, axis=1), 1e-6)
    return np.clip(.5 + dot / .3, 0, 1)


def trunk_ends(at, waist, wrist):
    """How far out the trunk reaches at these heights, as shares of the figure's: the waist's width above, more below the hips.
    By degrees, or a long coat is torn along the line where the one gives way to the other."""
    return waist + max(0., wrist - waist) * np.clip((.48 - at) / .12, 0, 1)


def head_rules(z, P):
    """Above 0 where the close-up head scan is the one to go by, in metres from where the body scan takes over (`z`: body/fuse-in.npz)."""
    zs, xs, _ = z['join']
    low = np.minimum(P[:, 2] - zs, xs - np.abs(P[:, 0]))              # its bust, not as far out as it was cut off
    if 'apart' in z:                                                  # `collar: body`: nearer his neck and hair than any cloth
        at = (P - z['apart_at'][:3]) / z['apart_at'][3]
        low = np.minimum(low, ndimage.map_coordinates(z['apart'], at.T, order=1, mode='nearest'))
    return np.maximum(low, P[:, 2] - z['chin']) if 'chin' in z else low          # above the chin all of it, long ears and all


@njit(cache=True)
def zbuf(px, d, T, h, w):
    """Nearest depth at each pixel."""
    Z = np.full((h, w), 1e9)
    for t in range(len(T)):
        a, b, c = T[t]
        ax, ay, bx, by, cx, cy = px[a, 0], px[a, 1], px[b, 0], px[b, 1], px[c, 0], px[c, 1]
        x0, x1 = max(int(np.floor(min(ax, bx, cx))), 0), min(int(np.ceil(max(ax, bx, cx))), w - 1)
        y0, y1 = max(int(np.floor(min(ay, by, cy))), 0), min(int(np.ceil(max(ay, by, cy))), h - 1)
        D = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(D) < 1e-12:
            continue
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                u = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / D
                v = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / D
                if u >= -.02 and v >= -.02 and u + v <= 1.02:
                    z = u * d[a] + v * d[b] + (1 - u - v) * d[c]
                    if z < Z[y, x]:
                        Z[y, x] = z
    return Z


@njit(cache=True)
def texels(q, TL, n):
    """Texel -> (triangle, barycentric) for one UV layout."""
    tri = np.full((n, n), -1, np.int32)
    bc = np.zeros((n, n, 3), np.float32)
    for t in range(len(TL)):
        a, b, c = TL[t]
        ax, ay, bx, by, cx, cy = q[a, 0], q[a, 1], q[b, 0], q[b, 1], q[c, 0], q[c, 1]
        x0, x1 = max(int(np.floor(min(ax, bx, cx))), 0), min(int(np.ceil(max(ax, bx, cx))), n - 1)
        y0, y1 = max(int(np.floor(min(ay, by, cy))), 0), min(int(np.ceil(max(ay, by, cy))), n - 1)
        D = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(D) < 1e-12:
            continue
        for y in range(y0, y1 + 1):
            for x in range(x0, x1 + 1):
                u = ((by - cy) * (x - cx) + (cx - bx) * (y - cy)) / D
                v = ((cy - ay) * (x - cx) + (ax - cx) * (y - cy)) / D
                w = 1 - u - v
                if u >= -.02 and v >= -.02 and w >= -.02:
                    tri[y, x] = t
                    bc[y, x, 0], bc[y, x, 1], bc[y, x, 2] = u, v, w
    return tri, bc


def normals(P, T):
    f = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
    N = np.stack([sum(np.bincount(T[:, i], f[:, k], len(P)) for i in range(3)) for k in range(3)], 1)
    return N / (np.linalg.norm(N, axis=1, keepdims=True) + 1e-15)


def graph(T, n):
    g = sparse.coo_matrix((np.ones(len(T) * 3, np.float32), (T.ravel(), T[:, [1, 2, 0]].ravel())), (n, n))
    return ((g + g.T) > 0).astype(np.float32).tocsr()


def averaging(g):
    return sparse.diags(1 / np.maximum(np.asarray(g.sum(1)).ravel(), 1)) @ g


def compact(P, T):
    u, i = np.unique(T, return_inverse=True)
    return P[u], i.reshape(-1, 3).astype(np.int32), u


def big_pieces(P, T, least):
    _, c = csgraph.connected_components(graph(T, len(P)), directed=False)
    P, T, _ = compact(P, T[(np.bincount(c)[c] > least)[T].all(1)])
    return P, T


def coarse(P, T, cell):
    """A rougher copy for outline work."""
    v, i = np.unique(np.round(P / cell), axis=0, return_inverse=True)
    t = i.reshape(-1)[T]
    return v * cell, t[(t[:, 0] != t[:, 1]) & (t[:, 1] != t[:, 2]) & (t[:, 0] != t[:, 2])]


def vote(P, N, T, views, k, tol):
    """What each picture's labels say about every vertex it can see: (vertices, k) weights."""
    A = np.zeros((len(P), k))
    for v, seg, weight in views:
        px, d = v.pixels(P), v.depth(P)
        h, w = seg.shape
        Z = zbuf(px - .5, d, T, h, w)
        x, y = px[:, 0].astype(int), px[:, 1].astype(int)
        cos = np.clip(-(N @ vp.VIEW_AXES[v.name][2]), 0, 1)
        ok = (x >= 0) & (x < w) & (y >= 0) & (y < h)
        ok[ok] &= d[ok] < Z[y[ok], x[ok]] + tol
        ok &= cos > .15
        lab = seg[y[ok], x[ok]]
        A[np.flatnonzero(ok)[lab > 0], lab[lab > 0]] += weight * cos[ok][lab > 0]
    return A


def settle(A, g, rounds, keep=.35):
    """Votes -> labels, smoothed over the surface; unseen vertices follow their neighbours."""
    c = np.minimum(A.sum(1), 1.)
    A = A / np.maximum(A.sum(1, keepdims=True), 1e-9)
    M, X = averaging(g), A * c[:, None] + 1e-9
    for _ in range(rounds):
        X = (1 - keep * c)[:, None] * (M @ X) + keep * c[:, None] * A
    return X.argmax(1)


def islands(lab, g, small):
    """Label patches under `small` vertices take the label round them."""
    small = np.asarray(small)
    e = g.tocoo()
    for _ in range(3):
        s = lab[e.row] == lab[e.col]
        n, c = csgraph.connected_components(sparse.coo_matrix((np.ones(s.sum()), (e.row[s], e.col[s])), g.shape), directed=False)
        least = small if small.ndim == 0 else small[np.minimum(lab, len(small) - 1)]
        bad = np.bincount(c)[c] < least
        if not bad.any():
            break
        b = bad[e.row] & ~bad[e.col]
        H = np.zeros((n, int(lab.max()) + 1))
        np.add.at(H, (c[e.row[b]], lab[e.col[b]]), 1)
        m = bad & (H.sum(1) > 0)[c]
        lab = lab.copy()
        lab[m] = H.argmax(1)[c[m]]
    return lab


def backdrop_mask(rgb, tol=22, fill=True):
    """The figure on a plain backdrop."""
    a = rgb.astype(float)
    bg = np.median(np.r_[a[:20].reshape(-1, 3), a[:, :10].reshape(-1, 3), a[:, -10:].reshape(-1, 3)], 0)
    m = cv2.medianBlur((np.linalg.norm(a - bg, axis=2) > tol).astype(np.uint8), 5)
    _, lab, st, _ = cv2.connectedComponentsWithStats(m)
    m = (lab == 1 + st[1:, 4].argmax()).astype(np.uint8)
    if fill:   # holes the drawing closes round (between an arm and the hip) stay open when they are backdrop and large
        inv = 1 - m
        _, lab, st, _ = cv2.connectedComponentsWithStats(inv)
        for i in range(1, len(st)):
            if st[i, 4] < 1500 and not (st[i, 0] == 0 or st[i, 1] == 0):
                m[lab == i] = 1
    return m > 0


def some(p, shape):
    """Triangles drawn filled; `p` (n, 3, 2) in sixteenths of a pixel. Lives here for the helper processes, which load only this file."""
    m = np.zeros(shape, np.uint8)
    for t in p:
        cv2.fillConvexPoly(m, t, 1, shift=4)
    return m


def clay(P, T, view, shape):
    """A plain grey picture of a mesh in a view, for the landmark detector."""
    h, w = shape
    px, d = view.pixels(P), view.depth(P)
    Z = zbuf(px - .5, d, T, h, w)
    hit = Z < 1e8
    z = np.where(hit, Z, np.nan) * view.scale
    gy, gx = np.gradient(z)
    n = np.stack([gx, gy, -np.ones_like(gx)], -1)
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    light = np.array([-.35, -.55, -.75])
    s = np.nan_to_num(np.clip(n @ (light / np.linalg.norm(light)), 0, 1))
    img = np.full((h, w, 3), 190, np.uint8)
    img[hit] = (55 + 175 * s[hit])[:, None]
    return img


def look(P, N, colours, path, box):
    """Front, left and back of coloured points."""
    x0, x1, z0, z1 = box
    H = 900
    W = int(H * (x1 - x0) / (z1 - z0))
    out = []
    for v in ('front', 'left', 'back'):
        ax, _, dr = vp.VIEW_AXES[v]
        X, Y = ((P @ ax - x0) / (x1 - x0) * W).astype(int), ((z1 - P[:, 2]) / (z1 - z0) * H).astype(int)
        ok = (X >= 0) & (X < W) & (Y >= 0) & (Y < H) & ((N @ dr) < 0)
        o = np.argsort(-(P @ dr))
        o = o[ok[o]]
        im = np.zeros((H, W, 3), np.uint8)
        im[Y[o], X[o]] = colours[o] * (.35 + .65 * np.abs(N[o] @ dr))[:, None]
        out.append(cv2.dilate(im, np.ones((2, 2)))[..., ::-1])
    cv2.imwrite(path, np.hstack(out))
