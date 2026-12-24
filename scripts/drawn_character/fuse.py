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
if 'chin' in z:                                        # common.head_rules, on the grid
    w = np.maximum(w, zz - z['chin'])
w = np.clip(.5 + w / fade, 0, 1).astype(np.float32)
w = w * w * (3 - 2 * w)
B.fill(tuple(lo.tolist()), tuple((hi - 1).tolist()), B.background, False)       # empty space is not copied: the body's own head would stay in blocks
B.copyFromArray(b * (1 - w) + h * w, ijk=tuple(lo.tolist()))
P, Q = B.convertToQuads()
T = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]]).astype(np.int32)
f = np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])
if np.einsum('ij,ij->', f.astype(float), P[T[:, 0]].astype(float)) < 0:     # outward
    T = T[:, ::-1]
np.savez(W + '/body/fused.npz', P=P, T=T)
print('FUSED', len(P), 'vertices')
