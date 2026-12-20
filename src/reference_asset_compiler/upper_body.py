"""Repose unarmed locomotion cycles on the native rig, in cm with +Y forward."""

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial.transform import Rotation
from .animation_motion import world_matrices


def unit(a):
    norm = np.linalg.norm(a, axis=-1, keepdims=True)
    if not np.all(np.isfinite(norm) & (norm > 1e-6)):
        raise ValueError("Degenerate anatomical axis")
    return a / norm


def basis(direction, up):
    x = unit(direction)
    z = unit(np.cross(x, up))
    return np.stack([x, np.cross(z, x), z], axis=-1)


def rot(axis, degrees):
    return Rotation.from_rotvec(np.asarray(degrees)[..., None] * axis, degrees=True).as_matrix()


def swing(a, b):
    a, b = unit(a), unit(b)
    return Rotation.from_quat(
        np.concatenate([np.cross(a, b), 1 + (a * b).sum(axis=-1, keepdims=True)], axis=-1)
    ).as_matrix()


def periodic(x, delay=0.0, width=1.0):
    # The last pose duplicates key zero. It must not receive an extra vote.
    v = gaussian_filter1d(x[:-1], width, axis=0, mode="wrap")
    f = np.arange(len(x)) - delay
    lo = np.floor(f).astype(int)
    t = f - lo
    return v[lo % len(v)] * (1 - t) + v[(lo + 1) % len(v)] * t


def repose(clip, idle, skeleton, gait, *, lateral=False):
    """Compute only local rotation overrides. Keep the source timing, position and contacts."""
    if gait not in ("walk", "jog", "sprint") or clip["fps"] not in (30, 60) or clip["frames"] < 8:
        raise ValueError("Expected a sampled walk, jog or sprint cycle")
    names = skeleton["bones"]
    world = world_matrices(clip, skeleton)
    rest = world_matrices(idle, skeleton)[0]
    n = clip["frames"]
    if len(world) != n:
        raise ValueError("Inconsistent key count")

    def pos(name):
        return world[:, names.index(name), :3, 3]

    def neutral(name):
        return rest[names.index(name), :3, 3]

    def axes(name):
        return world[:, names.index(name), :3, :3]

    def ref(name):
        return rest[names.index(name), :3, :3]

    targets = {}

    def set_axis(name, value):
        targets[name] = value

    def delta(prefix):
        return pos(prefix + "_l") - pos(prefix + "_r")

    def wave(value):
        centered = periodic(value, width=0.028 * n)
        centered -= (centered.max() + centered.min()) / 2
        return centered / max(abs(centered).max(), 1.0)

    arm = wave((delta("hand") - delta("upperarm"))[:, 1])
    knee = wave((delta("thigh") - delta("calf"))[:, 1])
    effort = {"walk": 0.0, "jog": 0.55, "sprint": 1.0}[gait]
    stride = wave(arm if lateral else 0.60 * arm + 0.40 * knee)
    # Shoulder leads the elbow, which leads the hand. Use the recorded stride clock.
    fps = clip["fps"]
    shoulder = periodic(stride, -0.028 * fps, 0.5)
    hand = periodic(stride, 0.032 * fps, 0.5)
    pulse = wave(pos("pelvis")[:, 2])
    vertical = np.array([0.0, 0.0, 1.0])
    right_axis = np.array([1.0, 0.0, 0.0])
    forward = np.array([0.0, 1.0, 0.0])
    # Carry the head above the spine and preserve the live turn lead from the post-process.
    for joint, child, mix in [("neck_01", "neck_02", 0.60), ("neck_02", "head", 0.5)]:
        bone = pos(child) - pos(joint)
        direction = unit(bone) * (1 - mix) + mix * unit(neutral(child) - neutral(joint))
        set_axis(joint, swing(bone, direction) @ axes(joint))
    head = axes("head") @ ref("head").T
    old = Rotation.from_matrix(head).as_rotvec(degrees=True)
    nod = (
        -1.3
        - 3.8 * effort
        + 0.25 * periodic(old[:, 0], 0.022 * fps)
        + (0.5 + 0.5 * effort) * periodic(pulse, 0.024 * fps)
    )
    tilt = 0.18 * periodic(old[:, 1]) - 0.85 * hand
    gaze = 0.32 * periodic(old[:, 2]) - 0.95 * shoulder
    set_axis("head", rot(vertical, gaze) @ rot(forward, tilt) @ rot(right_axis, nod) @ ref("head"))

    for s, side in (("l", 1.0), ("r", -1.0)):

        def key(prefix):
            return prefix + "_" + s

        def point(prefix):
            return pos(key(prefix))

        def origin(prefix):
            return neutral(key(prefix))

        def at(prefix, value):
            set_axis(key(prefix), value)

        clav = point("upperarm") - point("clavicle")
        # Counter-swing the shoulder girdle. Avoid carrying the source shrug into the sprint.
        step = side * stride
        scale = 0.52 if lateral else 1.0
        lead = side * shoulder * scale
        aim = np.stack(
            [
                np.full(n, side * 17.5),
                1.0 + lead * (2.0 + 1.5 * effort),
                -2.3 + 0.5 * pulse + 0.65 * lead,
            ],
            axis=-1,
        )
        at("clavicle", swing(clav, aim) @ axes(key("clavicle")))
        elevation = scale * step * (19.0 + 26.0 * effort) - 6.0 - 12.0 * effort
        flex = 17.0 + 71.0 * min(1.0, effort * 1.28) + (6.0 + 14.0 * effort) * side * hand
        if gait == "jog":
            flex += 10.0
        phi = np.deg2rad(elevation)
        theta = np.deg2rad(elevation + flex)
        upper = unit(
            np.stack(
                [side * (0.29 + 0.055 * effort - 0.045 * step), np.sin(phi), -np.cos(phi)], axis=-1
            )
        )
        # The hand passes outside the coat hem before it comes in toward the chest.
        clearance = {"walk": 0.29, "jog": 0.15, "sprint": 0.075}[gait]
        fore = unit(
            np.stack(
                [
                    side * (clearance - (0.12 + 0.24 * effort) * step),
                    np.sin(theta),
                    -np.cos(theta),
                ],
                axis=-1,
            )
        )
        up = np.stack([np.zeros(n), np.cos(theta), np.sin(theta)], axis=-1)
        # Build the elbow plane from the arm itself so the biceps follow the forearm.
        a0 = origin("lowerarm") - origin("upperarm")
        f0 = origin("hand") - origin("lowerarm")
        thumb = origin("index_01") - origin("pinky_01")
        arm_frame = basis(upper, up * np.sin(np.deg2rad(flex))[:, None] + fore)
        at("upperarm", arm_frame @ basis(a0, thumb).T @ ref(key("upperarm")))
        roll = side * (6.0 + 5.0 * effort + 3.0 * hand * side)
        frame = rot(fore, roll) @ basis(fore, up) @ basis(f0, thumb).T
        at("lowerarm", frame @ ref(key("lowerarm")))
        palm = origin("middle_01") - origin("hand")
        lag = side * (hand - stride)
        wrist = rot(right_axis, 3.5 * lag - 2.0 * step) @ rot(forward, side * (3.0 + effort))
        hand_frame = frame @ wrist
        at("hand", hand_frame @ ref(key("hand")))
        # Stagger closure across the palm, leaving the thumb free and the index softer.
        curl_axis = unit(thumb) * side
        pressure = 0.35 + 0.52 * effort + 0.10 * side * hand + 0.05 * pulse
        # Close the gaps at the knuckles before flexion. Curl alone leaves a fan.
        normal = unit(np.cross(palm, thumb))
        for finger, curl, spread in [
            ("index", 0.86, -13.0),
            ("middle", 1.0, -3.0),
            ("ring", 1.06, 6.0),
            ("pinky", 1.14, 17.0),
        ]:
            gather = rot(normal, pressure * spread)
            meta = finger + "_metacarpal"
            at(meta, hand_frame @ ref(key(meta)))
            for j, bend in enumerate((23.0, 61.0, 76.0), 1):
                name = f"{finger}_{j:02}"
                at(
                    name,
                    hand_frame @ rot(curl_axis, pressure * bend * curl) @ gather @ ref(key(name)),
                )
        for j, bend in enumerate((11.0, 19.0, 27.0), 1):
            name = f"thumb_{j:02}"
            at(name, hand_frame @ rot(unit(palm), -side * pressure * bend) @ ref(key(name)))
    changes = {}
    for name, target in targets.items():
        parent = names[skeleton["parents"][names.index(name)]]
        basis_parent = targets[parent] if parent in targets else axes(parent)
        local = basis_parent.transpose(0, 2, 1) @ target
        q = Rotation.from_matrix(local).as_quat()
        q[-1] = q[0]
        for i in range(1, len(q)):
            if q[i] @ q[i - 1] < 0:
                q[i] *= -1
        changes[name] = np.column_stack([np.array(clip["tracks"][name])[:, :3], q]).tolist()
    return changes


