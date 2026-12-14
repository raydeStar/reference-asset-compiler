"""Bake a directional finish on named hair materials in a static, acquired portrait.

See docs/HAIR_DETAIL.md. The only new triangles are the tapered flyaways.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from reference_asset_compiler.polish_glb import (  # noqa: E402
    accessor,
    append_accessor,
    faces,
    read_glb,
    write_glb,
)

SCHEMA = "reference-asset-compiler.hair-detail-recipe.v1"
RECEIPT = "reference-asset-compiler.hair-detail.v1"
# Section order matters. A later flyaway must leave space for the earlier ones.
SECTIONS = ("sweep", "fringe", "crown")
MIKK = (
    Path(__file__).with_name("hair") / "node_modules/three/examples/jsm/libs/mikktspace.module.js"
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def validate(raw, config):
    if config.get("schema") != SCHEMA or config.get("source_sha256") != sha(raw):
        raise ValueError("Expected a hair-detail recipe bound to this source SHA-256")
    if not config.get("acquisition_provenance", "").strip():
        raise ValueError("Record the portrait's image-conditioned acquisition")
    sections = config.get("sections")
    retained = config.get("retained_hair", [])
    if (
        config.get("tone") not in ("warm", "cool")
        or not isinstance(sections, dict)
        or not sections
        or sections.keys() - set(SECTIONS)
        or not isinstance(retained, list)
    ):
        raise ValueError(
            "Specify warm or cool tone, named hair sections and optional retained_hair"
        )
    names = [*sections.values(), *retained]
    if any(not isinstance(n, str) or not n.strip() for n in names) or len(names) != len(set(names)):
        raise ValueError("Each selected or retained hair material needs a distinct name")


def base_color(doc, binary, mat):
    pbr = mat.get("pbrMetallicRoughness", {})
    texture = pbr.get("baseColorTexture", {})
    if (
        "index" not in texture
        or texture.get("texCoord", 0) != 0
        or texture.get("extensions")
        or mat.get("alphaMode", "OPAQUE") != "OPAQUE"
        or pbr.get("baseColorFactor", [1] * 4) != [1] * 4
    ):
        raise ValueError("Hair needs an opaque, untinted base colour on untransformed UV0")
    tex = doc["textures"][texture["index"]]
    if tex.get("extensions") or "source" not in tex:
        raise ValueError("Expected an embedded PNG or JPEG hair texture")
    image = doc["images"][tex["source"]]
    if "uri" in image or "bufferView" not in image:
        raise ValueError("Hair texture must be embedded")
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    end = start + view["byteLength"]
    if view.get("buffer", 0) or view.get("extensions") or not 0 <= start < end <= len(binary):
        raise ValueError("Invalid embedded hair texture view")
    with Image.open(io.BytesIO(binary[start:end]), formats=("PNG", "JPEG")) as source:
        return np.array(source.convert("RGB"))


def portrait(doc, binary, config):
    """Resolve the masks by exact material name. Keep scalp caps and existing accents intact."""
    nodes = doc["nodes"]
    if (
        doc.get("skins")
        or doc.get("animations")
        or len(doc["scenes"]) != 1
        or sorted(doc["scenes"][0]["nodes"]) != list(range(len(nodes)))
    ):
        raise ValueError("Use one flat static portrait scene, without skinning or animation")
    by_name = {name: key for key, name in config["sections"].items()}
    retained = set(config.get("retained_hair", []))
    selected, skin, hair = {}, [], []
    for node in nodes:
        if any(
            field in node
            for field in (
                "matrix",
                "rotation",
                "scale",
                "children",
                "skin",
                "weights",
                "extensions",
            )
        ):
            raise ValueError("Portrait nodes support translation only")
        if "mesh" not in node:
            continue
        mesh = doc["meshes"][node["mesh"]]
        for primitive in mesh["primitives"]:
            if mesh.get("weights") or primitive.get("targets") or primitive.get("extensions"):
                raise ValueError("Use a static portrait without morphs or compressed primitives")
            indices = primitive["attributes"]
            pos = accessor(doc, binary, indices["POSITION"])
            offset = np.asarray(node.get("translation", [0, 0, 0]), dtype="d")
            if pos.shape[1] != 3 or offset.shape != (3,) or not np.isfinite(offset).all():
                raise ValueError("Invalid portrait coordinates")
            world = (pos + offset).astype("f")
            mat = doc["materials"][primitive["material"]] if "material" in primitive else {}
            name = mat.get("name")
            if name in config.get("retained_hair", []):
                retained.discard(name)
                continue
            if name not in by_name:
                skin.append(world)
                continue
            key = by_name[name]
            if key in selected or len(mesh["primitives"]) != 1:
                raise ValueError(
                    "Each named hair section must resolve to one single-primitive node"
                )
            if (
                set(indices) - {"POSITION", "NORMAL", "TANGENT", "TEXCOORD_0"}
                or not {"NORMAL", "TEXCOORD_0"} <= indices.keys()
            ):
                raise ValueError(
                    "Hair requires positions, normals and UV0 without other data streams"
                )
            normal = accessor(doc, binary, indices["NORMAL"]).astype("f")
            uv = accessor(doc, binary, indices["TEXCOORD_0"]).astype("f")
            if (
                normal.shape != world.shape
                or uv.shape != (len(pos), 2)
                or np.any(np.linalg.norm(normal, axis=1) < 0.9)
                or uv.min() < 0
                or uv.max() > 1
            ):
                raise ValueError("Check hair normals and UV0 within the unit square")
            if np.max(np.abs(world)) > 0.174:
                raise ValueError("Hair must be centred on the portrait origin in metres")
            tri = faces(doc, binary, primitive).astype("u4")
            corners = world[tri]
            if not np.any(np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])):
                raise ValueError("Hair section has zero surface area")
            attrs = dict(POSITION=world, NORMAL=normal, TEXCOORD_0=uv)
            selected[key] = (node, mat, attrs, tri, base_color(doc, binary, mat))
            hair.append((world, tri))
    if retained or set(selected) != set(by_name.values()) or not skin:
        raise ValueError("Missing named hair material or non-hair clearance surface")
    return selected, skin, hair


def material(doc, data, key, original, maps, strength, spec):
    textures = {}
    for kind, png in maps.items():
        data.extend(bytes(-len(data) % 4))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(data), byteLength=len(png)))
        data.extend(png)
        doc["images"].append(
            dict(name=f"{key}-{kind}", bufferView=len(doc["bufferViews"]) - 1, mimeType="image/png")
        )
        doc["textures"].append(dict(source=len(doc["images"]) - 1))
        textures[kind] = {"index": len(doc["textures"]) - 1}
    return dict(
        name=original["name"] + " | directional",
        doubleSided=original.get("doubleSided", False),
        pbrMetallicRoughness=dict(
            baseColorTexture=textures["base"],
            metallicFactor=0,
            roughnessFactor=1.0,
            metallicRoughnessTexture=textures["roughness"],
        ),
        normalTexture=textures["normal"],
        extensions={
            "KHR_materials_specular": {
                "specularFactor": spec,
                "specularTexture": textures["roughness"],
            },
            "KHR_materials_anisotropy": {
                "anisotropyStrength": strength,
                "anisotropyTexture": textures["anisotropy"],
            },
        },
    )


def attach(doc, data, node, attrs, tri, mat):
    # Append a fresh mesh to the source buffer. The node is already in portrait coordinates.
    streams = {k: append_accessor(doc, data, v, "VEC" + str(v.shape[1])) for k, v in attrs.items()}
    index = append_accessor(doc, data, tri, "SCALAR", 5123 if tri.max() < 65535 else 5125, 34963)
    doc["materials"].append(mat)
    primitive = dict(attributes=streams, indices=index, material=len(doc["materials"]) - 1)
    node.pop("translation", None)
    node["mesh"] = len(doc["meshes"])
    doc["meshes"].append(dict(name=node.get("name", mat["name"]), primitives=[primitive]))


def build(raw, config, blender):
    validate(raw, config)
    doc, binary = read_glb(raw)
    selected, skin, hair = portrait(doc, binary, config)
    keys = [key for key in SECTIONS if key in selected]
    cool = config["tone"] == "cool"
    node_bin = shutil.which("node")
    if not node_bin or not MIKK.is_file():
        raise ValueError("Install Node and run npm ci --ignore-scripts --prefix scripts/hair")
    from hair import flow, grain
    from hair.wisps import wisps

    data = bytearray(binary)
    used = doc.setdefault("extensionsUsed", [])
    for extension in ("KHR_materials_specular", "KHR_materials_anisotropy"):
        if extension not in used:
            used.append(extension)
    sections = {}
    with tempfile.TemporaryDirectory(prefix="rac-hair-") as scratch:
        folder = Path(scratch)
        for key in keys:
            node, original, source, faces_in, rgb = selected[key]
            geom = flow.charts(key, source, faces_in)
            field = flow.frame(folder, key, geom, node_bin)
            np.savez(
                folder / (key + ".npz"), p=geom["p"], n=geom["n"], t=geom["t"], fiber=field["fiber"]
            )
            maps, strength, spec = grain.bake(key, geom, grain.surface(key, geom, field, rgb), cool)
            mat = material(doc, data, key, original, maps, strength, spec)
            attrs, tri = flow.vertices(geom, field)
            if not np.array_equal(attrs["POSITION"][tri], source["POSITION"][faces_in]):
                raise ValueError("Tangent splitting changed the source sculpt")
            attach(doc, data, node, attrs, tri, mat)
            sections[key] = dict(
                material=original["name"],
                triangles=len(tri),
                vertices=len(attrs["POSITION"]),
                resolution=geom["size"],
                maps_sha256={name: sha(png) for name, png in maps.items()},
            )
        attrs, tri, samples = wisps(folder, blender, keys, skin, hair, cool)
    node = {"name": "Fine flyaways"}
    doc["scenes"][0]["nodes"].append(len(doc["nodes"]))
    doc["nodes"].append(node)
    mat = dict(
        name="Tapered wisps",
        doubleSided=True,
        pbrMetallicRoughness=dict(metallicFactor=0, roughnessFactor=0.49),
        extensions={"KHR_materials_specular": {"specularFactor": 0.24}},
    )
    attach(doc, data, node, attrs, tri, mat)
    doc["buffers"][0]["byteLength"] = len(data)
    result = write_glb(doc, data)
    return result, dict(
        schema=RECEIPT,
        source_sha256=sha(raw),
        output_sha256=sha(result),
        acquisition_provenance=config["acquisition_provenance"],
        sections=sections,
        flyaways=len(samples),
        added_triangles=len(tri),
        samples=samples,
        production_ready=False,
        visual_acceptance="pending",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "output", "report"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--textures", type=Path, required=True)
    parser.add_argument("--blender", type=Path, required=True)
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv[1:] if argv[:1] == ["--"] else argv)
    paths = (args.source, args.output, args.report, args.textures)
    if (
        len({p.resolve() for p in paths}) != len(paths)
        or args.output.exists()
        or args.report.exists()
    ):
        parser.error("Use distinct new output and receipt paths")
    raw = args.textures.read_bytes()
    data, receipt = build(
        args.source.read_bytes(), json.loads(raw.decode("utf-8-sig")), args.blender
    )
    receipt["config_sha256"] = sha(raw)
    for path in (args.output, args.report):
        path.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open("xb") as stream:
        stream.write(data)
    with args.report.open("x", encoding="utf-8") as stream:
        json.dump(receipt, stream, indent=2)
    print("HAIR_DETAIL_COMPLETE -- the comb has left the sculpt intact.")


if __name__ == "__main__":
    main()
