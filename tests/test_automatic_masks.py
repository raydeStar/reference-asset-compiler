"""Procedural swatches keep this test independent of private finished models."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from test_material_sweep import swatch
from compress_textures import read_glb, write_glb
from material_sweep import add_texture, starter, sweep
from studies import Engine
from studies.automask import classify, evidence


def painted(directory, name="Material.001", *, alpha="OPAQUE", factor=1):
    source, _ = swatch(directory)
    doc, binary = read_glb(source.read_bytes())
    blob = bytearray(binary)
    paint = np.full((64, 64, 3), [190, 162, 151], "u1")
    paint[:, 32:] = (178, 121, 42)
    paint[:16, :16] = (40, 160, 173)
    mr = np.full_like(paint, [255, 110, 0])
    mr[:, 32:, 2] = 250
    pbr = {"metallicFactor": factor}
    for slot, array in (("baseColorTexture", paint), ("metallicRoughnessTexture", mr)):
        pbr[slot], _ = add_texture(doc, blob, slot, array, None)
    doc["materials"][0] = {"name": name, "alphaMode": alpha, "pbrMetallicRoughness": pbr}
    doc["buffers"][0]["byteLength"] = len(blob)
    source.write_bytes(write_glb(doc, bytes(blob)))
    return source


def test_anonymous_slot_repeats_and_bakes(tmp_path, monkeypatch):
    source = painted(tmp_path)
    manifest = tmp_path / "recipe.json"
    starter(source, manifest, auto_masks=True, mask_size=64)
    cfg = json.loads(manifest.read_text())
    slot = cfg["materials"]["Material.001"]
    assert cfg["materials"]["Glass"] == {"keep": True}
    path = tmp_path / slot["mask"]
    labels = np.asarray(Image.open(path))
    assert labels.shape == (64, 64)
    assert [slot["labels"][str(i)] for i in labels[[1, 31, 31], [1, 5, 45]]] == [
        "enamel",
        "worn_leather",
        "hardware",
    ]
    other = starter(source, tmp_path / "repeat.json", auto_masks=True, mask_size=64)
    assert (
        other["materials"]["Material.001"]["mask_sha256"]
        == hashlib.sha256(path.read_bytes()).hexdigest()
    )

    def sample(self, prop, p, t, b, foot):
        return np.zeros((len(p), 2), "f"), np.zeros(len(p), "f")

    monkeypatch.setattr(Engine, "sample", sample)
    result = sweep(source, tmp_path / "done.glb", tmp_path / "report.json", manifest)
    assert result["materials"]["Material.001"]["mask_sha256"] == slot["mask_sha256"]
    path.write_bytes(b"stale")
    with pytest.raises(ValueError, match="mask hash"):
        sweep(source, tmp_path / "bad.glb", tmp_path / "bad.json", manifest)


@pytest.mark.parametrize("options", [{"alpha": "BLEND"}, {"factor": 0}, {"name": "Face_skin"}])
def test_ambiguous_unrelated_or_transparent_slots_stay_kept(tmp_path, options):
    source = painted(tmp_path, **options)
    cfg = starter(source, tmp_path / "keep.json", auto_masks=True)
    assert all(row == {"keep": True} for row in cfg["materials"].values())
    assert not list(tmp_path.glob("*.slot-*.png"))


def test_opt_in_only_and_never_overwrite(tmp_path):
    source = painted(tmp_path)
    assert starter(source, tmp_path / "stock.json", studies=True)["materials"]["Material.001"] == {
        "keep": True
    }
    other = tmp_path / "new.json"
    mask = tmp_path / "new.json.slot-0.png"
    mask.write_bytes(b"paint")
    with pytest.raises(FileExistsError):
        starter(source, other, auto_masks=True, mask_size=64)
    assert mask.read_bytes() == b"paint" and not other.exists()
    with pytest.raises(ValueError, match="size"):
        starter(source, other, auto_masks=True, mask_size=9000)
    with pytest.raises(ValueError, match="fitted"):
        starter(source, other, auto_masks=True, raider_masks=tmp_path)


def test_uv_padding_cannot_vote():
    paint = np.full((32, 32, 3), [210, 170, 45], "u1")
    response = np.full((32, 32, 2), [70, 255], "u1")
    used = np.zeros((32, 32), bool)
    used[12:16] = True
    response[used] = (100, 0)
    assert evidence(paint, response, used) is None
    assert evidence(paint, response, ~used)["surface"] == "metal"


def test_metal_trim_survives_discontinuous_response_across_islands():
    # Identical gold paint can carry quite different metal values around a lid.
    colors = [[174, 111, 46], [147, 95, 42], [191, 154, 126], [55, 68, 76],
              [43, 52, 56], [54, 188, 190], [197, 187, 165]]
    paint = np.tile(np.array(colors, "u1"), (24, 1, 1))
    response = np.full((24, len(colors), 2), [42, 36], "u1")
    response[:, 0, 1] = 254
    stats = evidence(paint, response, np.ones(paint.shape[:2], bool))
    labels = classify(paint, response, stats)
    assert labels[0].tolist() == [2, 2, 1, 3, 3, 1, 1]
    # A cool metal seed alone is no license to bronze a warm panel.
    response[:, 0, 1] = 36
    response[:, 3, 1] = 254
    stats = evidence(paint, response, np.ones(paint.shape[:2], bool))
    assert "hardware_chroma" not in stats
    assert classify(paint, response, stats)[0, 1] == 1
