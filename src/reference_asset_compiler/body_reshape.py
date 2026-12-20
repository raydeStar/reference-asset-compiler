"""Reshape a character's head, neck and shoulders before its weights are made (game review step 2b).

The artist found Ennix's neck long, his shoulders hunched and his head small (2026-12-19). Measured on attempt24:
8.2 heads tall (skull crown 1.742 m, chin 1.53 m), an 11.5 cm neck, and a coat whose shoulder line ran level at
1.47-1.48 m from the neck out to 26 cm, 6.8 cm above the shoulder joint, then dropped at a corner; shoulders slope
down from the neck. The rig is fitted first, so its joints stay where they are; only the surface changes.

The reshape is a smooth warp of space: each vertex moves by a function of where it is, the same for every layer, so
an outfit over a body stays over it. Shape keys are warped too, so a face morph grows with the head. Three parts, each
optional:

  head       scale about (midline, the head bone's depth, centre_z_m), then lower by lower_m; in full from chin_z_m
             up, fading to nothing at from_z_m down the neck, and below the chin only round the neck
  neck       thicker about the neck's axis (horizontal only), in full from to_z_m up to the chin; a point past
             radius_m (the neck's own) moves as far as the neck's surface does, so the collar round it makes room
             and no more: scaled about the axis, Ennix's lapels moved 1.4 cm forward with it (2026-12-19)

"Round the neck" is a box about the neck's axis: half_width_m to each side and half_depth_m to the front and back,
each fading out between its two numbers. The face lies 11-13 cm in front of the neck's axis: a round region of the
neck's width left the jaw half scaled, and a smile grew 45% upward and shrank 19% front to back (2026-12-19).
  shoulders  down by drop_m, ramping in from the neck (slope_x_m) and fading out down the upper arm (z_m) and above
             top_z_m (over 5 cm: the collar drops with the shoulders it sits on, the head does not); the outer
             shoulder in by narrow_m (narrow_x_m), with the same fades

Anchors come from the rig: the midline and the head's depth from the head bone, the neck's axis from neck_01.
"""
from __future__ import annotations

from typing import Any

import numpy as np

FOLD_LIMIT = 0.3        # the warp may squeeze space to this share of its volume, never fold it
ABOVE_CHIN_M = 0.08     # above the chin the head's scale reaches out past the neck over this height: over 3 cm it
#                         folded space beside the neck (the head moves 2.5 cm there, Ennix 2026-12-19)
OVER_TOP_M = 0.05       # the shoulders' drop fades out over this height above top_z_m


class ReshapeError(ValueError):
    pass


