"""Direct the review pawn once. Its evaluated motion is the portable performance."""

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import direct_sprint
import sprint_take as tools
import terrain_library
from reference_asset_compiler import running_turns as turns
from reference_asset_compiler import terrain_motion as terrain
from reference_asset_compiler.upper_body import measure_upper
from reference_asset_compiler.video_take import video_copy


def parse(raw):
    if not 0 < len(raw) <= 1024:
        raise ValueError("Use a short run request")
    req = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=tools.strict_object)
    validate(req)
    return req


def validate(req):
    if isinstance(req, dict) and "terrain" in req:
        terrain.validate(req)
    else:
        turns.schedule(req)


def brief(text):
    """Deliberately small grammar. No unrecognized trailing steps or silently ignored modifiers."""
    text = " ".join(text.lower().replace("°", " degrees ").replace("_", " ").split()).strip(" .")
    mode = re.search(r"(?:[., ]+)(?:use )?(baked|centered|in place)(?: travel| preview)?$", text)
    travel = "baked"
    if mode:
        travel = "baked" if mode[1] == "baked" else "centered"
        text = text[: mode.start()]
    text = re.sub(r"[., ]+(?:(?:then|and) )?(?:brake|stop)(?: at the end)?$", "", text)
    aliases = {
        "up stairs": "stairs",
        "up the stairs": "stairs",
        "on level ground": "level",
        "across a slope": "bank",
        "off a ledge": "drop",
        "and jump": "jump",
    }
    ground = re.fullmatch(r"(walk|jog) (" + "|".join((*terrain.ROUTES, *aliases)) + ")", text)
    if ground:
        request = dict(pace=ground[1], terrain=aliases.get(ground[2], ground[2]), travel=travel)
        terrain.validate(request)
        return request
    match = re.fullmatch(r"(?:continuous )?(jog|sprint)(?: continuously)?[ ,:]+(.+)", text)
    if not match:
        raise ValueError("Start with jog or sprint and give the turns in order")
    parts = re.split(
        r"\s*(?:,\s*(?:(?:and )?then |and )?| (?:and then|then|and|into) )\s*", match[2]
    )
    labels = []
    for part in parts:
        if re.fullmatch(
            r"(?:reverse|turn around|pivot|u[- ]turn|180(?: degrees?)?(?: pivot)?)", part
        ):
            labels.append("reverse")
            continue
        side = re.fullmatch(
            r"(?:(turn|cut|veer) )?(?:(45|90)(?: degrees?)? )?(?:to the )?(left|right)(?: (45|90)(?: degrees?)?)?",
            part,
        )
        if not side or (side[2] and side[4]) or (side[1] == "veer" and "90" in part):
            raise ValueError(
                "Choose left, right, veer left, veer right or reverse, separated by commas or then"
            )
        labels.append(("veer_" if side[1] == "veer" or "45" in part else "") + side[3])
    request = dict(pace=match[1], turns=labels, travel=travel)
    turns.schedule(request)
    return request


def interpret(text, ask):
    explicit = brief(text)
    if "terrain" in explicit:
        prompt = (
            "Return the terrain in JSON. A ledge means drop. Across a slope means bank. "
            "Otherwise copy the terrain word from the brief."
        )
        raw = ask([dict(role="system", content=prompt), dict(role="user", content=text)])
        try:
            data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=tools.strict_object)
        except (ValueError, RecursionError):
            data = None
        matched = data == {"terrain": explicit["terrain"]}
        return explicit, dict(source="model" if matched else "explicit_brief", matched=matched)
    count = len(explicit["turns"])
    prompt = f"Extract exactly {count} turns in order. Copy left, right, or reverse for each. Turn around and U-turn mean reverse. Ignore speeds, angles, stopping and travel mode. Return JSON."
    result = ask([dict(role="system", content=prompt), dict(role="user", content=text)])
    labels = ["left", "right", "reverse"]
    try:
        data = json.loads(result.decode("utf-8-sig"), object_pairs_hook=tools.strict_object)
        proposed = data["turns"]
        if not (
            set(data) == {"turns"}
            and type(proposed) is list
            and len(proposed) == count
            and all(t in labels for t in proposed)
        ):
            proposed = None
    except (ValueError, RecursionError, KeyError, TypeError):
        proposed = None
    expected = [t.removeprefix("veer_") for t in explicit["turns"]]
    if proposed != expected:
        return explicit, dict(source="explicit_brief", proposed=proposed)
    selected = [
        ("veer_" if t.startswith("veer_") else "") + s
        for t, s in zip(explicit["turns"], proposed, strict=True)
    ]
    return dict(explicit, turns=selected), dict(source="model", proposed=proposed)


