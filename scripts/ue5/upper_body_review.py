"""Copy the running blend grid and key only reviewed upper-body rotations."""

import hashlib
import json
import os
import sys
from pathlib import Path

import unreal

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sprint_review as sprint


def install():
    base = Path(os.environ["RAC_UPPER_BASE"])
    work = Path(os.environ["RAC_UPPER_OUT"])
    version = os.environ["RAC_UPPER_VERSION"]
    if version[:1] != "V" or not version[1:].isdigit():
        raise ValueError("Use a new numbered version")
    job = json.loads((base / "job.json").read_text())
    ue = job["unreal"]
    receipt = json.loads((base / "import.json").read_text())
    if not ue.get("review_running_cuts") or ue["mesh"] != receipt["mesh"]["path"]:
        raise ValueError("Expected the isolated pivot review")
    packet = work / (version + ".json")
    data = json.loads(packet.read_text())
    if hashlib.sha256((work / "raw.json").read_bytes()).hexdigest() != data["source_sha256"]:
        raise ValueError("Source grid changed")
    out = work / version
    lib = unreal.EditorAssetLibrary
    folder = "/Game/RAC/GameReview/Ennix/" + version + "/Anims"
    if lib.does_directory_exist(folder) or out.exists():
        raise ValueError("Use a fresh version")
    out.mkdir()
    sprint.ci.MESH = ue["mesh"]
    prefix = folder + "/Ennix" + version + "_"
    space = lib.duplicate_asset(ue["review_speed_blend"], prefix + "Space")
    samples = list(space.get_editor_property("sample_data"))
    copies = {}
    errors = {}
    for sample in samples:
        anim = sample.get_editor_property("animation")
        name = anim.get_path_name()
        if name.endswith("_MM_Idle"):
            continue
        if name not in copies:
            clip = data["clips"][name]
            seq = lib.duplicate_asset(
                name.split(".")[0], prefix + anim.get_name().split("_", 1)[-1]
            )
            copies[name] = seq
            if abs(seq.get_play_length() * clip["fps"] + 1 - clip["frames"]) > 0.001:
                raise ValueError("Duration mismatch")
            ctrl = seq.controller
            ctrl.open_bracket("Update upper-body rotation keys", False)
            try:
                for bone, track in clip["tracks"].items():
                    if not bone.startswith(
                        (
                            "clavicle_",
                            "upperarm_",
                            "lowerarm_",
                            "hand_",
                            "thumb_",
                            "index_",
                            "middle_",
                            "ring_",
                            "pinky_",
                            "neck_",
                            "head",
                        )
                    ):
                        raise ValueError("Unexpected bone " + bone)
                    if not ctrl.set_bone_track_keys(
                        bone,
                        [unreal.Vector(*k[:3]) for k in track],
                        [unreal.Quat(*k[3:]) for k in track],
                        [unreal.Vector(1, 1, 1)] * len(track),
                        False,
                    ):
                        raise ValueError("Failed " + bone)
            finally:
                ctrl.close_bracket(False)
            if not lib.save_loaded_asset(seq, False):
                raise RuntimeError("Sequence save failed")
            cm, deg = sprint.la._readback(seq, clip, clip["tracks"])
            if not (cm < 0.05 and deg < 0.1):
                raise ValueError((name, cm, deg))
            errors[name] = dict(cm=cm, deg=deg, sequence=seq.get_path_name())
        sample.set_editor_property("animation", copies[name])
    if set(copies) != set(data["clips"]):
        raise ValueError("Incomplete grid")
    space.set_editor_property("sample_data", samples)
    if unreal.AetherAnimLibrary.rebuild_blend_space(space) != len(
        samples
    ) or not lib.save_loaded_asset(space, False):
        raise RuntimeError("Grid rebuild failed")
    abp = lib.duplicate_asset(receipt["anim_blueprints"][0], prefix + "Preview")
    sprint.link(abp, space, job)
    receipt["anim_blueprints"] = [prefix + "Preview"]
    job["paths"].update(unreal=str(out), closeups=str(out / "closeups"))
    job["version"] = version
    ue.update(review_speed_blend=prefix + "Space", review_upper_body=True)
    report = dict(sha256=hashlib.sha256(packet.read_bytes()).hexdigest(), clips=errors)
    for filename, payload in [("job", job), ("import", receipt), ("upper", report)]:
        (out / (filename + ".json")).write_text(json.dumps(payload, indent=2))
    unreal.log("The shoulders have stepped down. The boots kept their appointments.")


if __name__ == "__main__":
    install()
