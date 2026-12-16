"""Local material votes in rest space for already painted surfaces."""

import numpy as np


def surface_votes(position, evidence, *, spacing, reach, neighbors=48):
    """Return soft support per sample. Each occupied spatial cell votes once.

    Call on one compatible region at a time. Filter incompatible surfaces
    before calling and use the result only on editable samples. Coordinates,
    spacing and reach must use the same units.
    """
    from scipy.spatial import cKDTree

    p = np.asarray(position, dtype="f")
    e = np.asarray(evidence, dtype="f")
    if (
        p.ndim != 2
        or p.shape[1] != 3
        or e.ndim != 2
        or len(p) != len(e)
        or not np.isfinite(p).all()
        or not np.isfinite(e).all()
        or not np.isfinite([spacing, reach]).all()
        or not 0 < spacing <= reach
        or not isinstance(neighbors, int)
        or neighbors < 1
        or np.any((e < 0) | (e > 1))
    ):
        raise ValueError(
            "Expected finite XYZ positions, aligned evidence in [0,1] and valid scales"
        )
    if not len(p):
        return e.copy()
    cell = np.floor((p - p.min(0)) / spacing).astype(np.int64)
    key = np.ravel_multi_index(cell.T, cell.max(0) + 1)
    unique, inverse, counts = np.unique(key, return_inverse=True, return_counts=True)
    inverse = inverse.ravel()

    def pool(arr):
        return np.stack([np.bincount(inverse, a) / counts for a in arr.T], axis=1)

    centers = pool(p)
    votes = pool(e)
    tree = cKDTree(centers)
    result = np.empty_like(votes)
    for start in range(0, len(unique), 32768):
        window = slice(start, start + 32768)
        dist, ix = tree.query(centers[window], k=min(len(unique), neighbors), workers=4)
        dist = dist.reshape(len(centers[window]), -1)
        ix = ix.reshape(dist.shape)
        weight = np.maximum(0, 1 - (dist / reach) ** 2) ** 2
        weight /= weight.sum(1, keepdims=True)
        result[window] = np.einsum("ij,ijk->ik", weight, votes[ix])
    return result[inverse].astype("f")


def connected_support(position, candidate, anchors, *, spacing, minimum_cells=12):
    """Retain candidate patches supported by multiple distinct anchor cells."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    p = np.asarray(position, dtype="f")
    allowed, seeds = np.asarray(candidate), np.asarray(anchors)
    if (
        p.ndim != 2
        or p.shape[1] != 3
        or not np.isfinite(p).all()
        or any(m.dtype != bool or m.shape != (len(p),) for m in (allowed, seeds))
        or not np.isfinite(spacing)
        or spacing <= 0
        or not isinstance(minimum_cells, int)
        or minimum_cells < 1
    ):
        raise ValueError("Expected aligned XYZ samples, boolean masks and positive cell sizes")
    kept = np.zeros(len(p), bool)
    if not (allowed & seeds).any():
        return kept
    cell = np.floor((p[allowed] - p[allowed].min(0)) / spacing).astype(np.int64)
    coords, inverse = np.unique(cell, axis=0, return_inverse=True)
    inverse = inverse.ravel()
    pairs = cKDTree(coords).query_pairs(1.75, output_type="ndarray")
    edges = coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(coords),) * 2)
    count, labels = connected_components(edges, directed=False)
    occupied = np.unique(inverse[seeds[allowed]])
    votes = np.bincount(labels[occupied], minlength=count)
    kept[allowed] = votes[labels[inverse]] >= minimum_cells
    return kept
