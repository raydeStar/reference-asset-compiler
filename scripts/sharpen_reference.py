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

Usage:
    python sharpen_reference.py SOURCE.png OUTPUT.png REPORT.json --torch-python PYTHON --weights RealESRGAN_x4plus.pth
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


def sharpen(source, output, report, python, weights) -> dict:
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
    args = parser.parse_args(argv)
    try:
        result = sharpen(args.source, args.output, args.report, args.torch_python, args.weights)
    except (ValueError, OSError, subprocess.TimeoutExpired) as problem:
        parser.exit(1, "RAC_ERROR {0}\n".format(problem))
    print(json.dumps(result, indent=2))
    print("SHARPEN_REFERENCE_COMPLETE -- the same marks, cut instead of smudged.")


if __name__ == "__main__":
    main()
