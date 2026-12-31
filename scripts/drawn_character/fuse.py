"""The body scan, the close-up head scan and the ears -> one closed surface, so there is no join to see.

  blender -b --factory-startup --python fuse.py -- <character folder> [voxel_mm]

Reads body/fuse-in.npz, writes body/fused.npz. All three become distance fields; near the join the body's fades into the
head's, and the ears are added. Blender is used for its OpenVDB. CPU, under a minute.
"""
import sys

import numpy as np
import openvdb as vdb

a = sys.argv[sys.argv.index('--') + 1:]
W, voxel = a[0], float(a[1] if len(a) > 1 else 1.3) / 1000
BAND = 9
z = np.load(W + '/body/fuse-in.npz')
tr = vdb.createLinearTransform(voxelSize=voxel)


def field(k):
    return vdb.FloatGrid.createLevelSetFromPolygons(z[k + '_V'].astype(np.float32), triangles=z[k + '_T'].astype(np.uint32), transform=tr, halfWidth=BAND)


zs, xs, fade = z['join']                               # the head rules above zs and within xs of the middle
B, H = field('body'), field('head')
V = z['head_V']
top = z['body_V'][(z['body_V'][:, 2] > zs) & (np.abs(z['body_V'][:, 0]) < np.abs(V[:, 0]).max() + .04)]      # its head goes, however far the nose sticks out
V = np.concatenate([V, top])
lo = np.floor((V.min(0) - .02) / voxel).astype(int)
hi = np.ceil((V.max(0) + .02) / voxel).astype(int)


def dense(g):
    q = np.empty(hi - lo, np.float32)
    g.copyToArray(q, ijk=tuple(lo.tolist()))
    return q


b, h = dense(B), dense(H)
for e in ('ear_l', 'ear_r'):
    if e + '_V' in z:
        q = dense(field(e))
        t = np.clip(.5 + (h - q) / .004, 0, 1)         # a soft crease where the ear meets the head
        h = h * (1 - t) + q * t - .001 * t * (1 - t)
x, zz = np.abs(np.arange(lo[0], hi[0]) * voxel)[:, None, None], (np.arange(lo[2], hi[2]) * voxel)[None, None, :]
w = np.minimum(zz - zs, xs - x)
if 'apart' in z:                                       # common.head_rules, on the grid
    A, at = z['apart'], z['apart_at']
    for k in range(3):                                 # linear in between, one direction at a time
        p = np.clip((np.arange(lo[k], hi[k]) * voxel - at[k]) / at[3], 0, A.shape[k] - 1.001)
        i, f = p.astype(int), (p % 1).astype(np.float32).reshape([-1 if j == k else 1 for j in range(3)])
        A = np.take(A, i, k) * (1 - f) + np.take(A, i + 1, k) * f
    w = np.minimum(w, A)
if 'chin' in z:
    w = np.maximum(w, zz - z['chin'])
w = np.clip(.5 + w / fade, 0, 1).astype(np.float32)
w = w * w * (3 - 2 * w)
B.fill(tuple(lo.tolist()), tuple((hi - 1).tolist()), B.background, False)       # empty space is not copied: the body's own head would stay in blocks
B.copyFromArray(b * (1 - w) + h * w, ijk=tuple(lo.tolist()))
for i in range(sum(k.endswith('_H') for k in z.files)):   # pieces.levels: the surface laid even, what stood out of it cut off, gaps in it filled
    H, on, (x0, z0, cell) = z[f'level{i}_H'], z[f'level{i}_in'] > 0, z[f'level{i}_at']
    h_, hs, d_, ds = z[f'level{i}_side']                  # across the picture, and away from it: which axis, and which way along it
    h_, d_ = int(h_), int(d_)
    box = np.zeros((2, 3))
    box[:, h_] = np.sort(hs * np.array([x0, x0 + H.shape[1] * cell]))
    box[:, d_] = np.sort(ds * np.array([H[on].min() - .03, H[on].max() + .012]))
    box[:, 2] = z0 - H.shape[0] * cell, z0
    lo, hi = np.floor(box[0] / voxel).astype(int), np.ceil(box[1] / voxel).astype(int)
    q = dense(B).transpose(h_, d_, 2)
    X, Y, Z = (np.arange(lo[k], hi[k]) * voxel * s for k, s in ((h_, hs), (d_, ds), (2, 1)))
    u, v = np.clip((X - x0) / cell, 0, H.shape[1] - 1.001), np.clip((z0 - Z) / cell, 0, H.shape[0] - 1.001)
    a, b, s, t = u.astype(int)[:, None], v.astype(int)[None], (u % 1)[:, None], (v % 1)[None]
    h = (H[b, a] * (1 - s) + H[b, a + 1] * s) * (1 - t) + (H[b + 1, a] * (1 - s) + H[b + 1, a + 1] * s) * t
    front = h[:, None, :] - Y[None, :, None]                      # above 0 in front of the even surface
    new = np.minimum(np.maximum(q, front), np.maximum(front, -front - .006))
    q = np.where(on[b, a][:, None, :], np.clip(new, -BAND * voxel, BAND * voxel), q).astype(np.float32)
    q = np.ascontiguousarray(q.transpose(np.argsort([h_, d_, 2])))
    B.fill(tuple(lo.tolist()), tuple((hi - 1).tolist()), B.background, False)
    B.copyFromArray(q, ijk=tuple(lo.tolist()))
P, Q = B.convertToQuads()
T = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]]).astype(np.int32)
f = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
if np.einsum('ij,ij->', f.astype(float), P[T[:, 0]].astype(float)) < 0:     # outward
    T = T[:, ::-1]
np.savez(W + '/body/fused.npz', P=P, T=T)
print('FUSED', len(P), 'vertices')
