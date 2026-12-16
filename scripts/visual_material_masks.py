"""Propose a reviewable material mask for one acquired, single-atlas prop."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt

import material_sweep as sw
from surface_atlas import read_image, triangles, raster
from studies.visual import consensus, fuse
from studies.hoops import complete_hoops
from studies.visual_views import render


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


profile = sw.read(sw.STUDIES)
palette = {
    "enamel": "#79ddf6",
    "hardware": "#f6bf53",
    "worn_steel": "#8672d8",
    "worn_leather": "#de735c",
    "wood_grain": "#bc8b53",
    "upholstery": "#48ca9b",
    "tarnished_metal": "#7693bc",
}


def add(name, color, lo, hi, spec, pattern="smooth", pitch=1, slope=0):
    profile["classes"][name] = dict(
        roughness=[lo, hi],
        metallic=0,
        specular=spec,
        pattern=pattern,
        pitch_mm=pitch,
        slope=slope,
        retain_normal=0.97,
    )
    palette[name] = "#" + color


add("sewing_thread", "d95271", 0.67, 0.88, 0.54, "fibres", 1.55, 0.085)
add("rope", "efcd82", 0.72, 0.94, 0.48, "fibres", 5, 0.09)
add("glaze", "8ddbef", 0.16, 0.26, 0.98)
add("foliage", "66cc85", 0.38, 0.63, 0.72)
add("terracotta", "ed8653", 0.68, 0.87, 0.55, "pores", 3, 0.035)
add("stone", "95a6c5", 0.7, 0.92, 0.52, "pebble", 12, 0.06)
add("moss", "81c668", 0.84, 0.98, 0.32, "fibres", 5, 0.065)
add("thatch", "ebc558", 0.77, 0.94, 0.42, "fibres", 8, 0.07)
add("window_glass", "5ce0dd", 0.18, 0.3, 1)
add("paper", "70a5e5", 0.58, 0.77, 0.5, "fibres", 0.54, 0.04)
add("solder_mask", "4fb997", 0.27, 0.43, 0.87)
add("chip_package", "8874cd", 0.44, 0.67, 0.73)
names = list(palette)


def classify(rec, d):
    if not consensus(rec) or not any(rec["views"]):
        return
    r, g, b = d["rgb"].astype("i2").T
    _, rough, metal = d["mr"].astype("i2").T
    votes = {p: d[p].astype("f") / 255 for p in rec["prompts"]}
    out = np.zeros(len(r), "u1")

    def use(name, where=slice(None)):
        out[where] = names.index(name) + 1

    if "flower pot" in votes:
        use("terracotta")
        use(
            "foliage",
            ((votes["leaves"] > 0.41) | (votes["stem"] > 0.43) | (g > 0.86 * r)) & (g > 0.59 * r),
        )
    elif "metal tool" in votes:
        use("worn_steel")
        use("tarnished_metal", (metal < 100) & (r - b > 39))
    elif "saucer" in votes:
        use("glaze")
        use(
            "hardware",
            (metal > 85)
            | (
                (votes["cup"] + votes["saucer"] > 0.45)
                & (b < 0.48 * r)
                & (r > 115)
                & (g > 0.55 * r)
            ),
        )
    elif "barrel" in votes:
        use("wood_grain")
        use(
            "tarnished_metal",
            (votes["metal band"] > 0.31) & ((metal > 65) | ((r - b < 28) & (rough < 206))),
        )
        use("rope", votes["rope"] > 0.43)
    elif "paper airplane" in votes:
        use("paper")
    elif "circuit board" in votes:
        use("solder_mask")
        use("chip_package", (g < r + 5) & (r < 93) & (b < 90))
        use(
            "hardware",
            (metal > 58)
            | ((r > 100) & (r > g + 12) & (r - b > 40))
            | ((r > 121) & (rough < 100))
            | ((votes["connector"] > 0.63) & (r > 90)),
        )
    elif "thread" in votes:
        use("enamel")
        use(
            "sewing_thread",
            ((votes["thread"] > 0.4) & (votes["rim"] < 0.5) & (r > 1.4 * g))
            | ((r > 2 * g) & (r > 1.6 * b) & (rough > 120)),
        )
        use("hardware", metal > 126)
    elif "rock" in votes:
        use("stone")
        use(
            "moss",
            ((votes["moss"] > 0.29) & (g - b > 25) & (r < 1.35 * g))
            | ((g - b > 37) & (r < 1.13 * g)),
        )
    elif "stone wall" in votes:
        use("stone")
        use("thatch", (votes["thatched roof"] > 0.43) & (votes["chimney"] < 0.43))
        use("wood_grain", votes["wooden door"] > 0.47)
        use("window_glass", (votes["window"] > 0.34) & (r > 144) & (g > 78))
    else:
        return
    return out


def validate(doc):
    if (
        len(doc.get("nodes", [])) != 1
        or len(doc.get("meshes", [])) != 1
        or len(doc.get("materials", [])) != 1
        or doc.get("skins")
        or doc.get("animations")
    ):
        raise ValueError("Expected one static mesh, node and material")
    node = doc["nodes"][0]
    if (
        node.get("mesh") != 0
        or "matrix" in node
        or not np.allclose(node.get("rotation", [0, 0, 0, 1]), [2**-0.5, 0, 0, 2**-0.5])
        or not np.allclose(node.get("scale", [1, 1, 1]), 1)
    ):
        raise ValueError("Expected the pilot layout with +90 degrees X rotation and unit scale")
    mat = doc["materials"][0]
    if not mat.get("name"):
        raise ValueError("Give the material slot a name before running the pilot")
    pbr = mat.get("pbrMetallicRoughness", {})
    if (
        mat.get("alphaMode", "OPAQUE") != "OPAQUE"
        or pbr.get("baseColorFactor", [1] * 4) != [1] * 4
        or any(
            k not in pbr or pbr[k].get("texCoord", 0) or pbr[k].get("extensions")
            for k in ("baseColorTexture", "metallicRoughnessTexture")
        )
    ):
        raise ValueError("Expected opaque, untinted base color and response on UV0")


def project(folder, doc, b, geometry, rec, hoops):
    p, uv, n, _ = geometry
    face, bary = raster(uv, 2048, 2048)
    a = face >= 0
    w = bary[a]
    xyz = np.einsum("ij,ijk->ik", np.c_[1 - w.sum(1), w], p[face[a]])

    def views():
        for i in range(8):
            yield (
                np.load(folder / "views" / f"{i}.npy"),
                np.load(folder / "views" / f"{i}.npz")["scores"],
            )

    vote, seen, local = fuse(a, xyz, rec["prompts"], views())
    m = doc["materials"][0]["pbrMetallicRoughness"]
    rgb, mr = [
        np.asarray(
            read_image(doc, b, m[x]).convert("RGB").resize((2048, 2048), Image.Resampling.BILINEAR)
        )[a]
        for x in ["baseColorTexture", "metallicRoughnessTexture"]
    ]
    info = dict(
        consensus=consensus(rec),
        localized=local,
        visible_fraction=float((seen > 0).mean()),
        multi_fraction=float((seen > 1).mean()),
        coverage={x: round(float((v > 0.5).mean()), 4) for x, v in vote.items()},
    )

    fields = dict(rgb=rgb, mr=mr, **{x: np.rint(v * 255).astype("uint8") for x, v in vote.items()})
    labels = classify(rec, fields)
    if labels is not None and hoops and "barrel" in vote:
        normal = np.einsum("ij,ijk->ik", np.c_[1 - w.sum(1), w], n[face[a]])
        editable = (
            (labels == names.index("wood_grain") + 1)
            & (fields["crate"] / 255 < 0.5)
            & (fields["rope"] / 255 < 0.35)
        )
        band = names.index("tarnished_metal") + 1
        added, info["fits"] = complete_hoops(
            xyz, normal, labels == band, fields["barrel"] / 255, editable
        )
        labels[added] = band
    return a, labels, info


def assign(src, folder, doc, b, geometry, hoops):
    dest = folder / "assignments.json"
    rec = sw.read(folder / "inference.json")
    cfg = sw.starter(src, folder / "inventory.json")
    if cfg["source_sha256"] != sw.read(folder / "source.json")["sha256"]:
        raise ValueError("Source changed during the pilot")
    for name, value in [("profile", profile), ("palette", palette)]:
        (folder / (name + ".json")).write_text(json.dumps(value, indent=2), encoding="utf-8")
    cfg.update(profile="profile.json", profile_sha256=sha(folder / "profile.json"))
    occ, labels, info = project(folder, doc, b, geometry, rec, hoops)
    if labels is not None:
        px = np.zeros(occ.shape, "u1")
        px[occ] = labels
        lut = {str(i): names[i - 1] for i in np.unique(labels)}
        pad = distance_transform_edt(~occ, return_distances=False, return_indices=True)
        mask = folder / "assignments.json.slot-0.png"
        Image.fromarray(px[tuple(pad)]).save(mask)
        cfg["materials"][next(iter(cfg["materials"]))] = dict(
            size=2048, mask=mask.name, labels=lut, mask_sha256=sha(mask)
        )
    cfg["automatic_masks"] = dict(
        method="visual-pilot-v1",
        visual_approval="pending",
        inference_sha256=sha(folder / "inference.json"),
        family=rec["family"],
        support=info,
        hoops_requested=hoops,
    )
    with dest.open("x", encoding="utf-8") as stream:
        json.dump(cfg, stream, indent=2)
    print(
        "Mask ready for inspection." if labels is not None else "No verdict. Keep the source.", dest
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path, help="Fresh run directory")
    parser.add_argument(
        "--models", type=Path, required=True, help="Local CLIP and Grounding DINO parent folder"
    )
    parser.add_argument(
        "--sam", type=Path, required=True, help="Trusted SAM ViT-B 01ec64 checkpoint"
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        help="Python with CUDA Torch, transformers and segment_anything",
    )
    parser.add_argument(
        "--hoops", action="store_true", help="Try to complete bands on one upright barrel"
    )
    args = parser.parse_args()
    src, folder = args.source, args.output
    raw = src.read_bytes()
    doc, b = sw.read_glb(raw)
    validate(doc)
    geometry = triangles(doc, b, 0)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "source.json").write_text(json.dumps(dict(sha256=sw.sha(raw))), encoding="utf-8")
    render(folder, doc, b, geometry)
    infer = Path(__file__).parent / "studies/visual_infer.py"
    subprocess.run(
        [args.python, "-I", str(infer), str(folder), str(args.models), str(args.sam)],
        check=True,
        env=dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1"),
    )
    assign(src, folder, doc, b, geometry, args.hoops)


if __name__ == "__main__":
    main()
