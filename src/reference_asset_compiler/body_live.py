"""``rac body-live``: a local page where a webcam drives a rigged character's whole body, hands and face.

The character is any GLB with a humanoid skeleton. Bones are found by name (Unreal's Manny, Mixamo, VRM and
common hand-made names) and everything else is measured from the rest pose, so there is nothing to set up. Face
shapes from ``rac face-rig``, or ARKit-named ones, follow the face. When the camera shows only a face, the page
does just the face. MediaPipe runs in the browser tab; nothing leaves the computer.
"""

from __future__ import annotations

import argparse
from functools import partial
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import re

import numpy as np

from .face_rig import PAGE, TongueWorker, _handler, add_tongue_args, page_files, tongue_command
from .io import sha256_file
from .polish_glb import append_accessor, read_glb, write_glb

MODELS = {
    "face": ("face_landmarker.task", "RAC_FACE_LANDMARKER"),
    "pose": ("pose_landmarker.task", "RAC_POSE_LANDMARKER"),
    "hand": ("hand_landmarker.task", "RAC_HAND_LANDMARKER"),
}
# Names after lower-casing and dropping everything but letters and digits. {s} is l/r or left/right.
_CENTRE = {"pelvis": ["pelvis", "hips", "hip", "jbipchips"], "head": ["head", "jbipchead"],
           "neck": ["neck01", "neck", "neck1", "jbipcneck"]}
_SIDED = {
    "clavicle": ["clavicle{s}", "{s}shoulder", "shoulder{s}", "{s}clavicle", "jbip{s}shoulder", "{s}collar"],
    "upperarm": ["upperarm{s}", "{s}arm", "{s}upperarm", "jbip{s}upperarm", "arm{s}", "{s}shldr"],
    "lowerarm": ["lowerarm{s}", "{s}forearm", "forearm{s}", "{s}lowerarm", "jbip{s}lowerarm"],
    "hand": ["hand{s}", "{s}hand", "jbip{s}hand"],
    "thigh": ["thigh{s}", "{s}upleg", "{s}upperleg", "upperleg{s}", "jbip{s}upperleg", "{s}thigh"],
    "calf": ["calf{s}", "{s}leg", "{s}lowerleg", "lowerleg{s}", "shin{s}", "jbip{s}lowerleg", "{s}shin", "{s}calf"],
    "foot": ["foot{s}", "{s}foot", "jbip{s}foot"],
    "ball": ["ball{s}", "{s}toebase", "toe{s}", "{s}toes", "{s}toe", "jbip{s}toebase"],
}
_FINGER = {"thumb": ["thumb"], "index": ["index"], "middle": ["middle"], "ring": ["ring"], "pinky": ["pinky", "little"]}
NEEDED = ["pelvis", "head"] + [f"{n}_{s}" for s in "lr" for n in
                               ("upperarm", "lowerarm", "hand", "thigh", "calf", "foot")]