def local_direct(text, port, model):
    count = len(brief(text).get("turns", []))
    schema = dict(
        type="object",
        properties=dict(
            turns=dict(
                type="array",
                minItems=count,
                maxItems=count,
                items=dict(type="string", enum=["left", "right", "reverse"]),
            )
        ),
        required=["turns"],
        additionalProperties=False,
    )
    if not count:
        schema.update(
            properties=dict(terrain=dict(type="string", enum=list(terrain.ROUTES))),
            required=["terrain"],
        )
    fmt = dict(type="json_schema", json_schema=dict(name="directions", strict=True, schema=schema))
    return interpret(
        text, lambda messages: direct_sprint.ask(port, model, messages, response_format=fmt)
    )


def binding(profile):
    spec = tools.read(profile)
    contact = spec["schema"] == "rac.running-take.v4"
    recovery = contact or spec["schema"] == "rac.running-take.v3"
    upper = recovery or spec["schema"] == "rac.running-take.v2"
    if not upper and spec["schema"] != "rac.running-take.v1":
        raise ValueError("Unknown running profile")
    paths = {}
    for key in (
        "rig",
        "job",
        "import",
        "runtime",
        "runner",
        "mesh",
        "graph",
        "module",
        "editor_module",
    ):
        entry = spec[key]
        p = (profile.parent / entry["path"]).resolve()
        if tools.sha(p) != entry["sha256"]:
            raise ValueError("Changed dependency " + key)
        paths[key] = p
    d = profile.parent
    job = tools.read(paths["job"])
    ue = job["unreal"]
    receipt = tools.read(paths["import"])
    version = job["version"]
    if upper:
        if not re.fullmatch(r"V[0-9]+", version) or not ue.get("review_upper_body"):
            raise ValueError("Expected the upper-body review graph")
        grid = ue["review_animation_version"] if recovery else version
        if not re.fullmatch(r"V[0-9]+", grid):
            raise ValueError("Unknown movement grid")
        prefix = f"/Game/RAC/GameReview/Ennix/{grid}/Anims/Ennix{grid}_"
        if (
            receipt["anim_blueprints"][0] != prefix + "Preview"
            or ue["review_speed_blend"] != prefix + "Space"
        ):
            raise ValueError("The movement grid and preview must match the review")
        root = (
            Path(ue["project"]).parent
            / "Content"
            / prefix.split("/Anims/")[0].removeprefix("/Game/")
            / "Anims"
        )
        actual = {p.name: tools.sha(p) for p in root.glob("*.uasset")}
        if len(actual) != 19 or actual != spec["animation_assets"]:
            raise ValueError("Changed upper-body sequences or blend grid")
    elif version != "V18":
        raise ValueError("Expected the V18 pivot profile")
    dest = "/Game/RAC/GameReview/Ennix/" + (version if recovery else "V18")
    if recovery:
        assets = Path(ue["project"]).parent / "Content" / dest.removeprefix("/Game/")
        if (
            ue["mesh"] != f"{dest}/SK_Ennix{version}"
            or paths["mesh"] != assets / f"SK_Ennix{version}.uasset"
            or paths["graph"] != assets / f"ABP_Ennix{version}_Drape.uasset"
            or receipt["dest"] != dest
        ):
            raise ValueError("Recovery graph or mesh belongs to another review")
    if not (
        paths["job"] == d / version / "job.json"
        and paths["import"] == d / version / "import.json"
        and paths["runner"] == d / "run.ps1"
        and paths["runtime"] == d / "runtime.py"
        and ue["review_running_cuts"]
        and ue["review_momentum"]
        and receipt["ok"]
        and ue["mesh"] == receipt["mesh"]["path"]
        and ue["dest"] == dest
        and ue.get("review_recovery", False) is recovery
        and ue.get("review_terrain", False) is contact
    ):
        raise ValueError("Expected bound running mesh and graph")
    bound = tools.bind(paths["rig"])
    if contact:
        samples = bound[1]["boots"]
        if tools.sha(samples) != ue.get("review_boot_samples") or not tools.read(samples).get(
            "full_soles"
        ):
            raise ValueError("Use the full heel samples calibrated for this terrain graph")
    return paths, ue, receipt, bound


def capture(d, out, request, render, version, *, recovery=False):
    ground = "terrain" in request
    control = (
        {"directed": terrain.course(request)}
        if ground
        else turns.controls(request, recovery=recovery)
    )
    script = out / "inputs.json"
    tools.write(script, control)
    env = os.environ.copy()
    env.pop("RAC_COURSES", None)
    env.pop("RAC_DIRECTED", None)
    env.pop("RAC_TERRAIN", None)
    env["RAC_TERRAIN" if ground else "RAC_DIRECTED"] = str(script)
    cmd = [
        "pwsh",
        "-NoProfile",
        "-File",
        str(d / "run.ps1"),
        version,
        out.name + "/live",
        "-Pose",
        "-Scenarios",
        "directed",
    ]
    if render:
        cmd.append("-Render")
    with (out / "capture.log").open("wb") as log:
        subprocess.run(cmd, check=True, env=env, timeout=510, stdout=log, stderr=subprocess.STDOUT)
    folder = out / "live"
    if (folder / "error.json").exists() or tools.read(folder / "done.json")["scenarios"] != [
        "directed"
    ]:
        raise ValueError("Incomplete continuous capture")
    return folder / "samples.json"


