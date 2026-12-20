"""One unbroken locomotion performance. Only the controller steers the character."""

import numpy as np
from .ground_motion import TURNS, native_take


def schedule(request):
    if type(request) is not dict or set(request) != {"pace", "turns", "travel"}:
        raise ValueError("Expected pace, turns and travel")
    if request["pace"] not in ("sprint", "jog") or request["travel"] not in ("centered", "baked"):
        raise ValueError("Expected jog or sprint and centered or baked travel")
    turns = request["turns"]
    if type(turns) is not list or not 1 <= len(turns) <= 4:
        raise ValueError("Choose one to four successive turns")
    if any(type(k) is not str or k not in TURNS or k == "straight" for k in turns):
        raise ValueError("Choose left, right, veer_left, veer_right or reverse")
    heading = 0
    result = []
    for i, k in enumerate(turns):
        delta = TURNS[k]
        # A reversal needs a braking impulse. Forcing the stick through a half circle
        # turns that plant into a long U-shaped detour.
        ticks = {45: 14, 90: 20, 180: 0}[abs(delta)]
        result.append(
            dict(turn=k, frame=99 + i * 60, ticks=ticks, entry=heading, exit=heading + delta)
        )
        heading += delta
    return result


RECOVERY_SECONDS = 4


def controls(request, hz=60, *, recovery=False):
    if hz not in (30, 60, 120):
        raise ValueError("Unsupported input rate")
    beats = schedule(request)
    events = [(0.0, "arm", 325), (0.0, "cam", -70, -7)]

    def steer(at, angle):
        a = np.deg2rad(angle + 70)
        events.append((at, "move", float(np.sin(a)), float(np.cos(a))))

    steer(0.4, 0)
    sprint = request["pace"] == "sprint"
    if sprint:
        events.append((0.88, "dash", True))
    for beat in beats:
        ticks = beat["ticks"] * hz // 60
        for i in range(ticks + 1):
            t = i / ticks if ticks else 1.0
            u = t * t * (3.0 - 2.0 * t)
            steer(
                (beat["frame"] * hz + i * 60) / (60 * hz),
                beat["entry"] + u * (beat["exit"] - beat["entry"]),
            )
    offset = len(beats) - 1
    if sprint:
        events.append((2.32 + offset, "dash", False))
    events.append((2.74 + offset, "move", 0.0, 0.0))
    return dict(duration=4.0 + offset + (RECOVERY_SECONDS if recovery else 0), events=events)


