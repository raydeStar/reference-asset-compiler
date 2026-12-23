"""rac match-artwork: a model moved onto its drawing and painted from it, with everything else carried through."""
from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from reference_asset_compiler import artwork_match as am
from reference_asset_compiler import artwork_review as ar
from reference_asset_compiler import flat_view as fv
from reference_asset_compiler.polish_glb import accessor, append_accessor, read_glb, write_glb

OLD, DRAWN, BACKDROP, SKIN = (120, 60, 50), (150, 70, 90), (110, 125, 150), (200, 140, 100)
SCALE, LEFT, FLOOR = 200, 150, 380                         # the drawing: pixels a metre, its middle column, the floor


def _png(colour, size=64):
    out = io.BytesIO()
    Image.new("RGB", (size, size), colour).save(out, "PNG")
    return out.getvalue()


def _panel(x0, x1, z0, z1, y, front, nx=12, nz=24):
    """A board facing the viewer or away, in world axes, returned in glTF's."""
    x, z = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(z0, z1, nz))
    points = np.c_[x.ravel(), z.ravel(), np.full(x.size, -y)]
    i = np.arange(nx * nz).reshape(nz, nx)
    a, b, c, d = i[:-1, :-1].ravel(), i[:-1, 1:].ravel(), i[1:, 1:].ravel(), i[1:, :-1].ravel()
    tri = np.r_[np.c_[a, b, c], np.c_[a, c, d]]
    u, v = (x.ravel() - x0) / (x1 - x0), 1 - (z.ravel() - z0) / (z1 - z0)
    return points, (tri if front else tri[:, ::-1]), np.c_[u, v], np.tile([0, 0, 1.0 if front else -1.0], (x.size, 1))


def _model(path: Path, rigged=False):
    """A coat (front board, back board on the other half of its picture), and a face above it with one face shape."""
    doc = dict(asset=dict(version="2.0"), scene=0, scenes=[dict(nodes=[0, 1])],
               nodes=[dict(name="Coat", mesh=0), dict(name="Face", mesh=1)], meshes=[], materials=[],
               textures=[dict(source=0), dict(source=1)], images=[], accessors=[], bufferViews=[],
               buffers=[dict(byteLength=0)])
    buffer = bytearray()

    def primitive(points, tri, uv, normals, material):
        return dict(attributes={"POSITION": append_accessor(doc, buffer, points, "VEC3"),
                                "NORMAL": append_accessor(doc, buffer, normals, "VEC3"),
                                "TEXCOORD_0": append_accessor(doc, buffer, uv, "VEC2")},
                    indices=append_accessor(doc, buffer, tri.reshape(-1, 1), "SCALAR", 5123, 34963), material=material)

    fp, ft, fu, fn = _panel(-.3, .3, 0, 1.2, -.1, True)
    bp, bt, bu, bn = _panel(-.3, .3, 0, 1.2, .1, False)
    coat = primitive(np.r_[fp, bp], np.r_[ft, bt + len(fp)], np.r_[fu * [.45, .9] + [.02, .05], bu * [.45, .9] + [.52, .05]],
                     np.r_[fn, bn], 0)
    hp, ht, hu, hn = _panel(-.12, .12, 1.25, 1.6, -.1, True, 8, 8)
    face = primitive(hp, ht, hu * .9 + .05, hn, 1)
    shape = np.zeros_like(hp)
    shape[:20, 1] = -.02
    face["targets"] = [{"POSITION": append_accessor(doc, buffer, shape, "VEC3")}]
    if rigged:
        n = len(fp) + len(bp)
        coat["attributes"]["JOINTS_0"] = append_accessor(doc, buffer, np.zeros((n, 4)), "VEC4", 5123)
        coat["attributes"]["WEIGHTS_0"] = append_accessor(doc, buffer, np.tile([1, 0, 0, 0], (n, 1)), "VEC4")
        doc["nodes"].append(dict(name="root"))
        doc["scenes"][0]["nodes"].append(2)
        doc["nodes"][0]["skin"] = 0
        doc["skins"] = [dict(joints=[2], inverseBindMatrices=append_accessor(doc, buffer, np.eye(4).reshape(1, 16), "MAT4"))]
        times = append_accessor(doc, buffer, np.array([[0], [1]]), "SCALAR")
        moves = append_accessor(doc, buffer, np.array([[0, 0, 0], [0, .1, 0]]), "VEC3")
        doc["animations"] = [dict(name="hop", samplers=[dict(input=times, output=moves)],
                                  channels=[dict(sampler=0, target=dict(node=2, path="translation"))])]
    doc["meshes"] = [dict(name="Coat", primitives=[coat]),
                     dict(name="Face", primitives=[face], extras=dict(targetNames=["jawOpen"]))]
    for name, colour in (("cloth", OLD), ("skin", SKIN)):
        image = _png(colour)
        buffer.extend(b"\0" * (-len(buffer) % 8))
        doc["bufferViews"].append(dict(buffer=0, byteOffset=len(buffer), byteLength=len(image)))
        buffer.extend(image)
        doc["images"].append(dict(bufferView=len(doc["bufferViews"]) - 1, mimeType="image/png"))
        doc["materials"].append(dict(name=name, pbrMetallicRoughness=dict(baseColorTexture=dict(index=len(doc["materials"])))))
    doc["buffers"][0]["byteLength"] = len(buffer)
    path.write_bytes(write_glb(doc, buffer))
    return path


