"""Joints a person put where they belong, laid over the ones a rig was built from.

A rig can be right everywhere but one knee. Finding every joint again would move
the ones that were already right, so a studio sends the joints of the rig being
corrected (``base``) and the few a person dragged (``moved``). What was dragged
goes exactly where it was put; only what has no place of its own follows it: the
twist bones along a limb, the bones between the hips, the chest and the head, the
fingers on a hand, the toe tip and the IK helpers. Every neighbouring joint stays.

Positions are the ones a browser GLB stores (metres, +Y up, facing +Z). The
request is bound to the exact mesh by hash, and nothing here approves anything:
the rig that follows is gated and bent through its poses like any other.

    python -m reference_asset_compiler.placed_joints <landmarks.json> <request.json> <mesh> <out.json>
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

SCHEMA = "reference-asset-compiler.placed-joints.v1"
SPACE = "gltf_metres_y_up"
REVIEW_STATUS = "placed_by_hand_pending_pose_review"

SIDES = ("l", "r")
DIGITS = ("thumb", "index", "middle", "ring", "pinky")
MOVABLE = ("pelvis", "spine_05", "neck_01", "head") + tuple(
    "{0}_{1}".format(part, side)
    for side in SIDES
    for part in ("clavicle", "upperarm", "lowerarm", "hand", "thigh", "calf", "foot", "ball"))
# What a person calls them, for a refusal somebody has to act on.
WORDS = {"pelvis": "hips", "spine_05": "chest", "neck_01": "neck", "head": "head", "clavicle": "collarbone",
         "upperarm": "shoulder", "lowerarm": "elbow", "hand": "wrist", "thigh": "hip", "calf": "knee",
         "foot": "ankle", "ball": "ball of the foot"}


class PlacedJointsRefused(ValueError):
    """The request cannot be followed, in words for the person who placed the joints."""


def words(bone: str) -> str:
    for side, name in (("_l", "left "), ("_r", "right ")):
        if bone.endswith(side):
            return name + WORDS.get(bone[:-2], bone[:-2])
    return WORDS.get(bone, bone)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _point(name: str, value: Any) -> list[float]:
    if (not isinstance(value, (list, tuple)) or len(value) != 3
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in value)):
        raise PlacedJointsRefused("The {0} needs three numbers, in metres.".format(words(name)))
    x, y, z = (float(v) for v in value)
    return [x, -z, y]


def read_request(path: Path, mesh_sha256: str | None = None) -> dict[str, Any]:
    """The request, checked as far as it can be before a mesh is opened."""
    try:
        request = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as problem:
        raise PlacedJointsRefused("The placed joints could not be read: {0}".format(problem)) from problem
    if not isinstance(request, dict) or request.get("schema") != SCHEMA:
        raise PlacedJointsRefused("Placed joints are read as {0}, not {1!r}.".format(
            SCHEMA, request.get("schema") if isinstance(request, dict) else request))
    if request.get("space") != SPACE:
        raise PlacedJointsRefused("Placed joints are in {0}, not {1!r}.".format(SPACE, request.get("space")))
    if mesh_sha256 is not None and str(request.get("source_sha256", "")).lower() != mesh_sha256.lower():
        raise PlacedJointsRefused("These joints were placed on a different mesh.")
    moved, base = request.get("moved"), request.get("base", {})
    if not isinstance(moved, dict) or not moved:
        raise PlacedJointsRefused("No joint was moved.")
    if not isinstance(base, dict):
        raise PlacedJointsRefused("The joints of the rig being corrected must be named one by one.")
    for name in moved:
        if name not in MOVABLE:
            raise PlacedJointsRefused("{0} is not a joint that can be placed by hand. Choose from {1}.".format(
                name, ", ".join(MOVABLE)))
    for name, value in list(moved.items()) + list(base.items()):
        _point(name, value)
    return request


def _between(before: dict[str, list[float]], joints: dict[str, list[float]], top: str, bottom: str, inner: list[str]) -> None:
    """Carry the joints between two others along with them, each by its own share of the way."""
    inner = [name for name in inner if name in joints]
    if not inner or top not in before or bottom not in before:
        return
    a, b = before[top], before[bottom]
    line = [b[i] - a[i] for i in range(3)]
    length = sum(v * v for v in line)
    for index, name in enumerate(inner):
        share = (sum((before[name][i] - a[i]) * line[i] for i in range(3)) / length if length > 1e-12
                 else (index + 1) / (len(inner) + 1))
        share = min(1.0, max(0.0, share))
        joints[name] = [before[name][i] + (joints[top][i] - a[i]) * (1 - share) + (joints[bottom][i] - b[i]) * share
                        for i in range(3)]


def place(landmarks: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    """The landmark file a rig is built from, with the placed joints in it."""
    result = copy.deepcopy(landmarks)
    joints: dict[str, list[float]] = result["joints"]
    height = float(result["height_m"])
    unknown = sorted(name for name in request["moved"] if name not in joints)
    if unknown:
        raise PlacedJointsRefused("This skeleton has no {0}.".format(words(unknown[0])))
    derived = copy.deepcopy(joints)
    for name, value in request.get("base", {}).items():
        if name in result["bones"]:
            joints[name] = _point(name, value)
    # An end is no bone, so the rig being corrected cannot name it: it stays as far from its joint as it was derived.
    for lead, end in (("{0}_{1}".format(a, side), "{0}_{1}".format(b, side)) for side in SIDES for a, b in (("ball", "toe_end"), ("hand", "hand_end"))):
        if lead in joints and end in joints and end not in result["bones"]:
            joints[end] = [derived[end][i] + joints[lead][i] - derived[lead][i] for i in range(3)]
    before = copy.deepcopy(joints)
    floor = float(joints["root"][2])
    middle = float(result.get("midline_x", 0.0))
    moved = {}
    for name, value in request["moved"].items():
        point = _point(name, value)
        if not (-0.02 * height <= point[2] - floor <= 1.02 * height) or abs(point[0] - middle) > height or abs(point[1]) > height:
            raise PlacedJointsRefused("The {0} was placed outside the character.".format(words(name)))
        joints[name] = point
        moved[name] = {"from": [round(v, 5) for v in before[name]], "to": [round(v, 5) for v in point],
                       "moved_cm": round(math.dist(before[name], point) * 100, 2)}

    # The back: a dragged neck is a joint of its own, so the chest and the head are its neighbours.
    _between(before, joints, "pelvis", "spine_05", ["spine_01", "spine_02", "spine_03", "spine_04"])
    _between(before, joints, "neck_01", "head", ["neck_02"])
    for side in SIDES:
        for top, bottom in (("upperarm", "lowerarm"), ("lowerarm", "hand"), ("thigh", "calf"), ("calf", "foot")):
            _between(before, joints, "{0}_{1}".format(top, side), "{0}_{1}".format(bottom, side),
                     ["{0}_twist_0{1}_{2}".format(top, n, side) for n in (1, 2)])

        def carry(lead: str, followers: list[str]) -> None:
            shift = [joints[lead][i] - before[lead][i] for i in range(3)]
            for name in followers:
                if name in joints:
                    joints[name] = [before[name][i] + shift[i] for i in range(3)]

        fingers = ["{0}_{1}_{2}".format(digit, part, side) for digit in DIGITS for part in ("metacarpal", "01", "02", "03")]
        carry("hand_" + side, fingers + ["hand_end_" + side])
        carry("ball_" + side, ["toe_end_" + side])
        for digit in DIGITS:
            second, third, tip = ("{0}_{1}_{2}".format(digit, part, side) for part in ("02", "03", "tip"))
            if second in joints and third in joints:
                joints[tip] = [2 * joints[third][i] - joints[second][i] for i in range(3)]
        for helper, lead in (("ik_foot_", "foot_"), ("ik_hand_", "hand_")):
            joints[helper + side] = list(joints[lead + side])
            joints[helper + side + "_end"] = [joints[lead + side][0], joints[lead + side][1], joints[lead + side][2] + 0.05 * height]
    joints["ik_hand_gun"] = list(joints["hand_r"])
    joints["ik_hand_gun_end"] = [joints["hand_r"][0], joints["hand_r"][1], joints["hand_r"][2] + 0.05 * height]

    for side in SIDES:
        for above, below in (("thigh", "calf"), ("calf", "foot")):
            a, b = "{0}_{1}".format(above, side), "{0}_{1}".format(below, side)
            if joints[a][2] <= joints[b][2]:
                raise PlacedJointsRefused("The {0} is not above the {1}.".format(words(a), words(b)))
    for name, bone in result["bones"].items():
        if math.dist(joints[bone["head"]], joints[bone["tail"]]) < 0.002 * height:
            raise PlacedJointsRefused("The {0} is on top of the joint next to it.".format(words(name)))

    result["placed_joints"] = {"schema": SCHEMA, "base": "supplied" if request.get("base") else "derived", "moved": moved}
    result["review_status"] = REVIEW_STATUS
    result["notes"] = list(result.get("notes", [])) + ["{0} placed by hand, {1:.1f} cm from where it was".format(
        words(name), entry["moved_cm"]) for name, entry in moved.items()]
    return result


def main(argv: list[str] | None = None) -> int:
    landmarks_path, request_path, mesh_path, output = (Path(value).resolve() for value in (argv or sys.argv[1:])[:4])
    try:
        if output.exists():
            raise PlacedJointsRefused("Refusing to overwrite landmark evidence: {0}".format(output))
        landmarks = json.loads(landmarks_path.read_text(encoding="utf-8-sig"))
        mesh = sha256(mesh_path)
        if landmarks.get("payload_fbx_sha256") != mesh:
            raise PlacedJointsRefused("The landmarks belong to a different mesh.")
        placed = place(landmarks, read_request(request_path, mesh))
        placed["placed_joints"]["request_sha256"] = sha256(request_path)
        placed["placed_joints"]["corrected_landmarks_sha256"] = sha256(landmarks_path)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(placed, indent=2) + "\n", encoding="utf-8")
    except PlacedJointsRefused as problem:
        print(str(problem))
        return 1
    print("[PLACED JOINTS] {0} moved={1}".format(output, ",".join(placed["placed_joints"]["moved"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