def _plain(name: str) -> str:
    name = re.sub(r"^.*(mixamorig\d*|bip0*1)", "", name, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", name.lower())


def bone_map(doc: dict, given: dict[str, int] | None = None) -> dict[str, int]:
    """Canonical bone name -> glTF node index, for the skeleton that carries most of the character.

    `given` holds the bones the user named; they win over the search."""
    skins = doc.get("skins", [])
    if not skins:
        raise ValueError("This character has no skeleton. Rig it first (scripts/run_rig_candidate.ps1), or use "
                         "rac face-live for a face alone")
    joints = max(skins, key=lambda s: len(s["joints"]))["joints"]
    known: dict[str, int] = {}
    for i in joints:
        known.setdefault(_plain(doc["nodes"][i].get("name", "")), i)
    found: dict[str, int] = {}

    def pick(canonical, names):
        for n in names:
            if n in known:
                found[canonical] = known[n]
                return

    for canonical, names in _CENTRE.items():
        pick(canonical, names)
    for s, word in (("l", "left"), ("r", "right")):
        for canonical, names in _SIDED.items():
            pick(f"{canonical}_{s}", [n.format(s=x) for n in names for x in (s, word)])
        for finger, names in _FINGER.items():
            for k in range(1, 4):
                pick(f"{finger}_0{k}_{s}", [form.format(f=n, k=k, s=x) for n in names for x in (s, word)
                                           for form in ("{f}0{k}{s}", "{s}hand{f}{k}", "{f}{k}{s}", "jbip{s}{f}{k}")])
        for part in ("upperarm", "lowerarm"):
            for k in (1, 2):
                pick(f"{part}_twist_0{k}_{s}", [f"{part}twist0{k}{s}"])
    found.update(given or {})
    missing = [n for n in NEEDED if n not in found]
    if missing:
        raise ValueError("Could not find these bones by name: %s. The skeleton has: %s. Give the right ones with "
                         "--bone %s=<name in the file>" % (", ".join(missing), ", ".join(
                             doc["nodes"][i].get("name", str(i)) for i in joints[:40]), missing[0]))
    return found


def rig_info(doc: dict, name: str, chosen: list[str] = ()) -> dict:
    """What the page needs to know about the character."""
    by_name = {n.get("name"): i for i, n in enumerate(doc["nodes"])}
    given = {}
    for item in chosen:
        canonical, _, actual = item.partition("=")
        if actual not in by_name:
            raise ValueError("--bone %s: the file has no bone named %r" % (item, actual))
        given[canonical] = by_name[actual]
    bones = bone_map(doc, given)
    shapes = sorted({t for m in doc["meshes"] for t in m.get("extras", {}).get("targetNames", [])})
    return {"character": name, "bones": bones, "face_shapes": len(shapes)}


def add_cli(commands) -> None:
    live = commands.add_parser("body-live", help="Serve a local page where your webcam drives a rigged character")
    live.add_argument("glb", type=Path, help="A rigged character GLB (scripts/blender/body_live_export.py makes a light one)")
    for kind, (file, variable) in MODELS.items():
        live.add_argument(f"--{kind}-model", type=Path,
                          help="MediaPipe %s (default: %s)%s" % (file, variable, "; optional" if kind == "hand" else ""))
    live.add_argument("--bone", action="append", default=[], metavar="PART=NAME",
                      help="Name a bone the search missed, such as upperarm_l=ArmL")
    live.add_argument("--name", help="Character name shown on the page (default: from the file name)")
    live.add_argument("--port", type=int, default=5289)
    live.add_argument("--no-browser", action="store_true")
    live.add_argument("--takes", type=Path, help="Folder for recorded takes (default: takes, beside the character)")
    add_tongue_args(live)
    bake = commands.add_parser("body-take", help="Put a recorded take on its character: an animated GLB for any engine")
    bake.add_argument("take", type=Path, help="A take folder, or its motion.json")
    bake.add_argument("--glb", type=Path, help="Another file of the same character (default: the one it was recorded with)")
    bake.add_argument("--out", type=Path, help="Default: character.glb in the take folder")
    bake.add_argument("--fps", type=float, default=30)
    bake.add_argument("--start", type=float, default=0, help="Seconds into the take")
    bake.add_argument("--end", type=float, help="Seconds into the take")


def _trs(node: dict) -> None:
    """An animated node may not carry a matrix: split it into translation, rotation and scale."""
    if "matrix" not in node:
        return
    m = np.array(node.pop("matrix"), float).reshape(4, 4).T
    scale = np.linalg.norm(m[:3, :3], axis=0) * (-1 if np.linalg.det(m[:3, :3]) < 0 else 1)
    r = m[:3, :3] / scale
    k = np.array([[r[0, 0] - r[1, 1] - r[2, 2], 0, 0, 0], [r[1, 0] + r[0, 1], r[1, 1] - r[0, 0] - r[2, 2], 0, 0],
                  [r[2, 0] + r[0, 2], r[2, 1] + r[1, 2], r[2, 2] - r[0, 0] - r[1, 1], 0],
                  [r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1], np.trace(r)]])
    q = np.linalg.eigh(k)[1][:, -1]
    node.update(translation=m[:3, 3].tolist(), rotation=(q / np.linalg.norm(q)).tolist(), scale=scale.tolist())