def _art(x, z, wide=1.0):
    return [LEFT + x * wide * SCALE, FLOOR - z * SCALE]


def _drawing(path: Path, wide=1.0, patch=None):
    picture = Image.new("RGB", (300, 400), BACKDROP)
    draw = ImageDraw.Draw(picture)
    draw.rectangle([*_art(-.3, 1.2, wide), *_art(.3, 0, wide)], fill=DRAWN)
    draw.rectangle([*_art(-.12, 1.6, wide), *_art(.12, 1.2, wide)], fill=SKIN)
    if patch:
        draw.rectangle([*_art(patch[0], patch[3]), *_art(patch[2], patch[1])], fill=patch[4])
    picture.save(path)


def _plan(folder: Path, wide=1.0, **changes):
    points = [dict(name=f"{x}/{z}", model=[x, z], art=_art(x, z, wide)) for x in (-.3, 0, .3) for z in (0, .6, 1.2)]
    plan = {"schema": am.PLAN_SCHEMA, "views": {"front": {"picture": {"path": "art.png"}, "points": points}},
            "paint": {"materials": ["cloth"]}, **changes}
    (folder / "plan.json").write_text(json.dumps(plan))
    return folder / "plan.json"


def _colour(model, view, x, z):
    picture, _ = model.draw(view, fv.Frame((0, .8), 1.8, (180, 180)))
    column = 90 + (x if view == "front" else -x) * 100
    return picture[int(90 - (z - .8) * 100), int(column)] * 255


def _load(path):
    return fv.Model(*read_glb(Path(path).read_bytes()))


@pytest.fixture
def folder(tmp_path):
    _model(tmp_path / "coat.glb")
    _drawing(tmp_path / "art.png")
    return tmp_path


def test_paints_what_the_drawing_shows_and_tones_what_it_does_not(folder):
    report = am.run(folder / "coat.glb", _plan(folder), folder / "out")
    after = _load(report["output"])
    assert np.allclose(_colour(after, "front", 0, .6), DRAWN, atol=4)
    assert np.allclose(_colour(after, "back", 0, .6), DRAWN, atol=6)        # no drawing of the back: the cloth's change
    assert report["paint"]["materials"]["cloth"]["from_the_drawing"] > .3
    assert report["review"]["flags"] == []


def test_carries_everything_else_through(folder):
    _model(folder / "rigged.glb", rigged=True)
    report = am.run(folder / "rigged.glb", _plan(folder), folder / "out")
    before, after = _load(folder / "rigged.glb"), _load(report["output"])
    kept = report["review"]["carried_through"]
    assert all(kept["unchanged"].values()) and kept["other_paint_unchanged"] == {"skin": True}
    assert (kept["skeletons"], kept["animations"], kept["face_shapes"]) == ([1], 1, 1)
    for a, b in zip(before.parts, after.parts):
        assert np.array_equal(a.points, b.points)
        for name, index in a.primitive["attributes"].items():
            assert np.array_equal(accessor(before.doc, before.binary, index),
                                  accessor(after.doc, after.binary, b.primitive["attributes"][name]))


