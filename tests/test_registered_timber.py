"""Keep the worktop finish on the timber, including the places a camera cannot see."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import registered_timber as timber
from compress_textures import read_glb
from project_reference_patch import project_patch
from surface_atlas import read_image
from test_reference_patch import repair_fixture


def fixture(tmp_path):
    source, recipe = repair_fixture(tmp_path)
    doc = json.loads(recipe.read_text())
    patch = doc["patches"][0]
    del patch["views"], patch["response"]
    a, b = tmp_path / "face.png", tmp_path / "ends.png"
    # Two artificial swatches, only for testing reconstruction and transport.
    px = np.full((64, 64, 3), [174, 92, 62], "B")
    px[:, 12:22, :] //= 3
    px[31:33, :, :] //= 2
    Image.fromarray(px).save(a)
    Image.fromarray(np.flip(px, axis=1)).save(b)
    patch["timber_wrap"] = t = dict(
        face=a.name,
        face_sha256=hashlib.sha256(a.read_bytes()).hexdigest(),
        ends=b.name,
        ends_sha256=hashlib.sha256(b.read_bytes()).hexdigest(),
        origin=[0, 0, 0],
        along=[1, 0, 0],
        across=[0, 1, 0],
        size_m=[0.012, 0.012, 0.002],
        margin_m=0.003,
        relief_m=0.0009,
        roughness=[0.63, 0.9],
        specular=0.4,
        joints=[[0.5, 0.45]],
    )
    recipe.write_text(json.dumps(doc))
    return source, recipe, t, a, b


def test_scoped_finish_under_light(tmp_path):
    source, recipe, _, _, _ = fixture(tmp_path)
    output = tmp_path / "board.glb"
    receipt = project_patch(source, output, tmp_path / "receipt.json", recipe)
    stats = receipt["statistics"][0]["timber_wrap"][0]
    assert stats["registered_joints"] == 1 and stats["texels"] == 32 * 64
    old, prefix = read_glb(source.read_bytes())
    doc, blob = read_glb(output.read_bytes())
    assert blob.startswith(prefix) and old["meshes"] == doc["meshes"]
    assert old["materials"][1] == doc["materials"][1]
    m = doc["materials"][0]
    pbr = m["pbrMetallicRoughness"]
    response = np.asarray(read_image(doc, blob, pbr["metallicRoughnessTexture"]))
    normal = np.asarray(read_image(doc, blob, m["normalTexture"]))
    assert np.ptp(response[:, :32, 1]) > 30
    assert np.ptp(normal[:, :32, :2]) > 30
    assert np.all(response[:, :32, 2] == 0)
    assert np.all(response[:, :32, 3] == 102)
    assert np.all(response[:, 32:] == 255)
    assert np.ptp(normal[:, 32:, :2]) == 0
    assert (
        m["extensions"]["KHR_materials_specular"]["specularTexture"]
        == pbr["metallicRoughnessTexture"]
    )


def test_board_coordinates_and_register(tmp_path):
    _, _, t, a, b = fixture(tmp_path)
    job = timber.prepare(t, a, b)
    pos = np.array(
        [
            [0.006, 0.006, 0],
            [0, 0.006, 0.001],
            [0.012, 0.006, 0.001],
            [0.006, 0, 0],
            [0.006, 0, 0.001],
            [0.006, 0.012, 0.001],
        ],
        "f",
    )
    face, ends, fold, blend = timber.coordinates(job, pos)
    np.testing.assert_allclose(face[:3, 1], 0.5)
    np.testing.assert_allclose(ends[:3, 0], 0.45)
    np.testing.assert_allclose(ends[1:3, 1], [0.25, 0.75])
    np.testing.assert_array_equal(blend, [0, 1, 1, 0, 0, 0])
    np.testing.assert_array_equal(fold, [0, 0, 0, -1, -1, 1])
    assert face[4, 1] < face[3, 1] and face[5, 1] > 1 - face[3, 1]


@pytest.mark.parametrize(
    "key,value",
    [
        ("origin", [0, np.nan, 0]),
        ("along", [0, 1, 0]),
        ("size_m", [1, 0, -1]),
        ("roughness", [0.9, 0.5]),
        ("specular", 1.4),
        ("margin_m", 0.00001),
        ("relief_m", 0.5),
        ("joints", [[0.3, 0.8], [0.4, 0.6]]),
        ("joints", [[0.9, 0.2]]),
    ],
)
def test_unsafe_registration_rejected(tmp_path, key, value):
    _, _, t, a, b = fixture(tmp_path)
    with pytest.raises(ValueError):
        timber.prepare({**t, key: value}, a, b)


def test_hash_and_scope_required(tmp_path):
    source, recipe, _, _, end = fixture(tmp_path)
    end.write_bytes(b"stale")
    with pytest.raises(ValueError, match="Stale ends"):
        project_patch(source, tmp_path / "out.glb", tmp_path / "out.json", recipe)
    data = json.loads(recipe.read_text())
    del data["patches"][0]["bounds"]
    recipe.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="separate bounds"):
        project_patch(source, tmp_path / "out.glb", tmp_path / "out.json", recipe)
    assert not (tmp_path / "out.glb").exists()


def test_long_edge_overhang_does_not_repaint_recessed_support(tmp_path):
    from project_reference_patch import sample, scope_weight

    _, _, t, a, b = fixture(tmp_path)
    job = timber.prepare(t, a, b)
    # Two cut ends, a point in the fade and a metal lip below each end.
    pos = np.array(
        [
            [0, 0.006, 0.001],
            [0.012, 0.006, 0.001],
            [0, 0.006, 0.0019],
            [0.0003, 0.006, 0.0021],
            [0.0117, 0.006, 0.0021],
        ],
        "f",
    )
    bounds = [[-0.001, -0.001, -0.001], [0.013, 0.013, 0.002]]
    blend = scope_weight(pos, {"bounds": bounds, "feather_m": 0.0002})
    np.testing.assert_allclose(blend, [1, 1, 0.5, 0, 0], atol=1e-5)
    color, normal, response = [
        np.tile(np.array(v, "f"), (len(pos), 1))
        for v in ([40, 50, 60, 255], [0, 0, 1], [172, 83, 240, 211])
    ]
    protected = [arr[3:].copy() for arr in (color, normal, response)]
    along, down = np.tile([0.0, 1.0, 0.0], (5, 1)), np.tile([0.0, 0.0, 1.0], (5, 1))
    stats = timber.apply(job, pos, along, down, blend, 0.2, color, normal, response, sample)
    # The third point is still a cut-end sample. Its scope weight governs
    # transfer strength, while the two recessed supports are outside scope.
    assert stats == {"texels": 3, "end_texels": 3, "registered_joints": 1}
    np.testing.assert_allclose(response[:, 2], [0, 0, 120, 240, 240], atol=0.01)
    assert np.all(response[:, 0] == 172)
    for old, new in zip(protected, (color, normal, response)):
        np.testing.assert_array_equal(old, new[3:])
