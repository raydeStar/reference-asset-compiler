"""Run an optional, isolated Google GNM single-portrait study."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

from .io import sha256_file, write_json


def add_cli(commands) -> None:
    parser = commands.add_parser("gnm-fit", help="Fit one portrait for local face review (CPU)")
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path, help="New review directory")
    parser.add_argument("--preset", choices=("vit_large", "edge_xxs"), default="vit_large",
                        help="Landmark model. Both mesh modes use the large GMR model.")
    parser.add_argument("--mode", choices=("landmarks", "stock", "regularized"),
                        default="landmarks")
    parser.add_argument("--python", default=sys.executable, help="GNM prediction interpreter")
    parser.add_argument("--gnm-root", type=Path, help="Optional Google GNM checkout")
    parser.add_argument("--cache-dir", type=Path, help="GNM weights cache")


def _opposed(template, vertices, triangles) -> int:
    """A diagnostic only. A genuine change of expression can rotate a normal too."""
    import numpy as np

    def normals(points):
        a, b, c = points[triangles].transpose(1, 0, 2)
        return np.cross(b - a, c - a)

    return int(np.count_nonzero((normals(template) * normals(vertices)).sum(axis=1) <= 0))


def _inspect(out: Path, mode: str, size: tuple[int, int]) -> dict:
    import numpy as np
    from PIL import Image

    with Image.open(out / "landmarks.png") as overlay:
        if overlay.size != size:
            raise ValueError("Landmark overlay dimensions changed")
        overlay.verify()
    with np.load(out / "landmarks.npz", allow_pickle=False) as marks:
        coords, edges, weights = marks["coords"], marks["edges"], marks["weights"]
        if (coords.shape != (729, 2) or weights.shape != (729,)
                or not np.isfinite(coords).all() or not np.isfinite(weights).all()
                or (weights <= 0).any() or edges.ndim != 2 or edges.shape[1] != 2
                or edges.dtype.kind not in "iu" or not edges.size
                or edges.min() < 0 or edges.max() >= len(coords)):
            raise ValueError("Invalid GNM v4 landmark graph")
    result = {"landmark_count": len(coords), "image_size": size}
    if mode == "landmarks":
        return result
    with np.load(out / "parameters.npz", allow_pickle=False) as params:
        shapes = {"identity": (253,), "expression": (383,), "rotations": (4, 3),
                  "translation": (3,)}
        for name, shape in shapes.items():
            if params[name].shape != shape or not np.isfinite(params[name]).all():
                raise ValueError(f"Invalid GNM {name}")
        if mode == "regularized":
            with np.load(out / "before_lip_check.npz", allow_pickle=False) as initial:
                result["lip_adjustment_applied"] = not np.array_equal(
                    initial["identity"], params["identity"]
                )
    with np.load(out / "head.npz", allow_pickle=False) as mesh:
        template = mesh["template"]
        if template.shape != (17821, 3) or not np.isfinite(template).all():
            raise ValueError("Invalid GNM v4 Head template")
        for key in ("faces", "lower_lip", "upper_lip"):
            t = mesh[key]
            if (t.ndim != 2 or t.shape[1] != 3 or not t.size or t.dtype.kind not in "iu"
                    or t.min() < 0 or t.max() >= len(template)):
                raise ValueError(f"Invalid triangle indices in {key}")
        faces = mesh["faces"]
        result.update(vertices=len(template), triangles=len(faces), units="metres")
        result["lip_normals"] = {}
        for pose in ("neutral", "expr"):
            vertices = mesh[pose]
            if vertices.shape != template.shape or not np.isfinite(vertices).all():
                raise ValueError(f"Invalid {pose} vertices")
            result["lip_normals"][pose] = {
                group: {"opposed_or_degenerate": _opposed(template, vertices, mesh[group]),
                        "total": len(mesh[group])}
                for group in ("upper_lip", "lower_lip")
            }
            with (out / f"{pose}.obj").open("x", encoding="ascii") as stream:
                np.savetxt(stream, vertices, fmt="v %.9g %.9g %.9g")
                np.savetxt(stream, faces.astype(np.int64) + 1, fmt="f %d %d %d")
    return result


def run(args: argparse.Namespace) -> dict:
    from PIL import Image

    image = args.image.resolve(strict=True)
    out = args.output.resolve()
    if image.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        raise ValueError("Use a single portrait PNG or JPEG")
    digest = sha256_file(image)
    with Image.open(image) as source:
        size = source.size
        source.verify()
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1", JAX_PLATFORMS="cpu")
    env.pop("PYTHONPATH", None)
    if args.gnm_root:
        root = args.gnm_root.resolve(strict=True)
        if not (root / "gnm" / "prediction").is_dir():
            raise ValueError("Expected a Google GNM checkout containing gnm/prediction")
        env["PYTHONPATH"] = str(root)
    if args.cache_dir:
        env["GNM_CACHE_DIR"] = str(args.cache_dir.resolve())
    worker = Path(__file__).with_name("gnm_worker.py").resolve()
    command = [args.python, "-P", str(worker), str(image), str(out), args.preset, args.mode]
    out.mkdir(parents=True, exist_ok=False)
    (out / ".rac-keep").write_text("Pending face review\n", encoding="utf-8")
    receipt = out / "fit.json"
    report = {"source": str(image), "source_sha256": digest, "model": "GNM v4 Head",
              "preset": args.preset, "mode": args.mode, "worker_sha256": sha256_file(worker),
              "status": "running", "approved": False, "output": str(out)}
    write_json(receipt, report)
    try:
        with (out / "fit.log").open("xb") as log:
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        if sha256_file(image) != digest:
            raise ValueError("Portrait changed during fitting")
        report.update(_inspect(out, args.mode, size))
        report["sha256"] = {p.name: sha256_file(p) for p in sorted(out.iterdir())
                            if p.suffix in {".obj", ".npz", ".png"}}
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        write_json(receipt, report)
        raise ValueError(f"GNM study failed ({exc}). See {out / 'fit.log'}") from exc
    report["status"] = "pending_visual_review"
    write_json(receipt, report)
    return report
