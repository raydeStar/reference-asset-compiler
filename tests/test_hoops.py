"""Barrel analogues fitted in 3D, independent of atlas layout and model weights."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studies.hoops import complete_hoops


def barrel():
    angle, height = np.meshgrid(np.arange(120) * np.pi / 60, np.linspace(-1, 1, 161))
    theta, z = angle.ravel(), height.ravel()
    normals = np.column_stack((np.cos(theta), np.sin(theta), np.zeros_like(z)))
    pos = (1 + 0.12 * z[:, None]) * normals
    pos[:, 2] = z
    rings = np.abs(np.abs(z) - 0.5) < 0.081
    seed = rings & (theta > 1.3)
    return pos, normals, rings, seed


@pytest.mark.parametrize("axis,scale", [(2, 1), (0, 0.001), (1, 100)])
def test_fill_tapered_bands_and_protect_neighbours(axis, scale):
    pos, normals, rings, seed = barrel()
    pos = np.roll(pos * scale, axis - 2, axis=1)
    normals = np.roll(normals, axis - 2, axis=1)
    eligible = ~seed
    gap = np.flatnonzero(rings & eligible)
    eligible[gap[::7]] = False
    normals[gap[::11]] *= -1
    body = np.ones(len(seed))
    body[gap] = 0
    changes, fits = complete_hoops(pos, normals, seed, body, eligible, axis=axis)
    assert len(fits) == 2
    assert not (changes & (~rings | ~eligible)).any()
    assert not changes[gap[::11]].any()
    assert changes.sum() > len(gap) * 0.7


def test_do_not_wrap_a_short_arc_or_sparse_speckles():
    pos, normals, rings, seed = barrel()
    body = np.ones(len(seed))
    for candidate in (seed & (pos[:, 0] < -0.6), rings & (np.arange(len(seed)) % 40 == 0)):
        additions, fits = complete_hoops(pos, normals, candidate, body, ~candidate)
        assert not additions.any() and not fits
    with pytest.raises(ValueError, match="aligned"):
        complete_hoops(pos, normals, seed, body[:-1], ~seed)


def test_raised_rivets_need_body_evidence():
    pos, normals, rings, seed = barrel()
    raised = np.flatnonzero(rings & ~seed)[:8]
    pos[raised, :2] *= 1.06
    body = np.ones(len(seed))
    body[raised[::2]] = 0
    additions, _ = complete_hoops(pos, normals, seed, body, ~seed)
    assert additions[raised[1::2]].all()
    assert not additions[raised[::2]].any()
