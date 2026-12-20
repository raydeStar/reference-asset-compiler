"""Fixed, repeatable ground-contact courses. Distances in Unreal centimetres."""

import math

import numpy as np

SLOPES = {"uphill": (0, 10), "downhill": (0, -10), "bank": (9, 0)}
STEPS = {"stairs": (100, 190, 280, 370), "drop": (295,)}
ROUTES = (*SLOPES, *STEPS, "jump", "level")


def validate(request):
    if type(request) is not dict or set(request) != {"terrain", "pace", "travel"}:
        raise ValueError("Expected terrain, pace and travel")
    if request["terrain"] not in ROUTES or request["pace"] not in ("walk", "jog"):
        raise ValueError("Unknown ground course or pace")
    if request["travel"] not in ("baked", "centered"):
        raise ValueError("Use baked or centered travel")
    if request["terrain"] in ("jump", "drop") and request["pace"] != "jog":
        raise ValueError("Use a jog for jump or drop")
    if request["terrain"] == "stairs" and request["pace"] != "walk":
        raise ValueError("Use a walk on the stair course")


def height(terrain, x, y):
    """Actual top face at every weighted boot vertex, independent of the game traces."""
    if terrain in STEPS:
        rise = 10 if terrain == "stairs" else -75
        return rise * np.searchsorted(STEPS[terrain], y, side="right")
    sx, sy = SLOPES.get(terrain, (0, 0))
    return x * math.tan(math.radians(sx)) + y * math.tan(math.radians(sy))


def course(request):
    validate(request)
    terrain = request["terrain"]
    walk = request["pace"] == "walk"
    events = [(0.0, "arm", 335), (0.0, "cam", -90, -6)]
    if walk:
        events.append((0.1, "speed", "walk"))
    events.append((0.5, "move", 1, 0))
    if terrain == "jump":
        events.extend([(1.1, "jump_down"), (1.35, "jump_up")])
    events.append((3.25 if walk else 3.0, "move", 0, 0))
    boxes = []
    if terrain in STEPS:
        edges = [-600, *STEPS[terrain], 2200]
        for a, b in zip(edges[:-1], edges[1:], strict=True):
            y = (a + b) / 2
            boxes.append(
                [[0, y, float(height(terrain, 0, y)) - 100], [1200, b - a, 200], [0, 0, 0]]
            )
    else:
        sx, sy = SLOPES.get(terrain, (0, 0))
        boxes.append(
            [[0, 0, -50 / math.cos(math.radians(sx + sy))], [1200, 4600, 100], [-sy, sx, 0]]
        )
    return dict(duration=6, events=events, boxes=boxes)


