"""A registered picture, sharpened before it is laid on a model.

`reference-patch` projects a picture onto a model's sheet. When that picture is
a crop of the reference -- one wall of a concept picture, a few hundred pixels
of it stretched over three metres -- the sheet ends up holding the crop
magnified, and no sheet size helps. On CT-08.1-B the limestone of all four
wall faces came from one 1440 pixel picture laid over 3.5 m: the 8192 sheet had
843 pixels a metre and the stone on it about 275. Shrunk to 4096 and back, the
stone differed by 0.4 of 255 grey levels. At arm's length the mason's tool
marks read as soft dunes.

So the picture is enlarged first. RealESRGAN x4 -- the weights
Hunyuan3D-Paint already ships for its own super-resolution, run in the
painter's own Python -- turns the soft marks into cut ones, and the picture is
then given back the tone of the picture it came from: the upscaler moved the
limestone's blue by three levels on its own, and the registered picture is the
contract. Everything broader than about a hundredth of the picture is taken
from the original again; only what is finer is kept from the upscale.

Nothing is drawn here and nothing is chosen: the output is the same picture,
with the same marks in the same places, at four times the size. It is a
candidate for `reference-patch` to project and for a person to look at on the
model, not an approval.

A picture whose detail runs much finer one way than the other is stopped before
anything runs. That is what a wall flattened out of a steep view of the
reference looks like: CT-04.3-B's two walls were seen at an angle in the
reference, came out with their stones twice as wide as tall, and sharpening
only cut the smear sharper. Such a picture is redrawn face-on first. Some
materials do run one way -- wood grain, boards, rope -- and those go ahead when
the reason is given, which the report keeps.

Usage:
    python sharpen_reference.py SOURCE.png OUTPUT.png REPORT.json --torch-python PYTHON --weights RealESRGAN_x4plus.pth
        [--detail-runs-one-way "oak grain runs along the boards"]
        [--detail-region corner 880 295 980 744] [--detail-region surround 104 375 727 598]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

SCALE = 4
# RealESRGAN_x4plus.pth as xinntao published it (BSD-3-Clause) and as Hunyuan3D-2.1 ships it.
WEIGHTS_SHA256 = "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"
# Tone is restored over this share of the picture's longer side: 12 pixels of a
# 1440 pixel picture, 3 cm of a 3.5 m wall. Wider than any tool mark, so the
# upscale keeps every mark; far narrower than a block, so each block keeps the
# colour the registered picture gave it.
TONE_SHARE = 1.0 / 120.0
LONGEST_SOURCE = 2048            # four times this is the largest sheet the compiler writes
TILE = 512
# How much finer a picture's detail may run one way than the other. Measured on
# Frastown's registered pictures: the face-on ones ran 0.95 to 1.23 (down over
# across), no picture that was not flattened ran past 1.44, CT-04.3-B's two
# flattened walls ran 1.75 and 1.91, and face-on pictures stretched twice
# across ran 1.58 to 2.83. Either way round: a picture squashed across is
# stopped too.
ONE_WAY_LIMIT = 1.5
ONE_WAY_TILE = 96                # pixels; the picture is measured in tiles that lie wholly on the subject
REGION_TILE = 64                 # a narrow quoin can be just 100 source pixels wide
ONE_WAY_LEAST_TILES = 24         # fewer than this and there is too little subject to tell
WORKER_LINE = "SHARPEN_WORKER "


def sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tone_sigma(shape) -> float:
    """How broad a tone is, in the source picture's pixels."""
    return max(2.0, max(shape[0], shape[1]) * TONE_SHARE)


def restore_tone(original, upscaled, sigma):
    """The upscale's detail on the original's tone.

    What the two pictures disagree about at scales broader than `sigma` (in the
    original's pixels) is taken from the original; the rest is the upscale's.
    The disagreement is measured at the original's size, where it is cheap, and
    stretched back: it is smooth by construction, so nothing is lost by that.
    """
    import cv2
    import numpy as np

    original = np.asarray(original, dtype=np.float32)
    upscaled = np.asarray(upscaled, dtype=np.float32)
    height, width = original.shape[:2]
    shrunk = cv2.resize(upscaled, (width, height), interpolation=cv2.INTER_AREA)
    broad = cv2.GaussianBlur(original - shrunk, (0, 0), float(sigma))
    lift = cv2.resize(broad, (upscaled.shape[1], upscaled.shape[0]), interpolation=cv2.INTER_CUBIC)
    return np.clip(upscaled + lift, 0.0, 255.0)