def run(profile, req, audit, render):
    validate(req)
    paths, ue, receipt, (rig, files, source, inspection) = binding(profile)
    ground = "terrain" in req
    if ground and not ue.get("review_terrain"):
        raise ValueError("Use the terrain contact profile for these courses")
    compiler = terrain if ground else turns
    out = Path(tempfile.mkdtemp(prefix="run-", dir=profile.parent))
    result = dict(
        status="blocked",
        human_approved=False,
        production_ready=False,
        directory=str(out),
        plan=req,
        direction_checks=audit,
        profile_sha256=tools.sha(profile),
        compiler_sha256=tools.sha(Path(compiler.__file__)),
        runner_sha256=tools.sha(Path(__file__)),
    )
    tools.write(out / "request.json", req)
    try:
        version = paths["job"].parent.name
        recovery = ue.get("review_recovery", False)
        trace = capture(profile.parent, out, req, render, version, recovery=recovery)
        result.update(samples_sha256=tools.sha(trace), inputs_sha256=tools.sha(out / "inputs.json"))
        data = tools.read(trace)
        info = data["info"]
        abp = receipt["anim_blueprints"][0]
        if (
            info["mesh"].split(".")[0] != ue["mesh"]
            or info["character"]["version"] != version
            or info["character"]["blueprint"] != abp + "." + abp.split("/")[-1] + "_C"
            or info["character"]["clips_missing"]
        ):
            raise ValueError("Unexpected review pawn")
        provenance = dict(
            source["provenance"],
            profile_binding=result["profile_sha256"],
            capture_sha256=result["samples_sha256"],
        )
        packet, report = compiler.compile_run(
            req,
            data["scenarios"]["directed"]["rows"],
            tools.read(files["skeleton"]),
            tools.read(files["boots"]),
            provenance,
            **({} if ground else {"recovery": recovery}),
        )
        if ue.get("review_upper_body"):
            report["upper_body"] = measure_upper(data["scenarios"]["directed"]["rows"], check=True)
        tools.write(out / "movement.json", report)
        (out / "clips.json").write_text(json.dumps(packet, allow_nan=False), encoding="utf-8")
        result.update(
            clip=report["clip"],
            frames=report["frames"],
            packet_sha256=tools.sha(out / "clips.json"),
        )
        exports = tools.export(
            rig["blender"], files["blend"], out, inspection, report["frames"], report["clip"]
        )
        if recovery:
            result["framewright"] = video_copy(
                out / "portable/animated.glb", out / "Framewright.glb", [report["clip"]]
            )
        if ground:
            result["video_clearance"] = terrain.video_clearance(out / "Framewright.glb", report)
        if ground and req["travel"] == "baked":
            stage = out / ("Ground-" + req["terrain"] + ".glb")
            stage.write_bytes(terrain.ground_glb(req))
            result["ground"] = dict(file=stage.name, sha256=tools.sha(stage), origin_m=[0, 0, 0])
        result.update(status="review_required", exports=exports)
    except (ValueError, KeyError, IndexError, TypeError, OSError, subprocess.SubprocessError) as e:
        result.update(status="rejected", reason=str(e)[:440])
    tools.write(out / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--model")
    parser.add_argument("--port", type=int, default=1235)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--render", action="store_true")
    parser.add_argument(
        "--reuse", action="store_true", help="Select the exact indexed terrain performance"
    )
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(1025)
        if len(raw) > 1024 or not 1 <= args.port <= 65535:
            raise ValueError("Use a short run request and a valid loopback port")
        if args.model:
            req, audit = local_direct(raw.decode("utf-8-sig"), args.port, args.model)
        else:
            req, audit = parse(raw), dict(source="json")
        if args.reuse and (args.render or args.plan_only):
            raise ValueError("Use --reuse alone to select a recorded take")
        if args.reuse:
            result = terrain_library.reuse(args.profile.resolve(), req, audit)
        elif args.plan_only:
            result = dict(
                status="proposal",
                plan=req,
                direction_checks=audit,
                human_approved=False,
                production_ready=False,
            )
        else:
            result = run(args.profile.resolve(), req, audit, args.render)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        OSError,
        RecursionError,
        http.client.HTTPException,
        subprocess.SubprocessError,
    ) as e:
        result = dict(
            status="blocked", reason=str(e)[:440], human_approved=False, production_ready=False
        )
    print(json.dumps(result, allow_nan=False))
    return 0 if result["status"] in ("review_required", "proposal") else 2


if __name__ == "__main__":
    raise SystemExit(main())
