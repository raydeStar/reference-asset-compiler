import hashlib
import json

import numpy as np
import pytest

from reference_asset_compiler import cli, portrait_finish as portrait
from reference_asset_compiler.polish_glb import accessor, append_accessor, faces, read_glb, write_glb


def fixture(tmp_path, op="outline", node=None, extra=None):
    doc = dict(asset={"version": "2.0"}, scenes=[{"nodes": [0]}], nodes=[dict(
        name="head", mesh=0, **(node or {}))], buffers=[{}], bufferViews=[], accessors=[])
    buf = bytearray()
    points = [[-.02, -.012, .04], [.02, -.012, .04], [0, .01, .04], [0, -.03, .04]]
    pos = append_accessor(doc, buf, points, "VEC3")
    normal = append_accessor(doc, buf, [[0, 0, 1]] * 4, "VEC3")
    indices = append_accessor(doc, buf, [0, 1, 2, 0, 3, 1], "SCALAR", 5123, 34963)
    prim = dict(attributes={"POSITION": pos, "NORMAL": normal}, indices=indices)
    doc["meshes"] = [dict(primitives=[prim])]
    doc["buffers"][0]["byteLength"] = len(buf)
    doc.update(extra or {})
    source, config, out = (tmp_path / s for s in ("model.glb", "fit.json", "review"))
    src = write_glb(doc, buf)
    source.write_bytes(src)
    recipe = dict(source_sha256=hashlib.sha256(src).hexdigest(), operation=op,
                  nodes={"head": 1.5 if op == "outline" else True})
    if op == "jaw":
        recipe.update(axis=[0, 0], theta_rad=[-1, 1], height_m=[0, 0], keep_below_m=-.1)
    if op == "proportions":
        recipe.update(origin_m=[0, 0, 0], scale=1)
    config.write_text(json.dumps(recipe))
    return ["portrait-finish", str(source), str(config), str(out)], source, config, out


@pytest.mark.parametrize("op", ["outline", "jaw", "proportions"])
def test_one_static_edit_preserves_original_and_refuses_overwrite(tmp_path, op):
    args, src, recipe, out = fixture(tmp_path, op)
    original = src.read_bytes()
    before, binary = read_glb(original)
    assert cli.main(args) == 0
    candidate = (out / "candidate.glb").read_bytes()
    doc, buf = read_glb(candidate)
    assert buf[:len(binary)] == binary
    assert len(buf) - doc["buffers"][0]["byteLength"] in range(4)
    assert (out / "recipe.json").read_bytes() == recipe.read_bytes()
    report = json.loads((out / "review.json").read_bytes())
    assert report["approved"] is False and report["status"] == "pending_visual_review"
    assert report["output_sha256"] == hashlib.sha256(candidate).hexdigest()
    new = doc["meshes"][-1]["primitives"][0]
    v = accessor(doc, buf, new["attributes"]["POSITION"])
    tri = faces(doc, buf, new)
    prev = accessor(before, binary, 0)
    if op == "outline":
        assert doc["meshes"][0] == before["meshes"][0]
        assert doc["nodes"][0]["children"] == [1]
        assert "KHR_materials_unlit" in doc["extensionsUsed"]
        assert doc["materials"][0]["doubleSided"] is False
        assert np.all(v[:, 2] > .04) and np.all(portrait._cross(v, tri)[:, 2] < 0)
    elif op == "jaw":
        assert v[0, 2] < prev[0, 2]
        np.testing.assert_array_equal(v[2:], prev[2:])
    else:
        assert v[0, 0] < prev[0, 0] and v[1, 0] > prev[1, 0]
    assert cli.main(args) == 2
    assert src.read_bytes() == original and (out / "candidate.glb").read_bytes() == candidate


@pytest.mark.parametrize("change", [
    {"source_sha256": "0" * 64}, {"nodes": {"missing": 1}}, {"nodes": {"head": -2}},
    {"nodes": {"head": float("nan")}}, {"operation": "mystery"}, {"nodes": {}},
])
def test_refuse_mismatched_source_or_unsafe_recipe(tmp_path, change):
    args, _, recipe, out = fixture(tmp_path)
    recipe.write_text(json.dumps({**json.loads(recipe.read_bytes()), **change}))
    assert cli.main(args) == 2 and not out.exists()


@pytest.mark.parametrize("node,extra", [
    ({"scale": [1, 2, 1]}, {}), ({"skin": 0}, {}), ({}, {"animations": [{}]}),
    ({}, {"images": [{"uri": "external.png"}]}),
    ({}, {"nodes": [{"name": "head", "mesh": 0}, {"name": "other", "mesh": 0}]}),
])
def test_unsupported_static_inputs(tmp_path, node, extra):
    args, _, _, out = fixture(tmp_path, node=node, extra=extra)
    assert cli.main(args) == 2 and not out.exists()


def test_guard_jaw_trace_order_and_triangle_orientation(tmp_path, monkeypatch):
    args, _, recipe, out = fixture(tmp_path, "jaw")
    data = json.loads(recipe.read_bytes())
    recipe.write_text(json.dumps(dict(data, theta_rad=[1, -1])))
    assert cli.main(args) == 2 and not out.exists()
    recipe.write_text(json.dumps(data))
    monkeypatch.setattr(portrait, "_jaw", lambda v, n, tri, config: (v * [-1, 1, 1], n))
    assert cli.main(args) == 2 and not out.exists()


def test_split_seam_is_welded_once():
    v = np.array([[0., 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0, 1, 0]])
    points, tri = portrait._hull(v, np.array([[0, 1, 2], [1, 3, 4]]), 1)
    assert len(points) == 4 and len(set(tri[0]) & set(tri[1])) == 2


def test_private_layers_require_exact_bytes_and_vertex_count(tmp_path):
    args, _, recipe, out = fixture(tmp_path)
    payload = np.full((4, 3), .5, dtype="<f4").tobytes()
    digest = hashlib.sha256(payload).hexdigest()
    config = json.loads(recipe.read_bytes())
    config["surface"] = {"colors": {"head": digest}}
    recipe.write_text(json.dumps(config))
    args.extend(["--layers", str(tmp_path)])
    (tmp_path / digest).write_bytes(payload[:-1])
    assert cli.main(args) == 2 and not out.exists()
    (tmp_path / digest).write_bytes(payload)
    assert cli.main(args) == 0
    doc, buf = read_glb((out / "candidate.glb").read_bytes())
    attr = doc["meshes"][0]["primitives"][0]["attributes"]
    np.testing.assert_array_equal(accessor(doc, buf, attr["COLOR_0"]), np.full((4, 3), .5))


def test_paint_repack_preserves_neighbors_and_refuses_shared_views():
    doc = dict(bufferViews=[dict(byteOffset=i, byteLength=4) for i in (0, 4, 8)],
               images=[{"bufferView": 1}], accessors=[{"bufferView": 0}])
    buf = bytearray(b"abcdold!efgh")
    portrait._replace_paint(doc, buf, {1: b"paint"})
    assert buf == b"abcdpaint\0\0\0efgh"
    assert doc["bufferViews"][2]["byteOffset"] == 12
    doc["images"].append({"bufferView": 1})
    with pytest.raises(ValueError, match="dedicated"):
        portrait._replace_paint(doc, buf, {1: b"more"})
