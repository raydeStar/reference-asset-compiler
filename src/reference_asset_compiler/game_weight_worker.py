"""Decimation worker for ``game_weight``: quadric edge collapse onto existing vertices, with PyMeshLab.

Run as ``python game_weight_worker.py jobs.npz answers.npz`` by an interpreter that has PyMeshLab. Optimal
placement is off, so every vertex of a result is one of the job's own points. A job with a UV per triangle
corner uses the texture-aware collapse, which keeps UV seams; MeshLab only gives every corner the texture
index that collapse needs when it reads a file, so such a job goes in through an OBJ. Each answer carries the
distances from the job's points to the result's surface (Hausdorff, sampled at the points), in model units.
"""
import os
import sys
import tempfile

import numpy as np
import pymeshlab as ml


def _load(ms, points, faces, wedge_uv, folder, locked):
    # Locked points are coloured black and every other point white; only triangles of white points are selected.
    colour = np.where(locked[:, None], 0.0, 1.0) * np.ones((1, 3))
    if wedge_uv is None:
        ms.add_mesh(ml.Mesh(vertex_matrix=points, face_matrix=faces.astype(np.int32),
                            v_color_matrix=np.column_stack((colour, np.ones(len(points))))))
        return
    uv = wedge_uv.reshape(-1, 2)
    with open(os.path.join(folder, "m.mtl"), "w") as handle:
        handle.write("newmtl m\nmap_Kd t.png\n")
    path = os.path.join(folder, "m.obj")
    with open(path, "w") as handle:
        handle.write("mtllib m.mtl\nusemtl m\n")
        # 9 significant digits bring every float32 back exactly, so results can be matched to source points.
        handle.write("".join("v %.9g %.9g %.9g %g %g %g\n" % (*p, *c) for p, c in zip(points, colour)))
        handle.write("".join("vt %.9g %.9g\n" % tuple(t) for t in uv))
        handle.write("".join("f %d/%d %d/%d %d/%d\n" % (a + 1, 3 * i + 1, b + 1, 3 * i + 2, c + 1, 3 * i + 3)
                             for i, (a, b, c) in enumerate(faces)))
    ms.load_new_mesh(path)


def decimate(points, faces, wedge_uv, goal, locked):
    """Collapse to about ``goal`` triangles. A locked point never moves or goes: MeshLab collapses only inside the
    selection and leaves every vertex of an unselected triangle as it is, so the triangles round a locked point
    are left out of the selection."""
    with tempfile.TemporaryDirectory(prefix="rac-gw-") as folder:
        ms = ml.MeshSet()
        _load(ms, points, faces, wedge_uv, folder, locked)
        source = ms.current_mesh_id()
        _load(ms, points, faces, wedge_uv, folder, locked)    # a second read keeps the texture indices a copy loses
        ms.apply_filter("compute_selection_by_condition_per_vertex", condselect="(r > 127)")
        # MeshLab's "inclusive" selects a triangle only when all three of its points are selected.
        ms.apply_filter("compute_selection_transfer_vertex_to_face", inclusive=True)
        # The goal counts the whole part; the collapse's target counts only the selected triangles.
        goal = max(4, int(goal) - (ms.current_mesh().face_number() - ms.current_mesh().selected_face_number()))
        if wedge_uv is not None:
            ms.apply_filter("meshing_decimation_quadric_edge_collapse_with_texture", targetfacenum=int(goal),
                            qualitythr=0.5, extratcoordw=1.0, preserveboundary=True, boundaryweight=2.0,
                            optimalplacement=False, preservenormal=True, planarquadric=True, selected=True)
        else:
            ms.apply_filter("meshing_decimation_quadric_edge_collapse", targetfacenum=int(goal), qualitythr=0.5,
                            preserveboundary=True, boundaryweight=2.0, preservenormal=True,
                            preservetopology=False, optimalplacement=False, planarquadric=True, autoclean=True,
                            selected=True)
        result = ms.current_mesh_id()
        mesh = ms.current_mesh()
        answer = dict(points=mesh.vertex_matrix().copy(), faces=mesh.face_matrix().copy(),
                      uv=mesh.wedge_tex_coord_matrix().copy() if wedge_uv is not None else None)
        distance = ms.get_hausdorff_distance(sampledmesh=source, targetmesh=result, samplevert=True,
                                             sampleedge=False, sampleface=False)
        answer["dist"] = np.array([distance["max"], distance["mean"], distance["RMS"]])
        return answer


def main(source, target):
    with np.load(source) as data:
        count = int(data["count"])
        out = {}
        for i in range(count):
            wedge = data[f"uv{i}"] if f"uv{i}" in data else None
            locked = data[f"locked{i}"].astype(bool) if f"locked{i}" in data else np.zeros(len(data[f"points{i}"]), bool)
            answer = decimate(data[f"points{i}"], data[f"faces{i}"], wedge, int(data[f"goal{i}"]), locked)
            out[f"points{i}"] = answer["points"]
            out[f"faces{i}"] = answer["faces"].astype("<i4")
            out[f"dist{i}"] = answer["dist"]
            if answer["uv"] is not None:
                out[f"uv{i}"] = answer["uv"]
    np.savez(target, **out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
