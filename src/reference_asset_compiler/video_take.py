"""Lossless bone-only video derivative of the native Blender GLB.

Only unused neutral shape keys are omitted. Copy interleaved views whole, so a
video take never resamples paint, geometry, skinning, or motion.
"""

import hashlib
from pathlib import Path

from .glb_rest_pose import binary_of, document_of, encode_glb, read_chunks, skeleton_identity


def compact(document, data, names=None):
    """Repack the self-contained, dense Blender subset used by running takes."""
    if len(document["buffers"]) != 1 or "uri" in document["buffers"][0] or not data:
        raise ValueError("Expected a single embedded buffer")
    animations = document["animations"]
    if names is not None:
        animations = [a for a in animations if a["name"] in names]
        if len(animations) != len(names):
            raise ValueError("Unknown or duplicate take")
        document["animations"] = animations
    if not animations or any(
        c["target"]["path"] not in ("translation", "rotation", "scale")
        for a in animations
        for c in a["channels"]
    ):
        raise ValueError("Cannot remove animated morphs")
    for obj in document["nodes"] + document["meshes"]:
        if any(obj.pop("weights", [])):
            raise ValueError("Cannot remove a posed morph")
    views, accessors, packed = [], [], bytearray()
    by_view, by_accessor, offsets = {}, {}, {}

    def view(index):
        if index not in by_view:
            src = document["bufferViews"][index]
            start, size = src.get("byteOffset", 0), src["byteLength"]
            if (
                src["buffer"] != 0
                or start < 0
                or size <= 0
                or start + size > len(data)
                or "extensions" in src
            ):
                raise ValueError("Unsupported or truncated buffer view")
            by_view[index] = len(views)
            # Identical cuffs may share bytes. They keep their own view metadata.
            block = memoryview(data)[start : start + size]
            if block not in offsets:
                offsets[block] = len(packed)
                packed.extend(block)
                packed.extend(bytes(-len(packed) % 4))
            views.append(dict(src, byteOffset=offsets[block]))
        return by_view[index]

    def accessor(index):
        if index not in by_accessor:
            src = document["accessors"][index]
            if "sparse" in src or "bufferView" not in src:
                raise ValueError("Expected dense motion and mesh attributes")
            by_accessor[index] = len(accessors)
            accessors.append(dict(src, bufferView=view(src["bufferView"])))
        return by_accessor[index]

    for mesh in document["meshes"]:
        mesh.get("extras", {}).pop("targetNames", None)
        for prim in mesh["primitives"]:
            if "extensions" in prim:
                raise ValueError("Expected standard Blender geometry")
            prim.pop("targets", None)
            prim["attributes"] = {k: accessor(i) for k, i in prim["attributes"].items()}
            if "indices" in prim:
                prim["indices"] = accessor(prim["indices"])
    for image in document.get("images", []):
        image["bufferView"] = view(image["bufferView"])
    for skin in document["skins"]:
        skin["inverseBindMatrices"] = accessor(skin["inverseBindMatrices"])
    for animation in animations:
        for sampler in animation["samplers"]:
            for key in ("input", "output"):
                sampler[key] = accessor(sampler[key])
    document.update(bufferViews=views, accessors=accessors, buffers=[dict(byteLength=len(packed))])
    return bytes(packed)


def video_copy(source: Path, dest: Path, names=None):
    chunks = read_chunks(source)
    doc = document_of(chunks)
    data = compact(doc, binary_of(chunks), names)
    out = encode_glb(doc, chunks, data)
    if len(out) > 64 * 1024**2:
        raise ValueError("Select fewer clips for the Framewright library")
    with dest.open("xb") as handle:
        handle.write(out)
    check = skeleton_identity(dest, source)
    if not check["equal"]:
        raise ValueError("Changed skeleton in video copy")
    return dict(
        file=dest.name,
        sha256=hashlib.sha256(out).hexdigest(),
        bytes=len(out),
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        clips=[a["name"] for a in doc["animations"]],
        skeleton=check,
        morphs=False,
    )
