"""face_tongue: tongue weights from GNM GLR landmarks. GNM itself is not run: the clip test replays recorded
measurements of GNM's own sample clips (tests/fixtures/gnm_tongue_clips.json)."""

import json
from pathlib import Path

import numpy as np
import pytest

from reference_asset_compiler import face_tongue as ft

CLIPS = json.loads((Path(__file__).parent / "fixtures" / "gnm_tongue_clips.json").read_text())["clips"]

MOUTH = dict(lips=0.01, open=0.2)          # sharp lips, a mouth just open


def _face(tip_offset=(0.0, 0.0), sigma=0.012):
    """Synthetic landmarks: eyes 60 px apart, lips a 50 px wide ring, a tongue tip near the mouth centre.
    The person's own left eye is on the image right (an unmirrored camera)."""
    groups = {"left_eye": np.arange(0, 4), "right_eye": np.arange(4, 8), "upper_lip": np.arange(8, 20),
              "lower_lip": np.arange(20, 32), "tongue_tip": np.arange(32, 40)}
    coords = np.zeros((40, 2))
    coords[0:4] = [230, 200] + np.random.default_rng(0).normal(0, .5, (4, 2))
    coords[4:8] = [170, 200] + np.random.default_rng(1).normal(0, .5, (4, 2))
    a = np.linspace(0, np.pi, 12)
    coords[8:20] = np.c_[200 + 25 * np.cos(a), 280 - 6 * np.sin(a)]
    coords[20:32] = np.c_[200 + 25 * np.cos(a), 282 + 8 * np.sin(a)]
    coords[32:40] = np.c_[200 + np.linspace(-8, 8, 8), np.full(8, 281.0)] + tip_offset
    sigmas = np.full((40, 1), 1.0)
    sigmas[32:40] = sigma * 60
    return coords, sigmas, groups


def test_measure_reads_sigma_in_eye_widths_and_side_toward_the_persons_left():
    coords, sigmas, groups = _face(sigma=0.03)
    m = ft.measure(coords, sigmas, groups)
    assert m["sigma"] == pytest.approx(0.03, rel=.02)
    assert abs(m["side"]) < .05
    left = ft.measure(*_face(tip_offset=(12, 0)))      # toward the image right = the person's own left
    right = ft.measure(*_face(tip_offset=(-12, 0)))
    assert left["side"] > .3 and right["side"] < -.3
    hanging = ft.measure(*_face(tip_offset=(0, 20)))
    assert hanging["drop"] > m["drop"] + .2


def test_measure_refuses_degenerate_eyes():
    coords, sigmas, groups = _face()
    coords[0:8] = [200, 200]
    with pytest.raises(ValueError):
        ft.measure(coords, sigmas, groups)


def test_groups_come_from_gnm_vertex_weights():
    weights = {name: np.zeros(100) for name in ft.GROUPS}
    for k, name in enumerate(ft.GROUPS):
        weights[name][10 * k:10 * k + 3] = 1.0
    landmark_indices = list(range(0, 100, 2))       # every other vertex is a landmark
    groups = ft.groups_from(landmark_indices, weights.__getitem__)
    assert list(groups["tongue_tip"]) == [0, 1]     # vertices 0 and 2
    weights["tongue_tip"][:] = 0
    with pytest.raises(ValueError, match="tongue_tip"):
        ft.groups_from(landmark_indices, weights.__getitem__)


def _shown(measured):
    """How far out the character's tongue comes, 0 to 1, frame by frame."""
    tracker, shown = ft.TongueTracker(), []
    for k in range(len(measured["sigma"])):
        tracker.update({n: measured[n][k] for n in ("sigma", "side", "drop", "lips", "open")})
        shown.append(tracker.weights().get("tongue_out", 0) / ft.POSE["tongue_out"])
    assert ft.BASELINE_RANGE[0] <= tracker.baseline <= ft.BASELINE_RANGE[1]
    return np.array(shown)


