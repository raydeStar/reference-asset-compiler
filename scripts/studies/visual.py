"""Experimental multiview fusion for single-atlas props. No model runtime at import."""

import numpy as np


def consensus(record):
    """The mean logit winner must also win a majority of the individual views."""
    distribution = record["distribution"]
    label = record["family"]
    winners = record["winners"]
    return (
        len(winners) >= 3
        and distribution[label] == max(distribution.values())
        and distribution[label] >= 0.5
        and winners.count(list(distribution).index(label)) > len(winners) // 2
    )


def fuse(occupied, positions, prompts, views, resolution=180):
    """Project depth-tested UV hits into rest-space cells shared across atlas seams.

    Each view gets at most one vote per cell. Restrict part evidence to views
    with a localized detection. A missed box is not a vote for the background.
    Return per-texel support, visibility counts and diagnostic coverage.
    """
    from scipy.spatial import cKDTree

    if len(positions) != occupied.sum() or not len(positions):
        raise ValueError("Expected rest positions in occupied texel order")
    span = np.ptp(positions, axis=0).max()
    if not np.isfinite(span) or span <= 0:
        raise ValueError("Expected a finite mesh with spatial extent")
    grid = np.floor((positions - positions.min(0)) * resolution / span).astype("i4")
    side = resolution + 1
    codes = grid @ np.array([side * side, side, 1], dtype="i4")
    _, first, index = np.unique(codes, return_index=True, return_inverse=True)
    coords = grid[first]
    atlas = np.full(occupied.shape, -1, dtype="i4")
    atlas[occupied] = index
    count = len(coords)
    seen = np.zeros(count, dtype="i4")
    totals = np.zeros((count, len(prompts)), dtype="f")
    valid = np.zeros_like(totals)
    localized = dict.fromkeys(prompts, 0)
    for xy, scores in views:
        if xy.shape != (*scores.shape[:2], 2) or scores.shape[2] != len(prompts):
            raise ValueError("Each camera requires aligned UVs and prompt masks")
        fg = (xy[..., 0] != 65535) & (xy[..., 1] != 65535)
        x, y = xy[fg].T
        if (
            (x < 0).any()
            or (y < 0).any()
            or (x >= atlas.shape[1]).any()
            or (y >= atlas.shape[0]).any()
        ):
            raise ValueError("Projected UVs are outside the atlas")
        cells = atlas[y, x]
        good = cells >= 0
        cells = cells[good]
        if not len(cells):
            continue
        hits = np.bincount(cells, minlength=count)
        seen += hits > 0
        for j, channel in enumerate(scores[fg][good].T):
            if not 0 < (channel > 0).mean() < 0.85:
                continue
            localized[prompts[j]] += 1
            strength = np.minimum(channel.astype("f") / 48, 1)
            totals[:, j] += np.bincount(cells, strength, minlength=count) / np.maximum(1, hits)
            valid[:, j] += hits > 0
    if not seen.any():
        raise ValueError("No visible surface observations")
    support = {}
    for j, name in enumerate(prompts):
        active = valid[:, j] > 0
        field = np.zeros(count, "f")
        if localized[name] >= 2:
            # Fill short holes in 3D, never by borrowing a neighbouring UV island.
            dist, nearest = cKDTree(coords[active]).query(coords, k=min(4, active.sum()), workers=4)
            dist = dist.reshape(count, -1)
            nearest = nearest.reshape(count, -1)
            weight = np.exp(-0.5 * dist**2) * (dist <= 3)
            field = (weight * totals[active, j][nearest]).sum(1) / np.maximum(
                1e-5, (weight * valid[active, j][nearest]).sum(1)
            )
        support[name] = field[index].astype("f")
    return support, seen[index], localized