def test_moves_the_surface_onto_the_drawing(folder):
    _drawing(folder / "art.png", wide=1.1)
    head = {"head": {"outline": [[-.4, 1.22], [.4, 1.22], [.4, 1.8], [-.4, 1.8]], "anchor": [0, 1.2], "feather_cm": 1}}
    report = am.run(folder / "coat.glb", _plan(folder, wide=1.1, shape={}, regions=head), folder / "out")
    before, after = _load(folder / "coat.glb"), _load(report["output"])
    coat, face = after.parts
    assert np.ptp(coat.points[:, 0]) / np.ptp(coat.points[:, 2]) == pytest.approx(.6 * 1.1 / 1.2, rel=.01)
    assert coat.points[:, 2].min() == pytest.approx(0, abs=1e-4)              # the feet stay on the floor
    assert np.ptp(face.points[:, 0]) == pytest.approx(.24, abs=1e-5)          # the head rides along in one piece
    old, new = (fv.posed(m.doc, m.binary, m.parts[1], {"jawOpen": 1}) - m.parts[1].points for m in (before, after))
    assert np.allclose(old, new, atol=1e-6)
    assert np.allclose(np.linalg.norm(coat.normals, axis=1), 1, atol=1e-5)
    assert report["review"]["flags"] == []


def test_height_points_leave_width_alone(folder):
    plan = json.loads(_plan(folder, wide=1.1, shape={}).read_text())
    for p in plan["views"]["front"]["points"]:
        if p["model"][1] < .5:
            p["fit"] = "height"
    (folder / "plan.json").write_text(json.dumps(plan))
    fit = am.fit_shape(am.load_plan(folder / "plan.json"))
    moved = fit.field([[.3, 0], [.3, 1.2]])
    assert moved[0, 0] == pytest.approx(.3, abs=2e-3)
    assert moved[1, 0] > .315


