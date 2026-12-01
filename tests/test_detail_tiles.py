"""Detail tiles repeat without a seam, carry physical relief, and say which classes got none."""

import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from detail_tiles import PIXELS_PER_METRE, make_tiles, maps_from_height, pores_height, srgb_encoded

from reference_asset_compiler.stages import STAGES, StageError, prepare_detail_tiles

PROFILE = {"schema": "rac.surface-response.v1", "classes": {
    "dry_cream_limestone": {"roughness": [0.64, 0.91], "metallic": 0, "specular": 0.62, "pattern": "pores",
                            "pitch_mm": 3.8, "slope": 0, "retain_normal": 1},
    "pale_dry_oak": {"roughness": [0.53, 0.77], "metallic": 0, "specular": 0.76, "pattern": "smooth",
                     "pitch_mm": 2.5, "slope": 0, "retain_normal": 1},
    "tarred_rope": {"roughness": [0.7, 0.9], "metallic": 0, "specular": 0.5, "pattern": "fibres",
                    "pitch_mm": 1.5, "slope": 0.2, "retain_normal": 1}}}


def step_across(plane, axis):
    """Mean step between neighbours inside the tile, and the step from its last line back to its first."""
    inside = np.abs(np.diff(plane, axis=axis)).mean()
    wrap = np.abs(np.take(plane, 0, axis=axis) - np.take(plane, -1, axis=axis)).mean()
    return float(inside), float(wrap)


def test_the_tile_repeats_without_a_seam():
    height, grain = pores_height(512, 3.8, seed=8)
    normal, rough = maps_from_height(height, grain)
    for plane in (height, normal[..., 0], normal[..., 1], rough):
        for axis in (0, 1):
            inside, wrap = step_across(plane, axis)
            assert wrap < 1.35 * inside, "the tile's edge must be no rougher than its middle"


def test_the_relief_is_millimetres_not_a_guess():
    height, grain = pores_height(512, 3.8, seed=8)
    normal, rough = maps_from_height(height, grain)
    tilt = np.degrees(np.arccos(np.clip(normal[..., 2], -1, 1)))
    assert 0.05 < float(height.std()) < 0.3, "dressed stone: a tenth of a millimetre or two of relief"
    assert 0.3 < float(height.max() - height.min()) < 2.5
    assert 2.0 < float(np.percentile(tilt, 90)) < 15.0, "grain, not orange peel and not glass"
    assert float(height.min()) < -0.5 and float(height.max()) < 0.5, "pits are cut into the face, not raised from it"
    assert 0.4 < float(rough.mean()) < 0.6 and rough[height < -0.3].mean() > rough.mean(), "pits are rougher"


def test_a_finer_pitch_makes_finer_and_more_pits():
    def pits_in(pitch):
        height, _ = pores_height(512, pitch, seed=8)
        count, _ = cv2.connectedComponents((height < -0.2).astype(np.uint8))
        return count - 1
    assert pits_in(8.0) >= 3, "even the coarsest stone has pits in a tile this size"
    assert pits_in(2.0) > 4 * pits_in(8.0), "a quarter of the pitch is sixteen times the pits to an area"
    coarse = np.abs(np.fft.fft2(pores_height(512, 8.0, seed=8)[0]))
    fine = np.abs(np.fft.fft2(pores_height(512, 2.0, seed=8)[0]))
    frequency = np.hypot(np.fft.fftfreq(512)[:, None], np.fft.fftfreq(512)[None, :])

    def centre(spectrum):
        return float((spectrum * frequency).sum() / spectrum.sum())

    assert centre(fine) > 1.5 * centre(coarse)


def test_one_seed_one_tile():
    first, _ = pores_height(256, 3.8, seed=8)
    again, _ = pores_height(256, 3.8, seed=8)
    other, _ = pores_height(256, 3.8, seed=9)
    assert np.array_equal(first, again) and not np.allclose(first, other)


