"""Conservative, opt-in material proposals for anonymous painted prop atlases."""

import hashlib
import io
import re
from pathlib import Path

import numpy as np
from PIL import Image

from surface_atlas import raster, read_image, triangles

# The numeric IDs are stable across props so the same palette works in every review.
LABELS = {
    1: "enamel",
    2: "hardware",
    3: "worn_steel",
    4: "worn_leather",
    5: "wood_grain",
    6: "upholstery",
    7: "tarnished_metal",
}
GENERIC = re.compile(r"(?:default(?:material)?|material|mat|lambert|painted)(?:[. _-]?\d+)?", re.I)


def evidence(rgb, response, occupied):
    """Estimate the palette and response range without letting unused UV padding vote."""
    r, g, b = rgb[occupied].T.astype("i2")
    rough, metal = response[occupied].T
    if not len(r):
        return None
    warm = (r > g) & (g > b) & (r - b > 24)
    matte = rough > 180
    # Some paint tools compress a metal signal into the lower half of the channel.
    high = float(np.percentile(metal, 95))
    cutoff = int(np.clip(round(high * 0.5), 40, 128))
    stats = {
        "warm_fraction": round(float(warm.mean()), 4),
        "cool_fraction": round(float(((g > r + 10) & (b > r + 10)).mean()), 4),
        "matte_fraction": round(float(matte.mean()), 4),
        "metal_cutoff": cutoff,
        "metal_p95": round(high, 2),
        "roughness_median": float(np.median(rough)),
    }
    if warm.mean() > 0.65 and matte.mean() > 0.5 and high < 160:
        if np.ptp(np.percentile(r, [5, 95])) < 32:
            return None
        # Strong dyed regions and a separate, smoother trim are common in upholstery.
        dyed = (r > 80) & (g < 0.6 * r) & (b < 0.55 * g) & matte
        stats["surface"] = "dyed textile" if dyed.mean() > 0.15 and high > 64 else "wood"
    elif high > 150 and (metal > 128).mean() > 0.8:
        stats["surface"] = "metal"
    elif high > 100 and (metal < 64).mean() > 0.15:
        # A low-gloss warm hide and a glossy enamel are especially easy to confuse.
        light = (metal < 64) & (r > 120) & (r > b) & (b > 0.6 * r)
        hide = light.mean() > 0.25 and 52 <= np.median(rough[light]) <= 155
        stats["surface"] = "leather and metal" if hide else "enamel and metal"
        if not hide:
            # Learn a brass swatch from conductive pixels. The painter can give
            # the same trim very different metal values on opposite UV islands.
            strong = warm & (metal >= max(160, high * 0.8)) & (r > 75) & (b < 0.55 * r)
            if strong.mean() >= 0.025:
                gr, br = (np.median(channel[strong] / r[strong]) for channel in (g, b))
                similar = (abs(g - gr * r) < 0.08 * r) & (abs(b - br * r) < 0.1 * r)
                if (similar & (metal < cutoff) & (r > 75)).mean() >= 0.025:
                    stats["hardware_chroma"] = [round(float(gr), 4), round(float(br), 4)]
            cool = (r < 100) & (b > r + 16) & (b > g) & (g > r)
            if cool.mean() > 0.04:
                stats["steel_chroma"] = round(float(np.median((b[cool] - r[cool]) / b[cool])), 4)
    elif (
        warm.mean() > 0.6
        and np.ptp(np.percentile(rough, [10, 90])) > 90
        and ((metal > 48).mean() > 0.005 and (g > r + 8).mean() > 0.01)
    ):
        stats["surface"] = "weathered finish"
    else:
        return None
    return stats