def test_refuses_a_fold_and_a_rig(folder):
    plan = json.loads(_plan(folder, shape={"max_move_cm": 30, "stiffness": 0}).read_text())
    plan["views"]["front"]["points"] += [dict(name="a", model=[.10, .3], art=_art(.20, .3)),
                                         dict(name="b", model=[.14, .3], art=_art(.05, .3))]
    (folder / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(am.ArtworkMatchError, match="Two pairs there disagree"):
        am.run(folder / "coat.glb", folder / "plan.json", folder / "out")
    assert not (folder / "out").exists()
    _model(folder / "rigged.glb", rigged=True)
    with pytest.raises(am.ArtworkMatchError, match="already rigged"):
        am.run(folder / "rigged.glb", _plan(folder, shape={}), folder / "out")


def test_guard_and_covered_keep_other_things_off_the_cloth(folder):
    patch = (-.1, .5, .1, .8, (40, 160, 60))
    _drawing(folder / "art.png", patch=patch)
    guarded = am.run(folder / "coat.glb", _plan(folder), folder / "guard")
    assert np.allclose(_colour(_load(guarded["output"]), "front", 0, .65), DRAWN, atol=12)
    free = _plan(folder, paint={"materials": ["cloth"], "guard": None})
    assert _colour(_load(am.run(folder / "coat.glb", free, folder / "free")["output"]), "front", 0, .65)[1] > 130
    plan = json.loads(free.read_text())
    corners = [_art(-.12, .48), _art(.12, .48), _art(.12, .82), _art(-.12, .82)]
    plan["views"]["front"]["covered"] = [{"by": "a leaf", "outline": corners}]
    (folder / "plan.json").write_text(json.dumps(plan))
    covered = am.run(folder / "coat.glb", folder / "plan.json", folder / "covered")
    assert np.allclose(_colour(_load(covered["output"]), "front", 0, .65), DRAWN, atol=12)


def test_kept_regions_keep_their_paint(folder):
    region = {"badge": {"outline": [[-.1, .5], [.1, .5], [.1, .8], [-.1, .8]], "anchor": [0, .6], "feather_cm": .5,
                        "keep_paint": True}}
    after = _load(am.run(folder / "coat.glb", _plan(folder, regions=region), folder / "out")["output"])
    assert np.allclose(_colour(after, "front", 0, .65), OLD, atol=3)
    assert np.allclose(_colour(after, "front", .2, .65), DRAWN, atol=4)


def test_flags_say_what_is_wrong(folder):
    plan = json.loads(_plan(folder).read_text())
    for p in plan["views"]["front"]["points"]:
        p["art"][0] += 60
    (folder / "plan.json").write_text(json.dumps(plan))
    flags = am.run(folder / "coat.glb", folder / "plan.json", folder / "out")["review"]["flags"]
    assert any("lands outside the character" in f for f in flags)


@pytest.mark.parametrize("change,message", [
    (lambda p: p.update(schema="other"), "Expected schema"),
    (lambda p: p.pop("paint"), "neither shape nor paint"),
    (lambda p: p.update(colour=1), "unknown fields"),
    (lambda p: p["views"]["front"].update(points=[]), "at least four body points"),
    (lambda p: p["views"]["front"]["points"][0].update(region="arm"), "no region named"),
    (lambda p: p["views"]["front"]["points"][0].update(fit="wide"), "fit is one of"),
    (lambda p: p["views"]["front"]["picture"].update(sha256="0"), "has changed"),
    (lambda p: p["views"]["front"]["picture"].update(path="gone.png"), "no picture at"),
    (lambda p: p["paint"].update(facing=[.8, .2]), "paint.facing"),
])
def test_plan_mistakes_are_named(folder, change, message):
    plan = json.loads(_plan(folder).read_text())
    change(plan)
    (folder / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(am.ArtworkMatchError, match=message):
        am.load_plan(folder / "plan.json")


def test_unknown_material_and_used_folder_are_refused(folder):
    with pytest.raises(am.ArtworkMatchError, match="no material named"):
        am.run(folder / "coat.glb", _plan(folder, paint={"materials": ["wool"]}), folder / "out")
    (folder / "used").mkdir()
    (folder / "used" / "x").write_text("x")
    with pytest.raises(am.ArtworkMatchError, match="not empty"):
        am.run(folder / "coat.glb", _plan(folder), folder / "used")


def test_guide_writes_gridded_pictures(folder):
    written = ar.guide(folder / "coat.glb", folder / "art.png", "front", folder / "guide")["written"]
    assert {"model", "drawing", "model-1", "model-4"} <= set(written)
    assert all(Path(p).is_file() for p in written.values())


def test_foreground_ignores_a_graded_backdrop():
    y, x = np.mgrid[0:200, 0:150]
    art = np.stack([.4 + .1 * y / 200, .45 + .1 * y / 200, .55 + .05 * x / 150], -1)
    art[60:140, 50:100] = (.6, .3, .2)
    mask = am.foreground(art)
    assert mask[100, 75] and not mask[20, 20] and not mask[180, 140]
    assert mask.sum() == pytest.approx(80 * 50, rel=.05)


def test_trim_learns_from_the_drawn_trim_beside_it_and_cloth_from_cloth():
    """The drawing's trim sits a few texels off the old one; each colour must still take its own change."""
    old, art = np.tile([70.0, 5, 15], (120, 120, 1)), np.tile([74.0, 8, 12], (120, 120, 1))
    old[:, 40:46], art[:, 44:50] = [60, 10, 52], [58, 22, 38]
    usable = np.ones((120, 120), bool)
    soft = [am._blur(a, usable, 8) for a in (old, art)]
    near, change = am._colour_pairs(old, art, *soft, usable, 8)
    cloth, trim = am._by_colour(np.array([[70.0, 5, 15], [60, 10, 52]]), near, change)
    assert np.allclose(cloth, [4, 3, -3], atol=1)
    assert np.allclose(trim, [-2, 12, -14], atol=2)


def test_paint_fades_where_the_drawing_stops_but_not_at_a_texture_gap():
    island = np.zeros((40, 100), bool)
    island[5:35, 10:90] = True
    seen = np.where(island, 1.0, 0.0)
    seen[:, 50:] = 0
    faded = am._fade_out(seen, island, 4)
    assert faded[5:35, 10:44].min() > .99                                 # right up to the island's own edge
    assert faded[20, 49] < .7 and (faded[:, 50:] == 0).all()