def tone_shift(original, candidate, sigma) -> dict:
    """How far a larger picture's tone sits from the original's, in 8-bit levels."""
    import cv2
    import numpy as np

    original = np.asarray(original, dtype=np.float32)
    shrunk = cv2.resize(np.asarray(candidate, dtype=np.float32), (original.shape[1], original.shape[0]),
                        interpolation=cv2.INTER_AREA)
    apart = (shrunk - original).astype(np.float64)
    broad = cv2.GaussianBlur(apart, (0, 0), float(sigma))
    return {"mean_shift_bgr": [round(float(value), 3) for value in apart.reshape(-1, apart.shape[-1]).mean(axis=0)],
            "broad_rms_levels": round(float(np.sqrt((broad ** 2).mean())), 3)}


def fine_detail(picture) -> float:
    """The Laplacian variance of a picture's luminance: what an enlargement adds and a blur removes."""
    import cv2
    import numpy as np

    picture = np.asarray(picture, dtype=np.float32)
    luminance = picture @ np.array([0.0722, 0.7152, 0.2126], dtype=np.float32)       # BGR
    return float(cv2.Laplacian(luminance, cv2.CV_32F, ksize=1).astype(np.float64).var())


def subject_mask(gray):
    """Where a picture has a subject: not a flat backdrop, and not a row or column copied outward.

    Registered pictures are often padded by repeating their edge pixels outward,
    which reads as perfect streaks one way. A pixel is padding when nine in ten
    of its neighbours along a row (or a column) are exactly equal to the next;
    a stretched picture still changes a little from pixel to pixel and is kept.
    The subject's own outline is left out too, being an edge in every direction.
    """
    import cv2
    import numpy as np

    levels = np.asarray(gray, dtype=np.int16)
    same_across = (np.diff(levels, axis=1, append=levels[:, -1:]) == 0).astype(np.float32)
    same_down = (np.diff(levels, axis=0, append=levels[-1:, :]) == 0).astype(np.float32)
    window = (15, 15)
    subject = (cv2.boxFilter(same_across, -1, window) < 0.9) & (cv2.boxFilter(same_down, -1, window) < 0.9)
    return cv2.erode(subject.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0


def proportion(picture, *, tile_size=ONE_WAY_TILE) -> dict:
    """How much finer a picture's detail runs down it than across it (1 is the same both ways).

    The luminance, less everything broader than 24 pixels (the blocks and
    courses, which are the drawing's business), is cut into overlapping tiles
    that lie wholly on the subject. Their power along rows and along columns is
    summed, and on each axis the bandwidth is the frequency below which 97% of
    the detail sits. A picture stretched N times across has its across bandwidth
    cut by about N.
    """
    import cv2
    import numpy as np

    picture = np.asarray(picture, dtype=np.float32)
    gray = picture @ np.array([0.0722, 0.7152, 0.2126], dtype=np.float32) if picture.ndim == 3 else picture
    mask = subject_mask(np.round(gray))
    detail = gray - cv2.GaussianBlur(gray, (0, 0), 24.0)
    size, step = tile_size, tile_size // 2
    window = np.hanning(size).astype(np.float32)
    across = np.zeros(size // 2, np.float64)
    down = np.zeros(size // 2, np.float64)
    tiles = 0
    for top in range(0, gray.shape[0] - size + 1, step):
        for left in range(0, gray.shape[1] - size + 1, step):
            if mask[top:top + size, left:left + size].mean() < 0.98:
                continue
            tile = detail[top:top + size, left:left + size]
            tile = tile - tile.mean()
            across += (np.abs(np.fft.rfft(tile * window[None, :], axis=1)) ** 2).sum(axis=0)[1:]
            down += (np.abs(np.fft.rfft(tile * window[:, None], axis=0)) ** 2).sum(axis=1)[1:]
            tiles += 1
    measured = {"tiles": tiles, "share_of_picture_measured": round(float(mask.mean()), 3)}
    if tiles < ONE_WAY_LEAST_TILES or across.sum() <= 0 or down.sum() <= 0:
        return {**measured, "down_over_across": None}

    def bandwidth(power):
        return float(np.searchsorted(np.cumsum(power) / power.sum(), 0.97) + 1)

    return {**measured, "down_over_across": bandwidth(down) / bandwidth(across)}


def check_proportion(picture, reason=None, *, region=None) -> dict:
    """Stop a picture whose detail runs much finer one way, unless a reason is given. Returns what the report keeps."""
    measured = proportion(picture, tile_size=REGION_TILE if region else ONE_WAY_TILE)
    ratio = measured["down_over_across"]
    reason = (reason or "").strip() or None
    kept = {"measure": "detail bandwidth down the picture over across it, on the subject only (1 = the same both ways)",
            "down_over_across": None if ratio is None else round(ratio, 3), "limit": ONE_WAY_LIMIT,
            "tiles": measured["tiles"], "share_of_picture_measured": measured["share_of_picture_measured"]}
    if ratio is None:
        return {**kept, "verdict": "too little subject to measure; not checked"}
    one_way = max(ratio, 1.0 / ratio)
    if one_way <= ONE_WAY_LIMIT:
        return {**kept, "verdict": "even"}
    if region:
        direction = "down" if ratio > 1 else "across"
        raise ValueError(f"Detail region {region!r} runs {one_way:.2f} times finer {direction} "
                         f"(limit {ONE_WAY_LIMIT}). Redraw it face-on and check the registration.")
    if reason:
        return {**kept, "verdict": "runs one way; accepted", "accepted_because": reason}
    finer, coarser, wide, tall = ("down", "across", "wider", "tall") if ratio > 1 else ("across", "down", "taller", "wide")
    raise ValueError(
        "The detail in this picture runs {0:.2f} times finer {1} than {2} (the limit is {3}). A wall flattened out "
        "of an angled view of the reference looks like this: its stones come out {4} than they are {5}, and "
        "sharpening would only cut the smear sharper. Redraw it face-on first (docs/REFERENCE_PATCH.md, \"A picture "
        "flattened out of an angled view\"). If the material really does run one way (wood grain, boards, rope), "
        "say so with --detail-runs-one-way \"why\" and it goes ahead with the reason in the report.".format(
            one_way, finer, coarser, ONE_WAY_LIMIT, wide, tall))


def check_regions(picture, regions) -> list[dict]:
    """Check named, non-directional details independently of the whole picture.

    A timber beam can earn an exception. The mason next door cannot borrow it.
    Coordinates are source pixels, with the right and bottom edges excluded.
    """
    height, width = picture.shape[:2]
    names = set()
    checks = []
    for region in regions or ():
        if not isinstance(region, (list, tuple)) or len(region) != 5:
            raise ValueError("Expected --detail-region NAME X0 Y0 X1 Y1")
        name, *bounds = region
        if not isinstance(name, str) or not name.strip() or name.strip() in names:
            raise ValueError("Each detail region needs a unique, nonempty name")
        name = name.strip()
        names.add(name)
        if not all(str(v).isascii() and str(v).isdecimal() for v in bounds):
            raise ValueError(f"Detail region {name!r} needs four nonnegative integer pixel coordinates")
        x0, y0, x1, y1 = map(int, bounds)
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise ValueError(f"Detail region {name!r} must have positive area inside {width} x {height}")
        measured = check_proportion(picture[y0:y1, x0:x1], region=name)
        if measured["down_over_across"] is None:
            raise ValueError(f"Detail region {name!r} has too little subject to measure "
                             f"({measured['tiles']} tiles, need {ONE_WAY_LEAST_TILES}). "
                             "Use a larger crop of the same material or a closer face-on source.")
        checks.append({"name": name, "bounds_px": [x0, y0, x1, y1], "tile_px": REGION_TILE, **measured})
    return checks


def read_picture(path):
    """A picture as BGR floats. A picture with holes in it is refused: the upscaler has no word for them."""
    import cv2
    import numpy as np

    picture = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if picture is None or picture.ndim < 2:
        raise ValueError("The picture could not be read: {0}".format(path))
    if picture.dtype != np.uint8:
        raise ValueError("The picture must be 8 bits a channel: {0}".format(path))
    if picture.ndim == 2:
        picture = np.dstack([picture] * 3)
    if picture.shape[2] == 4:
        if int(picture[..., 3].min()) < 255:
            raise ValueError("The picture has transparent pixels; give it a filled background first.")
        picture = picture[..., :3]
    return picture


def upscale(python, weights, source, target, timeout=900) -> dict:
    """Run the x4 network in the painter's Python and return what it reported."""
    finished = subprocess.run(
        [str(python), str(Path(__file__).resolve()), "--worker", str(source), str(target), str(weights)],
        capture_output=True, text=True, errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    told = [line for line in finished.stdout.splitlines() if line.startswith(WORKER_LINE)]
    if finished.returncode != 0 or not told or not Path(target).is_file():
        tail = "\n".join((finished.stderr or finished.stdout or "").splitlines()[-6:])
        raise ValueError("The upscaler did not finish (exit {0}):\n{1}".format(finished.returncode, tail))
    return json.loads(told[-1][len(WORKER_LINE):])


def worker(source, target, weights) -> None:
    """Inside the painter's Python: RealESRGAN x4, tiled, half precision, as Hunyuan3D-Paint runs it."""
    import types

    import cv2
    import torch
    import torchvision.transforms.functional as functional

    # basicsr still imports a module newer torchvision dropped; hand it the one function it wants.
    shim = types.ModuleType("torchvision.transforms.functional_tensor")
    shim.rgb_to_grayscale = functional.rgb_to_grayscale
    sys.modules.setdefault("torchvision.transforms.functional_tensor", shim)
    from basicsr.archs.rrdbnet_arch import RRDBNet
    from realesrgan import RealESRGANer

    started = time.time()
    network = RRDBNet(num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32, scale=SCALE)
    upsampler = RealESRGANer(scale=SCALE, model_path=str(weights), model=network, tile=TILE, tile_pad=24,
                             pre_pad=0, half=True, gpu_id=0)
    loaded = time.time() - started
    picture = cv2.imread(str(source), cv2.IMREAD_COLOR)
    torch.cuda.reset_peak_memory_stats()
    started = time.time()
    enlarged, _ = upsampler.enhance(picture, outscale=SCALE)
    torch.cuda.synchronize()
    seconds = time.time() - started
    if not cv2.imwrite(str(target), enlarged):
        raise SystemExit("could not write " + str(target))
    print(WORKER_LINE + json.dumps({
        "load_seconds": round(loaded, 2), "seconds": round(seconds, 2),
        "peak_vram_mib": int(round(torch.cuda.max_memory_allocated() / 2 ** 20)),
        "torch": torch.__version__, "device": torch.cuda.get_device_name(0)}), flush=True)


def sharpen(source, output, report, python, weights, one_way=None, regions=None) -> dict:
    import cv2
    import numpy as np

    source, output, report, weights = Path(source), Path(output), Path(report), Path(weights)
    if len({path.resolve() for path in (source, output, report)}) != 3:
        raise ValueError("Source, output and report need distinct paths")
    if output.exists() or report.exists():
        raise ValueError("Keep prior candidates; select new output and report paths")
    if output.suffix.lower() != ".png":
        raise ValueError("The sharpened picture is written as a PNG; name the output .png")
    picture = read_picture(source)
    height, width = picture.shape[:2]
    if max(height, width) > LONGEST_SOURCE:
        raise ValueError("A picture {0} pixels across needs no enlarging: four times it is past the largest "
                         "sheet ({1}).".format(max(height, width), LONGEST_SOURCE * SCALE))
    measured_proportion = check_proportion(picture, one_way)
    regional_checks = check_regions(picture, regions)
    if not weights.is_file():
        raise ValueError("The upscaler's weights are not at {0}".format(weights))
    weights_hash = sha256(weights)
    if weights_hash != WEIGHTS_SHA256:
        raise ValueError("These are not the RealESRGAN_x4plus weights this stage was proved with "
                         "(SHA-256 {0}...)".format(weights_hash[:12]))
    if not Path(python).is_file():
        raise ValueError("There is no Python at {0}".format(python))

    started = time.monotonic()
    raw = output.with_name(output.stem + ".upscaled-raw.png")
    told = upscale(python, weights, source, raw)
    upscaled_seconds = time.monotonic() - started
    try:
        enlarged = read_picture(raw)
        if enlarged.shape[:2] != (height * SCALE, width * SCALE):
            raise ValueError("The upscaler returned {0}, not four times {1}".format(enlarged.shape[:2], (height, width)))
        sigma = tone_sigma(picture.shape)
        before = tone_shift(picture, enlarged, sigma)
        fixed = np.round(restore_tone(picture, enlarged, sigma)).astype(np.uint8)
        raw_hash = sha256(raw)
    finally:
        raw.unlink(missing_ok=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), fixed):
        raise ValueError("The sharpened picture could not be written: {0}".format(output))
    stretched = cv2.resize(picture, (width * SCALE, height * SCALE), interpolation=cv2.INTER_CUBIC)
    was, raw_detail, now = fine_detail(stretched), fine_detail(enlarged), fine_detail(fixed)
    result = {
        "schema": "reference-asset-compiler.sharpened-reference.v1",
        "source": str(source.resolve()), "source_sha256": sha256(source), "source_size": [width, height],
        "output": str(output.resolve()), "output_sha256": sha256(output), "output_size": [width * SCALE, height * SCALE],
        "scale": SCALE,
        "upscaler": {"name": "RealESRGAN_x4plus", "weights": str(weights.resolve()), "weights_sha256": weights_hash,
                     "python": str(Path(python)), "tile": TILE, "half_precision": True,
                     "raw_output_sha256": raw_hash, **told},
        "proportion": measured_proportion,
        **({"detail_regions": regional_checks} if regional_checks else {}),
        "tone": {"restored_over_source_pixels": round(float(sigma), 2), "before": before,
                 "after": tone_shift(picture, fixed, sigma),
                 "why": "an upscaler moves colour a little in passing; the registered picture is the contract"},
        "fine_detail": {"measure": "Laplacian variance of luminance at the output size",
                        "source_stretched": round(was, 3), "upscaled": round(raw_detail, 3), "output": round(now, 3),
                        "times_the_source": round(now / was, 2) if was else None,
                        "kept_through_the_tone_step": round(now / raw_detail, 4) if raw_detail else None},
        "seconds": round(time.monotonic() - started, 2),
        "seconds_by_step": {"upscaling": round(upscaled_seconds, 2),
                            "tone_and_writing": round(time.monotonic() - started - upscaled_seconds, 2)},
        "drawn_here": "nothing; the same picture with the same marks in the same places, four times the size",
        "next": "project it with reference-patch (a mirrored face takes this picture mirrored) and look at it on the model",
        "requires_fixed_view_review": True,
        "production_grade": False,
    }
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main(argv=None) -> None:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if argv[:1] == ["--worker"]:
        worker(*argv[1:4])
        return
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("source", "output", "report"):
        parser.add_argument(name, type=Path)
    parser.add_argument("--torch-python", required=True, help="The painter's Python (it has torch, basicsr and realesrgan)")
    parser.add_argument("--weights", required=True, type=Path, help="RealESRGAN_x4plus.pth")
    parser.add_argument("--detail-runs-one-way", metavar="WHY",
                        help="Go ahead with a picture whose detail runs much finer one way than the other, "
                             "because the material does (e.g. 'oak grain runs along the boards'); kept in the report")
    parser.add_argument("--detail-region", action="append", nargs=5, metavar=("NAME", "X0", "Y0", "X1", "Y1"),
                        help="Require even detail within a named source pixel rectangle. Repeat for each "
                             "non-directional feature. A whole-picture exception never waives this check.")
    args = parser.parse_args(argv)
    try:
        result = sharpen(args.source, args.output, args.report, args.torch_python, args.weights,
                         one_way=args.detail_runs_one_way, regions=args.detail_region)
    except (ValueError, OSError, subprocess.TimeoutExpired) as problem:
        parser.exit(1, "RAC_ERROR {0}\n".format(problem))
    print(json.dumps(result, indent=2))
    print("SHARPEN_REFERENCE_COMPLETE -- the same marks, cut instead of smudged.")


if __name__ == "__main__":
    main()
