# SPDX-License-Identifier: MIT
"""Assemble checked ground transitions from a trusted game capture and a bounded request."""

import argparse
import http.client
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import direct_sprint
import sprint_take as tools
from reference_asset_compiler import ground_motion as motion

PROMPT = """Classify the direction of a single movement. Respond only with one label:
straight, left, right, veer_left, veer_right, reverse.
Use veer_left or veer_right for 45 degrees, left or right for 90.
A U-turn or turning around means reverse. No commentary or JSON."""


def interpret(brief, ask):
    """Check each proposal against an explicit action. Never guess a missing direction."""
    text = brief.lower().replace("_", " ").replace("°", " degrees ")
    if re.search(
        r"\b(no|not|never|without|instead|don't|walk|jump|climb|strafe|backwards?|seconds?|frames?)\b",
        text,
    ):
        raise ValueError("Use positive jog or sprint instructions with one direction per action")
    modes = set(re.findall(r"\b(centered|baked)\b", text))
    if re.search(r"\bin[- ]place\b|\btreadmill\b", text):
        modes.add("centered")
    if len(modes) > 1:
        raise ValueError("Choose one travel mode")
    starts = list(re.finditer(r"\b(jog(?:ging)?|sprint(?:ing)?)\b", text))
    if not 1 <= len(starts) <= 3 or re.search(
        r"left|right|straight|reverse|\d", text[: starts[0].start()]
    ):
        raise ValueError("Start each of 1–3 actions with jog or sprint, then give a direction")
    actions = []
    audit = []
    for index, start in enumerate(starts):
        part = text[start.start() : starts[index + 1].start() if index + 1 < len(starts) else None]
        angles = re.findall(r"\d+(?:\.\d+)?", part)
        if len(angles) > 1 or any(a not in ("45", "90", "180") for a in angles):
            raise ValueError("Supported turn angles are 45, 90 and 180 degrees")
        directions = re.findall(r"\b(left|right|straight|reverse|around)\b|\bu[- ]turn\b", part)
        if not directions and ("180" in angles or "forward" in part):
            directions = ["reverse" if "180" in angles else "straight"]
        if len(directions) != 1:
            raise ValueError("Name one direction per action, including straight")
        turn = directions[0] or "reverse"
        if turn == "around":
            turn = "reverse"
        if "180" in angles:
            if turn != "reverse":
                raise ValueError("Use reverse for the single 180-degree pivot")
        elif "45" in angles or "veer" in part:
            if turn not in ("left", "right") or "90" in angles:
                raise ValueError("A veer needs a side and a 45-degree cut")
            turn = "veer_" + turn
        elif "90" in angles and turn not in ("left", "right"):
            raise ValueError("Name the side for a 90-degree turn")
        proposal = ask([dict(role="system", content=PROMPT), dict(role="user", content=part)])
        label = proposal.decode("utf-8").strip().lower().strip('".')
        # Exact words outrank even a syntactically valid but opposite model suggestion.
        matched = label == turn
        audit.append(
            dict(
                proposed=label[:64] if label in motion.TURNS else None,
                source="model" if matched else "explicit_brief",
            )
        )
        actions.append(
            dict(
                pace="jog" if start[0].startswith("jog") else "sprint",
                turn=label if matched else turn,
            )
        )
    return dict(actions=actions, travel=next(iter(modes), "baked")), audit


def parse(raw):
    if len(raw) > 1024:
        raise ValueError("Request exceeds 1024 bytes")
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=tools.strict_object)
    motion.plan(obj)
    return obj


