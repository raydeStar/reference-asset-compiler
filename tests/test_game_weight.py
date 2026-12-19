"""rac game-weight: reduce a finished character part by part, keeping attributes and morphs exact."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from reference_asset_compiler import game_weight, portrait_finish
from reference_asset_compiler.polish_glb import accessor, append_accessor, faces, read_glb, write_glb


def _grid(n=12, seam=True):
    """An n x n quad grid in the XY plane (a gentle dome), cut down the middle into two UV islands."""
    xs = np.linspace(-.1, .1, n)
    points, uv, index = [], [], {}
    for j, y in enumerate(xs):
        for i, x in enumerate(xs):
            z = .02 * np.cos(x * 10) * np.cos(y * 10)
            sides = (0, 1) if seam and i == n // 2 else ((0,) if i <= n // 2 or not seam else (1,))
            for side in sides:
                index[i, j, side] = len(points)
                points.append((x, y, z))
                uv.append(((i / (n - 1) * .45 + .55 * side) if seam else i / (n - 1), j / (n - 1)))
    triangles = []
    for j in range(n - 1):
        for i in range(n - 1):
            side = 0 if i < n // 2 or not seam else 1
            a, b = index[i, j, side], index[i + 1, j, side]
            c, d = index[i + 1, j + 1, side], index[i, j + 1, side]
            triangles += [(a, b, c), (a, c, d)]
    points = np.array(points)
    normals = np.tile([0., 0, 1], (len(points), 1))
    return dict(POSITION=points, NORMAL=normals, TEXCOORD_0=np.array(uv)), np.array(triangles, np.int64)


def _glb(path: Path, *, morph=True, outline=True):
    attributes, triangles = _grid()
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])], nodes=[], meshes=[],
               materials=[dict(name="Skin"), dict(name="Comic ink outline")], accessors=[], bufferViews=[],
               buffers=[dict(byteLength=0)])
    buffer = bytearray()
    prim = dict(attributes={k: append_accessor(doc, buffer, v.astype("<f4"), "VEC3" if v.shape[1] == 3 else "VEC2")
                            for k, v in attributes.items()},
                indices=append_accessor(doc, buffer, triangles.astype("<u2").ravel(), "SCALAR", 5123, 34963),
                material=0)
    if morph:
        delta = np.zeros_like(attributes["POSITION"])
        delta[:, 2] = attributes["POSITION"][:, 0] * 2                      # a tilt every vertex carries exactly
        prim["targets"] = [{"POSITION": append_accessor(doc, buffer, delta.astype("<f4"), "VEC3")}]
    doc["meshes"].append(dict(name="Skin", primitives=[prim]))
    doc["nodes"].append(dict(name="Skin", mesh=0, children=[1] if outline else []))
    if outline:
        shell, shell_faces, _ = game_weight.hull(attributes["POSITION"], triangles, 1.6)
        hull = dict(attributes={"POSITION": append_accessor(doc, buffer, shell.astype("<f4"), "VEC3")},
                    indices=append_accessor(doc, buffer, shell_faces.astype("<u2").ravel(), "SCALAR", 5123, 34963),
                    material=1)
        if morph:
            hull["targets"] = [{"POSITION": append_accessor(doc, buffer, np.zeros_like(shell).astype("<f4"),
                                                            "VEC3")}]
        doc["meshes"].append(dict(name="Skin | ink outline", primitives=[hull]))
        doc["nodes"].append(dict(name="Skin | ink outline", mesh=1))
    else:
        del doc["nodes"][0]["children"]
    doc["buffers"][0]["byteLength"] = len(buffer)
    path.write_bytes(write_glb(doc, buffer))
    return attributes, triangles


def _identity_answer(job):
    """What a decimator that removed nothing would answer."""
    return dict(points=job["points"], faces=job["faces"], wedge_uv=job.get("wedge_uv"))


def test_a_reduction_that_keeps_every_point_gives_the_source_back_exactly():
    attributes, triangles = _grid()
    job = game_weight.prepare(attributes, triangles)
    kept, result, stats = game_weight.map_back(attributes, job, _identity_answer(job))
    assert stats["uv_exact_corners"] == stats["corners"] == triangles.size
    assert stats["seam_repicked_corners"] == 0 and stats["island_crossing_triangles"] == 0
    assert {tuple(sorted(t)) for t in kept[result]} == {tuple(sorted(t)) for t in triangles}


def test_a_corner_given_the_other_islands_uv_takes_its_own_islands_vertex():
    attributes, triangles = _grid()
    job = game_weight.prepare(attributes, triangles)
    answer = _identity_answer(job)
    seam = np.flatnonzero(job["locked"])[0]
    face = int(np.flatnonzero((job["faces"] == seam).any(axis=1))[0])
    corner = int(np.flatnonzero(job["faces"][face] == seam)[0])
    members = np.flatnonzero(job["point_of"] == seam)
    island = job["chart"][job["corners"][face]]
    other = [v for v in members if job["chart"][v] != island[corner]][0]
    answer["wedge_uv"] = answer["wedge_uv"].copy()
    answer["wedge_uv"][face, corner] = attributes["TEXCOORD_0"][other]   # the seam's other side
    kept, result, stats = game_weight.map_back(attributes, job, answer)
    assert stats["seam_repicked_corners"] == 1
    assert stats["island_crossing_triangles"] == 0
    assert stats["uv_exact_corners"] == triangles.size - 1


def test_seam_points_are_the_points_whose_vertices_carry_more_than_one_uv():
    attributes, triangles = _grid(seam=True)
    job = game_weight.prepare(attributes, triangles)
    seam_x = job["points"][job["locked"], 0]
    assert len(seam_x) == 12 and np.allclose(seam_x, seam_x[0])
    plain, plain_triangles = _grid(seam=False)
    assert not game_weight.prepare(plain, plain_triangles)["locked"].any()


def test_the_shell_matches_the_portrait_routes_ink_outline():
    attributes, triangles = _grid()
    ours, our_faces, _ = game_weight.hull(attributes["POSITION"], triangles, 1.6)
    theirs, their_faces = portrait_finish._hull(attributes["POSITION"], triangles, 1.6)
    assert np.allclose(ours, theirs, atol=1e-9)
    assert np.array_equal(our_faces, their_faces)


def test_a_part_extracted_and_spliced_back_is_unchanged(tmp_path):
    _glb(tmp_path / "m.glb", morph=False, outline=False)
    doc, binary = read_glb((tmp_path / "m.glb").read_bytes())
    part = game_weight.extract_part(doc, binary, "Skin")
    buffer = bytearray(binary)
    game_weight.splice_part(doc, buffer, "Skin", part)
    primitive = doc["meshes"][0]["primitives"][0]
    before_doc, before_bin = read_glb((tmp_path / "m.glb").read_bytes())
    before = before_doc["meshes"][0]["primitives"][0]
    for name in ("POSITION", "NORMAL", "TEXCOORD_0"):
        assert np.array_equal(accessor(doc, buffer, primitive["attributes"][name]),
                              accessor(before_doc, before_bin, before["attributes"][name]))
    assert np.array_equal(faces(doc, buffer, primitive), faces(before_doc, before_bin, before))
    assert doc["materials"][primitive["material"]]["name"] == "Skin"


def test_the_plan_names_every_shell_and_only_parts_the_model_has(tmp_path):
    _glb(tmp_path / "m.glb")
    plan = dict(schema=game_weight.PLAN_SCHEMA, parts={"Skin": 100})
    with pytest.raises(ValueError, match="outline_mm"):
        game_weight.reduce_glb(tmp_path / "m.glb", plan)
    with pytest.raises(ValueError, match="does not have"):
        game_weight.reduce_glb(tmp_path / "m.glb", dict(plan, parts={"Coat": 10}, outline_mm={"Skin": 1.6}))
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(dict(plan, rebake=["Coat"])))
    with pytest.raises(ValueError, match="rebake"):
        game_weight.load_plan(path)


def _pymeshlab_python():
    candidates = [os.environ.get("RAC_PYMESHLAB_PYTHON"), sys.executable]
    for candidate in filter(None, candidates):
        probe = subprocess.run([candidate, "-c", "import pymeshlab"], capture_output=True)
        if probe.returncode == 0:
            return candidate
    return None


@pytest.mark.skipif(importlib.util.find_spec("scipy") is None, reason="scipy")
def test_a_reduced_model_keeps_its_morph_and_seam_exact_and_rebuilds_its_shell(tmp_path):
    python = _pymeshlab_python()
    if python is None:
        pytest.skip("No interpreter with PyMeshLab (set RAC_PYMESHLAB_PYTHON)")
    attributes, triangles = _glb(tmp_path / "m.glb")
    plan = dict(schema=game_weight.PLAN_SCHEMA, parts={"Skin": 120}, outline_mm={"Skin": 1.6})
    doc, binary, report = game_weight.reduce_glb(tmp_path / "m.glb", plan, python=python)
    primitive = doc["meshes"][0]["primitives"][0]
    points = accessor(doc, binary, primitive["attributes"]["POSITION"])
    delta = accessor(doc, binary, primitive["targets"][0]["POSITION"])
    entry = report["parts"]["Skin"]["primitives"][0]
    assert entry["triangles_after"] <= 140 < entry["triangles_before"]
    assert entry["seam_points_kept"] == entry["seam_points"] == 12
    assert entry["island_crossing_triangles"] == 0 and entry["uv_exact_corners"] == entry["corners"]
    assert np.allclose(delta[:, 2], points[:, 0] * 2, atol=1e-7)          # the morph came with every vertex
    source = {tuple(p) for p in np.asarray(attributes["POSITION"], "<f4")}
    assert all(tuple(p) in source for p in points)
    shell = doc["meshes"][1]["primitives"][0]
    assert len(faces(doc, binary, shell)) == len(faces(doc, binary, primitive))
    assert len(shell["targets"]) == 1
    assert report["outlines"]["Skin"]["width_mm"] == 1.6


def _hair_cards(path: Path, count=6, rows=24, columns=6):
    """Twisted, waved strips whose UVs tile u across [0, 1] and run v from 0 to 1, as card hair does."""
    rng = np.random.default_rng(3)
    points, uv, triangles = [], [], []
    for card in range(count):
        base, twist = len(points), rng.uniform(-1, 1)
        for j in range(rows):
            t = j / (rows - 1)
            for i in range(columns):
                s = i / (columns - 1)
                angle = twist * t * 2 + card * .9
                points.append(((s - .5) * .03 * np.cos(angle) + card * .01, t * .15,
                               (s - .5) * .03 * np.sin(angle) + .02 * np.sin(t * 6 + card) + .4 * (s - .5) ** 2))
                uv.append(((card + s) / count, t))
        for j in range(rows - 1):
            for i in range(columns - 1):
                a = base + j * columns + i
                triangles += [(a, a + 1, a + columns + 1), (a, a + columns + 1, a + columns)]
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])], nodes=[dict(name="cards", mesh=0)],
               meshes=[], materials=[dict(name="hair")], accessors=[], bufferViews=[], buffers=[dict(byteLength=0)])
    buffer = bytearray()
    prim = dict(attributes={"POSITION": append_accessor(doc, buffer, np.array(points, "<f4"), "VEC3"),
                            "TEXCOORD_0": append_accessor(doc, buffer, np.array(uv, "<f4"), "VEC2")},
                indices=append_accessor(doc, buffer, np.array(triangles, "<u2").ravel(), "SCALAR", 5123, 34963),
                material=0)
    doc["meshes"].append(dict(name="cards", primitives=[prim]))
    doc["buffers"][0]["byteLength"] = len(buffer)
    path.write_bytes(write_glb(doc, buffer))


@pytest.mark.skipif(not os.environ.get("RAC_BLENDER"), reason="Set RAC_BLENDER for real Blender checks")
def test_blenders_collapse_keeps_card_uvs_inside_the_range_the_part_used(tmp_path):
    # Ennix K's crown came back from the collapse at u 1.0085 (four UV loops outside 0-1 at the rig gate). With the
    # texture repeating, those corners sample the far side of the atlas. These cards, unheld, reach v -0.009 and 1.010.
    _hair_cards(tmp_path / "cards.glb")
    script = Path(__file__).resolve().parents[1] / "scripts" / "blender" / "decimate_part.py"
    run = subprocess.run([os.environ["RAC_BLENDER"], "-b", "--factory-startup", "--python", str(script), "--",
                          str(tmp_path / "cards.glb"), str(tmp_path / "out.glb"), str(tmp_path / "out.json"), "240"],
                         capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stdout[-2000:]
    doc, binary = read_glb((tmp_path / "out.glb").read_bytes())
    uv = accessor(doc, binary, doc["meshes"][0]["primitives"][0]["attributes"]["TEXCOORD_0"])
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["triangles_after"] <= 260
    assert uv.min() >= 0 and uv.max() <= 1
    assert report["uv_clamped_loops"] > 0                                  # the fixture does overshoot unheld