def bake_take(args: argparse.Namespace) -> dict:
    """The motion of a take as an animation inside the character's own file, at an even frame rate."""
    motion = args.take / "motion.json" if args.take.is_dir() else args.take
    take = json.loads(motion.read_text(encoding="utf-8"))
    if take.get("format") != "rac-take" or len(take.get("frames", [])) < 2:
        raise ValueError(f"{motion} is not a recorded take")
    source = args.glb or Path(json.loads((motion.parent / "character.json").read_text(encoding="utf-8"))["glb"])
    doc, binary = read_glb(source.read_bytes())
    buffer, frames = bytearray(binary), take["frames"]
    t = np.array([f["t"] for f in frames], float)
    first, last = max(args.start, t[0]), min(args.end if args.end is not None else t[-1], t[-1])
    if last - first < 1 / args.fps:
        raise ValueError("Nothing to bake between %.2f and %.2f s; the take lasts %.2f s" % (first, last, t[-1]))
    at = np.arange(first, last + 1e-6, 1 / args.fps)
    if max(int(i) for f in frames[:1] for i in f["bones"]) >= len(doc["nodes"]):
        raise ValueError(f"{source.name} is not the character this take was recorded with")
    after = np.clip(np.searchsorted(t, at), 1, len(t) - 1)
    u = ((at - t[after - 1]) / np.maximum(t[after] - t[after - 1], 1e-6))[:, None]

    def even(v):
        return v[after - 1] * (1 - u) + v[after] * u

    times = append_accessor(doc, buffer, at - at[0], "SCALAR", target=None)
    samplers, channels = [], []

    def key(node, path, values, kind):
        samplers.append({"input": times, "output": append_accessor(doc, buffer, values, kind, target=None), "interpolation": "LINEAR"})
        channels.append({"sampler": len(samplers) - 1, "target": {"node": node, "path": path}})

    for i in frames[0]["bones"]:
        v = np.array([f["bones"][i] for f in frames], float)
        for k in range(1, len(v)):                         # q and -q are the same turn: keep to one side
            if v[k] @ v[k - 1] < 0:
                v[k] = -v[k]
        _trs(doc["nodes"][int(i)])
        rest = np.array(doc["nodes"][int(i)].get("rotation", [0, 0, 0, 1]), float)
        if (np.abs(v @ rest) < 1 - 1e-7).any():
            v = even(v)
            key(int(i), "rotation", v / np.linalg.norm(v, axis=1, keepdims=True), "VEC4")
    for i in frames[0]["moves"]:
        _trs(doc["nodes"][int(i)])
        key(int(i), "translation", even(np.array([f["moves"][i] for f in frames], float)), "VEC3")
    shaped = 0
    for i, node in enumerate(doc["nodes"]):
        names = doc["meshes"][node["mesh"]].get("extras", {}).get("targetNames") if "mesh" in node else None
        if names:
            key(i, "weights", even(np.array([[f["shapes"].get(n, 0) for n in names] for f in frames], float)).ravel(), "SCALAR")
            shaped += 1
    for view in doc["bufferViews"]:
        if view.get("target", 0) is None:
            del view["target"]
    doc.setdefault("animations", []).append({"name": motion.parent.name or "take", "samplers": samplers, "channels": channels})
    doc["buffers"][0]["byteLength"] = len(buffer)
    out = args.out or motion.parent / "character.glb"
    if out.resolve() == source.resolve():
        raise ValueError("--out would overwrite the character")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(write_glb(doc, bytes(buffer)))
    return {"out": str(out), "character": str(source), "seconds": round(float(at[-1] - at[0]), 3), "frames": len(at),
            "fps": args.fps, "bones": len(channels) - shaped - len(frames[0]["moves"]), "meshes_with_a_face": shaped,
            "sha256": sha256_file(out)}


def live(args: argparse.Namespace, serve=True) -> dict:
    glb = args.glb.resolve(strict=True)
    doc, _ = read_glb(glb.read_bytes())
    info = rig_info(doc, args.name or re.split(r"[-_]", glb.stem)[0], args.bone)
    models = {}
    for kind, (file, variable) in MODELS.items():
        given = getattr(args, f"{kind}_model") or os.environ.get(variable)
        if given and Path(given).is_file():
            models[kind] = Path(given).resolve()
        elif given or kind != "hand":
            raise ValueError("Give --%s-model %s or set %s (see docs/BODY_LIVE.md)" % (kind, file, variable))
    missing = [str(p) for p in page_files(PAGE).values() if not p.is_dir()]
    if missing:
        raise ValueError("Page libraries missing; run: npm ci --prefix scripts/face_live")
    info["hands"] = "hand" in models
    files = {"/": PAGE / "body.html", "/index.html": PAGE / "body.html", "/character.glb": glb,
             "/rig.json": json.dumps(info).encode(),
             **{f"/{n}": PAGE / n for n in ("body.js", "solve.js", "lift.js", "face.js", "tongue.js", "record.js")},
             **{f"/model/{MODELS[k][0]}": p for k, p in models.items()}}
    report = {"url": "http://127.0.0.1:%d/" % args.port, "glb": str(glb), "bones_found": len(info["bones"]),
              "face_shapes": info["face_shapes"],
              "models": {k: {"path": str(p), "sha256": sha256_file(p)} for k, p in models.items()}}
    command, env, report["tongue"] = tongue_command(args)
    takes = (args.takes or glb.parent / "takes").resolve()
    report["takes"] = str(takes)
    if not serve:
        return {**report, "files": files}
    tongue = TongueWorker(command, env) if command else None
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(_handler(glb, models["face"], PAGE, tongue=tongue, files=files,
                                                                              takes=takes)))
    print(json.dumps(report, indent=2), flush=True)
    if not args.no_browser:
        import webbrowser

        webbrowser.open(report["url"])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if tongue:
            tongue.close()
    return report