def binding(profile):
    config = tools.read(profile)
    if config["schema"] != "rac.ground-routes.v1":
        raise ValueError("Unknown ground capture profile")
    paths = {}
    for key in ("rig", "capture", "job", "import", "done"):
        entry = config[key]
        path = (profile.parent / entry["path"]).resolve()
        if tools.sha(path) != entry["sha256"]:
            raise ValueError(key + " binding changed")
        paths[key] = path
    rig, files, source, inspection = tools.bind(paths["rig"])
    job = tools.read(paths["job"])
    receipt = tools.read(paths["import"])
    capture = tools.read(paths["capture"])
    info = capture["info"]
    ue = job["unreal"]
    abp = receipt["anim_blueprints"][0]
    complete = tools.read(paths["done"])["scenarios"]
    if (
        not ue.get("review_momentum")
        or not receipt["ok"]
        or not ue["mesh"].startswith("/Game/RAC/GameReview/Ennix/")
        or info["mesh"].split(".")[0] != ue["mesh"]
        or receipt["mesh"]["path"] != ue["mesh"]
        or info["character"]["blueprint"] != abp + "." + abp.split("/")[-1] + "_C"
        or info["character"]["clips_missing"]
        or complete != list(capture["scenarios"])
        or (paths["capture"].parent / "error.json").exists()
    ):
        raise ValueError("Inconsistent or incomplete movement review")
    return rig, files, source, inspection, capture


def run(profile, raw):
    result = dict(
        status="blocked",
        human_approved=False,
        production_ready=False,
        next_action="inspect_request",
    )
    out = None
    try:
        request = parse(raw)
        result.update(plan=request, next_action="inspect_binding")
        rig, files, source, inspection, capture = binding(profile)
        out = Path(tempfile.mkdtemp(dir=profile.parent, prefix="route-")).resolve()
        (out / ".rac-keep").write_text("Review pending\n")
        result.update(
            directory=str(out),
            profile_sha256=tools.sha(profile),
            compiler_sha256=tools.sha(Path(motion.__file__)),
            adapter_sha256=tools.sha(Path(__file__)),
            next_action="inspect_motion",
        )
        tools.write(out / "request.json", request)
        provenance = dict(
            source["provenance"],
            profile_binding=result["profile_sha256"],
            capture_sha256=tools.read(profile)["capture"]["sha256"],
        )
        packet, report = motion.compile_plan(
            request, capture, tools.read(files["skeleton"]), tools.read(files["boots"]), provenance
        )
        tools.write(out / "movement.json", report)
        (out / "clips.json").write_text(json.dumps(packet, allow_nan=False), encoding="utf-8")
        result.update(
            clip=report["clip"],
            packet_sha256=tools.sha(out / "clips.json"),
            frames=report["frames"],
            next_action="inspect_export",
        )
        exports = tools.export(
            rig["blender"], files["blend"], out, inspection, report["frames"], report["clip"]
        )
        result.update(status="review_required", exports=exports, next_action="watch_motion")
    except (
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        RecursionError,
        OSError,
        subprocess.SubprocessError,
    ) as exc:
        result["reason"] = str(exc)[:500]
        if result["next_action"] == "inspect_motion":
            result["status"] = "rejected"
    if out:
        tools.write(out / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--model")
    parser.add_argument("--port", type=int, default=1235)
    parser.add_argument("--plan-only", action="store_true")
    args = parser.parse_args()
    audit = None
    try:
        raw = sys.stdin.buffer.read(1025)
        if args.model:
            if len(raw) > 1024 or not raw.strip() or not 1 <= args.port <= 65535:
                raise ValueError("Expected a short brief and a loopback port")
            proposal, audit = interpret(
                raw.decode("utf-8-sig"),
                lambda messages: direct_sprint.ask(args.port, args.model, messages),
            )
            raw = json.dumps(proposal).encode()
        if args.plan_only:
            result = dict(
                status="proposal", plan=parse(raw), human_approved=False, production_ready=False
            )
        else:
            result = run(args.profile.resolve(), raw)
        if audit is not None:
            result["direction_checks"] = audit
            if "directory" in result:
                tools.write(Path(result["directory"]) / "direction_checks.json", audit)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        RecursionError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        result = dict(
            status="blocked", reason=str(exc)[:240], human_approved=False, production_ready=False
        )
    print(json.dumps(result, allow_nan=False))
    return 0 if result["status"] in ("proposal", "review_required") else 2


if __name__ == "__main__":
    raise SystemExit(main())
