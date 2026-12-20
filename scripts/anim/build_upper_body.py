"""Generate repeatable upper-body overrides from a measured unarmed Unreal blend grid."""

import argparse
import json
from pathlib import Path

import sprint_take as tools
from reference_asset_compiler import upper_body


def build(raw, skeleton):
    if raw["bones"] != skeleton["bones"]:
        raise ValueError("The blend grid does not match the inspected rig")
    clips = raw["clips"]
    idle = [c for k, c in clips.items() if k.endswith("_MM_Idle")]
    if len(idle) != 1 or set(clips) != {row["asset"] for row in raw["grid"]}:
        raise ValueError("Expected a complete grid and a single neutral reference")
    changes = {}
    for name, clip in clips.items():
        if name.endswith("_MM_Idle"):
            continue
        modes = [g for g in ("walk", "jog", "sprint") if "_mf_unarmed_" + g + "_" in name.lower()]
        if len(modes) != 1:
            raise ValueError("Only unarmed movement is supported")
        overrides = upper_body.repose(
            clip,
            idle[0],
            skeleton,
            modes[0],
            lateral=name.endswith(("Jog_Left", "Jog_Right", "Walk_Left", "Walk_Right")),
        )
        changes[name] = dict(frames=clip["frames"], fps=clip["fps"], tracks=overrides)
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("skeleton", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    result = dict(
        source_sha256=tools.sha(args.raw),
        skeleton_sha256=tools.sha(args.skeleton),
        compiler_sha256=tools.sha(Path(upper_body.__file__)),
        clips=build(tools.read(args.raw), tools.read(args.skeleton)),
    )
    with args.out.open("x", encoding="utf-8") as f:
        json.dump(result, f, allow_nan=False)
    print("Upper-body keys ready for review. The boots kept their appointments.")


if __name__ == "__main__":
    main()
