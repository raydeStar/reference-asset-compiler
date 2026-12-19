"""rac paint-match: garment colours graded to the authority's swatches, the painted detail kept."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from reference_asset_compiler import paint_match as pm
from reference_asset_compiler.polish_glb import accessor, append_accessor, read_glb, write_glb

NAVY = (36, 45, 60)          # Ennix K's coat, near enough
SLATE = (64, 66, 70)         # the turnaround's coat
COPPER = (176, 102, 44)      # edging painted in another colour


def _texture(size=64):
    """A navy cloth with brush noise and a copper stripe down the middle columns."""
    rng = np.random.default_rng(7)
    a = np.clip(np.array(NAVY, float) + rng.normal(0, 6, (size, size, 1)), 0, 255)
    a[:, 28:36] = COPPER
    out = io.BytesIO()
    Image.fromarray(a.astype(np.uint8)).save(out, "PNG")
    return out.getvalue()


def _glb(path: Path, shared=False, skin=None, tinted=False):
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0])], nodes=[dict(name="Coat", mesh=0)],
               meshes=[], materials=[], textures=[dict(source=0)], images=[], accessors=[], bufferViews=[],
               buffers=[dict(byteLength=0)])
    buffer = bytearray()
    points = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0]], "<f4")
    uv = np.array([[0, 0], [1, 0], [1, 1], [0, 1]], "<f4")
    prim = dict(attributes={"POSITION": append_accessor(doc, buffer, points, "VEC3"),
                            "TEXCOORD_0": append_accessor(doc, buffer, uv, "VEC2")},
                indices=append_accessor(doc, buffer, np.array([0, 1, 2, 0, 2, 3], "<u2"), "SCALAR", 5123, 34963),
                material=0)
    if tinted:
        prim["attributes"]["COLOR_0"] = append_accessor(doc, buffer, np.full((4, 3), .5, "<f4"), "VEC3")
    doc["meshes"].append(dict(name="Coat", primitives=[prim]))
    if skin is not None:
        # a second quad with no texture: factor x vertex colour, both linear, as a face rig's skin is
        doc["nodes"].append(dict(name="Face", mesh=1))
        doc["scenes"][0]["nodes"].append(1)
        face = dict(attributes={"POSITION": append_accessor(doc, buffer, points + [2, 0, 0], "VEC3"),
                                "COLOR_0": append_accessor(doc, buffer, np.tile(np.array(skin[1], "<f4"), (4, 1)),
                                                           "VEC3")},
                    indices=append_accessor(doc, buffer, np.array([0, 1, 2, 0, 2, 3], "<u2"), "SCALAR", 5123,
                                            34963), material=1)
        doc["meshes"].append(dict(name="Face", primitives=[face]))
    image = _texture()
    buffer.extend(b"\0" * (-len(buffer) % 8))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=len(buffer), byteLength=len(image)))
    buffer.extend(image)
    doc["images"].append(dict(bufferView=len(doc["bufferViews"]) - 1, mimeType="image/png"))
    doc["materials"].append(dict(name="Coat cloth", pbrMetallicRoughness=dict(baseColorTexture=dict(index=0))))
    if skin is not None:
        doc["materials"].append(dict(name="Skin", pbrMetallicRoughness=dict(baseColorFactor=skin[0] + [1])))
    if shared:
        doc["materials"].append(dict(name="Collar", pbrMetallicRoughness=dict(baseColorTexture=dict(index=0))))
    doc["buffers"][0]["byteLength"] = len(buffer)
    path.write_bytes(write_glb(doc, buffer))
    return points


def _authority(path: Path):
    a = np.full((40, 80, 3), 200, np.uint8)
    a[5:35, 5:35] = SLATE
    a[18, 10:30] = (10, 10, 10)            # a seam the trim drops
    Image.fromarray(a).save(path)


def _plan(tmp_path: Path, **extra):
    _authority(tmp_path / "art.png")
    plan = dict(schema=pm.PLAN_SCHEMA, authority=dict(path="art.png"),
                materials={"Coat cloth": dict(swatches=[[5, 5, 35, 35]])}, **extra)
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return tmp_path / "plan.json"


def _base_colour(path: Path) -> np.ndarray:
    doc, binary = read_glb(path.read_bytes())
    image = doc["images"][doc["textures"][0]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return np.asarray(Image.open(io.BytesIO(binary[start:start + view["byteLength"]])).convert("RGB"), float)


def _hue(pixels):
    return pm.srgb_to_lab(pixels / 255)[..., 1:].reshape(-1, 2).mean(0)


def test_lab_round_trip_and_known_values():
    rgb = np.random.default_rng(1).random((2000, 3))
    assert np.abs(pm.lab_to_srgb(pm.srgb_to_lab(rgb)) - rgb).max() < 1e-9
    assert pm.srgb_to_lab(np.array([.5, .5, .5]))[0] == pytest.approx(53.39, abs=.01)


def test_the_garment_meets_the_swatch_and_keeps_its_painted_detail(tmp_path):
    points = _glb(tmp_path / "in.glb")
    report = pm.run(tmp_path / "in.glb", _plan(tmp_path), tmp_path / "out.glb")
    entry = report["materials"]["Coat cloth"]
    assert entry["delta_e_after"] < 3
    assert entry["luminance"]["after"] > 1.4 * entry["luminance"]["before"]
    before, after = _base_colour(tmp_path / "in.glb"), _base_colour(tmp_path / "out.glb")
    cloth = np.r_[0:28, 36:64]
    # the brush noise keeps its order: a brighter texel stays brighter
    b, a = before[:, cloth].mean(2).ravel(), after[:, cloth].mean(2).ravel()
    assert np.corrcoef(b, a)[0, 1] > .95
    # copper keeps its hue: its a*b* moves far less than the cloth's
    cloth_shift = np.linalg.norm(_hue(after[:, cloth]) - _hue(before[:, cloth]))
    copper_shift = np.linalg.norm(_hue(after[:, 28:36]) - _hue(before[:, 28:36]))
    assert copper_shift < .1 * cloth_shift
    # geometry is carried over byte for byte
    doc, binary = read_glb((tmp_path / "out.glb").read_bytes())
    assert np.array_equal(accessor(doc, binary, doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"]), points)
    assert report["authority"]["sha256"] == pm._sha(tmp_path / "art.png")


def test_strength_zero_changes_nothing_but_the_encoding(tmp_path):
    _glb(tmp_path / "in.glb")
    pm.run(tmp_path / "in.glb", _plan(tmp_path, strength=0), tmp_path / "out.glb")
    assert np.abs(_base_colour(tmp_path / "out.glb") - _base_colour(tmp_path / "in.glb")).max() <= 1


@pytest.mark.parametrize("problem, setup", [
    ("no materials named", lambda plan: plan["materials"].update({"Cape": dict(swatches=[[0, 0, 4, 4]])})),
    ("outside the", lambda plan: plan["materials"]["Coat cloth"].update(swatches=[[70, 30, 90, 50]])),
    ("has changed", lambda plan: plan["authority"].update(sha256="0" * 64)),
    ("swatches are boxes", lambda plan: plan["materials"]["Coat cloth"].update(swatches=[[9, 9, 3, 3]])),
])
def test_bad_plans_are_refused(tmp_path, problem, setup):
    _glb(tmp_path / "in.glb")
    path = _plan(tmp_path)
    plan = json.loads(path.read_text(encoding="utf-8"))
    setup(plan)
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(pm.PaintMatchError, match=problem):
        pm.run(tmp_path / "in.glb", path, tmp_path / "out.glb")
    assert not (tmp_path / "out.glb").exists()


def test_an_image_shared_with_a_material_outside_the_plan_is_refused(tmp_path):
    _glb(tmp_path / "in.glb", shared=True)
    with pytest.raises(pm.PaintMatchError, match="shares its base-colour image"):
        pm.run(tmp_path / "in.glb", _plan(tmp_path), tmp_path / "out.glb")


def test_a_material_can_be_matched_to_another_as_seen_with_its_vertex_colour(tmp_path):
    # Ennix's hands carried a more saturated orange than his painted face; the face's colour is its base colour
    # times its vertex colour, so the target must include both.
    factor, vertex = [.6, .3, .2], [.8, .7, .6]
    _glb(tmp_path / "in.glb", skin=(factor, vertex))
    plan = dict(schema=pm.PLAN_SCHEMA, materials={"Coat cloth": dict(like="Skin")})
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    report = pm.run(tmp_path / "in.glb", tmp_path / "plan.json", tmp_path / "out.glb")
    entry = report["materials"]["Coat cloth"]
    seen = pm.srgb_to_lab(pm.linear_to_srgb(np.array(factor) * np.array(vertex)))
    assert np.allclose(entry["lab"]["target"], seen, atol=.05)
    assert entry["target_from"] == "like Skin" and report["authority"] is None
    assert entry["delta_e_after"] < 3


def test_a_tinted_material_is_not_graded(tmp_path):
    _glb(tmp_path / "in.glb", tinted=True)
    with pytest.raises(pm.PaintMatchError, match="tints its texture"):
        pm.run(tmp_path / "in.glb", _plan(tmp_path), tmp_path / "out.glb")


@pytest.mark.parametrize("entry, problem", [
    (dict(), "give swatches"),
    (dict(swatches=[[5, 5, 35, 35]], like="Skin"), "give swatches"),
    (dict(like="Coat cloth"), "does not grade"),
])
def test_each_material_names_one_target(tmp_path, entry, problem):
    _authority(tmp_path / "art.png")
    plan = dict(schema=pm.PLAN_SCHEMA, authority=dict(path="art.png"), materials={"Coat cloth": entry})
    (tmp_path / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(pm.PaintMatchError, match=problem):
        pm.load_plan(tmp_path / "plan.json")
