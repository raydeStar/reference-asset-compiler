"""Finish an already painted prop in its rest coordinates, without a geometry bake."""

import argparse
import hashlib
import io
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from compress_textures import read_glb, write_glb
from hybrid_bakery import baked_goods, bread_returns, ironbound_counter, repair_panels
from hybrid_surfaces import PROFILES as STOCK_PROFILES, Fields
from prune_glb_payload import prune
from surface_atlas import raster, read_image, triangles, unit

PROFILES = {**STOCK_PROFILES, "baked-goods": baked_goods, "ironbound-counter": ironbound_counter}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded_channel(doc, blob, slot, name, pixels, quality=96):
    # Keep the old resource reachable if it also feeds AO or another material.
    data = io.BytesIO()
    Image.fromarray(pixels).save(data, format="JPEG", quality=quality, subsampling=0)
    payload = data.getvalue()
    blob.extend(b"\0" * (-len(blob) % 4))
    doc["bufferViews"].append(dict(buffer=0, byteOffset=len(blob), byteLength=len(payload)))
    blob.extend(payload)
    doc["images"].append(
        dict(name=name, bufferView=len(doc["bufferViews"]) - 1, mimeType="image/jpeg")
    )
    resource = dict(doc["textures"][slot["index"]]) if slot else {}
    resource["source"] = len(doc["images"]) - 1
    doc["textures"].append(resource)
    return {"index": len(doc["textures"]) - 1}


def original_map(doc, binary, slot, size):
    image = read_image(doc, binary, slot)
    if image.size != (size, size):
        raise ValueError("Use the original square, equally resolved paint and tangent normal")
    return np.array(image.convert("RGB"))


def halo(hit, radius=12):
    """Yield short strips of atlas gutter indices. All channels share the same donors."""
    h, w = hit.shape
    for start in range(0, h, 256):
        lo, hi = max(0, start - radius - 1), min(h, start + 256 + radius + 1)
        inside = hit[lo:hi] >= 0
        if not inside.any():
            continue
        dist, labels = cv2.distanceTransformWithLabels(
            (~inside).astype("u1"), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL
        )
        outer = (dist > 0) & (dist <= radius)
        outer[: start - lo] = False
        outer[start + 256 - lo :] = False
        destination = np.flatnonzero(outer)
        donor = np.flatnonzero(inside)[labels.flat[destination] - 1]
        yield destination + lo * w, donor + lo * w


def relief(rgb, metal_rough, normal, height, hit, mm_per_texel, scale):
    """Add slopes to the existing tangent normals. UV row direction opposes glTF +Y."""
    for gap, donor in halo(hit):
        height.flat[gap] = height.flat[donor]
        for image in (rgb, metal_rough):
            flat = image.reshape(-1, 3)
            flat[gap] = flat[donor]
    for y in range(0, len(hit), 96):
        slab = slice(y, y + 96)
        lo = max(0, y - 1)
        patch = height[lo : y + 97]
        take = slice(y - lo, y - lo + len(hit[slab]))
        dx = cv2.Sobel(patch, cv2.CV_32F, 1, 0, scale=-0.125)[take]
        dy = cv2.Sobel(patch, cv2.CV_32F, 0, 1, scale=0.125)[take]
        valid = hit[slab] >= 0
        slopes = np.stack([dx[valid], dy[valid]], axis=1)
        slopes /= mm_per_texel[hit[slab][valid], None]
        old = normal[slab][valid].astype("f") / 127.5 - 1
        old[:, :2] += old[:, 2:] * np.clip(slopes, -0.48, 0.48) / scale
        normal[slab][valid] = np.rint(127.5 * (1 + unit(old))).clip(0, 255).astype("u1")
    for gap, donor in halo(hit):
        flat = normal.reshape(-1, 3)
        flat[gap] = flat[donor]


