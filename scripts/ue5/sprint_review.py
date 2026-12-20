# SPDX-License-Identifier: MIT
"""Create a fresh Ennix sprint preview from a checked take in an isolated editor commandlet.

Use -ini:Engine:[/Script/Engine.AnimationSettings]:DefaultFrameRate=(Numerator=60,Denominator=1).
The Aether review uses its own mesh, copied BlendSpace and copied AnimBlueprint.
"""

import hashlib
import json
import os
import sys
from pathlib import Path

import unreal

sys.path.insert(
    0, str(Path(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir())) / "Tools")
)
import LibraryAnims as la  # noqa: E402
import CharacterInstall as ci  # noqa: E402


def build_space(space, sprint):
    if not sprint or sprint.get_editor_property("skeleton") != space.get_editor_property(
        "skeleton"
    ):
        raise ValueError("Sprint and review skeletons differ")
    axes = space.get_editor_property("blend_parameters")
    speed = axes[1]
    if abs(speed.get_editor_property("max") - 500.0) > 0.01:
        raise ValueError("Expected the 500 cm/s review blend space")
    samples = list(space.get_editor_property("sample_data"))
    added = []
    for row in samples:
        pos = row.get_editor_property("sample_value")
        if abs(pos.y - 500.0) > 0.01:
            continue
        forward = abs(pos.x) < 0.01
        entry = unreal.BlendSample()
        entry.set_editor_property("sample_value", unreal.Vector(pos.x, 840.0, 0.0))
        entry.set_editor_property(
            "animation", sprint if forward else row.get_editor_property("animation")
        )
        entry.set_editor_property(
            "rate_scale", 1.0 if forward else row.get_editor_property("rate_scale") * 840.0 / 500.0
        )
        added.append(entry)
    if sum(r.get_editor_property("animation") == sprint for r in added) != 1:
        raise ValueError("Missing unique forward run sample")
    speed.set_editor_property("max", 840.0)
    speed.set_editor_property("snap_to_grid", False)
    axes[1] = speed
    space.set_editor_property("blend_parameters", axes)
    space.set_editor_property("sample_data", samples + added)
    if unreal.AetherAnimLibrary.rebuild_blend_space(space) != len(samples) + len(added):
        raise RuntimeError("Unexpected sample count after rebuilding sprint row")
    return len(added)


def link(abp, space, job):
    changed = 0
    for graph in unreal.BlueprintEditorLibrary.list_graphs(abp):
        ed = unreal.BlueprintGraphEditor.get_graph_editor(graph)
        if not ed:
            continue
        for n in ed.list_all_nodes():
            try:
                inner = n.get_editor_property("node")
                prev = inner.get_editor_property("blend_space")
            except Exception:
                continue
            if prev and prev.get_path_name().split(".")[0] == job["unreal"]["review_speed_blend"]:
                inner.set_editor_property("blend_space", space)
                n.set_editor_property("node", inner)
                changed += 1
    if changed != 1:
        raise ValueError("Expected exactly one locomotion node")
    unreal.BlueprintEditorLibrary.compile_blueprint(abp)
    if not unreal.EditorAssetLibrary.save_loaded_asset(abp, False):
        raise RuntimeError("Could not save the copied blueprint")


def main():
    base = Path(os.environ["RAC_SPRINT_BASE"])
    dest = Path(os.environ["RAC_SPRINT_TRIAL"])
    version = os.environ["RAC_SPRINT_VERSION"]
    if not version.startswith("V") or not version[1:].isascii() or not version[1:].isdigit():
        raise ValueError("Expected a numbered review")
    job = json.loads((base / "job.json").read_text())
    imp = json.loads((base / "import.json").read_text())
    ue = job["unreal"]
    if not all(
        p.startswith("/Game/RAC/GameReview/Ennix/")
        for p in (ue["mesh"], ue["review_speed_blend"], imp["anim_blueprints"][0])
    ):
        raise ValueError("Requires the isolated Ennix review")
    ci.MESH = ue["mesh"]
    ci.ANIM_DIR = "/Game/RAC/GameReview/Ennix/" + version + "/Anims"
    ci.ANIM_PREFIX = "Ennix" + version + "_"
    name = "MF_Unarmed_Sprint_Fwd"
    prefix = ci.ANIM_DIR + "/" + ci.ANIM_PREFIX
    lib = unreal.EditorAssetLibrary
    if lib.does_directory_exist(ci.ANIM_DIR) or any(
        (dest / n).exists() for n in ("import.json", "job.json", "unreal.json", "preview.json")
    ):
        raise FileExistsError("Choose a fresh review directory and take")
    raw = (dest / "clips.json").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    report = json.loads((dest / "result.json").read_text())
    if report["status"] != "portable_verified" or report["packet_sha256"] != digest:
        raise ValueError("Expected a verified portable take")
    packet = json.loads(raw)
    clip = packet["clips"][name]
    if (
        clip["fps"] != 60
        or clip["speed_cm_s"] != 840
        or set(clip["contacts_s"]) != {"l", "r"}
        or not clip["loop"]
        or clip["root_motion"]
    ):
        raise ValueError("Wrong speed, markers or travel mode")
    mesh = unreal.load_asset(ci.MESH)
    seq = la._sequence(name, mesh.get_editor_property("skeleton"))
    la._key(seq, clip, packet["bones"])
    rate = seq.get_editor_property("platform_target_frame_rate").get_editor_property("default")
    if rate.numerator != 60 or rate.denominator != 1:
        raise ValueError("The platform must sample the authored 60 Hz keys")
    markers = la._sync_markers(seq, clip["contacts_s"])
    if markers != sorted((k.upper(), round(t, 4)) for k, t in clip["contacts_s"].items()):
        raise ValueError("Sync marker mismatch")
    cm, deg = la._readback(seq, clip, packet["bones"])
    evidence = dict(
        hz=rate.numerator,
        markers=markers,
        cm=cm,
        deg=deg,
        packet_sha256=digest,
        sequence=prefix + name,
    )
    (dest / "unreal.json").write_text(json.dumps(evidence, indent=2))
    if not (cm < 0.05 and deg < 0.1):
        raise ValueError("Raw sequence readback failed")
    space = lib.duplicate_asset(ue["review_speed_blend"], prefix + "Space")
    added = build_space(space, seq)
    if not lib.save_loaded_asset(space, False):
        raise RuntimeError("Could not save the copied blend space")
    abp = lib.duplicate_asset(imp["anim_blueprints"][0], prefix + "Preview")
    link(abp, space, job)
    imp["anim_blueprints"] = [prefix + "Preview"]
    job["paths"].update(unreal=str(dest), closeups=str(dest / "closeups"))
    ue["review_speed_blend"] = prefix + "Space"
    (dest / "import.json").write_text(json.dumps(imp, indent=2))
    (dest / "job.json").write_text(json.dumps(job, indent=2))
    (dest / "preview.json").write_text(
        json.dumps(dict(space=prefix + "Space", abp=prefix + "Preview", samples=added), indent=2)
    )
    unreal.log("Sprint preview created. The boots have their own timetable.")


if __name__ == "__main__":
    main()
