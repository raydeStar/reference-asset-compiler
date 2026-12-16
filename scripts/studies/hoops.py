"""Opt-in repair of metal bands on a segmented, upright round prop."""

import numpy as np


def complete_hoops(positions, normals, metal, body, editable, *, axis=2):
    """Return additions and fit evidence in occupied texel order.

    Use a known local axis and one candidate body per call. Other objects,
    rope and protected classes must be excluded from editable by the caller.
    No UV proximity is used. A ring has to earn its circumference.
    """
    from scipy.ndimage import gaussian_filter1d, label
    from scipy.optimize import least_squares

    pos = np.asarray(positions, dtype=float)
    n = np.asarray(normals, dtype=float)
    metal, body, editable = [np.asarray(a) for a in (metal, body, editable)]
    if (
        pos.ndim != 2
        or pos.shape[1] != 3
        or pos.shape != n.shape
        or axis not in (0, 1, 2)
        or any(a.shape != (len(pos),) for a in (metal, body, editable))
        or metal.dtype != bool
        or editable.dtype != bool
    ):
        raise ValueError("Expected aligned XYZ samples, boolean masks and one body score per texel")
    if not all(np.isfinite(a).all() for a in (pos, n, body)) or np.any((body < 0) | (body > 1)):
        raise ValueError("Expected finite samples and body scores in [0,1]")
    seed = metal & (body > 0.5)
    additions = np.zeros_like(metal)
    fits = []
    if seed.sum() < 256:
        return additions, fits
    plane = [i for i in range(3) if i != axis]
    xy = pos[:, plane]
    z = pos[:, axis]
    normals_xy = n[:, plane] / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
    extent = np.ptp(pos[body > 0.5], axis=0).max()
    if not extent or np.ptp(z[seed]) < extent * 0.005:
        return additions, fits
    # Find narrow peaks along the axis without assuming a hoop count or spacing.
    hist, edges = np.histogram(z[seed], bins=224)
    density = gaussian_filter1d(hist.astype(float), 1.25)
    regions, count = label(density > 0.22 * density.max())
    for region in range(1, count + 1):
        first, last = np.flatnonzero(regions == region)[[0, -1]]
        samples = seed & (z >= edges[first]) & (z <= edges[last + 1])
        if samples.sum() < 128:
            continue
        lo, hi = np.quantile(z[samples], [0.02, 0.98])
        width = hi - lo
        if width <= extent * 0.005:
            continue
        mid = (lo + hi) * 0.5
        pts = xy[samples]
        heights = z[samples] - mid
        center = np.median(pts, axis=0)
        initial = np.median(np.linalg.norm(pts - center, axis=1))

        def residual(params):
            return np.linalg.norm(pts - params[:2], axis=1) - params[2] - heights * params[3]

        # Allow a taper so the lower hoop can follow the curve of a bulging stave.
        fit = least_squares(
            residual, [*center, initial, 0], loss="soft_l1", f_scale=0.005 * extent, max_nfev=80
        )
        radius, slope = fit.x[2:]
        if not fit.success or radius <= 0 or abs(slope) > 0.65 or not 0.025 < width / radius < 0.42:
            continue
        error = np.abs(fit.fun)
        good = error < 0.04 * radius
        if good.mean() < 0.85:
            continue
        dx, dy = (pts[good] - fit.x[:2]).T
        angles = np.arctan2(dy, dx)
        sectors = np.histogram(angles, bins=36, range=(-np.pi, np.pi))[0]
        supported = int((sectors >= max(2, len(angles) / 360)).sum())
        if supported < 20:
            continue
        margin = width * 0.022
        eligible = editable & ~metal & (z >= lo - margin) & (z <= hi + margin)
        idx = np.flatnonzero(eligible)
        radial = xy[idx] - fit.x[:2]
        length = np.linalg.norm(radial, axis=1)
        alignment = (radial * normals_xy[idx]).sum(1) / np.maximum(length, 1e-12)
        predicted = radius + slope * (z[idx] - mid)
        tolerance = np.clip(np.quantile(error, 0.98) * 1.65, 0.025 * radius, 0.048 * radius)
        # Reject inward-facing crate walls even if they cross the fitted shell.
        accept = (np.abs(length - predicted) <= tolerance) & (alignment > 0.35)
        # A rivet can sit proud of the fitted band. Permit that extra depth only
        # on the segmented body. A parallel inset needs tighter normal agreement.
        offset = length - predicted
        raised = (body[idx] > 0.55) & (offset > 0) & (offset < 0.075 * radius)
        accept |= raised & (alignment > 0.05)
        accept |= (np.abs(offset) < 0.04 * radius) & (alignment > 0.9)
        additions[idx[accept]] = True
        fits.append(
            dict(
                center=fit.x[:2].tolist(),
                radius=float(radius),
                slope=float(slope),
                z_min=float(lo - margin),
                z_max=float(hi + margin),
                tolerance=float(tolerance),
                supported_sectors=supported,
                seed_texels=int(samples.sum()),
                added_texels=int(accept.sum()),
            )
        )
    return additions, fits
