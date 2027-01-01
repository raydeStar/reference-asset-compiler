"""Check a character's skeleton against a human body fitted inside its surface, and correct the joints that are wrong.

Google's GNM Body (Apache 2.0) is fitted to the mesh alone, on the CPU. It knows where a hip or the pivot of a skull
sits in a real body, so it answers what a slice through a coat cannot. `body_fit_worker.py` does the fitting in the
GNM environment; everything else, including every decision about the rig, is here and needs only numpy and scipy.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import numpy as np

from .body_live import bone_map
from .face_rig import _read, _world
from .io import sha256_file, write_json
from .polish_glb import accessor, faces

SIDES = (("l", "left"), ("r", "right"))
CHAIN = ("pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02", "head")
LIMBS = {"clavicle": "shoulder", "upperarm": "arm", "lowerarm": "elbow", "hand": "hand",
         "thigh": "leg", "calf": "knee", "foot": "foot"}
# How high GNM's joints sit in its average body, as shares of that body's height.
GNM_CHAIN = {"hips": .5253, "spine_1": .5822, "spine_2": .6472, "spine_3": .7029, "neck": .8178, "head": .8971}
# The same shares for a game skeleton's centre line (Epic's Manny, profiles/rigging/manny-reference-pose.json).
GAME_CHAIN = {"pelvis": .5312, "spine_01": .5515, "spine_02": .5885, "spine_03": .6282, "spine_04": .6753,
              "spine_05": .7816, "neck_01": .8464, "neck_02": .8739, "head": .9005}
GAME_HIP = .5181
BODY_README = "gnm/shape/README_BODY.md"
LOOSE_ARM = 24.            # the same for an upper arm: further off, and a sleeve hides where it is
SLEEVE = 40.               # and this far off it is no arm
LOOSE_HAND = 9.            # mm between the fitted hand and the surface, at 1.75 m
CHECK, WRONG, WRONG_CENTRE = .025, .04, .03     # of the character's height


def not_ready() -> str | None:
    """Why the default cannot run here, or None. The routes ask this before they use the fit by themselves."""
    python, root = os.environ.get("RAC_GNM_PYTHON"), os.environ.get("RAC_GNM_ROOT")
    if not python or not root:
        return "RAC_GNM_PYTHON and RAC_GNM_ROOT are not both set (docs/BODY_FIT.md)"
    if not Path(python).is_file():
        return f"RAC_GNM_PYTHON is not a file: {python}"
    if not (Path(root) / BODY_README).is_file():
        return f"RAC_GNM_ROOT is not a GNM checkout with GNM Body, 2026-12-21 or later: {root}"
    return None


def add_cli(commands) -> None:
    p = commands.add_parser("body-fit", help="Check a rig's joints against a human body fitted inside the mesh (CPU)")
    p.add_argument("character", type=Path, nargs="?", help="GLB, rigged or not, standing with its arms anywhere from down to a T")
    p.add_argument("output", type=Path, nargs="?", help="New review directory")
    p.add_argument("--check", action="store_true", help="Only say whether GNM is set up here; exit 1 if it is not")
    p.add_argument("--landmarks", type=Path,
                   help="humanoid-landmarks.json made from this mesh: check these joints and write a corrected copy")
    p.add_argument("--seeds", type=int, default=2, help="Independent fits; where they disagree a joint is not judged")
    p.add_argument("--python", default=os.environ.get("RAC_GNM_PYTHON") or sys.executable,
                   help="GNM interpreter (default: RAC_GNM_PYTHON)")
    p.add_argument("--gnm-root", type=Path, default=os.environ.get("RAC_GNM_ROOT") or None,
                   help="Google GNM checkout with GNM Body, 2026-12-21 or later (default: RAC_GNM_ROOT)")
    p.add_argument("--cache-dir", type=Path, help="GNM weights cache")
    p.add_argument("--reuse", type=Path, help="An earlier output of this same mesh: judge again without fitting again")


# ---------------------------------------------------------------- the surface

def read_character(path: Path):
    """Triangle corners at rest (glTF frame, metres) and the rig's joints by their usual names."""
    doc, binary = _read(path.read_bytes(), [], path.name)
    world, out = _world(doc), []
    for i, node in enumerate(doc["nodes"]):
        if "mesh" not in node:
            continue
        for q in doc["meshes"][node["mesh"]]["primitives"]:
            if q.get("mode", 4) != 4:
                continue
            p = accessor(doc, binary, q["attributes"]["POSITION"]).astype(float)
            if "skin" in node and "JOINTS_0" in q["attributes"]:
                skin = doc["skins"][node["skin"]]
                inverse = (accessor(doc, binary, skin["inverseBindMatrices"]).reshape(-1, 4, 4).transpose(0, 2, 1)
                           if "inverseBindMatrices" in skin else np.tile(np.eye(4), (len(skin["joints"]), 1, 1)))
                at = np.stack([world[j] @ m for j, m in zip(skin["joints"], inverse)])
                h, moved = np.c_[p, np.ones(len(p))], np.zeros_like(p)
                for s in range(8):
                    if f"JOINTS_{s}" not in q["attributes"]:
                        break
                    j = accessor(doc, binary, q["attributes"][f"JOINTS_{s}"]).astype(int)
                    w = accessor(doc, binary, q["attributes"][f"WEIGHTS_{s}"])
                    for k in range(4):
                        moved += w[:, k:k + 1] * np.einsum("nij,nj->ni", at[j[:, k]][:, :3], h)
                p = moved
            else:
                p = p @ world[i][:3, :3].T + world[i][:3, 3]
            out.append(p[faces(doc, binary, q)])
    if not out:
        raise ValueError("No triangles in this file")
    rig = {}
    if doc.get("skins"):
        rig = {name: world[i][:3, 3] for name, i in bone_map(doc).items()}
    return np.concatenate(out), rig


