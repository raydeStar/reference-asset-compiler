"""Tongue weights from Google GNM's dense landmarks (GLR), for the live face page.

MediaPipe's face tracker reports no tongue. GNM's GLR landmark model places 66 of its 729 points on the
tongue (30 on the tip), and its own uncertainty on those tip points is what tells a tongue that is out:
on GNM's four sample clips the tip sigma sits near 0.012 eye-widths with the tongue in (closed, smiling,
puckered or wide open) and rises to 0.035-0.09 once the tongue is out, side licks included. A dark mouth in a
hard laugh on a webcam reaches 0.06 as well, so the tip must also be less certain than the lips are, and must lie
at the lower lip instead of up inside the mouth. The points themselves say which way it points. This module is numpy only: the GNM worker
(``face_tongue_worker.py``) runs the model and calls it, and the tests run it on recorded measurements.
"""

from __future__ import annotations

from collections import deque

import numpy as np

GROUPS = ("tongue_tip", "upper_lip", "lower_lip", "left_eye", "right_eye")
"""GNM vertex groups the measurement uses. GNM's left is the person's own left."""

BASELINE = 0.012
"""Tip sigma (eye widths) with the tongue in, before this face has been seen for long."""
BASELINE_RANGE = (0.008, 0.02)
FLOOR = 0.026
"""The tongue starts to count past max(FLOOR, RATIO x this face's baseline) ..."""
RATIO = 2.2
SPAN = 0.016
"""... and counts fully SPAN later."""
OVER_LIPS = (1.6, 2.2)
"""Tip sigma over the lips' sigma: blur and distance raise both. Out reads about 2.5-4, in about 1, a laugh 2."""
OPEN = (0.18, 0.32)
REACH = (-0.075, 0.0)
"""How far below the lower lip's inner edge (eye widths) the tip must hang: a mouth open by OPEN[0] or less needs
REACH[0], one open by OPEN[1] or more REACH[1]. In a wide mouth a tip above the lip is a tongue lying in it."""
REACH_SOFT = 0.03
SHOW = (0.3, 0.6)
"""The part of the level that shows. Half a tongue lies across the teeth and always looks wrong."""
WINDOW = 150
"""Baseline samples kept (about ten seconds at 15 a second); the baseline is their 20th percentile."""
ATTACK, RELEASE = 0.6, 0.35
"""Easing toward a higher or a lower level per STEP_S of time (the clips' 10 a second), so a slower camera
or machine reaches the same level in the same time."""
STEP_S = 0.1

POSE = {"tongue_out": 1.7, "tongue_down": 0.6}
"""Fully out, as the held T key (live.js TONGUE): out alone reads as an open mouth from the front, and
1.3 / 0.4 stopped short of where a real tongue-out reaches."""
JAW = 0.5
"""Jaw opening at least this far times the level, so the tongue clears closed lips."""
SIDE = (0.1, 0.35)
"""Tip offset across the mouth (half-widths) where a sideways tongue starts and is full."""
SIDE_GAIN = 0.8


def groups_from(landmark_indices, vertex_group) -> dict:
    """Landmark rows in each group: ``vertex_group(name)`` gives GNM's per-vertex weight (> 0.5 counts)."""
    idx = np.asarray(landmark_indices)
    out = {}
    for name in GROUPS:
        rows = np.nonzero(np.asarray(vertex_group(name))[idx] > 0.5)[0]
        if not len(rows):
            raise ValueError("GNM landmarks have no %s points" % name)
        out[name] = rows
    return out


