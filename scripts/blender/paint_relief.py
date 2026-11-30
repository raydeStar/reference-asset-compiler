"""Relief read out of paint, without the seams the atlas put there.

The bake stage derives a normal map from the base colour's local luminance: the
paint is read as the relief it was drawn to represent. That derivation has one
input the paint never had -- the atlas layout. A texture is islands on a
gutter, and at every island edge the luminance steps from paint to fill. Read
as height, that step is a cliff running along every UV seam, and on a
generated character with six hundred islands the derived normal outlined all
six hundred: the eye region of a ninja came out looking like it was drawn on
triangles, because it was.

So the gutter is filled first, with the nearest paint pushed outward until the
blur can no longer reach an edge, and whatever the atlas does not cover is left
flat. Every function here is plain numpy so the behaviour can be tested with
no Blender in the room.
"""

from __future__ import annotations

import numpy as np

# The size the strength was tuned at. A feature of a given physical size spans
# twice the texels at 4096 that it spans at 2048, so its per-texel gradient is
# half as steep; without scaling, the same strength would raise half the relief.
REFERENCE_SIZE = 2048


def blur(plane, radius):
    """A cheap separable box blur, run three times so it reads as a gaussian."""
    radius = max(1, int(radius))
    result = plane
    for _ in range(3):
        padded = np.pad(result, radius, mode="edge")
        totals = np.cumsum(np.cumsum(padded, axis=0), axis=1)
        totals = np.pad(totals, ((1, 0), (1, 0)), mode="constant")
        size = 2 * radius + 1
        rows, columns = plane.shape
        result = (totals[size:size + rows, size:size + columns]
                  - totals[0:rows, size:size + columns]
                  - totals[size:size + rows, 0:columns]
                  + totals[0:rows, 0:columns]) / (size * size)
    return result


def coverage_at(mask, size):
    """A coverage mask resampled to another square size, nearest texel.

    The bake reaches the sheet at its own resolution and the paint may be at
    another; a mask that is a texel off would flatten a texel of real relief.
    Nearest rather than smooth, because coverage is a yes or a no.
    """
    mask = np.asarray(mask, dtype=bool)
    rows = np.arange(size) * mask.shape[0] // size
    columns = np.arange(size) * mask.shape[1] // size
    return mask[rows][:, columns]


def fill_outside(plane, coverage, steps):
    """Push covered values outward into uncovered texels, one texel a step.

    An uncovered texel next to covered ones takes their mean, and then counts
    as covered for the next step. After `steps` of this, every texel within
    that distance of an island carries that island's edge colour, so a blur
    that looks across the edge sees no edge. Texels further out than the blur
    can reach take the covered mean, which is neutral by construction.

    The sheet wraps: a texel on one border is next to the texel on the opposite
    one. Only the texels a step can change are visited (those beside the texels
    the step before filled), so a step costs the length of the islands' edges
    and not the sheet: at 8192 the 73 steps of a relief bake took about 165 s
    as whole-sheet passes. The sums are the same ones in the same order and
    precision, so the result is the same to the bit.
    """
    coverage = np.asarray(coverage, dtype=bool)
    if not coverage.any():
        return np.asarray(plane, dtype=np.float32).copy()
    filled = np.where(coverage, plane, 0.0).astype(np.float32)
    known = coverage.copy()
    rows, columns = known.shape
    known_flat = known.reshape(-1)
    remaining = known.size - int(np.count_nonzero(known))

    def neighbours(texels):
        """Flat indices of each texel's four neighbours, in the order the sums take them."""
        row, column = np.divmod(texels, columns)
        return (((row - 1) % rows) * columns + column, ((row + 1) % rows) * columns + column,
                row * columns + (column - 1) % columns, row * columns + (column + 1) % columns)

    # Scratch for dropping repeats without sorting: each candidate writes its
    # place in the list, and the one whose place is still there is kept.
    place = None
    candidates = None
    for step in range(int(steps)):
        if remaining == 0:
            break
        if step == 0:
            beside = np.zeros_like(known)
            for axis in (0, 1):
                for shift in (1, -1):
                    beside |= np.roll(known, shift, axis=axis)
            candidates = np.flatnonzero(beside & ~known)
            del beside
        values = filled.reshape(-1)
        total = np.zeros(candidates.size, dtype=filled.dtype)
        count = np.zeros(candidates.size, dtype=np.int32)
        for index in neighbours(candidates):
            seen = known_flat[index]
            total += np.where(seen, values[index], 0.0)
            count += seen
        grown = total / np.maximum(count, 1)
        if step == 0:
            # The first step's sums are in the plane's own float32; what it
            # writes, and everything after, is double.
            filled = filled.astype(grown.dtype)
        filled.reshape(-1)[candidates] = grown
        known_flat[candidates] = True
        remaining -= candidates.size
        if remaining == 0 or step + 1 == int(steps):
            break
        beside = np.concatenate(neighbours(candidates))
        beside = beside[~known_flat[beside]]
        if place is None:
            place = np.empty(known.size, dtype=np.int32 if 4 * known.size < 2 ** 31 else np.intp)
        order = np.arange(beside.size, dtype=place.dtype)
        place[beside] = order
        candidates = beside[place[beside] == order]
    if remaining:
        filled = np.where(known, filled, float(plane[coverage].mean()))
    return filled