def evaluate(request, rows, hz=60):
    """Verify the movement, impact and recovery separately from the boot mesh."""
    validate(request)
    if hz not in (30, 60, 120) or len(rows) != 6 * hz + 1:
        raise ValueError("Incomplete ground course")
    route = request["terrain"]

    def array(key):
        values = np.asarray([r[key] for r in rows], float)
        if not np.isfinite(values).all():
            raise ValueError("Non-finite samples")
        return values

    t = array("t")
    if abs(t[0]) > 0.001 or not np.allclose(np.diff(t), 1 / hz, atol=0.00021, rtol=0):
        raise ValueError("Discontinuous simulation clock")
    p = array("p")
    path = p - p[0]
    velocity = array("v")
    jog = request["pace"] == "jog"
    target = 500 if jog else 170
    if (
        max(abs(path[:, 0])) > 1
        or abs(path[-1, 1] - (1246 if jog else 459)) > 22
        or abs(path[-1, 2] - height(route, 0, path[-1, 1])) > 1
        or max(abs(np.diff(path[:, 1]))) > target / hz + 1
        or max(abs(velocity[(t < 0.4) | (t >= 4), 1])) > 2
        or max(abs(velocity[(t > 0.9) & (t < 2.9), 1] - target)) > 3
    ):
        raise ValueError("Unexpected course travel")
    if any(
        r["mode"] not in ("MOVE_WALKING", "MOVE_FALLING") or r.get("glide") or r.get("mantle")
        for r in rows
    ):
        raise ValueError("Unexpected movement mode")
    air = np.flatnonzero([r["mode"] == "MOVE_FALLING" for r in rows])
    report = dict(
        terrain=route, pace=request["pace"], travel=request["travel"], frames=len(rows), fps=hz
    )
    if route not in ("jump", "drop"):
        if air.size:
            raise ValueError("Lost contact on ground course")
        return report
    if not air.size or air[0] == 0 or air[-1] >= len(rows) - hz or np.any(np.diff(air) != 1):
        raise ValueError("Expected a single complete flight")
    strike = int(air[-1]) + 1
    impact = -float(velocity[air, 2].min())
    if route == "jump":
        valid = 600 < impact < 800 and 120 < path[air, 2].max() < 200
    else:
        valid = 320 < impact < 520 and path[air, 2].max() < 3
    pelvis = np.array([r["pose"]["pelvis"][2] for r in rows])
    bottom = strike + int(pelvis[strike : strike + hz // 4].argmin())
    bend = float(pelvis[strike] - pelvis[bottom])
    delay = (bottom - strike) / hz
    recovery = float(pelvis[strike + hz // 2] - pelvis[bottom])
    if not (valid and 0.03 <= delay <= 0.18 and 10 < bend < 38 and recovery > 6):
        raise ValueError("Missing or mistimed landing weight")
    report["landing"] = dict(
        frame=strike,
        speed_cm_s=impact,
        compression_cm=bend,
        seconds_to_bottom=delay,
        recovery_cm=recovery,
    )
    return report


def compile_run(request, rows, skeleton, boots, provenance):
    from .ground_motion import native_take

    report = evaluate(request, rows)
    route = request["terrain"]
    packet, report, path = native_take(
        rows,
        "terrain_" + route + "_" + request["pace"],
        request["travel"],
        report,
        skeleton,
        boots,
        provenance,
        surface=lambda x, y: height(route, x, y),
    )
    report.update(clip=next(iter(packet["clips"])), actor_path_cm_xyzw=path)
    check_contacts(rows, report)
    return packet, report


def check_contacts(rows, report):
    """Check both boots. Contact under a stationary actor cannot mask a sliding stride."""
    gap = np.stack([report[s + "_clearance_cm"] for s in "lr"], axis=1)
    balls = np.stack([[r["ball_" + s] for r in rows] for s in "lr"], axis=1)
    travel = np.linalg.norm(np.diff(balls[:, :, :2], axis=0), axis=2)
    active = np.array([r["mode"] == "MOVE_WALKING" and r["v"][1] > 40 for r in rows])
    stance = (gap < 2) & active[:, None]
    motion = travel[stance[1:] & stance[:-1]]
    if min(stance.sum(0)) < 10 or not motion.size or motion.mean() > 1.8 or motion.max() > 10:
        raise ValueError("Missing or sliding stance")
    report.update(stance_mean_cm=float(motion.mean()), stance_peak_cm=float(motion.max()))
    if "landing" in report:
        landing = report["landing"]
        hit = landing["frame"]
        foot = int(gap[hit].argmin())
        slip = float(travel[hit : hit + 4, foot].sum())
        if gap[hit : hit + 5, foot].max() > 2 or slip > 3:
            raise ValueError("Leading boot failed to take weight")
        landing.update(foot="lr"[foot], slip_cm=slip, clearance_cm=float(gap[hit, foot]))


def ground_glb(request):
    """Static collision reference for a traveling take. Unreal XYZ cm -> glTF XZY m."""
    from .glb_rest_pose import BIN_CHUNK, JSON_CHUNK, encode_glb

    if request["travel"] != "baked":
        raise ValueError("A fixed set needs a traveling take")
    nodes = []
    for center, size, (roll, pitch, _) in course(request)["boxes"]:
        # In these courses the surface always rotates about a single axis.
        a = math.radians(roll + pitch) / 2
        nodes.append(
            dict(
                mesh=0,
                translation=[center[k] / 100 for k in (0, 2, 1)],
                scale=[size[k] / 100 for k in (0, 2, 1)],
                rotation=[
                    math.sin(a) if roll else 0.0,
                    0.0,
                    math.sin(a) if pitch else 0.0,
                    math.cos(a),
                ],
            )
        )
    # One indexed unit box, with a separate normal on each face.
    points, normals, indices = [], [], []
    for i in range(3):
        for sign in (-1, 1):
            base = len(points)
            for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                points.append(np.roll([sign, u, sign * v], i) * 0.5)
                normals.append(np.roll([sign, 0, 0], i))
            indices.extend(base + j for j in (0, 1, 2, 0, 2, 3))
    data = bytearray()
    views = []
    accessors = []
    for array in (points, normals, indices):
        scalar = array is indices
        buf = np.asarray(array, dtype="<u2" if scalar else "<f4").tobytes()
        accessors.append(
            dict(
                bufferView=len(views),
                componentType=5123 if scalar else 5126,
                count=len(array),
                type="SCALAR" if scalar else "VEC3",
            )
        )
        views.append(dict(buffer=0, byteOffset=len(data), byteLength=len(buf)))
        data.extend(buf)
    accessors[0].update(min=[-0.5] * 3, max=[0.5] * 3)
    prim = dict(attributes=dict(POSITION=0, NORMAL=1), indices=2, material=0)
    mat = dict(
        pbrMetallicRoughness=dict(
            baseColorFactor=[0.23, 0.28, 0.32, 1.0], metallicFactor=0.0, roughnessFactor=0.9
        )
    )
    doc = dict(
        asset=dict(version="2.0"),
        scene=0,
        scenes=[dict(nodes=list(range(len(nodes))))],
        nodes=nodes,
        meshes=[dict(primitives=[prim])],
        materials=[mat],
        buffers=[dict(byteLength=len(data))],
        bufferViews=views,
        accessors=accessors,
    )
    return encode_glb(doc, [(JSON_CHUNK, b""), (BIN_CHUNK, b"")], bytes(data))


def video_clearance(file, report):
    """Reskin the video copy itself after Blender's four-influence export."""
    from scipy.spatial.transform import Rotation, Slerp

    from .polish_glb import accessor, read_glb

    doc, binary = read_glb(file.read_bytes())
    nodes = doc["nodes"]
    if len(doc["skins"]) != 1:
        raise ValueError("Expected one native skin")
    skin = doc["skins"][0]
    animations = [a for a in doc["animations"] if a["name"] == report["clip"]]
    if len(animations) != 1:
        raise ValueError("Missing terrain take in video copy")
    clip = animations[0]
    frames = report["frames"]
    times = np.arange(frames) / report["fps"]
    channels = {
        (ch["target"]["node"], ch["target"]["path"]): clip["samplers"][ch["sampler"]]
        for ch in clip["channels"]
    }
    parents = {child: i for i, node in enumerate(nodes) for child in node.get("children", [])}
    transforms = {}

    def read(index):
        return accessor(doc, binary, index)

    def sample(i, key, default):
        sampler = channels.get((i, key))
        if sampler is None:
            return np.broadcast_to(nodes[i].get(key, default), (frames, len(default)))
        t = read(sampler["input"]).ravel()
        y = read(sampler["output"])
        if sampler.get("interpolation") == "STEP":
            return y[(np.searchsorted(t, times, side="right") - 1).clip(0, len(t) - 1)]
        if sampler.get("interpolation", "LINEAR") != "LINEAR":
            raise ValueError("Expected linear or held Blender keyframes")
        if key == "rotation" and len(t) > 1:
            return Slerp(t, Rotation.from_quat(y))(times.clip(t[0], t[-1])).as_quat()
        return np.stack([np.interp(times, t, x) for x in y.T], axis=1)

    def world(i):
        if i not in transforms:
            if "matrix" in nodes[i]:
                raise ValueError("Expected native TRS joints")
            local = np.tile(np.eye(4), (frames, 1, 1))
            local[:, :3, 3] = sample(i, "translation", [0, 0, 0])
            local[:, :3, :3] = (
                Rotation.from_quat(sample(i, "rotation", [0, 0, 0, 1])).as_matrix()
                * sample(i, "scale", [1, 1, 1])[:, None, :]
            )
            transforms[i] = world(parents[i]) @ local if i in parents else local
        return transforms[i]

    inverse = read(skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
    names = [nodes[i]["name"] for i in skin["joints"]]
    foot = np.array([n.startswith(("foot_", "calf_", "ball_")) for n in names])
    offsets = (
        np.asarray(report["actor_path_cm_xyzw"])[:, :2]
        if report["travel"] == "centered"
        else np.zeros((frames, 2))
    )
    minima = np.full(frames, np.inf)
    count = 0
    for node in nodes:
        if node.get("skin") != 0:
            continue
        for primitive in doc["meshes"][node["mesh"]]["primitives"]:
            a = primitive["attributes"]
            points = read(a["POSITION"])
            if points[:, 1].min() > 0.12:
                continue
            if "WEIGHTS_1" in a:
                raise ValueError("Expected four influences in the video skin")
            joints = read(a["JOINTS_0"]).astype(int)
            weights = read(a["WEIGHTS_0"])
            keep = (points[:, 1] < 0.12) & ((foot[joints] * weights).sum(1) > 0.01)
            if not keep.any():
                continue
            joints, weights = joints[keep], weights[keep]
            if not np.allclose(weights.sum(1), 1, atol=0.001):
                raise ValueError("Invalid exported boot weights")
            v = np.column_stack((points[keep], np.ones(keep.sum())))
            count += len(v)
            result = np.zeros((frames, len(v), 3))
            for k in np.unique(joints):
                w = (weights * (joints == k)).sum(1)
                active = w > 0
                matrix = world(skin["joints"][k]) @ inverse[k]
                result[:, active] += np.einsum(
                    "fij,vj->fvi", matrix[:, :3, :], v[active] * w[active, None]
                )
            x, z, y = result.transpose(2, 0, 1) * 100
            gaps = z - height(report["terrain"], x + offsets[:, 0, None], y + offsets[:, 1, None])
            minima = np.minimum(minima, gaps.min(1))
    if (
        not count
        or not np.isfinite(minima).all()
        or minima.min() < -0.8
        or max(abs(minima[0]), abs(minima[-1])) > 1
    ):
        raise ValueError("Video boot clearance failed on " + report["clip"])
    return dict(vertices=count, min_cm=float(minima.min()), frame=int(minima.argmin()))
