"""GLSL Studies is optional. Verify the ordinary stage without a graphics driver."""

import hashlib
import json
import os
import sys
from pathlib import Path, PureWindowsPath

import numpy as np
from PIL import Image
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from test_material_sweep import swatch
from compress_textures import read_glb
from material_sweep import PROFILE, STUDIES, starter, sweep, validate_class
from studies import Engine, PROGRAMS, ROOT, assignment_path
from surface_atlas import read_image


def mixed(tmp_path):
    source, old = swatch(tmp_path)
    cfg = tmp_path / "studies.json"
    starter(source, cfg, studies=True)
    data = json.loads(cfg.read_text())
    names = [
        "glove_leather",
        "canvas",
        "worn_steel",
        "hardware",
        "wood_grain",
        "board_concrete",
        "skin_relief",
    ]
    labels = np.repeat(np.arange(1, 8, dtype="u1"), 32)
    mask = tmp_path / "seven.png"
    Image.fromarray(np.tile(labels, (224, 1))).save(mask)
    data["materials"]["Hand-painted"] = {
        "mask": mask.name,
        "size": 224,
        "mask_sha256": hashlib.sha256(mask.read_bytes()).hexdigest(),
        "labels": {str(i): name for i, name in enumerate(names, 1)},
    }
    cfg.write_text(json.dumps(data))
    return source, cfg


def test_assignment_references_across_windows_drives(tmp_path):
    directory = PureWindowsPath("C:/exports")
    for path in (
        PureWindowsPath("D:/profiles/studies.json"),
        PureWindowsPath("//nas/art/skin.png"),
    ):
        reference = assignment_path(path, directory)
        assert directory / reference == path
    assert assignment_path(tmp_path / "mask.png", tmp_path) == "mask.png"


def test_programs_are_bundled_and_opt_in(tmp_path):
    src, _ = swatch(tmp_path)
    cfg = tmp_path / "default.json"
    starter(src, cfg)
    assert (
        json.loads(cfg.read_text())["profile_sha256"]
        == hashlib.sha256(PROFILE.read_bytes()).hexdigest()
    )
    classes = json.loads(STUDIES.read_text())["classes"]
    for prop in classes.values():
        validate_class(prop)
    assert set(PROGRAMS) <= {p["pattern"] for p in classes.values()}
    assert classes["skin"]["pattern"] == "pores"
    assert all((ROOT / name).is_file() for paths in PROGRAMS.values() for name in paths)
    with pytest.raises(ValueError, match="Candidate06"):
        starter(src, tmp_path / "bad.json", raider_masks=tmp_path)


def test_dispatch_and_keep(tmp_path, monkeypatch):
    source, cfg = mixed(tmp_path)
    calls = []

    def sample(self, prop, p, t, b, foot):
        calls.append(prop["pattern"])
        assert p.max() <= 12.01
        return np.full((len(p), 2), 0.1, "f"), np.zeros(len(p), "f")

    monkeypatch.setattr(Engine, "sample", sample)
    target = tmp_path / "baked.glb"
    sweep(source, target, tmp_path / "run.json", cfg)
    assert set(calls) == set(PROGRAMS)
    d, b = read_glb(target.read_bytes())
    doc, old = read_glb(source.read_bytes())
    assert b.startswith(old)
    assert d["materials"][1] == doc["materials"][1]
    assert d["meshes"] == doc["meshes"]


def test_missing_driver_fails_closed(tmp_path, monkeypatch):
    source, cfg = mixed(tmp_path)
    monkeypatch.setitem(sys.modules, "moderngl", None)
    with pytest.raises(ValueError, match="studies extra"):
        sweep(source, tmp_path / "out.glb", tmp_path / "out.json", cfg)
    assert not (tmp_path / "out.glb").exists()
    assert not (tmp_path / "out.json").exists()


@pytest.mark.skipif(os.environ.get("RAC_TEST_GLSL") != "1", reason="requires OpenGL 4.3")
def test_real_shader_replay(tmp_path):
    source, cfg = mixed(tmp_path)
    for i in range(2):
        output = tmp_path / f"{i}.glb"
        receipt = sweep(source, output, tmp_path / f"{i}.json", cfg)
        assert set(receipt["studies"]["program_sha256"]) == set(PROGRAMS)
        d, b = read_glb(output.read_bytes())
        m = d["materials"][0]
        n = np.asarray(read_image(d, b, m["normalTexture"])).astype("f") / 127.5 - 1
        assert np.max(np.abs(np.linalg.norm(n, axis=2) - 1)) < 0.008
        for strip in np.split(n, 7, axis=1):
            assert np.std(strip[:, :, :2]) > 0.001
    assert (tmp_path / "0.glb").read_bytes() == (tmp_path / "1.glb").read_bytes()


@pytest.mark.skipif(os.environ.get("RAC_TEST_GLSL") != "1", reason="requires OpenGL 4.3")
@pytest.mark.parametrize("pattern", ["glsl_hardware", "glsl_metal"])
def test_scuffs_are_repeatable_without_tiling_or_mirroring(pattern):
    # Check repeated *locations*, since even a change in darkness can leave a stamp visible.
    grid = np.mgrid[-2:2:256j, -2:2:256j].reshape(2, -1).T.astype("f")
    p = np.column_stack([grid, np.zeros(len(grid), "f")])
    prop = {"pattern": pattern, "pitch_mm": 1.0, "slope": 0.04}
    t = np.tile(np.array([1, 0, 0], "f"), (len(p), 1))
    b = np.tile(np.array([0, 1, 0], "f"), (len(p), 1))
    foot = np.full(len(p), 0.012, "f")
    with Engine() as engine:

        def markings(offset):
            slope, rough = engine.sample(prop, p + np.array(offset, "f"), t, b, foot)
            assert np.isfinite(rough).all()
            return np.linalg.norm(slope, axis=1)

        original = markings((0, 0, 0))
        assert np.array_equal(original, markings((0, 0, 0)))
        assert np.count_nonzero(original > 0.01) > 100
        for shift in [(2, 0, 0), (0, 2, 0), (0, 0, 8)]:
            assert abs(np.corrcoef(original, markings(shift))[0, 1]) < 0.2


