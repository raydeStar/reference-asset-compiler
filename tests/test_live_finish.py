"""rac live-finish: a neck made of two tubes, a head on top, two lips and an eye. No renders, no real character."""

import argparse
import io

import numpy as np
from PIL import Image
import pytest

from reference_asset_compiler import live_finish
from reference_asset_compiler.polish_glb import accessor, append_accessor, read_glb, write_glb

BONES = {"pelvis": .9, "spine_05": 1.3, "neck_01": 1.45, "head": 1.55}
SIDED = ("upperarm", "lowerarm", "hand", "thigh", "calf", "foot")
AROUND, STEP = 48, .01


def _tube(low, high, radius, shift=0.):
    """Rings of points from low to high, with a chin: the front of a ring above 1.54 m stands forward."""
    levels = np.arange(round(low / STEP), round(high / STEP) + 1) * STEP
    a = np.linspace(0, 2 * np.pi, AROUND, endpoint=False)
    x, y = np.meshgrid(np.sin(a), levels)
    z = np.tile(np.cos(a), (len(levels), 1))
    wide = np.where(y > 1.535, radius + .04, radius)
    points = np.stack([x * wide, y, z * wide + shift], -1).reshape(-1, 3)
    i = np.arange((len(levels) - 1) * AROUND).reshape(-1, AROUND)
    j = np.roll(i, -1, 1)
    tri = np.concatenate([np.stack(t, -1).reshape(-1, 3) for t in ((i, j, i + AROUND), (j, j + AROUND, i + AROUND))])
    return points, tri


def _character(path, *, smooth=False, shades=(200, 120), jaw="jaw_drop", eye=None, teeth=False):
    """`smooth`: a neck that already bends and is coloured well. Otherwise the head's half follows the head alone."""
    names = list(BONES) + [f"{n}_{s}" for s in "lr" for n in SIDED]
    doc = {"asset": {"version": "2.0"}, "nodes": [{"name": n} for n in names], "buffers": [{"byteLength": 0}],
           "bufferViews": [], "accessors": [], "meshes": [], "materials": [], "images": [], "textures": []}
    data = bytearray()
    doc["nodes"][0]["children"], doc["nodes"][1]["children"], doc["nodes"][2]["children"] = [1], [2], [3]
    inverse = np.tile(np.eye(4), (len(names), 1, 1))
    inverse[:4, 1, 3] = [-h for h in BONES.values()]
    doc["skins"] = [{"joints": list(range(len(names))),
                     "inverseBindMatrices": append_accessor(doc, data, inverse.transpose(0, 2, 1).reshape(-1, 16), "MAT4", 5126)}]

    def add(name, points, tri, follow, shade, shapes=None):
        i = len(doc["materials"])
        raw = io.BytesIO()
        Image.new("RGB", (64, 64), (shade, shade, shade)).save(raw, "PNG")
        data.extend(b"\0" * (-len(data) % 4))
        doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(raw.getvalue())})
        data.extend(raw.getvalue())
        doc["images"].append({"bufferView": len(doc["bufferViews"]) - 1, "mimeType": "image/png"})
        doc["textures"].append({"source": i})
        doc["materials"].append({"name": name, "pbrMetallicRoughness": {"baseColorTexture": {"index": i}}})
        weights = np.zeros((len(points), 4))
        weights[:, 0], weights[:, 1] = 1 - follow, follow
        flat = points - [0, 0, points[:, 2].mean()]
        normal = flat * [1, 0, 1] / np.linalg.norm(flat * [1, 0, 1], axis=1, keepdims=True).clip(1e-9)
        uv = np.c_[np.arctan2(points[:, 0], points[:, 2]) / 2 / np.pi + .5, (points[:, 1] - 1.2) / .6].clip(0, 1)
        q = {"attributes": {"POSITION": append_accessor(doc, data, points, "VEC3", 5126),
                            "NORMAL": append_accessor(doc, data, normal, "VEC3", 5126),
                            "TEXCOORD_0": append_accessor(doc, data, uv, "VEC2", 5126),
                            "JOINTS_0": append_accessor(doc, data, np.tile([1, 3, 0, 0], (len(points), 1)), "VEC4", 5123),
                            "WEIGHTS_0": append_accessor(doc, data, weights, "VEC4", 5126)},
             "indices": append_accessor(doc, data, tri.ravel(), "SCALAR", 5125, 34963), "material": i}
        mesh = {"primitives": [q]}
        if shapes:
            q["targets"] = [{"POSITION": append_accessor(doc, data, v, "VEC3", 5126)} for v in shapes.values()]
            mesh["extras"] = {"targetNames": list(shapes)}
        doc["meshes"].append(mesh)
        doc["nodes"].append({"name": name, "mesh": len(doc["meshes"]) - 1, "skin": 0})

    head, head_tri = _tube(1.44, 1.75, .06)
    chest, chest_tri = _tube(1.25, 1.44, .06 if smooth else .068)
    chest[chest[:, 1] > 1.4395] = head[head[:, 1] < 1.4405]                     # they share their rim
    ease = (lambda y: np.clip((y - 1.38) / .16, 0, 1)) if smooth else (lambda y: (y > 1.4395) * 1.)
    down = np.zeros_like(head)
    down[(head[:, 1] > 1.54) & (head[:, 1] < 1.6) & (head[:, 2] > .05), 1] = -.02
    add("Face", head, head_tri, ease(head[:, 1]), shades[0], {jaw: down, "brow": down * .1})
    add("Chest", chest, chest_tri, ease(chest[:, 1]), shades[1])
    if teeth:
        add("Teeth", head * [.5, 1, .5], head_tri, np.ones(len(head)), 250, {jaw: np.tile([0, -.02, 0], (len(head), 1))})
    if eye is not None:
        a = np.linspace(-.02, .02, 9)
        x, y = np.meshgrid(a, a)
        ball = np.stack([x, y + 1.68, .1 + eye + 0 * x - (x ** 2 + y ** 2) * 5], -1).reshape(-1, 3)
        i = (np.arange(8)[:, None] * 9 + np.arange(8)).ravel()
        add("Eye", ball, np.r_[np.c_[i, i + 1, i + 9], np.c_[i + 1, i + 10, i + 9]], np.ones(81), 240)
    doc["buffers"][0]["byteLength"] = len(data)
    path.write_bytes(write_glb(doc, bytes(data)))
    return path


