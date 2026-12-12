"""Suggest regions to inspect for horizontal streaks added by section paint."""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import gaussian_filter


def directional_response(difference, surface):
    """Measure thin, coherent luminance changes along rows and columns of a fixed view."""
    # Widths are calibrated to a 1024-pixel reference view. Both filter axes
    # use one scale so cropping or stretching the camera would change the test.
    scale = max(difference.shape) / 1024.0
    weights = surface.astype(np.float32)

    def blur(signal, across, down):
        sigma = (down * scale, across * scale)
        support = gaussian_filter(weights, sigma, mode="nearest")
        return gaussian_filter(signal * weights, sigma, mode="nearest") / np.maximum(support, 0.01)

    horizontal = blur(difference, 13, 0.7) - blur(difference, 13, 3)
    vertical = blur(difference, 0.7, 13) - blur(difference, 3, 13)
    return np.sqrt(blur(horizontal**2, 8, 8)), np.sqrt(blur(vertical**2, 8, 8))


def streak_candidates(base, sections, surface, axis="horizontal"):
    """Return candidate pixels, given registered 8-bit RGB images and a surface mask."""
    if base.ndim != 3 or base.shape[2] != 3 or sections.shape != base.shape:
        raise ValueError("Use matching height, width and RGB channels for both views")
    if base.dtype != np.uint8 or sections.dtype != np.uint8:
        raise ValueError("Use 8-bit RGB views")
    if surface.shape != base.shape[:2] or surface.dtype != np.bool_ or not surface.any():
        raise ValueError("Supply a nonempty boolean surface mask at the view resolution")
    difference = (sections.astype(np.float32) - base).mean(axis=2)
    horizontal, vertical = directional_response(difference, surface)
    rows = surface & (horizontal > 1.55) & (horizontal > 1.55 * vertical)
    columns = surface & (vertical > 1.55) & (vertical > 1.55 * horizontal)
    if axis not in ("horizontal", "vertical", "both"):
        raise ValueError("Choose horizontal, vertical or both")
    return {"horizontal": rows, "vertical": columns, "both": rows | columns}[axis]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="Lossless unlit view before section painting")
    parser.add_argument("sections", type=Path, help="Unlit section output from the same camera")
    parser.add_argument("surface", type=Path, help="White on the surface being checked, black elsewhere")
    parser.add_argument("output", type=Path, help="New PNG with candidate regions in white")
    parser.add_argument("--axis", choices=("horizontal", "vertical", "both"), default="horizontal")
    args = parser.parse_args()
    try:
        with Image.open(args.base) as first, Image.open(args.sections) as second:
            with Image.open(args.surface) as mask:
                marked = streak_candidates(
                    np.asarray(first.convert("RGB")), np.asarray(second.convert("RGB")),
                    np.asarray(mask.convert("L")) > 127, args.axis,
                )
        with args.output.open("xb") as stream:
            Image.fromarray(marked).save(stream, format="PNG")
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"{marked.sum()} candidate pixels. Inspect the material before selecting faces.")


if __name__ == "__main__":
    main()
