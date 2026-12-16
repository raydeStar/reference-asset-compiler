"""Validate material support without the private character atlas."""

from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studies.continuity import connected_support, surface_votes


def test_surface_vote_crosses_seams_without_overweighting_dense_cells():
    p = np.array([[0, 0, 0], [0.002, 0, 0], [1, 0, 0]])
    e = np.array([[1, 0], [0, 1], [0, 1]])
    vote = surface_votes(p, e, spacing=0.001, reach=0.006)
    assert vote[1, 0] > 0 and vote[2, 0] == 0
    repeated = np.r_[0, 1, 2, np.zeros(100, dtype=int)]
    assert np.allclose(
        vote, surface_votes(p[repeated], e[repeated], spacing=0.001, reach=0.006)[:3]
    )
    assert np.allclose(vote.sum(1), 1)


def test_components_reject_detached_patches_and_respect_blocked_cells():
    p = np.zeros((7, 3))
    p[:, 0] = np.arange(7)
    candidate = np.ones(7, bool)
    candidate[3] = False
    anchors = np.array([1, 1, 0, 1, 0, 1, 0], bool)
    mask = connected_support(p, candidate, anchors, spacing=1, minimum_cells=2)
    assert mask.tolist() == [True, True, True, False, False, False, False]
    assert not connected_support(p, candidate, ~candidate, spacing=1).any()
    assert not connected_support(p[:1], candidate[:1], anchors[:1], spacing=1).any()


def test_invalid_evidence_is_rejected():
    p = np.zeros((2, 3))
    with pytest.raises(ValueError):
        surface_votes(p, [[2], [0]], spacing=1, reach=3)
    with pytest.raises(ValueError):
        connected_support(p, np.zeros(2), np.ones(2, bool), spacing=1)
