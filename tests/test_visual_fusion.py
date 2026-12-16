"""The pilot projection can be checked without a GPU or private models."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from studies.visual import consensus, fuse


def test_consensus_requires_majority_and_mean_winner():
    sample = dict(family="cup", distribution={"jar": 0.3, "cup": 0.7}, winners=[1, 0, 1])
    assert consensus(sample)
    assert not consensus(dict(sample, winners=[1, 0, 0]))
    assert not consensus(dict(sample, family="jar", winners=[0, 0, 0]))
    assert not consensus(dict(sample, winners=[1]))


def test_ignore_background_padding_and_oversized_boxes():
    used = np.array([[True, False, True, True]])
    xyz = np.array([[0, 0, 0], [1, 0, 0], [0, 0, 0.001]])
    xy = np.array([[[0, 0], [1, 0], [2, 0], [65535, 65535]]], dtype="u2")
    scores = np.array([[[100, 150], [200, 200], [0, 150], [100, 100]]], dtype="u1")
    views = [(xy, scores)] * 2
    masks, counts, localized = fuse(used, xyz, ["rim", "cup"], views)
    assert localized == {"rim": 2, "cup": 0}
    assert counts.tolist() == [2, 2, 2]
    assert masks["rim"].tolist() == [1, 0, 1]
    assert not masks["cup"].any()
    assert not fuse(used, xyz, ["rim", "cup"], views[:1])[0]["rim"].any()


def test_view_footprint_does_not_outvote_a_second_camera():
    used = np.ones((1, 2), bool)
    xyz = np.array([[0, 0, 0], [1, 0, 0]])
    xy = np.array([[[0, 0], [0, 0], [0, 0], [1, 0]]])
    scores = np.array([[[100], [100], [100], [0]]])
    votes, _, _ = fuse(used, xyz, ["roof"], [(xy, scores), (xy[:, 2:], 100 - scores[:, 2:])])
    assert votes["roof"].tolist() == [0.5, 0.5]
    with pytest.raises(ValueError, match="outside"):
        fuse(used, xyz, ["roof"], [(xy + 2, scores)])
    with pytest.raises(ValueError, match="No visible"):
        fuse(used, xyz, ["roof"], [])