def test_automatic_selection_keeps_ambiguous_slots(tmp_path):
    from compress_textures import write_glb

    src, _ = swatch(tmp_path)
    doc, blob = read_glb(src.read_bytes())
    doc["materials"] = [
        {"name": name}
        for name in (
            "Leather",
            "Fabric",
            "Steel",
            "Buckles",
            "Oak",
            "skin",
            "Body-Skin",
            "Upholstery",
            "Face_skin",
            "cloth + steel",
            "painted",
        )
    ]
    src.write_bytes(write_glb(doc, blob))
    cfg = tmp_path / "auto.json"
    starter(src, cfg, studies=True)
    slots = json.loads(cfg.read_text())["materials"]
    assert [v.get("class") for v in slots.values()] == [
        "worn_leather",
        "canvas",
        "worn_steel",
        "hardware",
        "wood_grain",
        "skin_relief",
        "skin_relief",
        "upholstery",
        None,
        None,
        None,
    ]
    assert all(slots[n] == {"keep": True} for n in ("Face_skin", "cloth + steel", "painted"))


def test_fitted_skin_masks_guard_face_clothing_and_hair():
    from studies.raider import skin_masks

    # Cheek, eyelid, beard, throat, nape, ear, and a leather lookalike.
    p = np.array(
        [
            (31, 1665, 106),
            (31, 1690, 115),
            (12, 1635, 110),
            (0, 1540, 60),
            (30, 1600, -35),
            (75, 1670, 12),
            (400, 1120, 20),
        ],
        "f",
    )
    rgb = np.tile([200, 128, 82], (len(p), 1)).astype("u1")
    response = np.tile([255, 130, 0, 115], (len(p), 1)).astype("u1")
    labels = np.full(len(p), 7)
    masks = skin_masks("FACE_skin", p, rgb, response, labels)
    assert np.flatnonzero(masks["face"]).tolist() == [0]
    assert np.flatnonzero(masks["neck_and_ear"]).tolist() == [3, 4, 5]
    assert not np.any(masks["face"] * masks["neck_and_ear"])
    response[:, 3] = 74
    assert not skin_masks("Raider repaired ear", p, rgb, response, labels)["repaired_ear"].any()
    response[:, 3] = 115
    labels[-1] = 4
    assert skin_masks("Material.001", p, rgb, response, labels)["forearms"][-1] == 0
    labels[-1] = 7
    assert skin_masks("Material.001", p, rgb, response, labels)["forearms"][-1] == 1


def test_fitted_layout_binds_source_and_mask_assignments():
    from studies.raider import assignments, MASKS, SOURCE, validate_layout

    rows = assignments("raider-v2")
    for name, digest in MASKS.items():
        if digest:
            rows[name].update(mask=name + ".png", mask_sha256=digest)
    cfg = dict(study_layout="raider-v2", source_sha256=SOURCE, materials=rows)
    validate_layout(cfg, "p", "p")
    assert rows["FACE_skin"]["labels"]["7"] == "skin_relief"
    assert rows["Material.001"]["labels"]["7"] == "skin_relief"
    assert "FACE_skin" not in assignments("raider-v1")
    rows["FACE_skin"]["mask_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="Different assignment"):
        validate_layout(cfg, "p", "p")


def test_automatic_skin_is_opt_in_and_bakes(tmp_path, monkeypatch):
    from compress_textures import write_glb

    src, _ = swatch(tmp_path)
    doc, blob = read_glb(src.read_bytes())
    doc["materials"][0]["name"] = "Skin"
    src.write_bytes(write_glb(doc, blob))
    stock = tmp_path / "stock.json"
    starter(src, stock)
    assert json.loads(stock.read_text())["materials"]["Skin"] == {"keep": True}
    cfg = tmp_path / "automatic.json"
    starter(src, cfg, studies=True)
    data = json.loads(cfg.read_text())
    data["materials"]["Skin"]["size"] = 64
    cfg.write_text(json.dumps(data))

    def sample(self, prop, p, t, b, foot):
        assert prop["pattern"] == "glsl_skin"
        return np.full((len(p), 2), 0.02, "f"), np.zeros(len(p), "f")

    monkeypatch.setattr(Engine, "sample", sample)
    report = sweep(src, tmp_path / "finished.glb", tmp_path / "report.json", cfg)
    assert report["materials"]["Skin"]["mode"] == "atlas"
    assert report["materials"]["Glass"]["mode"] == "kept"


def test_filtered_study_relief_is_reported(tmp_path, monkeypatch):
    src, cfg = mixed(tmp_path)

    def filtered(self, prop, p, t, b, foot):
        return np.zeros((len(p), 2), "f"), np.zeros(len(p), "f")

    monkeypatch.setattr(Engine, "sample", filtered)
    receipt = sweep(src, tmp_path / "filtered.glb", tmp_path / "receipt.json", cfg)
    for region in receipt["materials"]["Hand-painted"]["classes"].values():
        assert region["relief_texels"] == 0 and region["warning"]