def measure(coords, sigmas, groups) -> dict:
    """One frame: tip sigma and tip offset across the mouth, in the face's own frame.

    ``coords`` (N, 2) image pixels and ``sigmas`` (N,) or (N, D) from GLR. ``sigma`` is the tip points'
    mean sigma in eye widths. ``side`` is the tip's offset from the mouth centre in mouth half-widths,
    positive toward the person's own left. ``drop`` is how far the lowest tip point hangs below the
    lower lip's inner edge, in eye widths. ``lips`` is the lips' own sigma in eye widths, and ``open`` how far
    apart the lips' middles are, in eye widths."""
    c = np.asarray(coords, float)
    s = np.asarray(sigmas, float).reshape(len(c), -1).mean(axis=1)
    left, right = c[groups["left_eye"]].mean(axis=0), c[groups["right_eye"]].mean(axis=0)
    iod = float(np.linalg.norm(left - right))
    if not np.isfinite(iod) or iod < 1e-6:
        raise ValueError("Degenerate eyes")
    across = (left - right) / iod
    down = np.array([-across[1], across[0]])
    if down[1] < 0:
        down = -down
    lips = c[np.r_[groups["upper_lip"], groups["lower_lip"]]]
    centre = lips.mean(axis=0)
    half = max(float(np.ptp((lips - centre) @ across)) / 2, 1e-6)
    tip = c[groups["tongue_tip"]] - centre
    lower = c[groups["lower_lip"]] - centre
    tip_x, tip_y = tip @ across, tip @ down
    low_x, low_y = lower @ across, lower @ down
    # The lower lip's inner edge: its highest point in each of seven bands across the mouth.
    bands = np.linspace(low_x.min(), low_x.max(), 8)
    bx, by = [], []
    for a, b in zip(bands[:-1], bands[1:]):
        inside = (low_x >= a) & (low_x <= b)
        if inside.any():
            bx.append(low_x[inside].mean())
            by.append(low_y[inside].min())
    inner = np.interp(tip_x, bx, by)
    return {"sigma": float(s[groups["tongue_tip"]].mean() / iod),
            "side": float(tip_x.mean() / half),
            "drop": float((tip_y - inner).max() / iod),
            "lips": float(s[np.r_[groups["upper_lip"], groups["lower_lip"]]].mean() / iod),
            "open": float((low_y.mean() - ((c[groups["upper_lip"]] - centre) @ down).mean()) / iod)}


def _smoothstep(x):
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class TongueTracker:
    """Turns successive measurements of one face into a tongue level and the face rig's weights."""

    def __init__(self):
        self.samples = deque(maxlen=WINDOW)
        self.level = 0.0
        self.side = 0.0

    @property
    def baseline(self) -> float:
        if len(self.samples) < 10:
            return BASELINE
        return float(np.clip(np.percentile(self.samples, 20), *BASELINE_RANGE))

    def threshold(self, sensitivity=1.0) -> tuple:
        sensitivity = max(float(sensitivity), 0.25)
        start = max(FLOOR, RATIO * self.baseline) / sensitivity
        return start, start + SPAN / sensitivity

    def update(self, m: dict, sensitivity=1.0, dt=STEP_S) -> float:
        """Take one measurement ``dt`` seconds after the last; returns the level."""
        start, full = self.threshold(sensitivity)
        raw = _smoothstep((m["sigma"] - start) / (full - start))
        raw *= _smoothstep((m["sigma"] / max(m["lips"], 1e-6) - OVER_LIPS[0]) / (OVER_LIPS[1] - OVER_LIPS[0]))
        reach = float(np.interp(m["open"], OPEN, REACH))
        raw *= _smoothstep((m["drop"] - reach) / REACH_SOFT + 1)
        steps = min(max(float(dt), 0.0), 1.0) / STEP_S
        rate = ATTACK if raw > self.level else RELEASE
        self.level += (raw - self.level) * (1 - (1 - rate) ** steps)
        self.side += (m["side"] - self.side) * (1 - 0.5 ** steps)
        self.samples.append(m["sigma"])
        return self.level

    def reset(self):
        self.level = 0.0
        self.side = 0.0

    def weights(self, mirror=True) -> dict:
        """Face-rig weights. ``mirror``: the character copies you like a mirror image (the page's default)."""
        level = _smoothstep((self.level - SHOW[0]) / (SHOW[1] - SHOW[0]))
        if level < 0.01:
            return {}
        out = {name: round(value * level, 3) for name, value in POSE.items()}
        out["jaw_drop"] = round(JAW * level, 3)
        lean = _smoothstep((abs(self.side) - SIDE[0]) / (SIDE[1] - SIDE[0])) * SIDE_GAIN * level
        if lean > 0.01:
            own_left = self.side > 0
            out["tongue_left" if own_left != mirror else "tongue_right"] = round(lean, 3)
        return out