def luminance_of(albedo):
    albedo = np.asarray(albedo, dtype=np.float32)
    return 0.2126 * albedo[..., 0] + 0.7152 * albedo[..., 1] + 0.0722 * albedo[..., 2]


def normal_from_paint(albedo, strength, coverage=None, radius=6, target_tilt=None, stats=None):
    """A surface normal derived from the relief somebody painted.

    Only the local part of the paint is read: the luminance has its own blurred
    self subtracted first, because the broad steps between one colour and
    another are where one material meets another, not where the surface rises.

    With `coverage` -- which texels geometry actually reaches -- the gutter is
    filled from the islands before anything is measured, and uncovered texels
    come back flat. Without it the atlas's own seams are read as relief, which
    is the mistake this module exists to stop.

    The blur radius and the gain both scale with the sheet, so "0.3" means the
    same relief on a 4096 sheet as on the 2048 it was chosen on.

    With `target_tilt` (degrees), `strength` is not used: the gain is chosen so
    that one texel in ten the geometry reaches tilts at least that far. The
    same strength reads as a calm surface on one paint and as orange peel on a
    busier one (a section-painted mast at strength 1 tilted 41 degrees at that
    mark where a finished claw tilted 4.5), so a measured target is the setting
    that means the same thing on every model.

    `stats`, when given a dict, is filled with the gain used and the tilt the
    result has, in degrees, at the median, the 90th and the 99th percentile.

    Returns the encoded RGBA normal in [0, 1] and the mean absolute relief where
    the paint is, which is what "there is nothing here to raise" is judged by.
    """
    luminance = luminance_of(albedo)
    size = luminance.shape[0]
    scale = size / float(REFERENCE_SIZE)
    radius = max(1, int(round(radius * scale)))
    if coverage is not None:
        coverage = np.asarray(coverage, dtype=bool)
        if coverage.shape != luminance.shape:
            coverage = coverage_at(coverage, size)
        # Past three blur passes' reach, plus one so the last texel the blur
        # touches is also one the fill reached.
        luminance = fill_outside(luminance, coverage, 3 * radius + 1)
    relief = luminance - blur(luminance, radius)
    # Gradients along the map, which is the direction the surface tilts.
    dy, dx = np.gradient(relief)
    gain = strength * 32.0 * scale
    if target_tilt is not None:
        slope = np.hypot(dx, dy)
        inside = slope[coverage] if coverage is not None else slope.reshape(-1)
        mark = float(np.percentile(inside, 90)) if inside.size else 0.0
        gain = float(np.tan(np.radians(target_tilt))) / mark if mark > 0 else 0.0
    normal = np.dstack([-dx * gain, -dy * gain, np.ones_like(relief)])
    if coverage is not None:
        normal[~coverage] = (0.0, 0.0, 1.0)
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    encoded = np.clip(normal * 0.5 + 0.5, 0.0, 1.0)
    measured = relief[coverage] if coverage is not None else relief
    local = float(np.abs(measured).mean()) if measured.size else 0.0
    if stats is not None:
        tilt = np.degrees(np.arccos(np.clip(normal[..., 2], -1.0, 1.0)))
        held = tilt[coverage] if coverage is not None else tilt.reshape(-1)
        stats["gain"] = round(float(gain), 4)
        stats["equivalent_strength"] = round(float(gain) / (32.0 * scale), 4)
        if held.size:
            p50, p90, p99 = np.percentile(held, [50, 90, 99])
            stats["tilt_degrees"] = {"p50": round(float(p50), 2), "p90": round(float(p90), 2),
                                     "p99": round(float(p99), 2)}
    return np.dstack([encoded, np.ones_like(relief)]), local
