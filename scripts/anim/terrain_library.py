"""Index a verified terrain library once. Reuse requires no simulator or model server."""

import argparse
from pathlib import Path

import sprint_take as tools
from reference_asset_compiler import terrain_motion as terrain


def clip_name(request):
    terrain.validate(request)
    return "Ennix_terrain_{terrain}_{pace}_{travel}".format(**request)


def register(profile, packet, receipt, reports):
    root = profile.parent
    video = root / "Ennix-Terrain.glb"
    master = tools.read(receipt)
    source = tools.read(packet)
    spec = tools.read(profile)
    rig = tools.read(root / spec["rig"]["path"])
    if (
        (root / "takes.json").exists()
        or spec["schema"] != "rac.running-take.v4"
        or not master["technical_passed"]
        or master["error"]
        or master["source_sha256"] != rig["files"]["blend"]["sha256"]
        or master["packet_sha256"] != tools.sha(packet)
        or source["provenance"]["profile_binding"] != tools.sha(profile)
    ):
        raise ValueError("Expected a new, verified terrain library for this profile")
    from reference_asset_compiler.video_take import compact
    from reference_asset_compiler.glb_rest_pose import (
        read_chunks,
        document_of,
        binary_of,
        encode_glb,
    )

    original = receipt.parent / "animated.glb"
    exports = {Path(e["path"]).name: e["sha256"] for e in master["exports"]}
    if tools.sha(original) != exports["animated.glb"]:
        raise ValueError("The master changed")
    chunks = read_chunks(original)
    doc = document_of(chunks)
    data = compact(doc, binary_of(chunks))
    if video.read_bytes() != encode_glb(doc, chunks, data):
        raise ValueError("Unexpected video derivative")
    checks = tools.read(reports)
    if set(checks) != set(source["clips"]) or not checks:
        raise ValueError("Expected a report per clip")
    index = dict(
        schema="rac.terrain-library.v1",
        profile_sha256=tools.sha(profile),
        video_sha256=tools.sha(video),
        takes={},
    )
    for name, report in checks.items():
        req = {k: report[k] for k in ("terrain", "pace", "travel")}
        if (
            name != clip_name(req)
            or name != report["clip"]
            or report["frames"] != 361
            or report["fps"] != 60
        ):
            raise ValueError("Unexpected terrain report")
        for kind in ("glb_roundtrip", "fbx_roundtrip"):
            check = master[kind][name]
            if not check["passed"] or check["samples"] != 361:
                raise ValueError("Missing complete reimport for " + name)
        ground = None
        if req["travel"] == "baked":
            path = root / ("Ground-" + req["terrain"] + ".glb")
            if path.read_bytes() != terrain.ground_glb(req):
                raise ValueError("Set does not match " + name)
            ground = tools.sha(path)
        index["takes"][name] = dict(
            request=req, ground_sha256=ground, clearance=terrain.video_clearance(video, report)
        )
    tools.write(root / "takes.json", index)


def reuse(profile, request, audit):
    name = clip_name(request)
    root = profile.parent
    video = root / "Ennix-Terrain.glb"
    index = tools.read(root / "takes.json")
    if (
        index["schema"] != "rac.terrain-library.v1"
        or tools.sha(profile) != index["profile_sha256"]
        or tools.sha(video) != index["video_sha256"]
        or name not in index["takes"]
        or index["takes"][name]["request"] != request
    ):
        raise ValueError("Missing clip or changed terrain library")
    entry = index["takes"][name]
    baked = request["travel"] == "baked"
    result = dict(
        status="review_required",
        human_approved=False,
        production_ready=False,
        directory=str(root),
        plan=request,
        direction_checks=audit,
        source="library",
        clip=name,
        framewright=dict(file=video.name, sha256=index["video_sha256"]),
        video_clearance=entry["clearance"],
        playback=dict(
            clipName=name,
            motionVersion=3,
            rootMotion="Offset" if baked else "Hold",
            start=0,
            end=6,
            speed=1,
            loop=False,
            time=0,
        ),
    )
    if baked:
        stage = root / ("Ground-" + request["terrain"] + ".glb")
        if tools.sha(stage) != entry["ground_sha256"]:
            raise ValueError("Changed terrain set")
        result["ground"] = dict(file=stage.name, sha256=entry["ground_sha256"], origin_m=[0, 0, 0])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("profile", "packet", "receipt", "reports"):
        parser.add_argument("--" + key, type=Path, required=True)
    args = parser.parse_args()
    register(**{k: p.resolve() for k, p in vars(args).items()})
