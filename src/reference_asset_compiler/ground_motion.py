"""Grounded routes on a native game rig. Z up, +Y forward, cm, quaternion xyzw."""

import numpy as np
from scipy.spatial import ConvexHull
from scipy.spatial.transform import Rotation

from .animation_motion import (
    matrices,
    transforms,
    validate_packet,
    validate_skeleton,
    world_matrices,
)
from .sprint_fit import _soles


def boot_hulls(skeleton, boots, mesh):
    names = skeleton["bones"]
    validate_skeleton(skeleton, names)
    bind = matrices([skeleton["rest_local"][n] for n in names])
    for i, j in enumerate(skeleton["parents"]):
        bind[i] = (bind[j] if j >= 0 else matrices(skeleton["armature_transform"])) @ bind[i]
    result = dict(source=mesh)
    for side in ("left", "right"):
        samples = _soles(boots, names, bind, side[0])(bind[None])[0]
        foot = bind[names.index("foot_" + side[0])]
        local = (samples - foot[:3, 3]) @ foot[:3, :3]
        result[side] = local[ConvexHull(local).vertices].round(6).tolist()
    return result


TURNS = {
    "straight": 0,
    "veer_left": -45,
    "veer_right": 45,
    "left": -90,
    "right": 90,
    "reverse": 180,
}


def route_request(obj):
    """The director chooses a performance, never a path, command or pass threshold."""
    if type(obj) is not dict or set(obj) != {"pace", "turn", "travel"}:
        raise ValueError("Expected only pace, turn and travel")
    if obj["pace"] not in ("jog", "sprint") or obj["travel"] not in ("baked", "centered"):
        raise ValueError("Use jog or sprint with baked or centered travel")
    if not isinstance(obj["turn"], str) or obj["turn"] not in TURNS:
        raise ValueError("Unknown turn")
    return obj["pace"] + "_" + obj["turn"]