def part_faces(doc, binary, cfg, directory):
    """Carry labels over a vertex split only when all ordered triangle corners still agree."""
    from label_parts import mesh_from_glb, mesh_sha256

    part = cfg.get("part")
    if part is None:
        return None, None
    if len(doc["materials"]) != 1 or len(doc["meshes"][0]["primitives"]) != 1:
        raise ValueError("A part override requires a single painted primitive")
    if part["profile"] not in PROFILES or not isinstance(part["settings"], dict):
        raise ValueError("Unknown part finish or missing settings")
    raw = (directory / part["source"]).read_bytes()
    archive = (directory / part["labels"]).read_bytes()
    if sha(raw) != part["source_sha256"] or sha(archive) != part["labels_sha256"]:
        raise ValueError("Part source or labels have changed")
    old_p, old_uv, old_i = mesh_from_glb(*read_glb(raw))
    p, uv, indices = mesh_from_glb(doc, binary)
    with np.load(io.BytesIO(archive), allow_pickle=False) as labels:
        if str(labels["mesh_sha256"]) != mesh_sha256(old_p, old_uv, old_i):
            raise ValueError("Labels do not belong to the declared mesh")
        if str(labels["reference_sha256"]) != part["reference_sha256"]:
            raise ValueError("Labels were drawn from another reference")
        names = labels["names"].tolist()
        ids = labels["faces"]
    if (
        ids.shape != (len(indices),)
        or ids.dtype.kind not in "iu"
        or np.any(ids >= len(names))
        or np.any(ids < 0)
        or names.count(part["name"]) != 1
    ):
        raise ValueError("Expected one named region and a valid part ID on each face")
    if not np.array_equal(old_uv[old_i], uv[indices]):
        raise ValueError("Ordered UV corners have changed")
    error = float(np.max(abs(old_p[old_i] - p[indices])))
    if not np.isfinite(error) or error > 1e-6:
        raise ValueError("Ordered positions differ by more than one micrometre")
    selected = ids == names.index(part["name"])
    if selected.all() or not selected.any():
        raise ValueError("Part override must select a proper subset of faces")
    proof = dict(
        name=part["name"],
        profile=part["profile"],
        faces=int(selected.sum()),
        source_sha256=part["source_sha256"],
        labels_sha256=part["labels_sha256"],
        reference_sha256=part["reference_sha256"],
        ordered_uv_exact=True,
        max_position_error_m=error,
    )
    return selected, proof


