"""Fixed portrait surface tests. The optional full bake uses synthetic data only."""

import copy
import io
import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from reference_asset_compiler.polish_glb import (
    accessor,
    append_accessor,
    faces,
    read_glb,
    write_glb,
)
from reference_asset_compiler.polish_workflow import ALLOWED, MUTATES, load_recipe
from reference_asset_compiler.stages import STAGES, StageError, run_stage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import hair_detail as hair
from hair import flow


@pytest.fixture
def portrait():
    # One translated swatch and a separate underlying surface. No private character data.
    png = io.BytesIO()
    Image.new("RGB", (8, 8), (62, 35, 20)).save(png, format="PNG")
    buf = bytearray(png.getvalue())
    doc = dict(
        asset={"version": "2.0"},
        scene=0,
        scenes=[{"nodes": [0, 1]}],
        nodes=[dict(mesh=0, translation=[0, 0.05, 0.08]), dict(name="skin", mesh=1)],
        meshes=[],
        accessors=[],
        bufferViews=[dict(buffer=0, byteLength=len(buf))],
        images=[dict(bufferView=0, mimeType="image/png")],
        textures=[dict(source=0)],
        materials=[
            dict(name="locks", pbrMetallicRoughness={"baseColorTexture": {"index": 0}}),
            dict(name="face"),
        ],
    )
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype="f")
    position = np.c_[(uv - 0.5) * 0.12, np.zeros(4)]
    streams = dict(
        POSITION=append_accessor(doc, buf, position, "VEC3"),
        NORMAL=append_accessor(doc, buf, np.tile([0, 0, 1], (4, 1)), "VEC3"),
        TEXCOORD_0=append_accessor(doc, buf, uv, "VEC2"),
    )
    idx = append_accessor(doc, buf, [0, 1, 2, 0, 2, 3], "SCALAR", 5123, 34963)
    for m in (0, 1):
        doc["meshes"].append(
            dict(primitives=[dict(attributes=streams.copy(), indices=idx, material=m)])
        )
    doc["buffers"] = [dict(byteLength=len(buf))]
    raw = write_glb(doc, buf)
    return raw, dict(
        schema=hair.SCHEMA,
        source_sha256=hair.sha(raw),
        acquisition_provenance="Synthetic fixture",
        tone="warm",
        sections={"crown": "locks"},
    )


@pytest.mark.parametrize("who", ["ennix", "remora"])
def test_registered_recipe(who):
    recipe = load_recipe(ROOT / f"examples/polish/{who}-hair-detail.json", frozen=True)
    (step,) = recipe["steps"]
    assert step["stage"] == "hair-detail" and step["stage"] in ALLOWED & MUTATES
    assert STAGES[step["stage"]]["produces"] == hair.RECEIPT
    cfg = step["config"]
    assert cfg["schema"] == hair.SCHEMA
    assert set(cfg["sections"]) == ({"sweep"} if who == "remora" else {"fringe", "crown"})


@pytest.mark.parametrize(
    "change,reason",
    [
        (dict(source_sha256="0" * 64), "SHA-256"),
        (dict(acquisition_provenance=" "), "acquisition"),
        (dict(sections={"../bad": "locks"}), "sections"),
        (dict(retained_hair=["locks"]), "distinct"),
        (dict(tone="unknown"), "tone"),
        (dict(sections={"sweep": "missing"}), "Missing"),
    ],
)
def test_recipe_fails_before_launch(portrait, change, reason):
    raw, cfg = portrait
    with pytest.raises(ValueError, match=reason):
        hair.build(raw, cfg | change, None)


@pytest.mark.parametrize(
    "fault", ["skins", "animations", "morph", "shared", "rotation", "uv", "alpha", "scale"]
)
def test_unsuitable_portrait_rejected(portrait, fault):
    raw, cfg = portrait
    doc, b = read_glb(raw)
    pr = doc["meshes"][0]["primitives"][0]
    if fault in {"skins", "animations"}:
        doc[fault] = [{}]
    elif fault == "morph":
        pr["targets"] = [{"POSITION": 0}]
    elif fault == "shared":
        doc["nodes"].append(copy.deepcopy(doc["nodes"][0]))
        doc["scenes"][0]["nodes"].append(2)
    elif fault == "rotation":
        doc["nodes"][0]["rotation"] = [0, 0, 1, 0]
    elif fault == "uv":
        pr["attributes"]["TEXCOORD_1"] = 1
    elif fault == "alpha":
        doc["materials"][0]["alphaMode"] = "MASK"
    elif fault == "scale":
        doc["nodes"][0]["translation"] = [0, 1.65, 0]
    with pytest.raises(ValueError):
        hair.portrait(doc, b, cfg)