@pytest.mark.parametrize("blurred, most_flashes", [(False, 8), (True, 18)])
def test_gnm_sample_clips_tongue_out_found_and_tongue_in_quiet(blurred, most_flashes):
    """The four sample clips: closed, smiling, puckered and wide-open mouths, straight and sideways tongues."""
    found = total_out = flashes = total_in = 0
    for clip in CLIPS.values():
        shown = _shown(clip["blurred"] if blurred else clip)
        out = np.zeros(len(shown), bool)
        for a, b in clip["out"]:
            out[a:b + 1] = True
        keep = np.ones(len(shown), bool)
        keep[clip["skip"]] = False
        found += int((shown > .5)[out & keep].sum())
        total_out += int((out & keep).sum())
        flashes += int((shown > .05)[~out & keep].sum())         # even a little of it lies across the teeth
        total_in += int((~out & keep).sum())
    assert found >= total_out - 3 and total_out == 61
    assert flashes <= most_flashes and total_in == 327


def test_a_hard_laugh_is_not_a_tongue():
    """Measured on a webcam: a dark, wide mouth makes the tip as uncertain as a tongue that is out."""
    laugh = dict(sigma=.062, side=-.07, drop=-.127, lips=.031, open=.4)
    tracker = ft.TongueTracker()
    for _ in range(20):
        tracker.update(laugh)
    assert tracker.weights() == {}
    for _ in range(8):
        tracker.update({**laugh, "drop": .12, "lips": .02})      # the same mouth with the tongue over the lip
    assert tracker.weights()["tongue_out"] > 1.5


def test_half_a_tongue_is_not_shown():
    tracker = ft.TongueTracker()
    tracker.level = .28
    assert tracker.weights() == {}
    tracker.level = .62
    assert tracker.weights()["tongue_out"] == ft.POSE["tongue_out"]


def test_weights_follow_the_level_and_mirror_the_side():
    tracker = ft.TongueTracker()
    assert tracker.weights() == {}
    for _ in range(8):
        tracker.update(dict(sigma=0.07, side=0.5, drop=0.2, **MOUTH))
    assert tracker.level > .95
    w = tracker.weights(mirror=True)
    assert w["tongue_out"] == pytest.approx(ft.POSE["tongue_out"], rel=.05)
    assert w["jaw_drop"] == pytest.approx(ft.JAW, rel=.05)
    assert "tongue_right" in w and "tongue_left" not in w      # your left is his right in a mirror
    assert "tongue_left" in tracker.weights(mirror=False)
    for _ in range(12):
        tracker.update(dict(sigma=0.012, side=0.0, drop=0.0, **MOUTH))
    assert tracker.weights() == {}


def test_sensitivity_lowers_the_threshold():
    tracker = ft.TongueTracker()
    start, full = tracker.threshold()
    assert start == pytest.approx(max(ft.FLOOR, ft.RATIO * ft.BASELINE)) and full > start
    assert tracker.threshold(2.0)[0] == pytest.approx(start / 2)
    weak = dict(sigma=0.022, side=0.0, drop=0.0, **MOUTH)
    assert ft.TongueTracker().update(weak, 1.0) == 0
    assert ft.TongueTracker().update(weak, 2.0) > 0


def test_a_slower_camera_reaches_the_same_level_in_the_same_time():
    out = dict(sigma=0.07, side=0.0, drop=0.2, **MOUTH)
    fast, slow = ft.TongueTracker(), ft.TongueTracker()
    for _ in range(4):
        fast.update(out, dt=0.1)
    for _ in range(2):
        slow.update(out, dt=0.2)
    assert slow.level == pytest.approx(fast.level, rel=1e-9) and 0.9 < fast.level < 1
    long_wait = ft.TongueTracker()
    long_wait.update(out, dt=30)          # a stall counts as one second at most
    assert long_wait.level == pytest.approx(1, abs=1e-3)