def evaluate(request, rows, hz=60, *, recovery=False):
    """Measure steering on the pawn. Each cut must carry speed into the next approach."""
    beats = schedule(request)
    if len(rows) != controls(request, hz, recovery=recovery)["duration"] * hz + 1:
        raise ValueError("Unexpected continuous sample count")
    if any(r["mode"] != "MOVE_WALKING" or r.get("mantle") or r.get("glide") for r in rows):
        raise ValueError("Ground lost on course")

    def arr(name):
        x = np.asarray([r[name] for r in rows], float)
        if not np.isfinite(x).all():
            raise ValueError("Non-finite course sample")
        return x

    t = arr("t")
    if abs(t[0]) > 0.001 or not np.allclose(np.diff(t), 1 / hz, rtol=0, atol=0.00021):
        raise ValueError("Discontinuous simulation clock")
    pos = arr("p")
    speed = np.linalg.norm(arr("v")[:, :2], axis=1)
    yaw = arr("yaw")
    target = 840 if request["pace"] == "sprint" else 500
    if max(speed[t < 0.35]) > 2 or max(speed[t > t[-1] - 0.7]) > 2 or max(speed) > target + 5:
        raise ValueError("Expected one launch and one stop")
    if np.max(np.linalg.norm(np.diff(pos, axis=0), axis=1)) > 900 / hz:
        raise ValueError("Course contains a teleport")
    toes = np.stack([arr("ball_" + s) for s in "lr"], 1)
    low = toes[:, :, 2] < 3.5
    movement = np.linalg.norm(np.diff(toes[:, :, :2], axis=0), axis=-1)
    head = np.linalg.norm(np.diff(arr("head") - pos, axis=0), axis=1)
    keep = (t >= 1.25) & (t < 3 + len(beats) - 1.7)
    for beat in beats:
        start = beat["frame"] / 60
        reverse = beat["turn"] == "reverse"
        if reverse:
            keep &= (t < start) | (t >= start + 0.37)
        angle = beat["exit"] + 90
        approach = (t >= start - 0.28) & (t < start)
        leaving = (t >= start + 0.47) & (t < start + 0.64)
        coast = (t >= start + 0.47) & (t < start + 1.0)
        if np.any(abs((yaw[coast] - angle + 180) % 360 - 180) > 1):
            raise ValueError("Heading changed between turns")
        for window, heading in [(approach, beat["entry"] + 90), (leaving, angle)]:
            if (
                np.max(abs((yaw[window] - heading + 180) % 360 - 180)) > 1
                or np.max(abs(speed[window] - target)) > 5
            ):
                raise ValueError("Wrong heading or speed through " + beat["turn"])
        direction = np.array([np.cos(np.deg2rad(angle)), np.sin(np.deg2rad(angle))])
        travel = pos[leaving, :2] @ direction
        if travel[-1] - travel[0] < 0.11 * target:
            raise ValueError("Did not travel along the outgoing heading")
        if not reverse:
            arc = (t >= start) & (t < start + 0.47)
            delta = np.diff(np.unwrap(np.radians(yaw[arc])))
            if np.max(abs(delta)) > np.deg2rad(650 / hz) or np.any(
                delta * np.sign(TURNS[beat["turn"]]) < -0.005
            ):
                raise ValueError("Unblended steering arc")
        event = (t[1:] >= start - 0.05) & (t[1:] < start + 0.60)
        mask = low[1:] & low[:-1] & event[:, None]
        dx = movement[mask]
        if len(dx) < max(2, hz // 20):
            raise ValueError("Missing foot contacts")
        beat.update(
            pairs=len(dx),
            peak_cm=round(float(dx.max()), 3),
            total_cm=round(float(dx.sum()), 3),
            head_step_cm=round(float(max(head[event])), 3),
            min_speed=float(min(speed[1:][event])),
        )
        if hz == 60 and (beat["peak_cm"] > 10 or beat["total_cm"] > 32 or beat["head_step_cm"] > 9):
            raise ValueError("Excess motion through " + beat["turn"])
    if min(speed[keep]) < 0.74 * target or abs((yaw[-1] - angle + 180) % 360 - 180) > 1:
        raise ValueError("Unrequested stop or final turn")
    report = dict(
        beats=beats, frames=len(rows), fps=hz, peak_cm_s=float(max(speed)), travel=request["travel"]
    )
    if recovery:
        if max(speed[-RECOVERY_SECONDS * hz :]) > 2:
            raise ValueError("Unexpected travel during recovery")
        report["recovery"] = measure_recovery(rows, hz)
    return report


def measure_recovery(rows, hz):
    """Check the settled tail in component space, independent of the exit heading."""
    tail = rows[-RECOVERY_SECONDS * hz - 1 :]
    if len(tail) < RECOVERY_SECONDS * hz + 1:
        raise ValueError("Missing recovery frames")

    def point(name):
        x = np.asarray([r["pose"][name][:3] for r in tail], float)
        if x.shape != (len(tail), 3) or not np.isfinite(x).all():
            raise ValueError("Missing recovery joint " + name)
        return x

    chest = point("neck_01") - point("pelvis")
    span = float(np.ptp(chest[:, 1]))
    peak = float(np.linalg.norm(np.diff(chest, axis=0), axis=1).max() * hz)
    drift = max(float(np.linalg.norm(np.ptp(point("ball_" + s), axis=0))) for s in "lr")
    if not 0.25 < span < 6 or peak > 14 or drift > 0.25:
        raise ValueError("Frozen or discontinuous recovery, or shifting support")
    return dict(seconds=RECOVERY_SECONDS, chest_range_cm=span, peak_cm_s=peak, foot_drift_cm=drift)


def compile_run(request, rows, skeleton, boots, provenance, *, recovery=False):
    report = evaluate(request, rows, recovery=recovery)
    name = request["pace"] + "_" + "_".join(request["turns"])
    if recovery:
        name += "_recover"
    packet, report, path = native_take(
        rows, name, request["travel"], report, skeleton, boots, provenance
    )
    report.update(clip=next(iter(packet["clips"])), actor_path_cm_xyzw=path)
    return packet, report
