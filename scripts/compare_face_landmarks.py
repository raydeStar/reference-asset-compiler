"""Compare two registered front views without changing a character or approving a fit.

Use two face_landmarks.py receipts or two detect_face_landmarks_dwpose.py receipts.
The crop, camera and expression should match. Width and lift are in reference pixels.
Detector corners can miss the painted lids, so keep the clay overlay beside this report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np


# Pairs are ordered from image left to image right. Preserve asymmetry in the smile.
PAIRS = {
    "mediapipe_478_xy": {
        "left_eye": (33, 133), "right_eye": (362, 263), "mouth": (61, 291),
        "cheeks": (234, 454), "jaw": (172, 397),
    },
    "landmarks_68": {
        "left_eye": (36, 39), "right_eye": (42, 45), "mouth": (48, 54),
        "cheeks": (1, 15), "jaw": (4, 12),
    },
}


def read_points(data):
    if not isinstance(data, dict) or sum(key in data for key in PAIRS) != 1:
        raise ValueError("Expected one MediaPipe 478 or DWPose 68 face landmark set")
    layout = next(key for key in PAIRS if key in data)
    count, size_key = (478, "image_size") if layout == "mediapipe_478_xy" else (68, "size")
    size = data.get(size_key)
    if (not isinstance(size, list) or len(size) != 2
            or any(type(n) is not int or n <= 0 for n in size)):
        raise ValueError(f"Expected two positive pixel dimensions in {size_key}")
    points = np.asarray(data[layout], dtype=float)
    if points.shape != (count, 2) or not np.isfinite(points).all():
        raise ValueError(f"Expected {count} finite x,y pairs in {layout}")
    return layout, size, points


def compare(reference, candidate):
    key, (w, h), a = read_points(reference)
    other, (cw, ch), b = read_points(candidate)
    if key != other:
        raise ValueError("Use the same landmark layout on both views")
    if w * ch != h * cw:
        raise ValueError("Use the same aspect ratio and crop on both views")
    # Only undo an image resize. Fitting the eyes here could erase a real proportion error.
    b = b * (w / cw)
    measurements = {}
    for name, (i, j) in PAIRS[key].items():
        ref, test = a[[i, j]], b[[i, j]]
        if ref[1, 0] <= ref[0, 0] or test[1, 0] <= test[0, 0]:
            raise ValueError(f"Check {name} corner order and front camera")
        dx, dy = (test - ref).mean(axis=0)
        rw, ry = ref[1] - ref[0]
        tw, ty = test[1] - test[0]
        measurements[name] = {
            "reference_width": round(float(rw), 2),
            "candidate_width": round(float(tw), 2),
            "width_change": round(float(tw - rw), 2),
            "center_right": round(float(dx), 2),
            "center_down": round(float(dy), 2),
            "right_corner_lift_change": round(float(ry - ty), 2),
        }
    return {
        "schema": "reference-asset-compiler.face-landmark-comparison.v1",
        "layout": key,
        "reference_size": [w, h],
        "candidate_size": [cw, ch],
        "note": "Detector spans in reference pixels. Directions are image-relative. "
                "Check visible lids and contours separately in the clay views.",
        "features": measurements,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path, help="New JSON file. Defaults to stdout.")
    args = parser.parse_args()
    try:
        raw = {k: getattr(args, k).read_bytes() for k in ("reference", "candidate")}
        report = compare(**{k: json.loads(v) for k, v in raw.items()})
        report["input_sha256"] = {k: hashlib.sha256(v).hexdigest() for k, v in raw.items()}
        text = json.dumps(report, indent=2, allow_nan=False)
        if args.out:
            with args.out.open("x", encoding="utf-8") as f:
                f.write(text + "\n")
            print(f"Wrote {args.out}. The calipers have no vote on likeness.")
        else:
            print(text)
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