def shade(doc, binary, blob, index, cfg, fields, selected_faces):
    mat = doc["materials"][index]
    pbr = mat["pbrMetallicRoughness"]
    base = pbr["baseColorTexture"]
    if (
        mat.get("alphaMode", "OPAQUE") != "OPAQUE"
        or "occlusionTexture" not in mat
        or pbr.get("baseColorFactor", [1] * 4) != [1] * 4
    ):
        raise ValueError("Require opaque, untinted paint with a baked occlusion map")
    size = read_image(doc, binary, base).width
    if not 64 <= size <= 8192:
        raise ValueError("Unsupported atlas size")
    normal_scale = mat["normalTexture"].get("scale", 1)
    if not 0.05 <= normal_scale <= 4:
        raise ValueError("Check the source normal scale")
    rgb = original_map(doc, binary, base, size)
    normal = original_map(doc, binary, mat["normalTexture"], size)
    pos, uv, normals, _ = triangles(doc, binary, index)
    axes = np.asarray(cfg["axes"])
    if axes.dtype.kind != "i" or sorted(abs(axes).tolist()) != [1, 2, 3]:
        raise ValueError("Use a signed permutation of [1,2,3] for the local axes")
    matrix = np.eye(3, dtype="f")[abs(axes) - 1] * np.sign(axes[:, None]).astype("f")
    origin = np.asarray(cfg["origin_m"], dtype="f")
    if origin.shape != (3,) or not np.isfinite(origin).all():
        raise ValueError("A finite, local origin in metres is required")
    pos = (pos - origin) @ matrix.T
    normals = normals @ matrix.T
    added = 0
    if selected_faces is not None:
        if selected_faces.shape != (len(pos),):
            raise ValueError("Require one labelled triangle per local face")
        part = cfg["part"]
        if part["profile"] == "baked-goods" and "display_bounds_m" in part["settings"]:
            missing = (
                bread_returns(pos.mean(1), normals.mean(1), part["settings"]) & ~selected_faces
            )
            added = int(missing.sum())
            selected_faces = selected_faces | missing
            if selected_faces.all():
                raise ValueError("Display bounds swallow the entire base material")
    area = np.linalg.norm(np.cross(pos[:, 1] - pos[:, 0], pos[:, 2] - pos[:, 0]), axis=1)
    du, dv = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    chart = abs(du[:, 0] * dv[:, 1] - du[:, 1] * dv[:, 0])
    texel = np.maximum(0.01, np.sqrt(area / np.maximum(chart, 1e-15)) * (1000 / size))
    hit, bary = raster(uv, size, size)
    count = int(np.count_nonzero(hit >= 0))
    if not count or chart.sum() * size * size / 2 > count * 1.015 + 8:
        raise ValueError("Check for empty or overlapping UV charts before finishing")
    repairs = []
    if "stave_panels_m" in cfg["settings"]:
        if cfg["profile"] != "ironbound-counter":
            raise ValueError("Stave repair requires the ironbound counter profile")
        repairs = repair_panels(
            rgb, hit, bary, pos, selected_faces, cfg["settings"]["stave_panels_m"]
        )
    rm = np.zeros_like(rgb)
    height = np.zeros(hit.shape, "f")
    shader = PROFILES[cfg["profile"]]
    for y in range(0, size, 64):
        yy, xx = np.nonzero(hit[y : y + 64] >= 0)
        if not len(yy):
            continue
        yy += y
        tri = hit[yy, xx]
        b = bary[yy, xx]
        weights = np.c_[1 - b.sum(axis=1), b]
        location = np.einsum("ij,ijk->ik", weights, pos[tri])
        direction = unit(np.einsum("ij,ijk->ik", weights, normals[tri]))
        source_color = rgb[yy, xx].astype("f")
        if selected_faces is None:
            color, roughness, metal, rise = shader(
                fields, location.T, direction.T, source_color, cfg["settings"]
            )
        else:
            # Evaluate each material only on its assigned faces. A loaf need never learn carpentry.
            color = np.empty_like(source_color)
            roughness, metal, rise = np.empty((3, len(tri)), dtype="f")
            choose = selected_faces[tri]
            for active, spec in ((~choose, cfg), (choose, cfg["part"])):
                if active.any():
                    result = PROFILES[spec["profile"]](
                        fields,
                        location[active].T,
                        direction[active].T,
                        source_color[active],
                        spec["settings"],
                    )
                    color[active], roughness[active], metal[active], rise[active] = result
        if not all(np.isfinite(v).all() for v in (color, roughness, metal, rise)):
            raise ValueError("Nonfinite material response")
        rgb[yy, xx] = np.rint(color).clip(0, 255).astype("u1")
        rm[yy, xx, 0] = 255
        rm[yy, xx, 1] = np.rint(255 * roughness).clip(0, 255).astype("u1")
        rm[yy, xx, 2] = np.rint(255 * metal).clip(0, 255).astype("u1")
        height[yy, xx] = rise
    del bary
    # A tiny selected slot can share the full source atlas with a protected one.
    # Its private maps only need this slot's pixels and the filtering gutter.
    if len(doc["materials"]) > 1:
        rgb[hit < 0] = 0
        normal[hit < 0] = [128, 128, 255]
    relief(rgb, rm, normal, height, hit, texel, normal_scale)
    quality = cfg.get("jpeg_quality", 96)
    pbr["baseColorTexture"] = encoded_channel(doc, blob, base, "Hybrid color", rgb, quality)
    pbr["metallicRoughnessTexture"] = encoded_channel(
        doc, blob, pbr.get("metallicRoughnessTexture", base), "Hybrid response", rm, quality
    )
    pbr["roughnessFactor"] = pbr["metallicFactor"] = 1
    mat["normalTexture"].update(
        encoded_channel(doc, blob, mat["normalTexture"], "Hybrid relief", normal, quality)
    )
    return dict(
        index=index,
        name=mat["name"],
        size=size,
        triangles=len(pos),
        covered_texels=count,
        extra_part_faces=added,
        repaired_stave_texels=repairs,
    )


