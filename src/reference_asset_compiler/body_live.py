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

from .face_rig import PAGE, _handler, page_files
from .io import sha256_file
from .polish_glb import read_glb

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
             **{f"/{n}": PAGE / n for n in ("body.js", "solve.js", "face.js")},
             **{f"/model/{MODELS[k][0]}": p for k, p in models.items()}}
    report = {"url": "http://127.0.0.1:%d/" % args.port, "glb": str(glb), "bones_found": len(info["bones"]),
              "face_shapes": info["face_shapes"],
              "models": {k: {"path": str(p), "sha256": sha256_file(p)} for k, p in models.items()}}
    if not serve:
        return {**report, "files": files}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), partial(_handler(glb, models["face"], PAGE, files=files)))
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
    return report