def measure(rows, spec, hz=60):
    """Evaluate every take on the same flat course. Keep the support count beside the drift."""
    route_request(spec)
    if hz not in (30, 60, 120) or abs(len(rows) - 4 * hz - 1) > 1:
        raise ValueError("Expected a four second take")

    def arr(field):
        values = np.asarray([r[field] for r in rows], dtype=float)
        if not np.isfinite(values).all():
            raise ValueError("Non-finite " + field)
        return values

    t = arr("t")
    if abs(t[0]) > 1.1 / hz or not np.allclose(np.diff(t), 1 / hz, atol=0.00021):
        raise ValueError("Missing or duplicated simulation step")
    if any(r["mode"] != "MOVE_WALKING" for r in rows):
        raise ValueError("Lost the ground")
    yaw = np.unwrap(np.deg2rad(arr("yaw")))
    speed = np.linalg.norm(arr("v")[:, :2], axis=1)
    p = arr("p")
    heading = np.rad2deg(yaw[-1] - yaw[0])
    expected = TURNS[spec["turn"]]
    if abs((heading - expected + 180) % 360 - 180) > 1.0:
        raise ValueError("Incorrect exit heading")
    target = 840 if spec["pace"] == "sprint" else 500
    if (
        np.max(speed[t < 0.35]) > 2
        or np.max(speed[t > 3.3]) > 2
        or np.max(np.abs(speed[(t > 1.31) & (t < 1.62)] - target)) > 5
        or np.max(np.abs(speed[(t > 0.67) & (t < 0.85)] - 500)) > 3
    ):
        raise ValueError("Missing launch, pace or stop")
    forward = np.array([-np.sin(np.deg2rad(expected)), np.cos(np.deg2rad(expected))])
    delta = p[np.argmin(abs(t - 2.69)), :2] - p[np.argmin(abs(t - 2.15)), :2]
    if delta @ forward < 230 or np.max(np.linalg.norm(np.diff(p, axis=0), axis=1)) > 900 / hz:
        raise ValueError("Unexpected travel direction or teleport")
    pts = np.stack([arr("ball_" + k) for k in "lr"], 1)
    near = pts[:, :, 2] < 3.5
    motion = np.linalg.norm(np.diff(pts[:, :, :2], axis=0), axis=-1)
    head = np.linalg.norm(np.diff(arr("head") - p, axis=0), axis=-1)
    result = dict(
        heading_deg=round(float(heading), 2), peak_cm_s=round(float(speed.max())), windows={}
    )
    for event, b, e in [("launch", 0.38, 1.05), ("change", 1.6, 2.25), ("brake", 2.73, 3.7)]:
        mask = (t[1:] >= b) & (t[1:] < e)
        dx = motion[near[1:] & near[:-1] & mask[:, None]]
        if len(dx) < max(2, hz // 15):
            raise ValueError("Missing near-floor samples at " + event)
        result["windows"][event] = dict(
            pairs=len(dx),
            total_cm=round(float(dx.sum()), 3),
            peak_cm=round(float(dx.max()), 3),
            head_step_cm=round(float(head[mask].max()), 3),
        )
    return result


def stabilize_neutral_eyes(component, skeleton):
    """Keep sub-0.025 degree blend noise off the FBX Euler singularity at the bind pose."""
    fixed = {}
    names = skeleton["bones"]
    for eye in ("eye_l", "eye_r"):
        if eye not in names:
            continue
        index = names.index(eye)
        parent = skeleton["parents"][index]
        if parent < 0 or names[parent] != "head" or index in skeleton["parents"]:
            continue
        neutral = component[:, parent, :3, :3] @ matrices(skeleton["rest_local"][eye])[:3, :3]
        difference = neutral.transpose(0, 2, 1) @ component[:, index, :3, :3]
        peak = float(np.degrees(Rotation.from_matrix(difference).magnitude()).max())
        # One meaningful gaze key preserves the whole track.
        if peak < 0.025:
            component[:, index, :3, :3] = neutral
            fixed[eye] = peak
    return fixed


def compile_route(rows, spec, skeleton, boots, provenance):
    route = route_request(spec)
    report = measure(rows, spec)
    report["events_s"] = dict(launch=0.4, brake=2.74)
    if spec["turn"] != "straight":
        report["events_s"]["turn"] = 1.65
    if spec["pace"] == "sprint":
        report["events_s"].update(sprint=0.88, return_to_jog=2.32)
    return native_take(rows, route, spec["travel"], report, skeleton, boots, provenance)


def native_take(rows, route, travel, report, skeleton, boots, provenance, *, surface=None):
    """Recover native local transforms from one continuous 60 Hz game performance."""
    if travel not in ("centered", "baked"):
        raise ValueError("Unknown travel mode")
    names = skeleton["bones"]
    validate_skeleton(skeleton, names)
    if (
        "root" in names
        or skeleton["source_sha256"] != provenance["character_blend_sha256"]
        or not np.allclose(matrices(skeleton["armature_transform"]), np.eye(4))
    ):
        raise ValueError("Expected the inspected native rig with a synthetic actor root")
    if any(set(r["pose"]) != set(names) for r in rows):
        raise ValueError("Incomplete component pose")
    component = matrices([[r["pose"][n] for n in names] for r in rows])
    report["neutral_eye_correction_deg"] = stabilize_neutral_eyes(component, skeleton)
    actor = matrices([r["actor"] for r in rows])
    world = actor[:, None] @ component
    for n in ("ball_l", "ball_r", "head", "pelvis", "hand_l", "hand_r"):
        err = np.abs(world[:, names.index(n), :3, 3] - np.asarray([r[n] for r in rows]))
        if not (np.max(err) < 0.06):
            raise ValueError("Socket and component space disagree for " + n)
    actor[:, :2, 3] -= actor[0, :2, 3].copy()
    path = transforms(actor).tolist()
    if travel == "centered":
        actor[:, :2, 3] = 0
    local = component.copy()
    bind = matrices([skeleton["rest_local"][n] for n in names])
    for i, j in enumerate(skeleton["parents"]):
        if j >= 0:
            local[:, i] = np.linalg.inv(component[:, j]) @ component[:, i]
            bind[i] = bind[j] @ bind[i]
        else:
            local[:, i] = actor @ component[:, i]
    tracks = {n: transforms(local[:, i]).tolist() for i, n in enumerate(names)}
    name = "Ennix_" + route + "_" + travel
    clip = dict(
        fps=60,
        frames=len(rows),
        length=(len(rows) - 1) / 60,
        loop=False,
        root_motion=travel == "baked",
        tracks=tracks,
        contacts_s={},
    )
    packet = validate_packet(dict(bones=names, clips={name: clip}, provenance=provenance))
    recovered = world_matrices(clip, skeleton)
    if not np.allclose(recovered, actor[:, None] @ component, atol=1e-5, rtol=0):
        raise ValueError("Reconstructed tracks do not match gameplay")
    for side in "lr":
        sole = _soles(boots, names, bind, side)(recovered)
        clearance = sole[:, :, 2]
        if surface is not None:
            if travel == "centered":
                sole[:, :, :2] += np.asarray(path)[:, None, :2]
            clearance = clearance - surface(sole[:, :, 0], sole[:, :, 1])
            if not np.isfinite(clearance).all():
                raise ValueError("Invalid ground height")
        floor = clearance.min(1)
        if surface is not None:
            report[side + "_clearance_cm"] = floor.round(4).tolist()
        report[side + "_floor_cm"] = round(float(floor.min()), 4)
        if floor.min() < -0.8 or max(abs(floor[0]), abs(floor[-1])) > 1.0:
            raise ValueError("Boot floor error on " + side)
    return packet, report, path


def plan(request):
    """One to three grounded actions, joined at rest. Only one system can own travel."""
    if (
        type(request) is not dict
        or set(request) != {"actions", "travel"}
        or type(request["actions"]) is not list
        or not 1 <= len(request["actions"]) <= 3
    ):
        raise ValueError("Expected travel and one to three actions")
    specs = []
    for action in request["actions"]:
        if type(action) is not dict or set(action) != {"pace", "turn"}:
            raise ValueError("Each action needs just pace and turn")
        item = dict(action, travel=request["travel"])
        route_request(item)
        specs.append(item)
    return specs


def compile_plan(request, capture, skeleton, boots, provenance):
    from .animation_sequence import _blend, _smoothstep, planar_alignment

    specs = plan(request)
    names = skeleton["bones"]
    tracks = {}
    travel = None
    sections = []
    # Overlap only settled frames. The following launch still has 150 ms of anticipation.
    overlap = 16
    for spec in specs:
        key = route_request(spec)
        rows = capture["scenarios"][key]["rows"]
        packet, report, actor = compile_route(rows, spec, skeleton, boots, provenance)
        clip = next(iter(packet["clips"].values()))
        incoming = {n: np.asarray(v) for n, v in clip["tracks"].items()}
        if clip["frames"] != 241:
            raise ValueError("Expected the full 241-key capture")
        for event, w in report["windows"].items():
            if w["peak_cm"] > 10 or w["head_step_cm"] > 9 or w["total_cm"] > 32:
                raise ValueError(key + " excess near-floor movement or head jump at " + event)
        path = matrices(actor)
        offset = 0
        if travel is None:
            travel = path
            tracks = incoming
        else:
            offset = len(travel) - overlap
            align = planar_alignment(travel[-1], path[0])
            path = align @ path
            if spec["travel"] == "centered":
                align[:2, 3] = 0.0
            u = _smoothstep(np.linspace(0, 1, overlap))[:, None]
            for i, n in enumerate(names):
                if skeleton["parents"][i] < 0:
                    incoming[n] = transforms(align @ matrices(incoming[n]))
                mix = _blend(tracks[n][-overlap:], incoming[n][:overlap], u)
                tracks[n] = np.concatenate([tracks[n][:-overlap], mix, incoming[n][overlap:]])
            travel = np.concatenate([travel, path[overlap:]])
        sections.append(dict(route=key, start_frame=offset, measurements=report))
    name = (
        "Ennix_"
        + ("_".join(s["route"] for s in sections) if len(specs) < 3 else "movement_sequence")
        + "_"
        + request["travel"]
    )
    clip = dict(
        fps=60,
        frames=len(travel),
        length=(len(travel) - 1) / 60,
        loop=False,
        root_motion=request["travel"] == "baked",
        tracks={n: a.tolist() for n, a in tracks.items()},
        contacts_s={},
    )
    result = validate_packet(dict(bones=names, clips={name: clip}, provenance=provenance))
    world = world_matrices(clip, skeleton)
    for section in sections[1:]:
        start = section["start_frame"]
        joints = world[start - 1 : start + overlap + 1, :, :3, 3]
        if np.max(np.linalg.norm(np.diff(joints, axis=0), axis=2)) > 1.5:
            raise ValueError("Discontinuous standing poses at join")
        for side in "lr":
            foot = joints[:, names.index("ball_" + side)]
            if np.max(np.linalg.norm(foot - foot[0], axis=1)) > 0.6:
                raise ValueError("Foot drift at join")
    return result, dict(
        sections=sections,
        clip=name,
        frames=len(travel),
        fps=60,
        actor_path_cm_xyzw=transforms(travel).tolist(),
        travel=request["travel"],
    )


def controls(request, camera=-70):
    """Replay the same action order through the live pawn. Input axes follow the camera."""
    if type(camera) not in (int, float) or not -180 <= camera <= 180:
        raise ValueError("Expected a fixed follow camera")
    events = [(0.0, "arm", 325), (0.0, "cam", camera, -7)]
    heading = 0
    for index, spec in enumerate(plan(request)):
        t = index * 3.75

        def stick(at, angle):
            delta = np.deg2rad(angle - camera)
            return (at, "move", float(np.sin(delta)), float(np.cos(delta)))

        events.append(stick(t + 0.4, heading))
        if spec["pace"] == "sprint":
            events.append((t + 0.88, "dash", True))
        if spec["turn"] != "straight":
            heading += TURNS[spec["turn"]]
            events.append(stick(t + 1.65, heading))
        if spec["pace"] == "sprint":
            events.append((t + 2.32, "dash", False))
        events.append((t + 2.74, "move", 0, 0))
    return dict(duration=t + 4.0, events=events)


def check_replay(request, rows, trajectory):
    """Compare the live capsule with the shot path independently of the pose export."""
    specs = plan(request)
    count = 241 + 225 * (len(specs) - 1)
    if len(trajectory) != count or len(rows) not in (count, count + 1):
        raise ValueError("Unexpected route length")
    times = np.array([r["t"] for r in rows])
    if abs(times[0]) > 0.017 or not np.allclose(np.diff(times), 1 / 60, atol=0.00021):
        raise ValueError("Irregular game clock")
    position = np.array([r["p"] for r in rows[:count]])[:, :2]
    actual = position - position[0]
    delta = np.linalg.norm(actual - np.asarray(trajectory)[:, :2], axis=1)
    if not (delta.max() < 20.0 and delta[-1] < 15.0):
        raise ValueError(f"Live path mismatch, peak {delta.max():.2f} cm, end {delta[-1]:.2f} cm")
    if any(r["mode"] != "MOVE_WALKING" for r in rows):
        raise ValueError("Ground lost in replay")
    heading = 90
    for i, spec in enumerate(specs):
        heading += TURNS[spec["turn"]]
        end = rows[225 * i + 235]
        if abs((end["yaw"] - heading + 180) % 360 - 180) > 1 or not np.linalg.norm(end["v"]) < 2:
            raise ValueError("Incorrect heading or unsettled stop")
    return dict(
        peak_path_error_cm=float(delta.max()), end_error_cm=float(delta[-1]), actions=len(specs)
    )
