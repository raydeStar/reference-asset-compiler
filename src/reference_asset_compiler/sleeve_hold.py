"""Give the side of a sleeved coat back to the torso, in plain numpy (no Blender or engine), so it can be tested on its
own. Used by scripts/blender/game_review_bind.py (bind.sleeve_hold_cm).

An arm hanging beside a coat lies against it, and heat weights solved there give the coat's side the upper arm: Ennix's
was 20-80% upper arm from the armpit to the belt, and with his arms out it fanned from cuff to waist like a bat's wing
(the artist, 2026-12-22). Sleeve and side touch in space but not along the cloth, so each point below the shoulder goes
to what it reaches first along the surface: the outer sleeve, or the chest and back. The side gives its arm weight to
its own torso bones, the sleeve keeps the arm's, and the join is evened out over a band of cloth round the armpit.

Which way the cloth faces was tried first and tore the rolled cuffs, whose folds face the bone; cutting the triangles
that joined sleeve and side left holes in the armpit."""
from __future__ import annotations

import heapq
import re

import numpy as np

ARM = re.compile(r"^(upperarm|lowerarm|hand|thumb|index|middle|ring|pinky)(_.*)?_([lr])$")
MOVED = 1e-4


def _smooth(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _links(edges, lengths, use):
    out = {}
    for (a, b), length in zip(edges.tolist(), lengths.tolist()):
        if use[a] and use[b]:
            out.setdefault(a, []).append((b, length))
            out.setdefault(b, []).append((a, length))
    return out


def _main_patches(seeds, links, share=0.1):
    """The seeds without their stray patches: a fingertip of cloth that took the arm's weight is not a sleeve."""
    left, parts = set(np.nonzero(seeds)[0].tolist()), []
    while left:
        stack = [left.pop()]
        part = list(stack)
        while stack:
            for j, _ in links.get(stack.pop(), ()):
                if j in left:
                    left.discard(j)
                    stack.append(j)
                    part.append(j)
        parts.append(part)
    kept = np.zeros(len(seeds), bool)
    largest = max(map(len, parts), default=0)
    for part in parts:
        if len(part) >= share * largest:
            kept[part] = True
    return kept


def _along_the_cloth(seeds, links):
    """Each point's distance along the surface to the nearest seed (inf where none is joined to it)."""
    far = np.full(len(seeds), np.inf)
    far[seeds] = 0.0
    queue = [(0.0, i) for i in np.nonzero(seeds)[0].tolist()]
    while queue:
        d, i = heapq.heappop(queue)
        if d > far[i]:
            continue
        for j, step in links.get(i, ()):
            if d + step < far[j]:
                far[j] = d + step
                heapq.heappush(queue, (d + step, j))
    return far


def _filled(share, total, near, wanted, points):
    """A bone share for the wanted points that have next to none of their own: the mean of eight near ones that do."""
    lack = total < 0.05
    share[~lack] /= total[~lack, None]
    donors = np.nonzero(~lack & near)[0]
    if len(donors):
        for i in np.nonzero(lack & wanted)[0]:
            d = np.linalg.norm(points[donors] - points[i], axis=1)
            pick = np.argsort(d)[:8]
            w = 1.0 / (d[pick] + 0.004)
            share[i] = (share[donors[pick]] * w[:, None]).sum(axis=0) / w.sum()
    return share


def hold(points, edges, weights, bones, joints, band_m, sides="lr", max_influences=8):
    """points (n, 3) in metres, the bind pose, seams welded; edges (e, 2) between them, ink outlines left out; weights
    (n, b); bones: the b names; joints: {'upperarm_l': xyz, 'lowerarm_l': xyz, ..._r}; band_m: how much cloth round the
    armpit shares the bend. sides: the arms to do.

    Returns (new weights, report). Points it does not change keep exactly what they had."""
    points, edges = np.asarray(points, float), np.asarray(edges, np.int64).reshape(-1, 2)
    before = np.asarray(weights, float)
    after, count = before.copy(), len(points)
    lengths = np.linalg.norm(points[edges[:, 0]] - points[edges[:, 1]], axis=1)
    report = {"band_cm": round(band_m * 100, 2)}
    middle = (np.asarray(joints["upperarm_l"], float) + np.asarray(joints["upperarm_r"], float)) / 2
    changed = np.zeros(count, bool)
    for side in sides:
        arm = [i for i, name in enumerate(bones) if (m := ARM.match(name)) and m.group(3) == side]
        torso_bones = [i for i in range(len(bones)) if i not in set(arm)]
        S, E = np.asarray(joints[f"upperarm_{side}"], float), np.asarray(joints[f"lowerarm_{side}"], float)
        length = float(np.linalg.norm(E - S))
        axis, out = (E - S) / length, S - middle
        out = out / np.linalg.norm(out)
        rel = points - S
        t = rel @ axis / length                                     # 0 at the shoulder, 1 at the elbow
        radial = rel - np.outer(t * length, axis)
        total = after.sum(axis=1)
        whole = after / np.maximum(total, 1e-12)[:, None]
        share = whole[:, arm].sum(axis=1)
        reach = 1.5 * length
        local = (np.linalg.norm(rel, axis=1) < reach) & ((points - middle) @ out > -0.02) & (total > 1e-6)
        links = _links(edges, lengths, local)
        sleeve_seed = local & (share > 0.97) & (t > 0.3) & (radial @ out > 0) \
            & (np.linalg.norm(radial, axis=1) < 0.47 * length)
        torso_seed = local & (share < 0.03) & (t < 1.1)
        if not sleeve_seed.any() or not torso_seed.any():
            report[side] = {"skipped": "no clear outer sleeve or no clear torso beside the arm"}
            continue
        to_sleeve = _along_the_cloth(_main_patches(sleeve_seed, links), links)
        to_torso = _along_the_cloth(_main_patches(torso_seed, links), links)
        zone = local & (share > 0.002) & (t > 0.15) & (np.isfinite(to_sleeve) | np.isfinite(to_torso))
        torso, sleeve = zone & (to_torso < to_sleeve), zone & (to_sleeve <= to_torso)
        # round the shoulder's cap the bind's own blend stays; from there to 40% of the arm it gives way
        settled = _smooth((t - 0.15) / 0.25)
        new = share.copy()
        new[torso] = share[torso] * (1 - settled[torso])
        new[sleeve] = np.maximum(share[sleeve], share[sleeve] * (1 - settled[sleeve]) + settled[sleeve])
        a, b = edges[:, 0], edges[:, 1]
        join = (torso[a] & sleeve[b]) | (torso[b] & sleeve[a])
        passes = 0
        if join.any():
            seam = np.zeros(count, bool)
            seam[edges[join].ravel()] = True
            free = (_along_the_cloth(seam, links) < band_m) & (t > -0.17)
            inside = local[a] & local[b]
            ea, eb, stiff = a[inside], b[inside], 1.0 / np.maximum(lengths[inside], 5e-4)
            degree = np.bincount(ea, stiff, count) + np.bincount(eb, stiff, count) + 1e-12
            step = max(float(np.median(lengths[inside & free[a]])), 1e-3) if (inside & free[a]).any() else band_m
            passes = min(int((band_m / step) ** 2) + 1, 400)
            for _ in range(passes):
                mean = (np.bincount(ea, stiff * new[eb], count) + np.bincount(eb, stiff * new[ea], count)) / degree
                new[free] = (new[free] + mean[free]) / 2
        touched = local & (np.abs(new - share) > MOVED)
        near = np.linalg.norm(rel, axis=1) < reach
        of_arm = _filled(whole[:, arm].copy(), share, near, touched, points)
        of_torso = _filled(whole[:, torso_bones].copy(), 1 - share, near, touched, points)
        q = np.nonzero(touched)[0]
        mixed = np.zeros((len(q), len(bones)))
        mixed[:, arm] = of_arm[q] * new[q, None]
        mixed[:, torso_bones] = of_torso[q] * (1 - new[q, None])
        if mixed.shape[1] > max_influences:
            drop = np.argsort(mixed, axis=1)[:, :-max_influences]
            np.put_along_axis(mixed, drop, 0.0, axis=1)
        mixed[mixed < 0.002] = 0.0
        after[q] = mixed / np.maximum(mixed.sum(axis=1, keepdims=True), 1e-12)
        changed[q] = True
        report[side] = {"side_points": int(torso.sum()), "arm_share_before": round(float(share[torso].mean()), 3)
                        if torso.any() else 0.0,
                        "arm_share_after": round(float(after[torso][:, arm].sum(axis=1).mean()), 3) if torso.any() else 0.0,
                        "points_changed": int(len(q)), "smoothing_passes": passes,
                        "join_height_m": [round(float(z), 3) for z in np.percentile(
                            points[edges[join]].mean(axis=1)[:, 2], [0, 50, 100])] if join.any() else None}
    report["points_changed"] = int(changed.sum())
    return after, report