def scatter(corners, count, rng):
    """Points spread evenly over the surface, with the normals the file claims."""
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(cross, axis=1)
    if not size.sum() > 0:
        raise ValueError("The mesh has no area")
    i = rng.choice(len(corners), count, p=size / size.sum())
    u, v = np.sqrt(rng.random(count)), rng.random(count)
    points = np.einsum("nk,nkj->nj", np.c_[1 - u, u * (1 - v), u * v], corners[i])
    return points, cross[i] / size[i, None]


def outside(points, normals, dense, height):
    """Which points the open air touches, and their normals turned to face it.

    AI meshes come with parts inside out, linings, mouth bags and ink shells. Fill the air from outside in small
    cells: a point with air on neither side is hidden, and one with air only behind it is inside out."""
    from scipy import ndimage

    cell = .007 * height
    low = dense.min(0) - 3 * cell
    shape = np.ceil((dense.max(0) - low) / cell).astype(int) + 4
    solid = np.zeros(shape, bool)
    solid[tuple(((dense - low) / cell).astype(int).T)] = True
    label, _ = ndimage.label(~solid)
    air = label == label[0, 0, 0]

    def open_at(step):
        touched = np.zeros(len(points), bool)
        for k in (1.4, 2.1):
            at = np.clip(((points + k * step * cell * normals - low) / cell).astype(int), 0, shape - 1)
            touched |= air[tuple(at.T)]
        return touched

    def clear(step, reach=150):
        """How far, in cells, the way out stays free of any other surface; 150 cells is the whole height."""
        far, going = np.full(len(points), reach), np.ones(len(points), bool)
        for k in range(2, reach):
            at = ((points + (k + .4) * step * cell * normals - low) / cell).astype(int)
            inside = ((at >= 0) & (at < shape)).all(1)
            hit = np.zeros(len(points), bool)
            hit[inside] = solid[tuple(at[inside].T)]
            far[going & hit] = k
            going &= inside & ~hit
        return far

    front, back = open_at(1), open_at(-1)
    # A sleeve with a hole in it lets the air in, so both sides are open: then the way out is the clear one.
    ahead, behind = clear(1), clear(-1)
    sky = behind.max(initial=0)
    wrong = (back & ~front) | (back & front & (((behind == sky) & (ahead < sky)) | (behind > 2 * ahead + 5)))
    return front | back, normals * np.where(wrong, -1., 1.)[:, None], float(wrong.sum() / max(1, (front | back).sum()))


def facing_forward(points, height):
    """False when the character looks down -Z: the feet reach further that way from the lower legs.

    The leg's middle is read where it is slimmest front to back, between ankle and knee. A big boot is as deep at the
    ankle as at the sole, and its toe cap pulled the middle forward until a goblin seemed to stand back to front."""
    low = points[points[:, 1] < .035 * height]
    slim, middle = np.inf, None
    for share in np.arange(.06, .25, .02):
        ring = points[(points[:, 1] > share * height) & (points[:, 1] < (share + .03) * height), 2]
        if len(ring) >= 20:
            near, far = np.percentile(ring, (2, 98))
            if far - near < slim:
                slim, middle = far - near, (near + far) / 2
    if len(low) < 20 or middle is None:
        return True
    return np.percentile(low[:, 2], 98) - middle >= middle - np.percentile(low[:, 2], 2)


