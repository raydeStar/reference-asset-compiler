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
from hybrid_surfaces import PROFILES, Fields
from prune_glb_payload import prune
from surface_atlas import raster, read_image, triangles, unit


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


def shade(doc, binary, blob, index, cfg, fields):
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
    area = np.linalg.norm(np.cross(pos[:, 1] - pos[:, 0], pos[:, 2] - pos[:, 0]), axis=1)
    du, dv = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
    chart = abs(du[:, 0] * dv[:, 1] - du[:, 1] * dv[:, 0])
    texel = np.maximum(0.01, np.sqrt(area / np.maximum(chart, 1e-15)) * (1000 / size))
    hit, bary = raster(uv, size, size)
    count = int(np.count_nonzero(hit >= 0))
    if not count or chart.sum() * size * size / 2 > count * 1.015 + 8:
        raise ValueError("Check for empty or overlapping UV charts before finishing")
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
        color, roughness, metal, rise = shader(
            fields, location.T, direction.T, rgb[yy, xx].astype("f"), cfg["settings"]
        )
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
    return dict(index=index, name=mat["name"], size=size, triangles=len(pos), covered_texels=count)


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
    rows = [shade(doc, binary, blob, int(i), cfg, fields) for i in selected]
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