def _run(tmp_path, glb, *extra):
    parser = argparse.ArgumentParser()
    live_finish.add_cli(parser.add_subparsers())
    out = tmp_path / "out.glb"
    report = live_finish.run(parser.parse_args(["live-finish", str(glb), "--out", str(out), *extra]))
    return report, *read_glb(out.read_bytes())


def _read(doc, data, part, name):
    q = next(doc["meshes"][n["mesh"]] for n in doc["nodes"] if n.get("name") == part)["primitives"][0]
    return accessor(doc, data, q["attributes"][name])


def test_a_neck_in_two_halves_becomes_one(tmp_path):
    glb = _character(tmp_path / "in.glb")
    before = glb.read_bytes()
    report, doc, data = _run(tmp_path, glb, "--no-face")
    neck = report["neck"]
    assert [p.split(" | ")[0] for p in neck["parts"]] == ["Face", "Chest"]
    assert neck["join_reshaped"] and neck["bend_spread"] and neck["tone_evened"]
    assert glb.read_bytes() == before
    # Both sides of the join bend alike, and part way between chest and head.
    sides = []
    for part in ("Face", "Chest"):
        p, w = _read(doc, data, part, "POSITION"), _read(doc, data, part, "WEIGHTS_0")
        rim = np.abs(p[:, 1] - 1.44) < .004
        j = _read(doc, data, part, "JOINTS_0")
        sides.append((w * (j == 3)).sum(1)[rim].mean() + .5 * (w * (j == 2)).sum(1)[rim].mean())
        assert np.allclose(w.sum(1), 1, atol=1e-5)
    assert abs(sides[0] - sides[1]) < .02 and .1 < sides[0] < .9


def test_a_sound_neck_is_left_exactly_as_it_was(tmp_path):
    glb = _character(tmp_path / "in.glb", smooth=True, shades=(180, 180))
    report, doc, data = _run(tmp_path, glb, "--no-face")
    neck = report["neck"]
    assert not (neck["join_reshaped"] or neck["bend_spread"] or neck["tone_evened"])
    was = read_glb(glb.read_bytes())
    for part in ("Face", "Chest"):
        for name in ("POSITION", "NORMAL", "WEIGHTS_0", "JOINTS_0"):
            assert np.allclose(_read(doc, data, part, name), _read(*was, part, name), atol=1e-6), (part, name)


def test_the_face_is_not_the_teeth(tmp_path):
    report, *_ = _run(tmp_path, _character(tmp_path / "in.glb", jaw="mouth-open", teeth=True))
    assert report["face"]["part"].startswith("Face") and report["face"]["jaw"] == "mouth-open"


@pytest.mark.parametrize("proud, tucked", [(.001, True), (.0035, False)])
def test_an_eye_that_pokes_through_is_tucked_and_one_built_proud_is_not(tmp_path, proud, tucked):
    glb = _character(tmp_path / "in.glb", eye=proud)
    report, doc, data = _run(tmp_path, glb, "--no-neck")
    (eye,) = report["face"]["eyes"]
    assert ("left_alone" in eye) is not tucked
    front = _read(doc, data, "Eye", "POSITION")[:, 2].max()
    assert (front < .1) if tucked else front == pytest.approx(.1 + proud, abs=1e-6)
    if not tucked:
        report, doc, data = _run(tmp_path, glb, "--no-neck", "--eyes", "tuck")
        assert _read(doc, data, "Eye", "POSITION")[:, 2].max() < .1


def test_errors_say_what_to_do(tmp_path):
    glb = _character(tmp_path / "in.glb")
    parser = argparse.ArgumentParser()
    live_finish.add_cli(parser.add_subparsers())
    with pytest.raises(ValueError, match="overwrite"):
        live_finish.run(parser.parse_args(["live-finish", str(glb), "--out", str(glb)]))
    with pytest.raises(ValueError, match="no bone named 'Nope'"):
        _run(tmp_path, glb, "--bone", "head=Nope")
    with pytest.raises(ValueError, match="jaw shape.*face-rig"):
        _run(tmp_path, _character(tmp_path / "b.glb", jaw="unknown"))
