"""Find smooth short stretches on the acquired locks, in a clean background Blender instance."""

import sys
from pathlib import Path

import numpy as np
from mathutils import Vector, geometry
from mathutils.bvhtree import BVHTree


def trace(path, key):
    with np.load(path / (key + ".npz")) as archive:
        geom = dict(archive)
    faces = geom["t"]
    points = geom["p"]
    normals = [Vector(v).normalized() for v in geom["n"]]
    verts = [Vector(v) for v in points]
    tree = BVHTree.FromPolygons(verts, faces, all_triangles=True)
    f = [tuple(Vector(v) for v in tri) for tri in geom["fiber"]]

    def frame(q, t):
        i, j, k = faces[t]
        x, y, z = verts[i], verts[j], verts[k]
        n = geometry.barycentric_transform(
            q, x, y, z, normals[i], normals[j], normals[k]
        ).normalized()
        tangent = geometry.barycentric_transform(q, x, y, z, *f[t]).normalized()
        return n, tangent

    fp = points[faces]
    area = np.linalg.norm(np.cross(fp[:, 1] - fp[:, 0], fp[:, 2] - fp[:, 0]), axis=1).astype("d")
    prob = area / area.sum()
    rng = np.random.default_rng(8245)
    points_out = []
    ids = []
    for t in rng.choice(len(faces), size=6200, p=prob):
        v = Vector(rng.dirichlet([1.0, 1.0, 1.0]) @ fp[t])
        normal, direction = frame(v, t)
        # Discard the inner shells. An eyebrow needn't grow out of a parting.
        radial = (v - Vector((0, 0.030, 0))).normalized()
        if normal.dot(radial) < 0.32:
            continue
        if tree.ray_cast(v + normal * 0.00015, normal, 0.038)[0] is not None:
            continue
        if key == "sweep" and v.y < -0.082:
            continue
        if key == "fringe" and v.y < 0.038:
            continue
        if key == "crown" and v.y < -0.04:
            continue
        step = float(rng.uniform(0.00130, 0.00265))
        if rng.random() < 0.22:
            direction = -direction
        pathrow = [[*v, *normal]]
        for j in range(22):
            goal = v + direction * step
            near, n, next_face, dist = tree.find_nearest(goal, step * 0.62)
            if near is None:
                break
            sn, fd = frame(near, next_face)
            if normal.dot(sn) < 0.78 or abs(fd.dot(direction)) < 0.50:
                break
            if direction.dot(fd) < 0:
                fd = -fd
            if (near - v).length < step * 0.65:
                break
            v = near
            normal = sn
            direction = direction * 0.78 + fd * 0.22
            direction = (direction - direction.dot(normal) * normal).normalized()
            pathrow.append([*v, *normal])
        if len(pathrow) < 13:
            continue
        # Use only measured points. Variable lengths adapt to the short hair at the ear.
        line = np.array(pathrow)
        length = len(line)
        row = np.array(
            [np.interp(np.linspace(0, length - 1, 17), np.arange(length), z) for z in line.T]
        ).T
        points_out.append(row)
        ids.append(t)
    print(key, len(ids), "possible accents. The comb has been selective.", flush=True)
    np.savez(path / (key + "-paths.npz"), lines=np.array(points_out), ids=np.array(ids))


if __name__ == "__main__":
    folder, *keys = sys.argv[sys.argv.index("--") + 1 :]
    for key in keys:
        trace(Path(folder), key)
