"""Where the game must hold a character so its hands meet walls and ledges, worked out from its own climbing poses.

The traversal clips were authored round a wall and a lip at fixed places, and the climbing component's settings are
those places: feet 207 cm under the lip, the body 82 cm off a ledge's face and 62 off a wall. The clips copy joint
angles, so another body's knuckles end elsewhere. The settings here put its knuckles where the clips' own contact is,
whoever the game's hero is at the time: Ennix was once matched against a hero whose own knuckles hung 6 cm under the
lip. Checked against the numbers found by hand in the game: Remora V25 195.2 / 75.6 / 55.9 (195 / 75.5 / 56.5) and
V24 190.9 / 75.9 / 55.9 (191 / 76 / 55.5).

Plain Python (no Unreal), so it can be tested on its own. Lengths are centimetres in the character's own frame: up
from the feet and forward from the capsule's axis."""
from __future__ import annotations

KNUCKLE_UNDER_LIP = 0.3
"""How far under the lip the first finger joints rest in the hang the clips were tuned on."""
KNUCKLE_OFF_LEDGE = 9.35
KNUCKLE_OFF_WALL = 5.6
KNEE_CLEAR = 3.5
"""Least room between a knee joint and the face, about half a knee's thickness: Remora V25's, passed in the game."""


def fit(hang: dict[str, tuple[float, float]], climb: dict[str, tuple[float, float]],
        limits: dict[str, tuple[float, float]]) -> dict:
    """hang and climb: (forward, up) of middle_01_l/r and calf_l/r, averaged over the idle clips.

    Returns the component settings and hands_forward: how far the climbing clips' hands must reach further forward,
    where long thighs and short arms would otherwise put the knees through the wall (Remora V26: 9 cm)."""
    def hands(pose, axis):
        return (pose["middle_01_l"][axis] + pose["middle_01_r"][axis]) / 2

    def knee(pose):
        return max(pose["calf_l"][0], pose["calf_r"][0]) + KNEE_CLEAR
    from_hands = hands(climb, 0) + KNUCKLE_OFF_WALL
    wanted = {"hang_feet_below_lip": hands(hang, 1) + KNUCKLE_UNDER_LIP,
              "hang_distance": max(hands(hang, 0) + KNUCKLE_OFF_LEDGE, knee(hang)),
              "wall_distance": max(from_hands, knee(climb))}
    settings = {k: round(min(max(v, limits[k][0]), limits[k][1]), 1) for k, v in wanted.items()}
    forward = settings["wall_distance"] - from_hands
    return {"settings": settings, "hands_forward_cm": round(forward, 1) if forward > 1.0 else 0.0,
            "held_to_limits": sorted(k for k, v in wanted.items() if abs(settings[k] - v) > 0.06)}