def _num(value: Any, label: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= float(value) <= high:
        raise ReshapeError(f"reshape.{label} must be a number in [{low}, {high}], not {value!r}")
    return float(value)


def _span(value: Any, label: str, low: float, high: float) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        raise ReshapeError(f"reshape.{label} must be [low, high]")
    a, b = (_num(v, label, low, high) for v in value)
    if not a < b:
        raise ReshapeError(f"reshape.{label} must rise: [low, high]")
    return [a, b]


FIELDS = {
    "head": {"scale": (0.8, 1.3), "centre_z_m": (0.2, 3.0), "lower_m": (0.0, 0.05), "chin_z_m": (0.2, 3.0),
             "from_z_m": (0.2, 3.0)},
    "neck": {"scale": (0.8, 1.3), "from_z_m": (0.2, 3.0), "to_z_m": (0.2, 3.0), "radius_m": (0.02, 0.2),
             "half_width_m": (0.02, 0.5), "half_depth_m": (0.02, 0.5)},
    "shoulders": {"drop_m": (0.0, 0.1), "narrow_m": (0.0, 0.06), "slope_x_m": (0.0, 0.6), "narrow_x_m": (0.0, 0.6),
                  "z_m": (0.2, 3.0), "top_z_m": (0.2, 3.0)},
}
SPANS = {"half_width_m", "half_depth_m", "slope_x_m", "narrow_x_m", "z_m"}


def validate(raw: Any) -> dict[str, Any] | None:
    """The recipe's reshape, every field given (the heights are the character's own), or None for no reshape."""
    if raw is None:
        return None
    if not isinstance(raw, dict) or not raw:
        raise ReshapeError("reshape must be an object with head, neck or shoulders")
    unknown = sorted(set(raw) - set(FIELDS))
    if unknown:
        raise ReshapeError(f"reshape has an unknown part {unknown[0]!r}")
    out: dict[str, Any] = {}
    for part, spec in raw.items():
        if not isinstance(spec, dict):
            raise ReshapeError(f"reshape.{part} must be an object")
        missing = sorted(set(FIELDS[part]) - set(spec))
        extra = sorted(set(spec) - set(FIELDS[part]))
        if extra:
            raise ReshapeError(f"reshape.{part} has an unknown setting {extra[0]!r}")
        if missing:
            raise ReshapeError(f"reshape.{part} needs {', '.join(missing)}")
        out[part] = {key: (_span(value, f"{part}.{key}", *FIELDS[part][key]) if key in SPANS
                           else _num(value, f"{part}.{key}", *FIELDS[part][key])) for key, value in spec.items()}
    head, neck, shoulders = out.get("head"), out.get("neck"), out.get("shoulders")
    if shoulders and not shoulders["z_m"][1] <= shoulders["top_z_m"]:
        raise ReshapeError("reshape.shoulders.top_z_m must not be below the top of z_m")
    if head and not head["from_z_m"] + 0.03 <= head["chin_z_m"]:
        raise ReshapeError("reshape.head.from_z_m must be at least 3 cm below chin_z_m")
    if neck and not neck["to_z_m"] <= (head["chin_z_m"] if head else neck["to_z_m"]):
        raise ReshapeError("reshape.neck.to_z_m must not be above reshape.head.chin_z_m")
    if head and not neck:
        raise ReshapeError("reshape.head needs reshape.neck for the neck's size (scale 1 leaves the neck as it is)")
    if neck and not head:
        raise ReshapeError("reshape.neck needs reshape.head for the chin's height (scale 1 leaves the head as it is)")
    return out


def _smooth(a: float, b: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def warp(points: np.ndarray, spec: dict[str, Any], anchors: dict[str, float]) -> np.ndarray:
    """Points (n, 3), world metres, z up, moved by the reshape. anchors: midline_x, neck_y, head_y."""
    p = np.asarray(points, dtype=float)
    x, y, z = p[:, 0], p[:, 1], p[:, 2]
    mx, ny = anchors["midline_x"], anchors["neck_y"]
    out = p.copy()
    head, neck, shoulders = spec.get("head"), spec.get("neck"), spec.get("shoulders")
    if head and neck:
        inside = ((1.0 - _smooth(*neck["half_width_m"], np.abs(x - mx)))      # 1 round the neck, 0 out by the
                  * (1.0 - _smooth(*neck["half_depth_m"], np.abs(y - ny))))   # shoulders, chest and back
        chin = head["chin_z_m"]
        radial = np.maximum(inside, _smooth(chin, chin + ABOVE_CHIN_M, z))
        w = _smooth(head["from_z_m"], chin, z) * radial
        centre = np.array([mx, anchors["head_y"], head["centre_z_m"]])
        out += (head["scale"] - 1.0) * w[:, None] * (p - centre)
        out[:, 2] -= head["lower_m"] * w
        wn = _smooth(neck["from_z_m"], neck["to_z_m"], z) * (1.0 - _smooth(chin, chin + 0.04, z)) * inside
        rho = np.hypot(x - mx, y - ny)
        reach = neck["radius_m"]
        push = (neck["scale"] - 1.0) * wn * np.where(rho > reach, reach / np.maximum(rho, 1e-9), 1.0)
        out[:, 0] += push * (x - mx)
        out[:, 1] += push * (y - ny)
    if shoulders:
        side = np.abs(x - mx)
        fade = _smooth(*shoulders["z_m"], z) * (1.0 - _smooth(shoulders["top_z_m"], shoulders["top_z_m"] + OVER_TOP_M, z))
        out[:, 2] -= shoulders["drop_m"] * _smooth(*shoulders["slope_x_m"], side) * fade
        out[:, 0] -= np.sign(x - mx) * shoulders["narrow_m"] * _smooth(*shoulders["narrow_x_m"], side) * fade
    return out


def region(spec: dict[str, Any], anchors: dict[str, float]) -> tuple[np.ndarray, np.ndarray]:
    """A box holding everything the warp moves (low corner, high corner)."""
    zs = [v for part in spec.values() for key, v in part.items() if key.endswith("z_m")]
    zs = [b for v in zs for b in (v if isinstance(v, list) else [v])]
    low = np.array([anchors["midline_x"] - 0.6, anchors["neck_y"] - 0.5, min(zs) - 0.02])
    high = np.array([anchors["midline_x"] + 0.6, anchors["neck_y"] + 0.5, max(zs) + 0.45])
    return low, high


def least_volume(spec: dict[str, Any], anchors: dict[str, float], step: float = 0.015) -> float:
    """The smallest share of its volume the warp leaves any bit of space (its Jacobian's determinant) over its
    region; at or below 0 space folds over itself, and a layer would pass through the one beneath it."""
    low, high = region(spec, anchors)
    axes = [np.arange(lo, hi + step, step) for lo, hi in zip(low, high)]
    grid = np.stack(np.meshgrid(*axes, indexing="ij"), axis=-1).reshape(-1, 3)
    h = 1e-4
    columns = [(warp(grid + h * e, spec, anchors) - warp(grid - h * e, spec, anchors)) / (2 * h) for e in np.eye(3)]
    jac = np.stack(columns, axis=-1)            # (n, 3 outputs, 3 inputs)
    return float(np.linalg.det(jac).min())


def neck_profile(spec: dict[str, Any], anchors: dict[str, float]) -> dict[str, Any] | None:
    """Sample the combined warp on a neck-sized cylinder. This is a recipe diagnostic, not a mesh measurement."""
    if "neck" not in spec:
        return None
    head, neck = spec["head"], spec["neck"]
    radius = neck["radius_m"]
    heights = np.linspace(min(head["from_z_m"], neck["from_z_m"]), head["chin_z_m"], 101)
    axis = np.column_stack((np.full_like(heights, anchors["midline_x"]),
                            np.full_like(heights, anchors["neck_y"]), heights))
    edge = np.array([radius, 0., 0.])
    width = (warp(axis + edge, spec, anchors)[:, 0] - warp(axis - edge, spec, anchors)[:, 0]) / (2 * radius)
    height = np.diff(warp(axis, spec, anchors)[:, 2]) / np.diff(heights)
    return {"peak_width_scale": round(float(width.max()), 4),
            "at_source_z_m": round(float(heights[width.argmax()]), 4),
            "min_vertical_scale": round(float(height.min()), 4),
            "wider_than_both_settings": bool(width.max() > max(1., head["scale"], neck["scale"]) + 1e-5)}


def check(spec: dict[str, Any], anchors: dict[str, float]) -> float:
    volume = least_volume(spec, anchors)
    if volume < FOLD_LIMIT:
        raise ReshapeError(f"the reshape squeezes space to {volume:.2f} of its volume (at least {FOLD_LIMIT} kept): "
                           "spread its bands or move less")
    return volume
