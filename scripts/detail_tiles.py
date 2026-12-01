"""Tiling detail maps for the surfaces a model's sheet cannot carry.

One 8192 sheet over a 3.3 m corner of wall is 843 pixels a metre: a texel is
1.2 mm. A player in a headset at arm's length wants two to three times that,
and a pore, a pit or a grain of stone is smaller than a texel anyway, which is
why `material-sweep` fades its own fine pattern out on a sheet that coarse. So
the finest layer does not go on the sheet at all. It is a small tile that
repeats, laid by world position in the engine's material and switched on, class
by class, by the surface mask the compiler already writes.

This stage makes those tiles from the same surface profile `material-sweep`
reads: for each class whose pattern it knows, a height map, a normal map and a
roughness map, 4096 pixels to the metre, seamless because they are built in the
frequency domain. The amounts are physical -- millimetres of relief -- so the
normal means the same thing on every model. Nothing is taken from a picture or
downloaded: it is noise with the proportions of the stone the profile names,
from a seed.

A class with a pattern no tile is made for yet (fibres, weave, metal) is named
in the report with the reason, not skipped silently.

Usage:
    python detail_tiles.py PROFILE.json TILES.json REPORT.json [--resolution 4096] [--seed 8]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

PIXELS_PER_METRE = 4096          # 0.244 mm a texel, whatever the tile's size
SIZES = (512, 1024, 2048, 4096)
PROFILE_SCHEMA = "rac.surface-response.v1"
# Relief in millimetres for dressed, weathered stone: grain you feel with a
# fingertip, a face that is not a mirror, and pits you can see.
PORES = {"grain_mm": 0.02, "swell_mm": 0.10, "small_pit_mm": 0.30, "large_pit_mm": 0.70}


def pores_height(size: int, pitch_mm: float, seed: int):
    """A pitted stone face as height in millimetres, periodic in both directions.

    Everything scales with the profile's pitch: the grain is a sixth of it and
    up, the pits an eighth and a third of it across and about one to a pitch
    squared. Bands are cut in the frequency domain, so the tile has no edge.
    """
    import numpy as np

    rng = np.random.default_rng(seed)
    texel_mm = 1000.0 / PIXELS_PER_METRE
    tile_cm = size * texel_mm / 10.0
    fy = np.fft.fftfreq(size)[:, None]
    fx = np.fft.fftfreq(size)[None, :]
    frequency = np.sqrt(fx * fx + fy * fy) / texel_mm                 # cycles a millimetre

    def band(low_mm, high_mm, slope):
        low_mm = max(low_mm, 2.2 * texel_mm)                           # nothing finer than the texels can hold
        spectrum = np.fft.fft2(rng.standard_normal((size, size)))
        keep = (frequency > 1.0 / max(high_mm, low_mm * 1.5)) & (frequency < 1.0 / low_mm)
        plane = np.fft.ifft2(spectrum * np.where(keep, np.maximum(frequency, 1e-9) ** (-slope), 0.0)).real
        return plane / max(float(plane.std()), 1e-12)

    def pits(per_cm2, radius_mm):
        count = max(1, int(round(per_cm2 * tile_cm * tile_cm)))
        plane = np.zeros((size, size), np.float64)
        np.add.at(plane, (rng.integers(0, size, count), rng.integers(0, size, count)), rng.uniform(0.4, 1.0, count))
        dimple = np.exp(-0.5 * (frequency * 2.0 * np.pi * max(radius_mm, 1.2 * texel_mm)) ** 2)
        plane = np.fft.ifft2(np.fft.fft2(plane) * dimple).real
        return plane / max(float(plane.max()), 1e-12)

    pitch_cm = pitch_mm / 10.0
    grain = band(0.16 * pitch_mm, 1.6 * pitch_mm, 1.3)
    swell = band(1.6 * pitch_mm, 16.0 * pitch_mm, 1.6)
    small = pits(0.72 / (pitch_cm * pitch_cm), 0.12 * pitch_mm)
    large = pits(0.05 / (pitch_cm * pitch_cm), 0.34 * pitch_mm)
    height = (PORES["grain_mm"] * grain + PORES["swell_mm"] * swell
              - PORES["small_pit_mm"] * small - PORES["large_pit_mm"] * large)
    return height, grain


GENERATORS = {"pores": pores_height}


def maps_from_height(height_mm, grain):
    """Normal (green down, as Unreal reads it) and roughness from a periodic height in millimetres."""
    import numpy as np

    texel_mm = 1000.0 / PIXELS_PER_METRE
    # Central differences that wrap, so the normal has no seam where the tile repeats.
    dx = (np.roll(height_mm, -1, axis=1) - np.roll(height_mm, 1, axis=1)) / (2.0 * texel_mm)
    dy = (np.roll(height_mm, -1, axis=0) - np.roll(height_mm, 1, axis=0)) / (2.0 * texel_mm)
    normal = np.dstack([-dx, -dy, np.ones_like(dx)])
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    # Pits hold dust and scatter; rubbed high grain is a little smoother. Centred on a half, to multiply by.
    rough = np.clip(0.5 + 0.22 * np.clip(-height_mm / 0.5, -1.0, 1.0) + 0.02 * grain, 0.0, 1.0)
    return normal, rough


def srgb_encoded(linear):
    """Stored so a colour sampler, which decodes sRGB, hands back the linear value meant."""
    import numpy as np

    linear = np.clip(linear, 0.0, 1.0)
    return np.where(linear <= 0.0031308, linear * 12.92, 1.055 * np.power(linear, 1.0 / 2.4) - 0.055)


def sha256(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_tiles(profile_path, output, report, size=4096, seed=8) -> dict:
    import cv2
    import numpy as np

    profile_path, output, report = Path(profile_path), Path(output), Path(report)
    if len({path.resolve() for path in (profile_path, output, report)}) != 3:
        raise ValueError("Profile, output and report need distinct paths")
    if output.exists() or report.exists():
        raise ValueError("Keep prior candidates; select new output and report paths")
    if size not in SIZES:
        raise ValueError("A tile is {0} pixels across".format(", ".join(str(value) for value in SIZES)))
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    if profile.get("schema") != PROFILE_SCHEMA or not isinstance(profile.get("classes"), dict):
        raise ValueError("Expected a {0} surface profile, the one material-sweep reads".format(PROFILE_SCHEMA))
    folder = output.with_suffix("")
    made, without = {}, {}
    for number, (name, surface) in enumerate(sorted(profile["classes"].items())):
        pattern = surface.get("pattern")
        if pattern not in GENERATORS:
            without[name] = ("its pattern is smooth; it has no fine relief to add" if pattern == "smooth"
                             else "no detail tile is made for the pattern '{0}' yet".format(pattern))
            continue
        pitch = float(surface.get("pitch_mm", 0))
        if not 0.5 <= pitch <= 100:
            raise ValueError("The class {0} needs a pitch between 0.5 and 100 mm to size its detail".format(name))
        height, grain = GENERATORS[pattern](size, pitch, seed + number)
        normal, rough = maps_from_height(height, grain)
        folder.mkdir(parents=True, exist_ok=True)
        low, high = float(height.min()), float(height.max())
        files = {"height": "{0}-height.png".format(name), "normal": "{0}-normal.png".format(name),
                 "roughness_srgb": "{0}-roughness-srgb.png".format(name)}
        cv2.imwrite(str(folder / files["height"]), np.round((height - low) / (high - low) * 65535).astype(np.uint16))
        cv2.imwrite(str(folder / files["normal"]),
                    cv2.cvtColor(np.round((normal * 0.5 + 0.5) * 65535).astype(np.uint16), cv2.COLOR_RGB2BGR))
        cv2.imwrite(str(folder / files["roughness_srgb"]),
                    cv2.cvtColor(np.round(srgb_encoded(rough) * 255).astype(np.uint8), cv2.COLOR_GRAY2BGR))
        tilt = np.degrees(np.arccos(np.clip(normal[..., 2], -1.0, 1.0)))
        made[name] = {
            "pattern": pattern, "pitch_mm": pitch, "seed": seed + number,
            "files": {key: "{0}/{1}".format(folder.name, value) for key, value in files.items()},
            "sha256": {key: sha256(folder / value) for key, value in files.items()},
            "height_range_mm": round(high - low, 4), "height_rms_mm": round(float(height.std()), 4),
            "tilt_degrees": {"p50": round(float(np.percentile(tilt, 50)), 2), "p90": round(float(np.percentile(tilt, 90)), 2),
                             "p99": round(float(np.percentile(tilt, 99)), 2)},
            "roughness_mean": round(float(rough.mean()), 4),
        }
    if not made:
        raise ValueError("No class in this profile has a pattern a detail tile is made for ({0})".format(
            ", ".join(sorted(GENERATORS))))
    manifest = {
        "schema": "rac.detail-tiles.v1", "size": size, "tile_m": size / PIXELS_PER_METRE,
        "pixels_per_metre": PIXELS_PER_METRE,
        "conventions": {"normal": "tangent space, green down (Unreal reads it as it is; flip green for glTF)",
                        "roughness_srgb": "a multiplier centred on 0.5, sRGB-encoded so a colour sampler returns it linear",
                        "height": "16 bits across height_range_mm"},
        "classes": made,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    result = {
        "schema": "reference-asset-compiler.detail-tiles.v1",
        "profile": str(profile_path.resolve()), "profile_sha256": sha256(profile_path),
        "output": str(output.resolve()), "output_sha256": sha256(output), "tiles_folder": str(folder.resolve()),
        "size": size, "tile_m": manifest["tile_m"], "mm_per_texel": round(1000.0 / PIXELS_PER_METRE, 4),
        "classes_with_a_tile": made, "classes_without": without,
        "made_from": "the surface profile and a seed; nothing downloaded and nothing taken from a picture",
        "used_by": "scripts/ue5/build_detail_material.py, on the class the surface mask marks",
        "requires_fixed_view_review": True, "production_grade": False,
    }
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--"]:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("source", "output", "report"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--resolution", type=int, default=4096, help="Tile size in pixels; always 4096 to the metre")
    parser.add_argument("--seed", type=int, default=8)
    args = parser.parse_args(argv)
    try:
        result = make_tiles(args.source, args.output, args.report, args.resolution, args.seed)
    except (ValueError, KeyError, OSError, TypeError) as problem:
        parser.exit(1, "RAC_ERROR {0}\n".format(problem))
    print(json.dumps(result, indent=2))
    print("DETAIL_TILES_COMPLETE -- small enough to be grain, large enough to be seen.")


if __name__ == "__main__":
    main()