def finish(source, output, report, recipe):
    started = time.perf_counter()
    if (
        len({p.resolve() for p in (source, output, report, recipe)}) != 4
        or output.exists()
        or report.exists()
    ):
        raise ValueError("Choose distinct, new paths for the derivative and receipt")
    raw = source.read_bytes()
    cfg = json.loads(recipe.read_text(encoding="utf-8-sig"))
    if cfg["schema"] != "rac.hybrid-recipe.v1" or cfg["source_sha256"] != sha(raw):
        raise ValueError("Bind this recipe to the exact source SHA-256")
    if cfg["profile"] not in PROFILES or not isinstance(cfg["settings"], dict):
        raise ValueError("Select a known hybrid profile and settings")
    quality = cfg.get("jpeg_quality", 96)
    if type(quality) is not int or not 88 <= quality <= 98:
        raise ValueError("Supply JPEG quality from 88 to 98")
    doc, binary = read_glb(raw)
    if not binary or any("uri" in im for im in doc["images"]):
        raise ValueError("Only embedded GLB sources are supported")
    if len(doc["meshes"]) != 1 or any("skin" in node for node in doc["nodes"]):
        raise ValueError("Use one unskinned rest mesh with metre units")
    materials = doc["materials"]
    selected = cfg["materials"]
    if (
        not isinstance(selected, dict)
        or not selected
        or any(
            str(i) not in {str(k) for k in range(len(materials))}
            or materials[int(i)]["name"] != name
            for i, name in selected.items()
        )
    ):
        raise ValueError("Bind every edited material by index and name")
    fields = Fields(cfg["seed"])
    blob = bytearray(binary)
    selected_faces, part_proof = part_faces(doc, binary, cfg, recipe.parent)
    rows = [shade(doc, binary, blob, int(i), cfg, fields, selected_faces) for i in selected]
    doc["buffers"][0]["byteLength"] = len(blob)
    compact, stored, packing = prune(doc, bytes(blob))
    if packing["materials_before_after"][0] != len(compact["materials"]):
        raise ValueError("Remove orphan materials before applying the finish")
    result = write_glb(compact, stored)
    check, reopened = read_glb(result)
    if check["meshes"] != doc["meshes"] or not reopened.startswith(stored):
        raise ValueError("Reopened model failed mesh or embedded data check")
    proof = dict(
        schema="reference-asset-compiler.hybrid-finish.v1",
        ok=True,
        source_sha256=sha(raw),
        output_sha256=sha(result),
        recipe_sha256=sha(recipe.read_bytes()),
        profile=cfg["profile"],
        seed=cfg["seed"],
        materials=rows,
        part=part_proof,
        packing=packing,
        jpeg_quality=quality,
        embedded_image_bytes=sum(
            check["bufferViews"][im["bufferView"]]["byteLength"] for im in check["images"]
        ),
        cpu_seconds_elapsed=round(time.perf_counter() - started, 3),
        original_ao_retained=True,
        new_paint_jobs=0,
        geometry_bakes=0,
        visual_acceptance="pending",
        production_ready=False,
    )
    for path in (output, report):
        path.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(result)
    report.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf8")
    return proof


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("source", "output", "report"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--textures", required=True, type=Path)
    args = parser.parse_args(argv)
    cv2.setNumThreads(1)
    try:
        finish(args.source, args.output, args.report, args.textures)
    except (ValueError, KeyError, TypeError, IndexError, OSError, cv2.error) as exc:
        parser.exit(1, f"RAC_ERROR {exc}\n")
    print("HYBRID_FINISH_OK — the patina is new, the joinery remains untouched.")


if __name__ == "__main__":
    main(sys.argv[2:] if sys.argv[1:2] == ["--"] else sys.argv[1:])
