"""The normal suite needs neither checkpoints nor a second interpreter."""

import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image
import pytest

from reference_asset_compiler import cli, gnm_fit, gnm_worker
from reference_asset_compiler.io import read_json, sha256_file


@pytest.fixture
def portrait(tmp_path):
    path = tmp_path / "portrait study.png"
    Image.new("RGB", (32, 44)).save(path)
    return path, tmp_path / "candidate"


def _observations(out):
    Image.new("RGB", (32, 44)).save(out / "landmarks.png")
    np.savez(out / "landmarks.npz", coords=np.zeros((729, 2)), edges=[[0, 728]],
             weights=np.ones(729))


def test_landmarks_are_default_isolated_and_retained(monkeypatch, portrait, capsys):
    image, out = portrait
    root = out.parent / "google"
    (root / "gnm/prediction").mkdir(parents=True)
    calls = []

    def worker(cmd, *, env, **kwargs):
        calls.append(cmd)
        assert env["JAX_PLATFORMS"] == "cpu" and env["CUDA_VISIBLE_DEVICES"] == "-1"
        assert env["PYTHONPATH"] == str(root)
        assert env["GNM_CACHE_DIR"] == str(root / "weights")
        assert kwargs["check"]
        _observations(out)

    monkeypatch.setattr(gnm_fit.subprocess, "run", worker)
    args = ["gnm-fit", str(image), str(out), "--gnm-root", str(root),
            "--cache-dir", str(root / "weights"), "--python", "isolated python"]
    assert cli.main(args) == 0
    report = json.loads(capsys.readouterr().out)
    assert report == read_json(out / "fit.json")
    assert report["source_sha256"] == sha256_file(image)
    assert report["status"] == "pending_visual_review" and not report["approved"]
    assert report["landmark_count"] == 729 and (out / ".rac-keep").exists()
    assert set(report["sha256"]) == {"landmarks.png", "landmarks.npz"}
    assert calls[0][0] == "isolated python"
    assert Path(calls[0][2]).is_file()
    assert calls[0][3:] == [str(image), str(out), "vit_large", "landmarks"]
    assert cli.main(args) == 2
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["exit", "missing", "changed", "nonfinite", "indices"])
def test_failed_fit_never_retries_or_approves(monkeypatch, portrait, failure):
    image, out = portrait
    calls = []

    def worker(cmd, **kwargs):
        calls.append(cmd)
        if failure == "exit":
            raise subprocess.CalledProcessError(1, cmd)
        if failure == "missing":
            return
        _observations(out)
        if failure == "changed":
            image.write_bytes(b"changed")
        else:
            coords = np.ones((729, 2))
            if failure == "nonfinite":
                coords[10] = np.nan
            np.savez(out / "landmarks.npz", coords=coords, weights=np.ones(729),
                     edges=[[0, 729 if failure == "indices" else 1]])

    monkeypatch.setattr(gnm_fit.subprocess, "run", worker)
    assert cli.main(["gnm-fit", str(image), str(out)]) == 2
    receipt = read_json(out / "fit.json")
    assert len(calls) == 1 and receipt["status"] == "failed" and not receipt["approved"]


@pytest.mark.parametrize("mode", ["regularized", "stock"])
def test_opposed_normals_are_reported_and_obj_is_one_based(monkeypatch, portrait, mode):
    image, out = portrait

    def worker(cmd, **kwargs):
        assert cmd[-2:] == ["edge_xxs", mode]
        _observations(out)
        np.savez(out / "parameters.npz", identity=np.zeros(253), expression=np.zeros(383),
                 rotations=np.zeros((4, 3)), translation=np.zeros(3))
        if mode == "regularized":
            np.savez(out / "before_lip_check.npz", identity=np.zeros(253))
        vertices = np.zeros((17821, 3))
        vertices[1, 0] = vertices[2, 1] = 1
        expr = vertices.copy()
        expr[2, 1] = -1
        tri = [[0, 1, 2]]
        np.savez(out / "head.npz", faces=tri, template=vertices, neutral=vertices, expr=expr,
                 lower_lip=tri, upper_lip=tri)

    monkeypatch.setattr(gnm_fit.subprocess, "run", worker)
    assert cli.main(["gnm-fit", str(image), str(out), "--mode", mode,
                     "--preset", "edge_xxs"]) == 0
    report = read_json(out / "fit.json")
    assert not report["approved"]
    assert report["lip_normals"]["neutral"]["lower_lip"]["opposed_or_degenerate"] == 0
    assert report["lip_normals"]["expr"]["lower_lip"]["opposed_or_degenerate"] == 1
    for file in ("neutral.obj", "expr.obj"):
        assert (out / file).read_text().endswith("f 1 2 3\n")
        assert report["sha256"][file] == sha256_file(out / file)


class Mouth:
    # A one-coefficient model with a single moving triangle, in metres.
    def __init__(self, scale):
        self.template_vertex_positions = np.eye(3) * scale
        self.template_vertex_positions[0] = 0
        self.vertex_identity_basis = np.zeros((1, 3, 3))
        self.vertex_identity_basis[0, 2, 2] = scale

    def triangles_group(self, name):
        return np.array([[0, 1, 2]])

    def __call__(self, identity, expression=None):
        delta = identity[0] + (expression[0] if expression is not None else 0)
        return self.template_vertex_positions + delta * self.vertex_identity_basis[0]


def test_lip_guard_uses_one_identity_for_both_poses():
    mesh = Mouth(0.001)
    identity = np.array([-0.8])
    expression = np.array([-0.4])
    corrected = gnm_worker._adjust_lips(mesh, identity, expression)
    assert mesh(identity, expression)[2, 2] < 0
    assert mesh(corrected, expression)[2, 2] > 0
    assert mesh(corrected)[2, 2] > 0
    np.testing.assert_array_equal(identity, [-0.8])


def test_lip_guard_leaves_clean_or_excessive_changes_alone():
    for scale, start in [(0.001, 0.1), (0.01, -1.4)]:
        identity = np.array([start])
        actual = gnm_worker._adjust_lips(Mouth(scale), identity, np.array([-0.4]))
        np.testing.assert_array_equal(actual, identity)
