"""Finger joints traced from a hand's own shape, in plain numpy (no Blender), so it can be tested on its own.

Used by scripts/blender/fit_hand_landmarks.py when one template hand, turned and scaled, cannot be brought inside the
mesh's. Ennix's thumb is shorter and his fingers straighter than Manny's (2026-12-21), and no single turn and scale put
more than 14 of his 24 joints inside. Here each digit is found as a branch of the hand and its joints are set along the
branch's middle, so length, spread and curl come from the mesh."""
from __future__ import annotations

import heapq

import numpy as np

DIGITS = ("thumb", "index", "middle", "ring", "pinky")
KNUCKLE_BEHIND_WEB = 0.2
"""A knuckle lies inside the palm, this share of the finger's free length behind the web."""
MIDDLE_JOINT, END_JOINT, TIP = 0.45, 0.73, 0.95
"""Where the second and third joints and the tip, just inside the skin, lie from the knuckle to the end."""


def walk_from(points: np.ndarray, pairs: np.ndarray, start: np.ndarray) -> np.ndarray:
    """Distance along the mesh's edges from the nearest of the start points."""
    around: list[list[tuple[int, float]]] = [[] for _ in range(len(points))]
    for a, b in np.asarray(pairs).tolist():
        d = float(np.linalg.norm(points[a] - points[b]))
        around[a].append((b, d))
        around[b].append((a, d))
    far = np.full(len(points), np.inf)
    far[start] = 0.0
    queue = [(0.0, int(i)) for i in start]
    heapq.heapify(queue)
    while queue:
        d, i = heapq.heappop(queue)
        if d > far[i]:
            continue
        for j, step in around[i]:
            if d + step < far[j]:
                far[j] = d + step
                heapq.heappush(queue, (d + step, j))
    return far


def branches(far: np.ndarray, pairs: np.ndarray, least: float) -> list[dict]:
    """The hand's branches: from each far end inward until it meets another branch at least `least` long.

    Returns tip (point), web (the distance where it meets the other) and members (its points beyond the web)."""
    around: list[list[int]] = [[] for _ in range(len(far))]
    for a, b in np.asarray(pairs).tolist():
        around[a].append(b)
        around[b].append(a)
    home: dict[int, int] = {}
    group: dict[int, dict] = {}
    found: list[dict] = []

    def close(g: dict, level: float) -> None:
        if not g["closed"]:
            g["closed"] = True
            found.append({"tip": g["tip"], "web": level, "members": np.array(sorted(g["members"]))})
    for i in np.argsort(-far, kind="stable").tolist():
        if not np.isfinite(far[i]):
            continue
        met = sorted({home[j] for j in around[i] if j in home}, key=lambda t: -far[t])
        if not met:
            home[i] = i
            group[i] = {"tip": i, "members": [i], "closed": False}
            continue
        long = [t for t in met if group[t]["closed"] or far[t] - far[i] >= least]
        if len(long) > 1:
            for t in long:
                close(group[t], float(far[i]))
        keep = group[met[0]]
        for t in met[1:]:
            keep["closed"] = keep["closed"] or group[t]["closed"]
            for j in group[t]["members"]:
                home[j] = met[0]
            keep["members"] += group[t]["members"]
            del group[t]
        home[i] = met[0]
        keep["members"].append(i)
    return found


def middle_line(points: np.ndarray, far: np.ndarray, branch: dict, slices: int = 8) -> np.ndarray:
    """The branch's middle from its web to its tip: the centre of each slice.

    Taken from the tip inward, leaving out points much farther from the finger's line than its own skin: beside the web
    a slice can take in a strip of palm, which pulled the knuckle toward it."""
    p, d = points[branch["members"]], far[branch["members"]]
    top, web = float(far[branch["tip"]]), branch["web"]
    line, widths = [points[branch["tip"]]], []
    for level in np.linspace(web, top, slices + 1)[-2::-1]:
        band = p[np.abs(d - level) <= 0.75 * (top - web) / slices]
        if len(line) > 2 and len(band):
            axis = line[-1] - line[max(-4, -len(line))]
            axis = axis / max(float(np.linalg.norm(axis)), 1e-9)
            away = band - line[-1]
            away = np.linalg.norm(away - np.outer(away @ axis, axis), axis=1)
            band = band[away <= 1.8 * float(np.median(widths))]
        if len(band) >= 3:
            middle = centre(band)
            widths.append(float(np.linalg.norm(band - middle, axis=1).max()))
            line.append(middle)
    return np.array(line[::-1])


def centre(band: np.ndarray) -> np.ndarray:
    """The middle of a ring of points, however unevenly they are spaced round it: the centre of the smallest ball
    round them (each step moves toward the farthest one)."""
    at = band.mean(axis=0)
    for k in range(200):
        at = at + (band[int(np.argmax(((band - at) ** 2).sum(axis=1)))] - at) / (k + 2)
    return at


def along_line(line: np.ndarray, share: float) -> np.ndarray:
    """The point at this share of a line's length."""
    steps = np.linalg.norm(np.diff(line, axis=0), axis=1)
    at = np.r_[0.0, np.cumsum(steps)]
    return np.array([np.interp(share * at[-1], at, line[:, k]) for k in range(3)])


def trace(points: np.ndarray, pairs: np.ndarray, wrist: np.ndarray, start: np.ndarray) -> dict[str, list[np.ndarray]] | None:
    """The three joints and the tip of each digit, or None when the hand does not show five.

    points: (n, 3) the hand's surface. pairs: its edges. wrist: the wrist joint. start: the points at the wrist."""
    far = walk_from(points, pairs, start)
    reach = float(far[np.isfinite(far)].max())
    found = branches(far, pairs, 0.12 * reach)
    if len(found) != 5:
        return None
    # the thumb leaves the hand nearest the wrist; the rest follow in order from its side
    found.sort(key=lambda b: b["web"])
    thumb, fingers = found[0], found[1:]
    lines = [middle_line(points, far, b) for b in (thumb, *fingers)]
    # (across the fingers only: their lengths and webs differ along them)
    base = np.array([line[: len(line) // 2 + 1].mean(axis=0) for line in lines[1:]])
    ahead = np.mean([line[-1] - line[0] for line in lines[1:]], axis=0)
    ahead = ahead / np.linalg.norm(ahead)
    flat = base - base.mean(axis=0)
    flat = flat - np.outer(flat @ ahead, ahead)
    _, _, axes = np.linalg.svd(flat, full_matrices=False)
    row = axes[0] if (lines[0].mean(axis=0) - base.mean(axis=0)) @ axes[0] < 0 else -axes[0]
    order = np.argsort(base @ row)
    out: dict[str, list[np.ndarray]] = {}
    line = lines[0]
    root = 0.5 * line[0] + 0.5 * wrist
    out["thumb"] = [root, line[0] + 0.2 * (root - line[0]), along_line(line, 0.41), along_line(line, TIP)]
    for name, k in zip(DIGITS[1:], order.tolist(), strict=True):
        line = lines[1 + k]
        free = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
        back = line[0] - line[min(2, len(line) - 1)]
        back = back / max(float(np.linalg.norm(back)), 1e-9)
        home = wrist - line[0]
        back = back + home / max(float(np.linalg.norm(home)), 1e-9)      # half on along the finger, half to the wrist
        whole = np.vstack([line[0] + KNUCKLE_BEHIND_WEB * free * back / np.linalg.norm(back), line])
        out[name] = [whole[0], along_line(whole, MIDDLE_JOINT), along_line(whole, END_JOINT),
                     along_line(whole, TIP)]
    return out