def test_preserve_corners_and_mirrored_tangents(portrait):
    raw, cfg = portrait
    doc, buf = read_glb(raw)
    selected, skin, _ = hair.portrait(doc, buf, cfg)
    node, mat, attrs, t, rgb = selected["crown"]
    assert len(skin) == 1 and np.allclose(attrs["POSITION"][:, 2], 0.08)
    attrs["TEXCOORD_0"][3] = attrs["TEXCOORD_0"][2]
    geo = flow.charts("crown", attrs, t)
    uv = geo["uv"][geo["t"]]
    assert np.all(np.abs(np.linalg.det(uv[:, 1:] - uv[:, :1])) > 0)
    assert np.array_equal(geo["p"][geo["t"]], attrs["POSITION"][t])
    # Rejoin the seam with a deliberately mirrored tangent frame.
    geo = flow.charts(
        "crown", attrs | {"TEXCOORD_0": np.array([[0, 0], [1, 0], [1, 1], [0, 1]], "f")}, t
    )
    tangents = np.tile(np.array([1, 0, 0, 1], "f"), (2, 3, 1))
    tangents[1, :, 3] = -1
    streams, indices = flow.vertices(geo, {"tan": tangents})
    assert len(streams["POSITION"]) == 6
    assert np.array_equal(streams["POSITION"][indices], attrs["POSITION"][t])
    assert np.array_equal(streams["TANGENT"][indices, 3], tangents[:, :, 3])
    data = bytearray(buf)
    maps = {
        k: buf[: doc["bufferViews"][0]["byteLength"]]
        for k in ("base", "roughness", "normal", "anisotropy")
    }
    finish = hair.material(doc, data, "crown", mat, maps, 0.69, 0.135)
    assert (
        finish["extensions"]["KHR_materials_specular"]["specularTexture"]
        == finish["pbrMetallicRoughness"]["metallicRoughnessTexture"]
    )
    hair.attach(doc, data, node, streams, indices, finish)
    assert data.startswith(buf) and "translation" not in node
    assert doc["nodes"][1] == {"name": "skin", "mesh": 1}
    assert len(doc["images"]) == 5


def test_requires_bound_input_and_fresh_destination(tmp_path, portrait):
    source = tmp_path / "input.glb"
    source.write_bytes(portrait[0])
    with pytest.raises(StageError, match="textures"):
        run_stage("hair-detail", source, tmp_path / "out.glb", tmp_path / "report.json", ROOT)
    with pytest.raises(SystemExit):
        hair.main(
            [
                str(source),
                str(source),
                "report.json",
                "--textures",
                "recipe.json",
                "--blender",
                "blender",
            ]
        )
    assert source.read_bytes() == portrait[0]


@pytest.mark.skipif(
    not os.getenv("RAC_HAIR_TEST_BLENDER"),
    reason="Requires hair extra, local MikkTSpace and Blender",
)
def test_offline_bake(tmp_path, portrait):
    raw, cfg = portrait
    src = tmp_path / "in.glb"
    src.write_bytes(raw)
    recipe = tmp_path / "config.json"
    recipe.write_text(json.dumps(cfg))
    out, report = tmp_path / "out.glb", tmp_path / "receipt.json"
    result = run_stage(
        "hair-detail", src, out, report, ROOT, os.environ["RAC_HAIR_TEST_BLENDER"], textures=recipe
    )
    assert result["ok"], result
    receipt = json.loads(report.read_text())
    assert receipt["output_sha256"] == hair.sha(out.read_bytes())
    assert receipt["flyaways"] > 0 and receipt["added_triangles"] == 64 * receipt["flyaways"]
    assert not receipt["production_ready"] and receipt["visual_acceptance"] == "pending"
    doc, b = read_glb(out.read_bytes())
    old, old_b = read_glb(raw)
    assert b.startswith(old_b) and src.read_bytes() == raw
    assert doc["nodes"][1] == old["nodes"][1]
    assert doc["meshes"][:2] == old["meshes"]
    assert len(doc["nodes"]) == 3
    assert len(doc["images"]) == 5
    for image in doc["images"][1:]:
        view = doc["bufferViews"][image["bufferView"]]
        start = view["byteOffset"]
        png = b[start : start + view["byteLength"]]
        kind = image["name"].split("-")[1]
        assert hair.sha(png) == receipt["sections"]["crown"]["maps_sha256"][kind]
    pr = doc["meshes"][doc["nodes"][0]["mesh"]]["primitives"][0]
    tangent = accessor(doc, b, pr["attributes"]["TANGENT"])
    assert np.allclose(np.linalg.norm(tangent[:, :3], axis=1), 1)
    assert len(faces(doc, b, pr)) == 2
    assert len(faces(doc, b, doc["meshes"][-1]["primitives"][0])) == receipt["added_triangles"]
