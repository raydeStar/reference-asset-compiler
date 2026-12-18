"""Matched portraits, mismatched jaws, and the occasional disappearing smile."""
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import compare_face_landmarks as review


def portrait(mp=True, scale=1):
    pairs = ([(33, 133), (362, 263), (61, 291), (234, 454), (172, 397)] if mp else
             [(36, 39), (42, 45), (48, 54), (1, 15), (4, 12)])
    points = [[0, 0] for _ in range(478 if mp else 68)]
    for k, (i, j) in enumerate(pairs):
        points[i] = [scale * (10 + k), scale * (20 + k)]
        points[j] = [scale * (30 + k), scale * (20 + k)]
    return {("mediapipe_478_xy" if mp else "landmarks_68"): points,
            ("image_size" if mp else "size"): [100 * scale, 110 * scale]}


@pytest.mark.parametrize("mp", [True, False])
def test_resized_control_has_no_drift(mp):
    report = review.compare(portrait(mp), portrait(mp, 2))
    assert len(report["features"]) == 5
    for row in report["features"].values():
        assert row["reference_width"] == row["candidate_width"] == 20
        assert row["width_change"] == row["center_right"] == row["center_down"] == 0
        assert row["right_corner_lift_change"] == 0


def test_width_and_corner_lift_have_image_relative_signs():
    candidate = portrait(scale=2)
    pts = candidate["mediapipe_478_xy"]
    pts[291][1] -= 8
    pts[172][0] -= 6
    pts[397][0] += 10
    pts[133][0] -= 12
    rows = review.compare(portrait(), candidate)["features"]
    assert rows["mouth"]["right_corner_lift_change"] == 4
    assert rows["mouth"]["center_down"] == -2
    assert rows["jaw"]["width_change"] == 8
    assert rows["jaw"]["center_right"] == 1
    assert rows["left_eye"]["width_change"] == -6
    assert rows["right_eye"]["width_change"] == 0


def test_dwpose_jaw_and_smile():
    candidate = portrait(False)
    candidate["landmarks_68"][12][0] -= 3
    candidate["landmarks_68"][54][1] += 5
    rows = review.compare(portrait(False), candidate)["features"]
    assert rows["jaw"]["width_change"] == -3
    assert rows["mouth"]["right_corner_lift_change"] == -5


def test_refuse_unmatched_or_corrupt_receipts():
    with pytest.raises(ValueError, match="same landmark"):
        review.compare(portrait(False), portrait())
    with pytest.raises(ValueError, match="aspect ratio"):
        review.compare(portrait(), dict(portrait(), image_size=[110, 100]))
    for bad in ([], [[0, 0]] * 478, [[0, float("nan")]] * 478, [[1, 1, 2]] * 478):
        with pytest.raises(ValueError):
            review.compare(portrait(), dict(portrait(), mediapipe_478_xy=bad))


def test_cli_preserves_existing_files_and_records_hashes(tmp_path, monkeypatch):
    ref, other, output = [tmp_path / f"{name}.json" for name in ("ref", "other", "report")]
    original = json.dumps(portrait()).encode()
    ref.write_bytes(original)
    other.write_text(json.dumps(portrait(scale=2)))
    args = ["compare", str(ref), str(other), "--out"]
    monkeypatch.setattr(sys, "argv", [*args, str(output)])
    review.main()
    record = json.loads(output.read_text())
    assert record["input_sha256"]["reference"] == hashlib.sha256(original).hexdigest()
    monkeypatch.setattr(sys, "argv", [*args, str(ref)])
    with pytest.raises(SystemExit) as error:
        review.main()
    assert error.value.code != 0 and ref.read_bytes() == original
