"""Fit a forward in-place sprint from the licensed UAL cycle. All distances are centimetres."""

import copy
import math

import numpy as np
from scipy.spatial.transform import Rotation, Slerp

from .animation_motion import (
    _aim,
    matrices,
    sample_clip,
    transforms,
    validate_packet,
    validate_skeleton,
    world_matrices,
)

SPRINT = "MF_Unarmed_Sprint_Fwd"


def _smooth(values, locked=(), strength=3.0):
    """Minimise cyclic second differences with hard constraints at planted samples."""
    eye = np.eye(len(values) - 1)
    d2 = np.roll(eye, 1, 0) + np.roll(eye, -1, 0) - 2 * eye
    system = eye + strength * (d2.T @ d2)
    system[list(locked)] = eye[list(locked)]
    smoothed = np.linalg.solve(system, values[:-1].reshape(len(eye), -1)).reshape(values[:-1].shape)
    return np.concatenate([smoothed, smoothed[:1]])


def _chain(world, parents, side, target, rotation, rest, pole):
    """Reach with two rigid links, preserving the knee plane even at full extension."""
    hip, knee, foot, ball = side
    a, b, c = world[[hip, knee, foot], :3, 3]
    upper, lower = np.linalg.norm(b - a), np.linalg.norm(c - b)
    vector = target - a
    distance = np.linalg.norm(vector)
    if distance < abs(upper - lower) + 0.01:
        raise ValueError("Foot target folded the knee past its limit")
    axis = vector / distance
    distance = min(distance, upper + lower - 0.3)
    target = a + distance * axis
    pole = pole - axis * (pole @ axis)
    # A straight source knee can choose either bend. Bias the pole toward the front.
    pole += 6 * (np.array([0.0, 1.0, 0.0]) - axis * axis[1])
    if np.linalg.norm(pole) < 1e-5:
        raise ValueError("No usable knee pole")
    along = (upper**2 - lower**2 + distance**2) / (2 * distance)
    bend = a + along * axis + math.sqrt(max(0, upper**2 - along**2)) * pole / np.linalg.norm(pole)
    result = world.copy()
    result[hip, :3, :3] = _aim(world[hip, :3, :3], b - a, bend - a)
    result[knee, :3, :3] = _aim(world[knee, :3, :3], c - b, target - bend)
    result[knee, :3, 3] = bend
    result[foot, :3, :3] = rotation
    result[foot, :3, 3] = target
    result[ball] = result[foot] @ rest[ball]
    return {i: np.linalg.inv(result[parents[i]]) @ result[i] for i in side}


def _soles(boots, names, rest_world, side):
    """Precompute weighted bind points once. Use the same vertices before and after the fit."""
    remap = np.array([names.index(n) for n in boots["bones"]])
    data = []
    for mesh in boots["meshes"]:
        ids = mesh["sides"][side]
        if not ids:
            continue
        joints = remap[np.asarray(mesh["indices"])[ids]]
        w = np.asarray(mesh["weights"])[ids]
        xyz = np.asarray(mesh["points_cm"])[ids]
        keep = xyz[:, 2] <= xyz[:, 2].min() + 6.0
        if not keep.any():
            continue
        data.append((joints[keep], w[keep], xyz[keep]))
    if not data:
        raise ValueError("Missing boot samples on " + side)
    meshes = []
    inv = np.linalg.inv(rest_world)
    for joints, w, xyz in data:
        points = []
        if not np.allclose(w.sum(1), 1, atol=0.001):
            raise ValueError("Unnormalised boot weights")
        for bone in np.unique(joints):
            weight = (w * (joints == bone)).sum(1)
            if not weight.any():
                continue
            local = np.c_[xyz, np.ones(len(xyz))] @ inv[bone].T
            points.append((bone, local * weight[:, None]))
        meshes.append(points)

    def evaluate(world):
        return np.concatenate(
            [sum(world[:, bone, :3] @ local.T for bone, local in group) for group in meshes], axis=2
        ).transpose(0, 2, 1)

    return evaluate


def _metrics(world, soles, frames, speed, fps, ball):
    points = soles(world)
    floor = points[:, :, 2].min(axis=1)
    near = np.argmin(np.mean(points[frames, :, 2], axis=0))
    travel = points[frames, near, :2].copy()
    travel[:, 1] += frames * speed / fps
    return dict(
        hold_frames=frames.tolist(),
        minimum_cm=float(floor.min()),
        support_error_cm=float(np.max(np.abs(floor[frames]))),
        slip_cm=float(np.max(np.linalg.norm(travel - travel[0], axis=1))),
        marker_min_cm=float(world[:, ball, 2, 3].min()),
        vertices=points.shape[1],
    )


