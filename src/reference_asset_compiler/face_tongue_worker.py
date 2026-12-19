"""Tongue tracking for ``rac face-live``: GNM's GLR landmarks on face crops from the page.

Executed only in the GNM prediction environment (python -P face_tongue_worker.py --threads N), as a
child of the face-live server, which speaks to it over its standard input and output:

    in:   one JSON line {"n": bytes, "size": side, "crop": [ox, oy, scale], "box": [x0, y0, x1, y1],
          "t": ms, "mirror": bool, "sensitivity": float}, then n = side x side x 3 bytes of RGB
    out:  one JSON line per frame {"level", "weights", "sigma", "side", "baseline", "ms"}

The crop is the page's video frame cut around the face: crop pixel = (video pixel - (ox, oy)) * scale.
``box`` is MediaPipe's face box in crop pixels. The previous frame's GNM landmarks (kept in video pixels)
frame the next one; after a gap, or when they leave MediaPipe's box, the box starts over. The first line
written is {"ready": true, ...} or {"error": ...}.
"""

import importlib.util
import json
import os
from pathlib import Path
import sys
import time

import numpy as np

GAP_MS = 500
"""Frames further apart than this start from MediaPipe's box again ..."""
RESET_MS = 3000
"""... and further apart than this, or with the face somewhere else, start the tongue level over."""


def _tongue_module():
    path = Path(__file__).with_name("face_tongue.py")
    spec = importlib.util.spec_from_file_location("rac_face_tongue", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _say(payload):
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def main(threads):
    from gnm.prediction import gnm_loader
    from gnm.prediction.models import catalog
    from gnm.prediction.predictors import landmarks
    from gnm.prediction.predictors.backends import tflite
    from gnm.shape import gnm_numpy as gn

    ft = _tongue_module()
    cache = os.environ.get("GNM_CACHE_DIR")
    kwargs = {"cache_dir": cache} if cache else {}
    head = dict(version=gn.GNMMajorVersion.V4, variant=gn.GNMVariant.HEAD)
    model = landmarks.LandmarkModel.from_remote(
        **head, preset=catalog.LandmarkModelPreset.EDGE_XXS, **kwargs,
        backend_options=tflite.TFLiteOptions(accelerator="cpu", num_threads=threads))
    mesh = gnm_loader.load_gnm_from_remote(gn.GNM, **head, **kwargs)
    groups = ft.groups_from(model.decoder.metadata.landmark_indices, mesh.vertex_group)
    tracker = ft.TongueTracker()
    _say({"ready": True, "preset": "edge_xxs", "threads": threads,
          "tip_points": int(len(groups["tongue_tip"]))})

    previous, previous_t = None, None
    stdin = sys.stdin.buffer
    while True:
        line = stdin.readline()
        if not line:
            return
        start = time.perf_counter()
        try:
            header = json.loads(line)
            data = stdin.read(int(header["n"]))
            ox, oy, scale = (float(v) for v in header["crop"])
            x0, y0, x1, y1 = (float(v) for v in header["box"])
            t = float(header.get("t", 0))
            side = int(header["size"])
            image = np.frombuffer(data, np.uint8).reshape(side, side, 3)
            size = (image.shape[1], image.shape[0])
            gap = t - previous_t if previous is not None and previous_t is not None else None
            moved = True
            if gap is not None:
                points = (previous - (ox, oy)) * scale
                centre = points.mean(axis=0)
                width = x1 - x0
                moved = (abs(centre[0] - (x0 + x1) / 2) > 0.35 * width
                         or abs(centre[1] - (y0 + y1) / 2) > 0.35 * width)
            fresh = moved or not 0 <= gap <= GAP_MS
            if moved or not 0 <= gap <= RESET_MS:
                tracker.reset()
            if fresh:
                box = np.array([[x0, y0], [x1, y0], [x0, y1], [x1, y1]], float)
                prediction = model.predict_from_image(
                    image, roi=model.roi_from_points(box, image_size=size), refinement_steps=1)
            else:
                prediction = model.predict_from_image(
                    image, roi=model.roi_from_points(points, image_size=size))
            coords = np.asarray(prediction.image_coordinates[0], float)
            sigmas = np.asarray(prediction.image_sigmas[0], float)
            measured = ft.measure(coords, sigmas, groups)
            level = tracker.update(measured, header.get("sensitivity", 1.0),
                                   ft.STEP_S if gap is None or moved else gap / 1000)
            previous, previous_t = coords / scale + (ox, oy), t
            _say({"level": round(level, 3), "weights": tracker.weights(bool(header.get("mirror", True))),
                  "sigma": round(measured["sigma"], 4), "side": round(measured["side"], 3),
                  "baseline": round(tracker.baseline, 4), "fresh": bool(fresh),
                  "ms": round(1000 * (time.perf_counter() - start), 1)})
        except Exception as exc:  # one bad frame must not end the session
            previous = None
            _say({"error": "%s: %s" % (type(exc).__name__, exc)})


if __name__ == "__main__":
    args = sys.argv[1:]
    count = int(args[args.index("--threads") + 1]) if "--threads" in args else 4
    try:
        main(count)
    except Exception as exc:
        _say({"error": "%s: %s" % (type(exc).__name__, exc)})
        raise