def classify(rgb, response, stats):
    """Assign finish families by local appearance, retaining narrow painted boundaries."""
    r, g, b = rgb.astype("i2").transpose(2, 0, 1)
    metal = response[:, :, 1]
    family = stats["surface"]
    cutoff = stats["metal_cutoff"]
    warm = (r > b + 28) & (r >= g)
    if family == "wood":
        out = np.full(r.shape, 5, dtype="u1")
    elif family == "dyed textile":
        # A scuffed trim can be just as rough as the fabric around it.
        trim = warm & (g > 0.62 * r) & (metal >= cutoff * 0.94)
        out = np.where(trim, 5, 6)
    elif family == "weathered finish":
        # Preserve cool painted accents. Dark nonconductive regions may be handles.
        accent = (g > r + 10) | (b > r + 10)
        fittings = (metal >= cutoff) | ((r - g > 24) & (g - b > 20))
        out = np.where(accent, 1, np.where(fittings, 2, np.where(r < 60, 4, 7)))
    else:
        polished = (g > r + 10) & (b > r + 10)
        if stats["cool_fraction"] > 0.1:
            polished &= (g > 86) & (g > b * 0.93)
        blue_steel = (b > r + 16) & (r < 100) & (b > g * 1.03)
        body = 4 if family == "leather and metal" else 1
        out = np.where(metal >= cutoff, np.where(warm, 2, 3), body)
        if family == "enamel and metal":
            out[blue_steel] = 3
            if "hardware_chroma" in stats:
                gr, br = stats["hardware_chroma"]
                # Match ratios rather than brightness so shadowed gold survives.
                same = (abs(g - gr * r) < 0.125 * r) & (abs(b - br * r) < 0.17 * r)
                out[same & (r > 45) & (r > g) & (g > b)] = 2
            if "steel_chroma" in stats:
                # Dark, low-chroma parts of a rail can fall below the absolute cutoff.
                cool = (g > r) & (b >= g) & (r < 100) & (b > 20)
                out[cool & (b - r > 0.42 * stats["steel_chroma"] * b)] = 3
        out[polished] = 1
    return out.astype("u1")


def propose(doc, binary, index, size):
    mat = doc["materials"][index]
    pbr = mat.get("pbrMetallicRoughness", {})
    ext = mat.get("extensions", {})
    spec = ext.get("KHR_materials_specular", {})
    if (
        doc.get("skins")
        or mat.get("alphaMode", "OPAQUE") != "OPAQUE"
        or ext.keys() - {"KHR_materials_specular"}
        or spec.keys() - {"specularFactor", "specularColorFactor"}
    ):
        return None, "Review skinned, transparent or extended materials separately"
    if not all(k in pbr for k in ("baseColorTexture", "metallicRoughnessTexture")):
        return None, "Both base color and metallic-roughness maps are required"
    if pbr.get("baseColorFactor", [1] * 4) != [1] * 4:
        return None, "Review tinted base colors separately"
    _, uv, *_ = triangles(doc, binary, index)
    if not np.isfinite(uv).all() or uv.min() < -1e-5 or uv.max() > 1.00001:
        return None, "Review tiled or invalid UVs separately"
    paint = read_image(doc, binary, pbr["baseColorTexture"]).convert("RGB")
    mr = read_image(doc, binary, pbr["metallicRoughnessTexture"]).convert("RGB")
    factors = np.array([pbr.get("roughnessFactor", 1), pbr.get("metallicFactor", 1)], "f")

    def sample(n):
        def resize(image):
            return np.asarray(image.resize((n, n), Image.Resampling.BILINEAR))

        return resize(paint), np.rint(resize(mr)[:, :, 1:] * factors).clip(0, 255).astype("u1")

    n = min(size, 384)
    occupied = raster(uv, n, n)[0] >= 0
    stats = evidence(*sample(n), occupied)
    if stats is None:
        return None, "No supported finish has sufficient texture evidence"
    labels = classify(*sample(size), stats)
    stream = io.BytesIO()
    Image.fromarray(labels).save(stream, format="PNG")
    return (stream.getvalue(), {str(i): LABELS[i] for i in np.unique(labels)}), stats


def generate(doc, binary, cfg, output: Path, size):
    """Generate sidecars only for generic slots. Never silently replace a painted mask."""
    if type(size) is not int or not 32 <= size <= 4096:
        raise ValueError("Automatic mask size must be between 32 and 4096")
    review = {"method": "prop-pbr-v3", "visual_approval": "pending", "slots": {}}
    pending = []
    for index, mat in enumerate(doc["materials"]):
        name = mat["name"]
        if not GENERIC.fullmatch(name.strip()) or cfg["materials"][name] != {"keep": True}:
            continue
        try:
            result, details = propose(doc, binary, index, size)
        except (ValueError, KeyError, IndexError, OSError) as error:
            result, details = None, str(error)
        if result is None:
            review["slots"][name] = {"keep": details}
            continue
        data, labels = result
        path = output.with_name(f"{output.name}.slot-{index}.png")
        if path.exists():
            raise FileExistsError(f"Keep the previous mask and choose a fresh output: {path}")
        pending.append((path, data))
        cfg["materials"][name] = {
            "size": size,
            "mask": path.name,
            "labels": labels,
            "mask_sha256": hashlib.sha256(data).hexdigest(),
        }
        review["slots"][name] = details
    cfg["automatic_masks"] = review
    for path, data in pending:
        with path.open("xb") as stream:
            stream.write(data)
