"""View-only prompts for a fixed set of candidate materials. No lookup by filename."""

from pathlib import Path
import argparse
import json
import hashlib

import numpy as np
import torch
from PIL import Image
from transformers import (
    CLIPModel,
    CLIPProcessor,
    AutoModelForZeroShotObjectDetection,
    AutoProcessor,
)
from segment_anything import SamPredictor, sam_model_registry

families = {
    "a spool of sewing thread": ["thread", "spool", "string", "rim"],
    "a coiled rope": ["rope", "knot"],
    "a potted houseplant": ["leaves", "flower pot", "soil", "stem"],
    "a tree": ["trunk", "leaves"],
    "a moss covered boulder": ["rock", "moss", "grass"],
    "a metal hand tool": ["metal tool", "handle", "wrench"],
    "a wooden chair": ["wood", "seat"],
    "a teacup and saucer": ["cup", "saucer", "gold rim", "handle"],
    "a porcelain vase": ["vase", "flowers"],
    "a printed circuit board": ["circuit board", "microchip", "connector", "pins"],
    "a leather bag": ["leather", "buckle"],
    "wooden barrels and crates": ["barrel", "crate", "rope", "metal band"],
    "a folded paper airplane": ["paper airplane", "wing"],
    "a model jet aircraft": ["airplane", "wing"],
    "a stone cottage with a thatched roof": [
        "thatched roof",
        "stone wall",
        "wooden door",
        "window",
        "chimney",
    ],
    "a log cabin": ["roof", "log", "window", "door"],
    "a brick building": ["brick wall", "roof", "window", "door"],
    "an upholstered sofa": ["cushion", "legs"],
    "a cardboard box": ["cardboard", "tape"],
    "a glass bottle": ["glass", "cap"],
    "a clock": ["clock", "dial"],
    "a book": ["cover", "paper"],
    "a toy robot": ["robot", "wheel"],
    "a shoe": ["shoe", "lace"],
    "a metal treasure chest": ["chest", "lock"],
    "a piece of clothing": ["fabric", "button"],
    "a basket of fruit": ["basket", "fruit"],
    "a plastic toy": ["toy"],
    "an animal": ["fur", "eye"],
    "a person": ["hair", "skin", "clothing"],
}


@torch.inference_mode()
def run(root, models, sam_path):
    def model(cls, path):
        return (
            cls.from_pretrained(models / path, local_files_only=True, use_safetensors=True)
            .to("cuda")
            .eval()
        )

    folder = root / "views"
    files = [
        models / x / "model.safetensors" for x in ["clip-vit-large-patch14", "grounding-dino-base"]
    ] + [sam_path]
    weights = {}
    for path in files:
        with path.open("rb") as f:
            weights[path.parent.name + "/" + path.name] = hashlib.file_digest(
                f, "sha256"
            ).hexdigest()
    if (
        weights[sam_path.parent.name + "/" + sam_path.name]
        != "ec2df62732614e57411cdcf32a23ffdf28910380d03139ee0f4fcbe91eb8c912"
    ):
        raise ValueError("Expected the original SAM ViT-B 01ec64 checkpoint")
    clip = model(CLIPModel, "clip-vit-large-patch14")
    prep = CLIPProcessor.from_pretrained(
        models / "clip-vit-large-patch14", local_files_only=True, use_fast=False
    )
    det = model(AutoModelForZeroShotObjectDetection, "grounding-dino-base")
    proc = AutoProcessor.from_pretrained(
        models / "grounding-dino-base", local_files_only=True, use_fast=False
    )
    sam = SamPredictor(sam_model_registry["vit_b"](checkpoint=sam_path).to("cuda").eval())
    images = [Image.open(folder / f"{i}.png").convert("RGB") for i in range(8)]
    tokens = prep(
        text=["a photo of " + k for k in families], images=images, return_tensors="pt", padding=True
    ).to("cuda")
    logits = clip(**tokens).logits_per_image.float()
    ranks = logits.mean(0).softmax(0)
    family = list(families)[int(ranks.argmax())]
    prompts = families[family]
    record = dict(
        weights=weights,
        family=family,
        prompts=prompts,
        distribution=dict(zip(families, ranks.tolist())),
        winners=logits.argmax(1).tolist(),
        views=[],
    )
    print("Pilot proposes", family, round(ranks.max().item(), 4), flush=True)
    for i, img in enumerate(images):
        fg = np.load(folder / f"{i}.npy")[:, :, 0] != 65535
        inputs = proc(images=img, text=". ".join(prompts) + ".", return_tensors="pt").to("cuda")
        result = proc.post_process_grounded_object_detection(
            det(**inputs),
            inputs.input_ids,
            threshold=0.17,
            text_threshold=0.16,
            target_sizes=[img.size[::-1]],
        )[0]
        names = result["text_labels"]
        sam.set_image(np.array(img))
        candidates = []
        masks = np.zeros((*fg.shape, len(prompts)), dtype="uint8")
        for box, score, name in zip(result["boxes"].tolist(), result["scores"].tolist(), names):
            matches = [j for j, s in enumerate(prompts) if s in name or name in s.split()]
            if len(matches) != 1 or not name:
                continue
            j = matches[0]
            seg, conf, _ = sam.predict(box=np.array(box), multimask_output=True)
            best = conf.argmax()
            region = seg[best] & fg
            if region.sum() < 100 or conf[best] < 0.62:
                continue
            masks[:, :, j][region] = np.maximum(
                masks[:, :, j][region], int(min(1, score * float(conf[best])) * 255)
            )
            candidates.append(
                [
                    prompts[j],
                    round(score, 3),
                    round(float(conf[best]), 3),
                    round(float(region.sum() / fg.sum()), 4),
                ]
            )
        np.savez_compressed(folder / f"{i}.npz", scores=masks)
        record["views"].append(candidates)
    (root / "inference.json").write_text(json.dumps(record, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("sam", type=Path)
    args = parser.parse_args()
    run(args.job, args.models, args.sam)
