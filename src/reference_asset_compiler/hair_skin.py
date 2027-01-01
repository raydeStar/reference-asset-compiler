"""Skin painted on the hair's surface, given the face's finish.

The hair of a drawn character is one surface from crown to sideburn, and the painter carries the temple's skin onto
its edge. The game then lights that strip with the hair's settings (darker, no softening), so a hard orange patch sits
beside the ear (Ennix, 2026-12-31). The strip is found by comparing with the character's own skin and hair, so blond
or red hair is left alone, and repainted to come out as bright and as saturated as the skin next to it."""
from __future__ import annotations

from typing import Any

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


def to_linear(rgb):
    rgb = np.asarray(rgb, np.float32)
    return np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)


def to_srgb(rgb):
    rgb = np.clip(rgb, 0, 1)
    return np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055).astype(np.float32)


def _ramp(x, low, high):
    t = np.clip((x - low) / (high - low), 0, 1)
    return t * t * (3 - 2 * t)


def typical(rgb) -> np.ndarray:
    """The middle colour of a picture in linear light, its unpainted near-black left out."""
    flat = np.asarray(rgb, np.float32).reshape(-1, 3)
    lin = to_linear(flat[:: max(1, len(flat) // 200_000)])
    lit = lin[lin @ LUMA > 0.002]
    return np.median(lit if len(lit) else lin, axis=0)


def match_skin(hair, skin_colour, skin_look: dict[str, Any], hair_look: dict[str, Any]):
    """The hair's base colour (sRGB 0-1, H x W x 3) with its skin-coloured texels corrected, and the share changed.

    ``skin_colour`` is ``typical`` of the character's own skin texture."""
    hair = np.asarray(hair, np.float32)
    skin_y, hair_y = float(skin_colour @ LUMA), float(typical(hair) @ LUMA)
    if hair_y > 0.45 * skin_y:      # hair near the skin's own brightness: nothing tells the two apart for certain
        return hair, 0.0
    lin = to_linear(hair)
    y = lin @ LUMA
    tint = lin / np.maximum(y, 1e-4)[..., None]
    off = np.abs(tint - skin_colour / skin_y).max(-1)
    low = 0.5 * (hair_y + 0.45 * skin_y)
    weight = _ramp(y, low, low + 0.25 * skin_y) * (1 - _ramp(off, 0.45, 0.8))
    grey = y[..., None]
    saturation = float(skin_look.get("saturation", 1.0)) / float(hair_look.get("saturation", 1.0))
    gain = float(skin_look.get("albedo", 1.0)) / float(hair_look.get("albedo", 1.0))
    wanted = (grey + (lin - grey) * saturation) * gain
    return np.where(weight[..., None] > 0, to_srgb(lin + (wanted - lin) * weight[..., None]), hair), float(weight.mean())
