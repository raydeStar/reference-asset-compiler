"""Derive independent jaw and eye controls from a RAC face rig, in world metres."""

import numpy as np


def neck_drop(z, chain, amount):
    """Translate the skull rigidly, easing to zero at the chest. Bound the peak axial compression."""
    span = chain["head"] - chain["keep_below"]
    if span <= 0 or amount < 0 or 1.5 * amount > 0.5 * span:
        raise ValueError("Neck adjustment would compress the throat by more than half")
    t = np.clip((z - chain["keep_below"]) / span, 0., 1.)
    return amount * t * t * (3 - 2 * t)


def rim_weight(points, start=.50):
    """Smooth lateral falloff from the central iris or incisors to the outer edges."""
    x = points[:, 0]
    width = np.ptp(x)
    if width < 1e-6 or not 0 <= start < 1:
        raise ValueError("Expected a measurable facial part and a fractional start")
    t = np.clip((np.abs(2 * (x - x.min()) / width - 1) - start) / (1 - start), 0., 1.)
    return t * t * (3 - 2 * t)


def fit_hinge(rest, moved, axes, strict=True):
    """Least squares rotation in one plane. A translation has no trustworthy pivot."""
    a, b = rest[:, axes], moved[:, axes]
    if len(a) < 8 or not np.isfinite([a, b]).all():
        raise ValueError("Face hinge needs finite samples on a rigid part")
    p, q = a - a.mean(0), b - b.mean(0)
    angle = np.arctan2(p[:, 0] @ q[:, 1] - p[:, 1] @ q[:, 0], (p * q).sum())
    if not 3 <= abs(np.degrees(angle)) <= 50:
        raise ValueError("Face hinge has no reliable rotation")
    c, s = np.cos(angle), np.sin(angle)
    rotation = np.array([[c, -s], [s, c]])
    centre = np.linalg.solve(np.eye(2) - rotation, b.mean(0) - rotation @ a.mean(0))
    predicted = (a - centre) @ rotation.T + centre
    rms = np.sqrt(np.mean(np.sum((predicted - b) ** 2, axis=1)))
    travel = np.sqrt(np.mean(np.sum((b - a) ** 2, axis=1)))
    if strict and (rms > 0.25 * travel or np.linalg.norm(centre - a.mean(0)) > 2 * np.linalg.norm(np.ptp(a, axis=0))):
        raise ValueError("Face hinge fit is too far from the measured motion")
    return centre, rotation, {"degrees": float(np.degrees(angle)), "rms_mm": float(rms * 1000)}


def jaw_fit(rest, opened, teeth):
    """Project each soft tissue displacement onto the rigid jaw's arc, leaving residual motion to morphs."""
    centre, rotation, report = fit_hinge(rest[teeth], opened[teeth], [1, 2])
    offset = rest[:, 1:] - centre
    arc = offset @ rotation.T - offset
    energy = np.sum(arc * arc, axis=1)
    share = np.sum(arc * (opened - rest)[:, 1:], axis=1) / np.maximum(energy, 1e-6)
    return np.r_[rest[teeth, 0].mean(), centre], np.clip(share, 0, 1), report


def eye_fit(rest, left, up):
    """Two nonparallel turns locate the eyeball even when the mesh is only a corneal cap."""
    use = np.ones(len(rest), bool)
    for share in np.r_[np.linspace(.9, .3, 18), [.3] * 6]:        # narrow eyes show, and turn, less than half their ball
        # a ball that keeps its narrow side with the head does not turn as one piece there
        (xy, turn, _), (yz, tilt, _) = (fit_hinge(rest[use], m[use], k, strict=False) for m, k in ((left, [0, 1]), (up, [1, 2])))
        off = np.maximum(np.linalg.norm((rest[:, :2] - xy) @ turn.T + xy - left[:, :2], axis=1),
                         np.linalg.norm((rest[:, 1:] - yz) @ tilt.T + yz - up[:, 1:], axis=1))
        use = off <= max(np.quantile(off, share), 1e-6)
    xy, _, yaw = fit_hinge(rest[use], left[use], [0, 1])
    yz, _, pitch = fit_hinge(rest[use], up[use], [1, 2])
    if abs(xy[1] - yz[0]) > 0.25 * np.ptp(rest[:, 0]):
        raise ValueError("Gaze pivots disagree on eye depth")
    return np.array([xy[0], (xy[1] + yz[0]) / 2, yz[1]]), {"yaw": yaw, "pitch": pitch}