def test_a_colour_sampler_gets_the_roughness_back():
    linear = np.linspace(0.0, 1.0, 256)
    stored = np.round(srgb_encoded(linear) * 255) / 255
    decoded = np.where(stored <= 0.04045, stored / 12.92, ((stored + 0.055) / 1.055) ** 2.4)
    assert float(np.abs(decoded - linear).max()) < 0.01


def write_profile(folder, profile=PROFILE):
    path = folder / "material-response.json"
    path.write_text(json.dumps(profile), encoding="utf-8")
    return path


def test_the_stage_makes_tiles_for_pitted_classes_and_names_the_rest(tmp_path):
    output, report = tmp_path / "detail-tiles.json", tmp_path / "detail-tiles.report.json"
    result = make_tiles(write_profile(tmp_path), output, report, size=512, seed=8)
    manifest = json.loads(output.read_text(encoding="utf-8"))
    assert manifest["schema"] == "rac.detail-tiles.v1" and manifest["size"] == 512
    assert manifest["tile_m"] == pytest.approx(512 / PIXELS_PER_METRE), "the tile shrinks with its size; the grain does not"
    assert list(manifest["classes"]) == ["dry_cream_limestone"]
    assert set(result["classes_without"]) == {"pale_dry_oak", "tarred_rope"}
    assert "smooth" in result["classes_without"]["pale_dry_oak"] and "fibres" in result["classes_without"]["tarred_rope"]
    stone = manifest["classes"]["dry_cream_limestone"]
    for key, relative in stone["files"].items():
        path = tmp_path / relative
        assert path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == stone["sha256"][key]
    normal = cv2.imread(str(tmp_path / stone["files"]["normal"]), cv2.IMREAD_UNCHANGED)
    assert normal.shape == (512, 512, 3) and normal.dtype == np.uint16
    assert float(normal[..., 0].mean()) > 60000, "blue (stored first by OpenCV) is the normal's up"
    rough = cv2.imread(str(tmp_path / stone["files"]["roughness_srgb"]), cv2.IMREAD_UNCHANGED)
    assert rough.dtype == np.uint8 and 170 < float(rough.mean()) < 200, "a half, sRGB-encoded, is about 188"
    assert json.loads(report.read_text(encoding="utf-8")) == result
    assert result["requires_fixed_view_review"] is True and result["profile_sha256"] == hashlib.sha256((tmp_path / "material-response.json").read_bytes()).hexdigest()


def test_a_profile_with_nothing_to_make_is_an_error_not_an_empty_manifest(tmp_path):
    smooth = {"schema": PROFILE["schema"], "classes": {"pale_dry_oak": PROFILE["classes"]["pale_dry_oak"]}}
    output = tmp_path / "tiles.json"
    with pytest.raises(ValueError, match="No class in this profile"):
        make_tiles(write_profile(tmp_path, smooth), output, tmp_path / "report.json", size=512)
    assert not output.exists()


def test_bad_sizes_other_files_and_earlier_candidates_are_refused(tmp_path):
    profile = write_profile(tmp_path)
    with pytest.raises(ValueError, match="pixels across"):
        make_tiles(profile, tmp_path / "a.json", tmp_path / "a.report.json", size=1000)
    (tmp_path / "b.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Keep prior candidates"):
        make_tiles(profile, tmp_path / "b.json", tmp_path / "b.report.json", size=512)
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"schema": "something-else", "classes": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="surface profile"):
        make_tiles(other, tmp_path / "c.json", tmp_path / "c.report.json", size=512)


def test_the_stage_takes_a_size_and_a_seed_and_refuses_an_odd_size():
    assert prepare_detail_tiles({})["arguments"] == []
    assert prepare_detail_tiles({"resolution": 2048, "seed": 3})["arguments"] == ["--resolution", "2048", "--seed", "3"]
    with pytest.raises(StageError, match="4096 to the metre"):
        prepare_detail_tiles({"resolution": 768})
    stage = STAGES["detail-tiles"]
    assert stage["output_suffix"] == ".json" and stage["produces"] == "reference-asset-compiler.detail-tiles.v1"