def fit_sprint(packet, skeleton, boots, spec):
    """Retain upper-body performance. Fit the feet to a measured floor and a declared travel speed."""
    validate_packet(packet)
    validate_skeleton(skeleton, packet["bones"])
    names, parents = skeleton["bones"], skeleton["parents"]
    clip = packet["clips"][SPRINT]
    if (
        names != packet["bones"]
        or set(names) != set(boots["bones"])
        or not clip["loop"]
        or clip["root_motion"]
        or clip.get("timing")
        or clip.get("transition")
        or "root" in clip["tracks"]
        or clip["fps"] != 60
        or skeleton["source_sha256"] != packet["provenance"]["character_blend_sha256"]
    ):
        raise ValueError(
            "Expected the inspected 60 Hz native in-place sprint, without a root track or events"
        )
    speed, count, width = spec["speed_cm_s"], spec["cycle_frames"], spec["width_cm"]
    fps = clip["fps"]
    source = world_matrices(clip, skeleton)
    rest = matrices([skeleton["rest_local"][b] for b in names])
    bind = rest.copy()
    for i, parent in enumerate(parents):
        bind[i] = (
            bind[parent] if parent >= 0 else matrices(skeleton["armature_transform"])
        ) @ rest[i]
    new = copy.deepcopy(clip)
    new.update(
        tracks=sample_clip(clip, np.linspace(0, clip["length"], count + 1)),
        length=count / fps,
        frames=count + 1,
        speed_cm_s=speed,
        contacts_s={},
    )
    before, after = {}, {}
    original = world_matrices(new, skeleton)
    for side, sign in [("l", 1), ("r", -1)]:
        leg = [names.index(n + "_" + side) for n in ("thigh", "calf", "foot", "ball")]
        if [parents[i] for i in leg[1:]] != leg[:-1]:
            raise ValueError("Expected direct thigh/calf/foot/ball hierarchy")
        hip, knee, foot, ball = leg
        soles = _soles(boots, names, bind, side)
        phase = spec["support_phase"][side]
        center = round(phase * count)
        new["contacts_s"][side] = center / fps
        support = np.arange(center - 2, center + 3)
        before[side] = _metrics(
            source,
            soles,
            np.arange(
                round(phase * (clip["frames"] - 1)) - 2, round(phase * (clip["frames"] - 1)) + 3
            ),
            speed,
            fps,
            ball,
        )
        targets, rotations = [], []
        for i, pose in enumerate(original):
            delta = (i - center + count // 2) % count - count // 2
            t = np.clip((abs(delta) - 2) / 5.0, 0.0, 1.0)
            swing = t * t * (3 - 2 * t)
            tilt = np.clip(10.0 + 3 * delta, 5.0, 29.0)
            flat = Rotation.from_euler("zx", [sign * 4.0, -tilt], degrees=True).as_matrix()
            contact = flat @ bind[foot, :3, :3]
            rotation = Slerp([0.0, 1.0], Rotation.from_matrix([contact, pose[foot, :3, :3]]))(
                swing
            ).as_matrix()
            # Keep a fixed material point under the forefoot as the heel rolls up.
            pivot = np.array([sign * width / 2.0, 15.0 - speed * delta / fps, 0.0])
            planted = pivot - flat @ np.array([0.0, 16.0, -5.0])
            free = pose[foot, :3, 3].copy()
            free[0] = sign * width / 2.0 + 0.36 * (free[0] - sign * 24.0)
            free[1] *= speed * count / (clip["speed_cm_s"] * (clip["frames"] - 1))
            free[2] += 4.0
            targets.append((1 - swing) * planted + swing * free)
            rotations.append(rotation)
        targets = _smooth(np.asarray(targets), support, 5.0)
        pole = _smooth(original[:, knee, :3, 3] - original[:, hip, :3, 3], strength=8.0)
        rotations = Rotation.from_matrix(_smooth(np.asarray(rotations), support)).as_matrix()
        for iteration in range(5):
            for i, pose in enumerate(original):
                local = _chain(pose, parents, leg, targets[i], rotations[i], rest, pole[i])
                for idx, mat in local.items():
                    new["tracks"][names[idx]][i] = transforms(mat).tolist()
            world = world_matrices(new, skeleton)
            if iteration == 4:
                break
            points = soles(world)
            floor = points[:, :, 2].min(axis=1)
            pivot_idx = np.argmin(np.mean(points[support, :, 2], axis=0))
            delta = (np.arange(count + 1) - center + count // 2) % count - count // 2
            drift = points[:, pivot_idx, :2] - points[center, pivot_idx, :2]
            drift[:, 1] += speed * delta / fps
            correction = np.zeros_like(targets)
            correction[support, :2] = -drift[support]
            correction[support, 2] = (
                0.24 - floor[support]
            )  # Centre the subframe dip around the floor.
            targets += _smooth(correction, support)
            targets[:, 2] += np.maximum(
                0.0, np.clip(np.abs(delta) - 2, 0, 3) - floor - correction[:, 2]
            )
        after[side] = _metrics(world, soles, support, speed, fps, ball)
        ik = "ik_foot_" + side
        if ik in names:
            parent = parents[names.index(ik)]
            if parent < 0:
                raise ValueError("Unexpected foot IK parent")
            new["tracks"][ik] = transforms(
                np.linalg.inv(world[:, parent]) @ world[:, foot]
            ).tolist()
    for track in new["tracks"].values():
        track[-1] = track[0].copy()
    result = copy.deepcopy(packet)
    result["clips"] = {SPRINT: new}
    result["provenance"]["sprint_fit"] = spec
    return validate_packet(result), dict(before=before, after=after)


def sprint_spec(request):
    """Small declarative interface. Keep travel speed, contact timing and gates with the rig."""
    if type(request) is not dict or set(request) != {"action", "cycle_frames", "width_cm"}:
        raise ValueError("Expected only action, cycle_frames, width_cm")
    if request["action"] != "sprint":
        raise ValueError("Only the forward sprint is calibrated")
    frames, width = request["cycle_frames"], request["width_cm"]
    if type(frames) is not int or frames not in (30, 32, 34, 36):
        raise ValueError("Choose 30, 32, 34 or 36 frames")
    if type(width) is not int or not 16 <= width <= 26:
        raise ValueError("Choose an integer width of 16 through 26 cm")
    return dict(
        speed_cm_s=840, cycle_frames=frames, width_cm=width, support_phase=dict(l=0.15, r=0.65)
    )


def measure_sprint(packet, skeleton, boots, spec):
    """Check interpolation between planted keys, the swing and the cyclic seam independently."""
    validate_packet(packet)
    validate_skeleton(skeleton, packet["bones"])
    clip = packet["clips"][SPRINT]
    count = spec["cycle_frames"]
    if (
        clip["frames"] != count + 1
        or clip["fps"] != 60
        or clip["speed_cm_s"] != spec["speed_cm_s"]
        or not clip["loop"]
        or clip["root_motion"]
        or "root" in clip["tracks"]
        or any(track[0] != track[-1] for track in clip["tracks"].values())
    ):
        raise ValueError("Sprint timing, travel or loop closure changed")
    names = skeleton["bones"]
    bind = matrices([skeleton["rest_local"][b] for b in names])
    for i, parent in enumerate(skeleton["parents"]):
        bind[i] = (
            bind[parent] if parent >= 0 else matrices(skeleton["armature_transform"])
        ) @ bind[i]
    rate = 4
    sub = sample_clip(clip, np.arange(count * rate + 1) / (rate * 60))
    world = world_matrices(dict(tracks=sub), skeleton)
    report = {}
    for side in "lr":
        center = round(spec["support_phase"][side] * count)
        if abs(clip["contacts_s"][side] * 60 - center) > 1e-6:
            raise ValueError("Plant marker changed")
        hold = np.arange((center - 2) * rate, (center + 2) * rate + 1)
        soles = _soles(boots, names, bind, side)
        metrics = _metrics(
            world, soles, hold, spec["speed_cm_s"], 60 * rate, names.index("ball_" + side)
        )
        metrics["hold_frames"] = [center - 2, center + 2]
        for bone in ("calf", "foot", "ball"):
            positions = world[:-1:rate, names.index(bone + "_" + side), :3, 3]
            delta = np.roll(positions, -1, axis=0) + np.roll(positions, 1, axis=0) - 2 * positions
            metrics[bone + "_second_difference_cm"] = float(np.linalg.norm(delta, axis=1).max())
        report[side] = metrics
    return report


def sprint_failures(measurements):
    """Thresholds for this sprint at 60 Hz. Report each failure so the next attempt has a reason."""
    failures = []
    limits = dict(
        slip_cm=0.5,
        support_error_cm=0.5,
        calf_second_difference_cm=8.0,
        foot_second_difference_cm=7.0,
        ball_second_difference_cm=7.0,
    )
    for side in "lr":
        values = measurements[side]
        for field, limit in limits.items():
            if not math.isfinite(values[field]) or values[field] > limit:
                failures.append(f"{side} {field} exceeds {limit}")
        if not math.isfinite(values["minimum_cm"]) or values["minimum_cm"] < -0.5:
            failures.append(f"{side} sole penetrates the floor by over 0.5 cm")
    return failures