def surface(corners, count=60000, seed=0):
    rng = np.random.default_rng(seed)
    low = corners[..., 1].min()
    corners = corners - [0, low, 0]
    height = corners[..., 1].max()
    if not .3 < height < 4:
        raise ValueError(f"The character is {height:.2f} m tall; expected metres, standing up along Y")
    points, normals = scatter(corners, 3 * count, rng)
    dense, _ = scatter(corners, 1_500_000, rng)
    seen, normals, flipped = outside(points, normals, dense, height)
    if seen.sum() < 5000:
        raise ValueError("Almost none of the surface faces the open air; is this one closed body?")
    points, normals = points[seen][:count], normals[seen][:count]
    if not facing_forward(points, height):
        raise ValueError("The character faces -Z. Turn it to face +Z (glTF's front) first")
    return dict(points=points, normals=normals), dict(height_m=float(height), floor_m=float(low),
                                                      hidden=float(1 - seen.mean()), inside_out=flipped)


# ---------------------------------------------------------------- from GNM's joints to a game skeleton's

def game_joints(joints: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """GNM's fitted joints as a game skeleton's: the same place along the spine, not the same joint number.

    Only the height along the spine is borrowed. How far forward each joint lies is the fitted spine's own curve."""
    ups, at, out = np.array(list(GNM_CHAIN.values())), np.stack([joints[n] for n in GNM_CHAIN]), {}
    for name in CHAIN:
        k = int(np.clip(np.searchsorted(ups, GAME_CHAIN[name]) - 1, 0, len(ups) - 2))
        t = (GAME_CHAIN[name] - ups[k]) / (ups[k + 1] - ups[k])        # past the head joint it runs on along the neck
        out[name] = at[k] + t * (at[k + 1] - at[k])
    for s, side in SIDES:
        for game, gnm in LIMBS.items():
            out[f"{game}_{s}"] = joints[f"{side}_{gnm}"]
    return out


def believable(run: dict, height: float) -> list[str]:
    """Why this fit must not be used; empty when it may."""
    off, scale = run["off_mm"], 1.75 / height

    def part(*names):
        return max(v for k, v in off.items() if k in names) * scale

    # Not the neck: a hood or a high collar hides it, and the head and chest either side of it hold it in place.
    checks = (("head", part("head"), 16), ("torso", part("hips", "spine_1", "spine_2", "spine_3"), 24),
              ("left arm", part("left_arm", "left_elbow"), SLEEVE), ("right arm", part("right_arm", "right_elbow"), SLEEVE),
              ("left leg", part("left_leg", "left_knee"), 24), ("right leg", part("right_leg", "right_knee"), 24))
    return [f"{name}: the body misses the surface by {value:.0f} mm (limit {limit})"
            for name, value, limit in checks if value > limit]


def loose_hands(run: dict, height: float) -> set[str]:
    """Wrists not to be judged: a hand that did not lock on slides along the arm (Ennix's beside his coat, 5 cm)."""
    return {f"hand_{s}" for s, side in SIDES if run["off_mm"][f"{side}_hand"] * 1.75 / height > LOOSE_HAND}


def loose_arms(run: dict, height: float) -> set[str]:
    """Joints of an arm in a thick or rolled-up sleeve: it says nothing about that arm, and nothing against the rest of the
    body. One sleeve 1 mm over the limit had cost Ennix his hips, neck and head."""
    return {f"{joint}_{s}" for s, side in SIDES for joint in ("upperarm", "lowerarm", "hand")
            if max(run["off_mm"][f"{side}_{n}"] for n in ("arm", "elbow")) * 1.75 / height > LOOSE_ARM}


def judge(rig: dict, fitted: dict, spread: dict, height: float, loose=()) -> list[dict]:
    rows = []
    for name in fitted:
        if name not in rig:
            continue
        d = np.asarray(rig[name]) - fitted[name]
        far = float(np.linalg.norm(d))
        if name in loose or spread[name] > .012 * height:
            verdict = "unsure"
        elif far > (WRONG_CENTRE if name in CHAIN else WRONG) * height:
            verdict = "wrong"
        else:
            verdict = "check" if far > CHECK * height else "ok"
        rows.append(dict(joint=name, verdict=verdict, off_cm=round(far * 100, 1),
                         up_cm=round(float(d[1]) * 100, 1), out_cm=round(float(d[0]) * (-100 if name.endswith("_r") else 100), 1),
                         forward_cm=round(float(d[2]) * 100, 1), fits_agree_to_cm=round(spread[name] * 100, 1)))
    return rows


# ---------------------------------------------------------------- correcting a landmark file

def _to_blender(p, floor):
    return [float(p[0]), float(-p[2]), float(p[1] + floor)]


def _from_blender(p, floor):
    return np.array([p[0], p[2] - floor, -p[1]])


def correct_landmarks(marks: dict, fitted: dict, rows: list[dict], floor: float) -> tuple[dict, list[str]]:
    """Move the joints a body knows better than a slice does.

    The centre line is always moved: the landmark step only places it at a share of the total height, hair and hat
    included. An arm or leg joint is measured there, so it moves only when it is plainly wrong, and then on both
    sides. Fingers are never moved by this step except to go along with their wrist."""
    out, joints = copy.deepcopy(marks), marks["joints"]
    new = {k: np.asarray(v, float) for k, v in joints.items()}
    verdict, moved = {r["joint"]: r["verdict"] for r in rows}, []

    def put(name, value):
        new[name] = np.asarray(value, float)
        moved.append(name)

    for name in CHAIN:                      # up and depth only: left and right stay on the character's own middle
        if verdict.get(name) not in (None, "unsure"):
            put(name, [joints[name][0], *_to_blender(fitted[name], floor)[1:]])
    if "head" in moved and "head_end" in new:
        new["head_end"] = np.array([new["head"][0], new["head"][1], new["head_end"][2]])
    for limb in LIMBS:
        pair = [f"{limb}_{s}" for s, _ in SIDES]
        if any(verdict.get(n) == "wrong" for n in pair) and all(verdict.get(n) not in (None, "unsure") for n in pair):
            for n in pair:
                put(n, _to_blender(fitted[n], floor))
    if "pelvis" in moved and "spine_05" in new and "thigh_l" in new:
        # Hip joints above the pelvis turn the hips inside out. Keep it as far over them as a body has it, and the
        # lower spine's shares of the way up.
        least = max(new["thigh_l"][2], new["thigh_r"][2]) + (
            GAME_CHAIN["pelvis"] - GAME_HIP) * marks["height_m"]
        if new["pelvis"][2] < least:
            low, top = new["pelvis"][2], new["spine_05"][2]
            for name in CHAIN[:5]:
                new[name][2] = least + (new[name][2] - low) * (top - least) / (top - low)
    hand_parts = ("thumb", "index", "middle", "ring", "pinky", "hand_end")
    for s, _ in SIDES:
        if f"hand_{s}" in moved:
            shift = new[f"hand_{s}"] - np.asarray(joints[f"hand_{s}"], float)
            for n in new:
                if n.endswith(f"_{s}") and n.startswith(hand_parts):
                    new[n] = new[n] + shift
        for limb, a, b in (("upperarm", "upperarm", "lowerarm"), ("lowerarm", "lowerarm", "hand"),
                           ("thigh", "thigh", "calf"), ("calf", "calf", "foot")):
            for k in (1, 2):
                n = f"{limb}_twist_0{k}_{s}"
                if n in new:
                    new[n] = new[f"{a}_{s}"] + (new[f"{b}_{s}"] - new[f"{a}_{s}"]) * k / 3
        for n, source in ((f"ik_foot_{s}", f"foot_{s}"), (f"ik_hand_{s}", f"hand_{s}")):
            if n in new:
                shift = new[source] - np.asarray(joints[source], float)
                new[n] = new[n] + shift
                if f"{n}_end" in new:
                    new[f"{n}_end"] = new[f"{n}_end"] + shift
    if "hand_r" in moved:
        for n in ("ik_hand_gun", "ik_hand_gun_end"):
            if n in new:
                new[n] = new[n] + new["hand_r"] - np.asarray(joints["hand_r"], float)
    out["joints"] = {k: [float(x) for x in v] for k, v in new.items()}
    out["reviewed_by"], out["review_status"] = None, "derived_pending_overlay_review"
    out["body_fit"] = {"moved": moved, "model": "GNM v4 Body"}
    out.setdefault("notes", []).append("body-fit moved: " + (", ".join(moved) or "nothing"))
    return out, moved


# ---------------------------------------------------------------- the picture

BONES = [("pelvis", "spine_01"), ("spine_01", "spine_02"), ("spine_02", "spine_03"), ("spine_03", "spine_04"),
         ("spine_04", "spine_05"), ("spine_05", "neck_01"), ("neck_01", "neck_02"), ("neck_02", "head"),
         *[(a + s, b + s) for s in ("_l", "_r") for a, b in (("clavicle", "upperarm"), ("upperarm", "lowerarm"),
           ("lowerarm", "hand"), ("thigh", "calf"), ("calf", "foot"))],
         ("spine_05", "clavicle_l"), ("spine_05", "clavicle_r"), ("pelvis", "thigh_l"), ("pelvis", "thigh_r")]


def picture(path, corners, floor, skeletons, title, height=1100):
    """Front and side: the character in grey with each skeleton drawn through it. skeletons: (label, colour, joints)."""
    from PIL import Image, ImageDraw
    from .flat_view import rasterize

    c = corners - [0, floor, 0]
    scale = (height - 110) / c[..., 1].max()
    normal = np.cross(c[:, 1] - c[:, 0], c[:, 2] - c[:, 0])
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    middle, sheets = np.median(c.reshape(-1, 3), 0), []
    for across, depth, sign in ((0, 2, 1), (2, 0, -1)):
        span = np.abs(c[..., across] - middle[across]).max()
        width = int(2 * span * scale) + 80

        def flat(p):
            return np.stack([width / 2 + (p[..., across] - middle[across]) * scale, height - 30 - p[..., 1] * scale], -1)

        ids, _, _ = rasterize(flat(c).reshape(-1, 2), -sign * c[..., depth].reshape(-1),
                              np.arange(len(c) * 3).reshape(-1, 3), (height, width))
        shade = 150 + 80 * np.abs(normal[:, depth]) + 15 * normal[:, 1]
        image = np.full((height, width), 255.)
        image[ids >= 0] = shade[ids[ids >= 0]]
        sheet = Image.fromarray(np.repeat(np.clip(image, 0, 255).astype(np.uint8)[..., None], 3, 2))
        draw = ImageDraw.Draw(sheet)
        for _, colour, joints in skeletons:
            for a, b in BONES:
                if a in joints and b in joints:
                    draw.line([tuple(flat(joints[a])), tuple(flat(joints[b]))], fill=colour, width=4)
            for n in {n for pair in BONES for n in pair} & set(joints):
                x, y = flat(joints[n])
                draw.ellipse((x - 6, y - 6, x + 6, y + 6), fill=colour, outline="white")
        sheets.append(sheet)
    whole = Image.new("RGB", (sum(s.width for s in sheets), height), "white")
    x = 0
    for s in sheets:
        whole.paste(s, (x, 0))
        x += s.width
    draw = ImageDraw.Draw(whole)
    draw.text((14, 10), title, fill="black", font_size=24)
    x = 14
    for label, colour, _ in skeletons:
        draw.rectangle((x, 48, x + 22, 66), fill=colour)
        draw.text((x + 30, 44), label, fill="black", font_size=20)
        x += 60 + int(draw.textlength(label, font_size=20))
    whole.save(path)


# ---------------------------------------------------------------- the command

def _environment(args):
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="-1", JAX_PLATFORMS="cpu")
    env.pop("PYTHONPATH", None)
    if args.gnm_root:
        root = Path(args.gnm_root).resolve(strict=True)
        if not (root / BODY_README).is_file():
            raise ValueError("This GNM checkout has no GNM Body; use one from 2026-12-21 or later")
        env["PYTHONPATH"] = str(root)
    if args.cache_dir:
        env["GNM_CACHE_DIR"] = str(args.cache_dir.resolve())
    return env


