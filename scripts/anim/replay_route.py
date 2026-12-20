"""Generate bounded controller inputs or check a previously captured standalone replay."""

import argparse
import json
from pathlib import Path

import ground_take
import sprint_take as tools
from reference_asset_compiler import ground_motion as motion


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--check", type=Path)
    args = parser.parse_args()
    d = args.directory
    req = ground_take.parse((d / "request.json").read_bytes())
    if args.check:
        if (args.check / "error.json").exists() or tools.read(args.check / "done.json")[
            "scenarios"
        ] != ["directed"]:
            raise ValueError("Incomplete gameplay capture")
        data = tools.read(args.check / "samples.json")
        report = tools.read(d / "movement.json")
        result = motion.check_replay(
            req, data["scenarios"]["directed"]["rows"], report["actor_path_cm_xyzw"]
        )
        result.update(
            status="review_required",
            human_approved=False,
            production_ready=False,
            mesh=data["info"]["mesh"],
            blueprint=data["info"]["character"]["blueprint"],
            samples_sha256=tools.sha(args.check / "samples.json"),
        )
        print(json.dumps(result))
    else:
        print(json.dumps(motion.controls(req)))


if __name__ == "__main__":
    main()