def measure_upper(rows, *, check=False):
    """Evaluate native Unreal samples, including transitions in and out of the run."""

    def point(name):
        v = np.asarray([row["pose"][name][:3] for row in rows], dtype=float)
        if v.shape != (len(rows), 3) or not np.isfinite(v).all():
            raise ValueError("Missing or invalid joint sample")
        return v

    def bend(u, v):
        return np.rad2deg(np.arccos(np.clip((unit(u) * unit(v)).sum(axis=-1), -1, 1)))

    if len(rows) < 3:
        raise ValueError("Missing movement frames")
    shoulder = point("upperarm_l") - point("upperarm_r")
    metrics = dict(shoulder_height_difference_cm=float(abs(shoulder[:, 2]).max()))
    for s in "lr":
        fore = point("hand_" + s) - point("lowerarm_" + s)
        palm = point("middle_01_" + s) - point("hand_" + s)
        fingers = point("middle_03_" + s) - point("middle_02_" + s)
        wrist = bend(fore, palm)
        curl = bend(palm, fingers)
        metrics[s] = dict(
            wrist_max_deg=float(wrist.max()),
            wrist_median_deg=float(np.median(wrist)),
            curl_min_deg=float(curl.min()),
            curl_max_deg=float(curl.max()),
        )
        if check and (wrist.max() > 25 or curl.max() > 115 or curl.min() < 20):
            raise ValueError("Wrist or finger excursion on " + s)
    quat = np.asarray([row["pose"]["head"][3:] for row in rows], dtype=float)
    q = Rotation.from_quat(quat)
    metrics["head_local_step_deg"] = float(np.degrees((q[1:] * q[:-1].inv()).magnitude()).max())
    if check and metrics["shoulder_height_difference_cm"] > 14:
        raise ValueError("Excess shoulder height difference")
    return metrics