def assess(fit: Path, height: float) -> tuple[dict, dict, dict, list[str]]:
    """The chosen fit as game joints, how far the seeds spread, its own report, and why not to use it."""
    runs = json.loads((fit / "runs.json").read_text(encoding="utf-8"))
    with np.load(fit / "fit.npz", allow_pickle=False) as data:
        names, joints = [str(n) for n in data["joint_names"]], data["joints"]
    each = [game_joints(dict(zip(names, j))) for j in joints]
    good = [i for i, r in enumerate(runs) if not believable(r, height)]
    best = min(good or range(len(runs)), key=lambda i: runs[i]["loss"])
    spread = {n: max(float(np.linalg.norm(e[n] - each[best][n])) for e in each) for n in each[best]}
    return each[best], spread, runs[best], [] if good else believable(runs[best], height)


def run(args: argparse.Namespace) -> dict:
    if not args.character or not args.output:
        raise ValueError("Give a character GLB and a new output directory")
    source, out = args.character.resolve(strict=True), args.output.resolve()
    if not 1 <= args.seeds <= 5:
        raise ValueError("--seeds is 1 to 5")
    digest = sha256_file(source)
    corners, rig = read_character(source)
    points, facts = surface(corners)
    height, floor = facts["height_m"], facts["floor_m"]
    rig = {k: np.asarray(v) - [0, floor, 0] for k, v in rig.items()}
    marks = None
    if args.landmarks:
        marks = json.loads(args.landmarks.read_text(encoding="utf-8-sig"))
        if abs(marks["height_m"] - height) > .02 * height:
            raise ValueError(f"The landmarks are for a {marks['height_m']:.2f} m mesh; this one is {height:.2f} m")
        rig = {k: _from_blender(v, floor) for k, v in marks["joints"].items()}
    if all(f"{n}_{s}" in rig for n in ("upperarm", "hand") for s in "lr"):
        for s, side in SIDES:
            points[f"guide_{side}"] = rig[f"hand_{s}"] - rig[f"upperarm_{s}"]
    out.mkdir(parents=True, exist_ok=False)
    (out / ".rac-keep").write_text("Pending rig review\n", encoding="utf-8")
    worker = Path(__file__).with_name("body_fit_worker.py").resolve()
    report = {"source": str(source), "source_sha256": digest, "model": "GNM v4 Body (preview)", "surface": facts,
              "worker_sha256": sha256_file(worker), "approved": False, "status": "running"}
    write_json(out / "body-fit.json", report)
    try:
        fit = out
        if args.reuse:
            fit = args.reuse.resolve(strict=True)
            if json.loads((fit / "body-fit.json").read_text(encoding="utf-8"))["source_sha256"] != digest:
                raise ValueError("--reuse is a fit of another mesh")
            report["reused"] = str(fit)
        else:
            np.savez(out / "surface.npz", **points)
            with (out / "fit.log").open("xb") as log:
                subprocess.run([args.python, "-P", str(worker), str(out / "surface.npz"), str(out), str(args.seeds)],
                               env=_environment(args), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, check=True)
        fitted, spread, chosen, why_not = assess(fit, height)
    except Exception as exc:
        report.update(status="failed", error=str(exc))
        write_json(out / "body-fit.json", report)
        raise ValueError(f"The body fit failed ({exc}). See {out / 'fit.log'}") from exc
    rows = [] if why_not else judge(rig, fitted, spread, height, loose_hands(chosen, height) | loose_arms(chosen, height))
    report.update(chosen_fit={k: chosen[k] for k in ("seed", "start", "loss", "off_mm", "unexplained")},
                  usable=not why_not, why_not=why_not, joints=rows,
                  body_joints={k: [round(float(x), 4) for x in v + np.array([0, floor, 0])] for k, v in fitted.items()})
    skeletons = [("body fit", (30, 110, 220), fitted)]
    if rig:
        skeletons.insert(0, ("this rig", (235, 120, 0), rig))
    if marks and not why_not:
        fixed, moved = correct_landmarks(marks, fitted, rows, floor)
        fixed["body_fit"]["source_landmarks_sha256"] = sha256_file(args.landmarks)
        write_json(out / "humanoid-landmarks-body.json", fixed)
        report["landmarks"] = {"source": str(args.landmarks.resolve()), "moved": moved,
                               "corrected": str(out / "humanoid-landmarks-body.json")}
    picture(out / "body-fit.png", corners, floor, skeletons, source.stem + (" - NOT USABLE" if why_not else ""))
    wrong = [r for r in rows if r["verdict"] == "wrong"]
    report["flags"] = (["Not a body this can judge: " + "; ".join(why_not)] if why_not else
                       [f"{r['joint']} is {r['off_cm']} cm from where a body has it "
                        f"({abs(r['up_cm'])} cm too {'high' if r['up_cm'] > 0 else 'low'})" for r in wrong])
    report["status"] = "not_applicable" if why_not else "pending_visual_review"
    write_json(out / "body-fit.json", report)
    return {k: report[k] for k in ("status", "usable", "flags")} | {
        "picture": str(out / "body-fit.png"), "report": str(out / "body-fit.json"),
        "landmarks": report.get("landmarks", {}).get("corrected")}
