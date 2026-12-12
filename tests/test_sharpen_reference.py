"""A registered picture is enlarged with its marks kept and its tone put back.

The network itself needs a GPU and the painter's environment, so it is stood in
for here by a plain enlargement that misbehaves the way the real one was
measured to: it adds fine detail and it moves colour. Everything the stage does
around the network is the real code.
"""

import hashlib
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import sharpen_reference
from sharpen_reference import (ONE_WAY_LIMIT, SCALE, check_proportion, fine_detail, proportion, restore_tone,
                               sharpen, tone_shift, tone_sigma)

from reference_asset_compiler.stages import STAGES, StageError, prepare_sharpen_reference


def blocks(size=120, seed=3):
    """Six flat blocks of different stone colour with a little grain: a registered picture in miniature."""
    rng = np.random.default_rng(seed)
    picture = np.zeros((size, size, 3), np.float32)
    for row in range(2):
        for column in range(3):
            tone = rng.uniform(110, 170, 3)
            picture[row * size // 2:(row + 1) * size // 2, column * size // 3:(column + 1) * size // 3] = tone
    return np.clip(picture + rng.normal(0, 2.0, picture.shape), 0, 255).astype(np.uint8)


def misbehaving_upscale(picture, cast=(3.5, 0.5, -1.0), seed=5):
    """Four times the size, with fine marks the source never had and a colour cast across the whole picture."""
    rng = np.random.default_rng(seed)
    big = cv2.resize(picture.astype(np.float32), None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)
    marks = rng.normal(0, 9.0, big.shape[:2]).astype(np.float32)[..., None]
    drift = np.linspace(-3, 3, big.shape[1], dtype=np.float32)[None, :, None]
    return np.clip(big + marks + drift + np.array(cast, np.float32), 0, 255).astype(np.uint8)


def test_tone_comes_back_and_the_marks_stay():
    picture = blocks()
    enlarged = misbehaving_upscale(picture)
    sigma = tone_sigma(picture.shape)
    before = tone_shift(picture, enlarged, sigma)
    fixed = restore_tone(picture, enlarged, sigma)
    after = tone_shift(picture, fixed, sigma)
    assert max(abs(value) for value in before["mean_shift_bgr"]) > 3.0, "the stand-in must move colour, or this proves nothing"
    assert max(abs(value) for value in after["mean_shift_bgr"]) < 0.15
    assert after["broad_rms_levels"] < 0.25 * before["broad_rms_levels"]
    assert fine_detail(fixed) == pytest.approx(fine_detail(enlarged), rel=0.03), "the tone step must not blur the marks"
    assert fixed.shape == enlarged.shape


def test_an_enlargement_with_the_right_tone_is_left_alone():
    picture = blocks()
    honest = cv2.resize(picture, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)
    fixed = restore_tone(picture, honest, tone_sigma(picture.shape))
    assert float(np.abs(fixed - honest.astype(np.float32)).max()) < 1.5


def test_each_block_keeps_its_own_colour_not_the_pictures_average():
    picture = blocks()
    enlarged = misbehaving_upscale(picture)
    fixed = restore_tone(picture, enlarged, tone_sigma(picture.shape))
    size = picture.shape[0]
    for row in range(2):
        for column in range(3):
            inner = (slice(row * size // 2 + 12, (row + 1) * size // 2 - 12), slice(column * size // 3 + 12, (column + 1) * size // 3 - 12))
            large = tuple(slice(part.start * SCALE, part.stop * SCALE) for part in inner)
            assert np.allclose(fixed[large].reshape(-1, 3).mean(0), picture[inner].reshape(-1, 3).mean(0), atol=0.6)


def test_tone_is_restored_over_a_hundred_and_twentieth_of_the_picture():
    assert tone_sigma((1440, 1440, 3)) == pytest.approx(12.0)
    assert tone_sigma((720, 1440, 3)) == pytest.approx(12.0)
    assert tone_sigma((64, 64, 3)) == 2.0, "a thumbnail still gets a real blur"


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """The stage with the network replaced: same files, same hashes, same refusals."""
    source = tmp_path / "stone.png"
    cv2.imwrite(str(source), blocks())
    weights = tmp_path / "RealESRGAN_x4plus.pth"
    weights.write_bytes(b"not the real weights")
    python = tmp_path / "python.exe"
    python.write_bytes(b"")
    calls = []

    def fake(python_path, weights_path, source_path, target_path, timeout=900):
        calls.append((str(python_path), str(weights_path), str(source_path), str(target_path)))
        cv2.imwrite(str(target_path), misbehaving_upscale(cv2.imread(str(source_path))))
        return {"seconds": 0.1, "peak_vram_mib": 1}

    monkeypatch.setattr(sharpen_reference, "upscale", fake)
    monkeypatch.setattr(sharpen_reference, "WEIGHTS_SHA256", hashlib.sha256(weights.read_bytes()).hexdigest())
    return {"source": source, "weights": weights, "python": python, "calls": calls, "folder": tmp_path}


def test_the_stage_writes_the_picture_and_says_what_it_did(stand_in):
    output, report = stand_in["folder"] / "sharp.png", stand_in["folder"] / "sharp.json"
    result = sharpen(stand_in["source"], output, report, stand_in["python"], stand_in["weights"])
    written = json.loads(report.read_text(encoding="utf-8"))
    assert written == result and written["schema"] == "reference-asset-compiler.sharpened-reference.v1"
    assert cv2.imread(str(output)).shape[:2] == (120 * SCALE, 120 * SCALE) and written["output_size"] == [480, 480]
    assert written["source_sha256"] == hashlib.sha256(stand_in["source"].read_bytes()).hexdigest()
    assert written["output_sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert max(abs(value) for value in written["tone"]["after"]["mean_shift_bgr"]) < 0.3
    assert max(abs(value) for value in written["tone"]["before"]["mean_shift_bgr"]) > 3.0
    assert written["fine_detail"]["times_the_source"] > 3 and written["fine_detail"]["kept_through_the_tone_step"] > 0.95
    assert written["requires_fixed_view_review"] is True and written["production_grade"] is False
    assert len(stand_in["calls"]) == 1, "one run of the network: a failure is reported, not retried"
    assert not list(stand_in["folder"].glob("*upscaled-raw*")), "the raw enlargement is not left beside the picture"


def test_a_candidate_already_there_is_not_written_over(stand_in):
    output, report = stand_in["folder"] / "sharp.png", stand_in["folder"] / "sharp.json"
    output.write_bytes(b"earlier")
    with pytest.raises(ValueError, match="Keep prior candidates"):
        sharpen(stand_in["source"], output, report, stand_in["python"], stand_in["weights"])
    assert output.read_bytes() == b"earlier" and not stand_in["calls"]


def test_other_weights_are_refused_before_anything_runs(stand_in):
    stand_in["weights"].write_bytes(b"some other network")
    with pytest.raises(ValueError, match="not the RealESRGAN_x4plus weights"):
        sharpen(stand_in["source"], stand_in["folder"] / "a.png", stand_in["folder"] / "a.json", stand_in["python"], stand_in["weights"])
    assert not stand_in["calls"]


def test_a_picture_with_holes_or_already_at_sheet_size_is_refused(stand_in):
    holed = np.dstack([blocks(), np.full((120, 120), 255, np.uint8)])
    holed[10:20, 10:20, 3] = 0
    cv2.imwrite(str(stand_in["folder"] / "holed.png"), holed)
    with pytest.raises(ValueError, match="transparent"):
        sharpen(stand_in["folder"] / "holed.png", stand_in["folder"] / "b.png", stand_in["folder"] / "b.json", stand_in["python"], stand_in["weights"])
    cv2.imwrite(str(stand_in["folder"] / "big.png"), np.zeros((16, 2049, 3), np.uint8))
    with pytest.raises(ValueError, match="needs no enlarging"):
        sharpen(stand_in["folder"] / "big.png", stand_in["folder"] / "c.png", stand_in["folder"] / "c.json", stand_in["python"], stand_in["weights"])
    with pytest.raises(ValueError, match="PNG"):
        sharpen(stand_in["source"], stand_in["folder"] / "d.jpg", stand_in["folder"] / "d.json", stand_in["python"], stand_in["weights"])
    assert not stand_in["calls"]


def test_a_network_that_returns_the_wrong_size_is_an_error_and_leaves_nothing(stand_in, monkeypatch):
    def wrong(python_path, weights_path, source_path, target_path, timeout=900):
        cv2.imwrite(str(target_path), np.zeros((100, 100, 3), np.uint8))
        return {}
    monkeypatch.setattr(sharpen_reference, "upscale", wrong)
    output, report = stand_in["folder"] / "e.png", stand_in["folder"] / "e.json"
    with pytest.raises(ValueError, match="not four times"):
        sharpen(stand_in["source"], output, report, stand_in["python"], stand_in["weights"])
    assert not output.exists() and not report.exists() and not list(stand_in["folder"].glob("*upscaled-raw*"))


def studio_tree(root, python=True, weights=True):
    import os
    place = root / ".venv-hy3d21" / ("Scripts" if os.name == "nt" else "bin")
    place.mkdir(parents=True)
    if python:
        (place / ("python.exe" if os.name == "nt" else "python")).write_bytes(b"")
    checkpoints = root / "upstream" / "Hunyuan3D-2.1" / "hy3dpaint" / "ckpt"
    checkpoints.mkdir(parents=True)
    if weights:
        (checkpoints / "RealESRGAN_x4plus.pth").write_bytes(b"")
    return root


def test_the_stage_finds_the_painters_python_and_weights_in_the_studio_tree(tmp_path):
    prepared = prepare_sharpen_reference({}, studio_tree(tmp_path / "studio"))["arguments"]
    assert prepared[0] == "--torch-python" and ".venv-hy3d21" in prepared[1]
    assert prepared[2] == "--weights" and prepared[3].endswith("RealESRGAN_x4plus.pth")
    other = tmp_path / "other-python.exe"
    other.write_bytes(b"")
    assert prepare_sharpen_reference({"torch_python": str(other)}, tmp_path / "studio")["arguments"][1] == str(other.resolve())


def test_a_studio_tree_without_them_is_refused_by_name(tmp_path):
    with pytest.raises(StageError, match="painter's Python"):
        prepare_sharpen_reference({}, studio_tree(tmp_path / "a", python=False))
    with pytest.raises(StageError, match="RealESRGAN_x4plus.pth"):
        prepare_sharpen_reference({}, studio_tree(tmp_path / "b", weights=False))


def test_the_stage_is_registered_as_a_gpu_stage_that_writes_a_png():
    stage = STAGES["sharpen-reference"]
    assert stage["output_suffix"] == ".png" and stage["produces"] == "reference-asset-compiler.sharpened-reference.v1"
    assert stage["estimate"]["free_vram_mib"] >= 3072, "the network peaked at 2.9 GiB on the wall it was proved on"
    source = (Path(__file__).resolve().parents[1] / "src" / "reference_asset_compiler" / "stages.py").read_text(encoding="utf-8")
    line = next(text for text in source.split("gpu_stages = (", 1)[1].split(")", 1)[:1])
    assert '"sharpen-reference"' in line, "the stage must wait its turn for the workstation's one GPU"


# A picture flattened out of an angled view: stopped before anything runs, unless the material runs one way.

def grain(size=480, seed=7):
    """Stone blocks with fine grain the same both ways: a face-on registered picture in miniature."""
    rng = np.random.default_rng(seed)
    fine = cv2.GaussianBlur(rng.normal(0, 1, (size, size)).astype(np.float32), (0, 0), 1.0)
    picture = np.zeros((size, size, 3), np.float32)
    for row in range(4):
        for column in range(3):
            picture[row * size // 4:(row + 1) * size // 4, column * size // 3:(column + 1) * size // 3] = rng.uniform(100, 170, 3)
    return np.clip(picture + (fine / fine.std() * 12)[..., None], 0, 255).astype(np.uint8)


def stretched(picture, factor, across=True):
    """The middle of a picture stretched `factor` times, at its own size: what flattening a steep view does."""
    height, width = picture.shape[:2]
    if across:
        big = cv2.resize(picture, (int(width * factor), height), interpolation=cv2.INTER_CUBIC)
        left = (big.shape[1] - width) // 2
        return big[:, left:left + width]
    big = cv2.resize(picture, (width, int(height * factor)), interpolation=cv2.INTER_CUBIC)
    top = (big.shape[0] - height) // 2
    return big[top:top + height]


def test_a_face_on_picture_reads_the_same_both_ways():
    for seed in range(4):
        measured = check_proportion(grain(seed=seed))
        assert measured["verdict"] == "even" and 0.85 < measured["down_over_across"] < 1.15
        assert measured["tiles"] >= 24 and measured["limit"] == ONE_WAY_LIMIT


def test_stretching_a_picture_shows_in_the_measure_by_about_as_much():
    picture = grain()
    assert proportion(stretched(picture, 2.0))["down_over_across"] == pytest.approx(2.0, rel=0.15)
    assert proportion(stretched(picture, 2.0, across=False))["down_over_across"] == pytest.approx(0.5, rel=0.15)
    assert proportion(stretched(picture, 1.25))["down_over_across"] < ONE_WAY_LIMIT, "a slight stretch is not stopped"


def test_edge_padding_and_a_flat_backdrop_are_not_measured():
    picture = grain(size=720)
    picture[:, :160] = picture[:, 160:161]           # the edge copied outward, as registered pictures are padded
    picture[:, -160:] = picture[:, -161:-160]
    picture[:60] = 200                               # and a flat backdrop above
    measured = check_proportion(picture)
    assert measured["verdict"] == "even", "streaks that are padding are not the picture's detail"
    assert measured["share_of_picture_measured"] < 0.5


def test_too_little_subject_is_said_and_not_stopped():
    measured = check_proportion(blocks())
    assert measured["down_over_across"] is None and measured["verdict"].startswith("too little subject")


@pytest.mark.parametrize("across, says", [(True, "finer down than across"), (False, "finer across than down")])
def test_a_flattened_picture_is_stopped_before_the_network_runs(stand_in, across, says):
    source = stand_in["folder"] / "flattened.png"
    cv2.imwrite(str(source), stretched(grain(), 2.0, across=across))
    output, report = stand_in["folder"] / "f.png", stand_in["folder"] / "f.json"
    with pytest.raises(ValueError, match=says) as stopped:
        sharpen(source, output, report, stand_in["python"], stand_in["weights"])
    assert "Redraw it face-on" in str(stopped.value) and "--detail-runs-one-way" in str(stopped.value)
    assert not stand_in["calls"] and not output.exists() and not report.exists()


def test_a_material_that_runs_one_way_goes_ahead_with_its_reason_kept(stand_in):
    source = stand_in["folder"] / "boards.png"
    cv2.imwrite(str(source), stretched(grain(), 2.0))
    output, report = stand_in["folder"] / "g.png", stand_in["folder"] / "g.json"
    result = sharpen(source, output, report, stand_in["python"], stand_in["weights"],
                     one_way="oak grain runs along the boards")
    kept = json.loads(report.read_text(encoding="utf-8"))["proportion"]
    assert kept == result["proportion"] and kept["verdict"] == "runs one way; accepted"
    assert kept["accepted_because"] == "oak grain runs along the boards" and kept["down_over_across"] > ONE_WAY_LIMIT
    assert len(stand_in["calls"]) == 1


def test_an_even_picture_has_its_measure_in_the_report(stand_in):
    source = stand_in["folder"] / "even.png"
    cv2.imwrite(str(source), grain())
    report = stand_in["folder"] / "h.json"
    sharpen(source, stand_in["folder"] / "h.png", report, stand_in["python"], stand_in["weights"], one_way="  ")
    kept = json.loads(report.read_text(encoding="utf-8"))["proportion"]
    assert kept["verdict"] == "even" and "accepted_because" not in kept, "a blank reason is no reason"


def test_the_stage_and_the_command_line_pass_the_reason_on(tmp_path):
    from reference_asset_compiler import cli
    prepared = prepare_sharpen_reference({"detail_runs_one_way": "rope lay"}, studio_tree(tmp_path / "studio"))
    assert prepared["arguments"][-2:] == ["--detail-runs-one-way", "rope lay"]
    assert "--detail-runs-one-way" not in prepare_sharpen_reference({}, tmp_path / "studio")["arguments"]
    assert "detail_runs_one_way" in STAGES["sharpen-reference"]["options"]
    stage = ["run-stage", "sharpen-reference", "--source", "a.png", "--output", "b.png", "--report", "b.json"]
    assert cli.build_parser().parse_args(stage + ["--detail-runs-one-way", "rope lay"]).detail_runs_one_way == "rope lay"


@pytest.mark.parametrize("across", [True, False])
def test_local_stretch_cannot_hide_in_good_stone_or_borrow_an_oak_exception(stand_in, across):
    source = stand_in["source"]
    picture = grain(size=640)
    picture[:, 500:620] = stretched(grain(size=640, seed=6), 3, across=across)[:, 500:620]
    assert check_proportion(picture)["verdict"] == "even"
    cv2.imwrite(str(source), picture)
    with pytest.raises(ValueError, match="corner.*face-on"):
        sharpen(source, source.with_name("sharp.png"), source.with_name("result.json"),
                stand_in["python"], stand_in["weights"], one_way="oak boards",
                regions=[["wall", 20, 10, 460, 630], ["corner", 510, 60, 610, 580]])
    assert not stand_in["calls"]
    assert not source.with_name("sharp.png").exists()


@pytest.mark.parametrize("bounds", [
    ["", 0, 0, 160, 160], ["cap", -1, 0, 100, 100], ["cap", 0, 0, 100, 321],
    ["cap", 0, 0, 321, 100], ["cap", 30, 10, 0, 200], ["cap", 0, 20, 120, 20],
    ["cap", 0.5, 0, 120, 120], ["cap", "a", 20, 100, 200], ["missing", 1, 2],
])
def test_a_bad_detail_rectangle_is_not_silently_clipped(bounds):
    with pytest.raises(ValueError, match="region"):
        sharpen_reference.check_regions(grain(size=320), [bounds])


def test_named_regions_must_be_measurable_and_unique():
    area = ["pier", 0, 0, 320, 320]
    with pytest.raises(ValueError, match="pier.*too little"):
        sharpen_reference.check_regions(np.full((320, 320), 130), [area])
    with pytest.raises(ValueError, match="unique"):
        sharpen_reference.check_regions(grain(size=320), [area, area])


def test_multiple_regions_reach_the_stage_and_survive_in_its_receipt(stand_in, tmp_path):
    from reference_asset_compiler import cli
    flags = ["--detail-region", "corner", "0", "0", "192", "320",
             "--detail-region", "sill", "96", "64", "384", "384"]
    args = cli.build_parser().parse_args(["run-stage", "sharpen-reference", "--source", "a.png",
                                          "--output", "b.png", "--report", "b.json", *flags])
    studio = studio_tree(tmp_path / "studio")
    assert "detail_region" in STAGES["sharpen-reference"]["options"]
    options = {"detail_region": args.detail_region}
    assert prepare_sharpen_reference(options, studio)["arguments"][-len(flags):] == flags
    assert "--detail-region" not in prepare_sharpen_reference({}, studio)["arguments"]
    with pytest.raises(StageError, match="NAME"):
        prepare_sharpen_reference({"detail_region": ["wrong"]}, studio)
    cv2.imwrite(str(stand_in["source"]), grain(size=384))
    output, report = tmp_path / "sharp.png", tmp_path / "result.json"
    sharpen(stand_in["source"], output, report, stand_in["python"], stand_in["weights"],
            regions=args.detail_region)
    checks = json.loads(report.read_text())["detail_regions"]
    assert [c["name"] for c in checks] == ["corner", "sill"]
    assert checks[1]["bounds_px"] == [96, 64, 384, 384]
    assert all(c["tile_px"] == 64 and c["verdict"] == "even" for c in checks)
    assert len(stand_in["calls"]) == 1
