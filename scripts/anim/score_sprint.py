"""Score the straight Unreal sprint and brake capture. Bone sockets are proxies for contact."""

import argparse
import json
from pathlib import Path

import numpy as np

import sprint_take


def score(rows, hz, frames):
    if hz not in (30, 60, 120) or not rows or rows[0]["t"] > 0.05 or rows[-1]["t"] < 4.45:
        raise ValueError("Missing sprint or braking samples")
    times = np.array([r["t"] for r in rows])
    if not np.allclose(np.diff(times), 1 / hz, atol=0.0002):
        raise ValueError("Nonuniform game capture")
    span = [r for r in rows if 1 < r["t"] < 3.1]
    velocity = np.array([r["v"] for r in span])
    if any(r["mode"] != "MOVE_WALKING" for r in span) or not np.allclose(
        velocity, [0, 840, 0], atol=[1, 8.4, 1]
    ):
        raise ValueError("Expected grounded forward travel at 840 cm/s")
    if any(np.linalg.norm(r["v"]) > 1 for r in rows if r["t"] >= 4.2):
        raise ValueError("Did not come to rest")
    measurements = {}
    failures = []
    for side in "lr":
        pts = np.asarray([r["ball_" + side] for r in span])
        if not np.isfinite(pts).all() or abs(pts[:, 2].min()) > 5:
            raise ValueError("Invalid toe height")
        near = pts[:, 2] < pts[:, 2].min() + 2
        distance = np.linalg.norm(np.diff(pts[:, :2], axis=0), axis=1)
        speed = distance[near[1:] & near[:-1]] * hz
        starts = np.flatnonzero(near[1:] & ~near[:-1]) + 1
        if len(speed) < 5 or len(starts) < 3:
            raise ValueError("Insufficient independent plants")
        median, p90 = np.percentile(speed, [50, 90])
        error = float(np.max(np.abs(np.diff(starts) / hz - frames / 60)))
        measurements[side] = dict(
            pairs=len(speed),
            starts=len(starts),
            median_cm_s=round(float(median), 2),
            p90_cm_s=round(float(p90), 2),
            period_error_s=round(error, 4),
        )
        if error > 1.1 / hz:
            failures.append(side + " stride period mismatch")
        if hz == 60 and (median > 20 or p90 > 80):
            failures.append(side + " excessive near-ground motion")
    return measurements, failures


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("take", type=Path)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    report = dict(status="blocked", reasons=[], human_approved=False, production_ready=False)
    try:
        data = sprint_take.read(args.take / "result.json")
        ue = sprint_take.read(args.take / "unreal.json")
        spec = data["spec"]
        if (
            data["status"] != "portable_verified"
            or data["packet_sha256"] != ue["packet_sha256"]
            or sprint_take.sha(args.take / "clips.json") != ue["packet_sha256"]
            or ue["hz"] != 60
            or [m[0] for m in ue["markers"]] != ["L", "R"]
        ):
            raise ValueError("Preview packet or timing mismatch")
        if (args.capture / "error.json").exists() or not (args.capture / "done.json").exists():
            raise ValueError("Incomplete game run")
        path = args.capture / "samples.json"
        sample = sprint_take.read(path)
        preview = sprint_take.read(args.take / "preview.json")
        expected = preview["abp"] + "." + preview["abp"].split("/")[-1] + "_C"
        if sample["info"]["character"]["blueprint"] != expected:
            raise ValueError("Wrong animation blueprint")
        if sample["info"]["character"]["clips_missing"]:
            raise ValueError("Missing review clips")
        result, failures = score(sample["scenarios"]["sprint"]["rows"], 60, spec["cycle_frames"])
        report.update(
            status="rejected" if failures else "review_required",
            reasons=failures,
            packet_sha256=data["packet_sha256"],
            samples_sha256=sprint_take.sha(path),
            measurements=result,
            next_action="inspect_capture" if failures else "watch_motion",
        )
    except (OSError, KeyError, ValueError, TypeError, IndexError) as exc:
        report["reasons"] = [str(exc)]
    print(json.dumps(report))
    return 0 if report["status"] == "review_required" else 2


if __name__ == "__main__":
    raise SystemExit(main())
