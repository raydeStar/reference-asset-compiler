"""A character's own joints, from the points found in its drawing (scripts/drawn_character/measure.py, points.json).

A game skeleton's joints are normally placed at a grown person's shares of the height. A goblin whose head is a third of
him then gets his shoulders at eye level. The drawing knows better: the pose finder saw his shoulders, elbows, wrists,
knees and ankles. Here they become metres in the model's own frame, and the joints no finder sees (the spine, the neck,
the collarbones) keep a person's order and spacing between the ones it did see. Numpy only, so it is tested without Blender.
"""
import json

import numpy as np

SCHEMA = "reference-asset-compiler.drawn-character-points.v1"
CHIN = .868                 # of a person's height; the skull's joint sits just above it
SIDES = {"l": "l_", "r": "r_"}
FINGERS = {"thumb": 1, "index": 5, "middle": 9, "ring": 13, "pinky": 17}        # first of four in the drawing's 21 hand points


def read(path):
    """Metres, x to the character's left, z up from the floor: {joint_side: (x, z)}, and the chin's height."""
    with open(path, encoding="utf-8-sig") as f:
        points = json.load(f)
    if points.get("schema") != SCHEMA:
        raise RuntimeError("{0} is not a drawn character's points.json".format(path))
    size, middle, floor = points["px_per_m"], points["centre_x"], points["floor_y"]

    def at(p):
        return np.array([(p[0] - middle) / size, (floor - p[1]) / size])
    out = {"{0}_{1}".format(joint, side): at(points["body"][mark + joint])
           for joint in ("shoulder", "elbow", "wrist", "knee", "ankle") for side, mark in SIDES.items()}
    # Both sides at one height, for a character drawn standing straight: the finder is a few pixels out either way.
    for joint in ("shoulder", "knee", "ankle"):
        level = (out[joint + "_l"][1] + out[joint + "_r"][1]) / 2
        out[joint + "_l"][1] = out[joint + "_r"][1] = level
    for side, hand in (points.get("hands") or {}).items():
        if len(hand) == 21:
            out["fingers_" + side] = {f: [at(p) for p in hand[k:k + 4]] for f, k in FINGERS.items()}
    out["chin"] = float(at(points["face"][8])[1])
    return out


def own_heights(template, hip, shoulder, chin, top):
    """Turns a person's share of the height into this character's height above the floor: the hips, shoulders, chin and
    crown fall where they are on the character, and everything between keeps its place between them."""
    shares = [0., float(template["thigh_l"][2]), float(template["upperarm_l"][2]), CHIN, 1.]
    heights = [0., hip, shoulder, chin, top]
    if any(b <= a for a, b in zip(heights, heights[1:])):
        raise RuntimeError("The drawing's points are out of order from floor to crown: "
                           + ", ".join("{0:.2f}".format(h) for h in heights))
    return lambda share: float(np.interp(share, shares, heights))


def depth(cast, x, z, reach):
    """The middle of the body front to back at (x, z): where a line from the front and one from the back first meet it."""
    front = cast(np.array([x, -reach, z]), np.array([0., 1., 0.]), 2 * reach)
    back = cast(np.array([x, reach, z]), np.array([0., -1., 0.]), 2 * reach)
    return None if front is None or back is None else float(front[0][1] + back[0][1]) / 2


def level_toe(ankle, toe, person_ankle, person_toe):
    """Where the toe would be if the foot sloped as a person's does, with this character's own heading and reach."""
    ankle, away, person = np.asarray(ankle, float), np.subtract(toe, ankle), np.subtract(person_toe, person_ankle)
    slope = person[2] / np.linalg.norm(person[:2])
    return ankle + np.array([away[0], away[1], slope * np.linalg.norm(away[:2])])


def fingers(cast, drawn, side, wrist, floor, reach):
    """The finger joints where the drawing shows them, halfway through each finger; None when the model's hand is not
    there (a hand drawn from its edge, or hidden). {name without its side: point}, tips as `<finger>_tip`."""
    out, missed = {}, 0
    for finger, spots in (drawn.get("fingers_" + side) or {}).items():
        y = wrist[1]
        for part, (x, z) in zip(("01", "02", "03", "tip"), spots):
            hit = depth(cast, x, floor + z, reach)
            missed += hit is None and part != "tip"
            y = y if hit is None else hit
            out["{0}_{1}".format(finger, part)] = np.array([x, y, floor + z])
    return out if out and missed <= 2 else None


def fingertip(points, wrist, elbow):
    """The point furthest on from the wrist, the way the forearm goes, among what lies within reach of a hand."""
    way = wrist - elbow
    fore = float(np.linalg.norm(way))
    rel = points - wrist
    along, away = rel @ (way / fore), np.linalg.norm(rel, axis=1)
    hand = points[(along > 0) & (away < 1.6 * fore) & (away < 2.2 * np.maximum(along, .25 * fore))]
    if len(hand) < 20:
        return None
    return hand[np.argmax((hand - wrist) @ way)]
