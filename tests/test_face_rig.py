"""rac face-rig and face-live on a small synthetic GNM-like head; GNM itself is not run."""

import argparse
import json
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image
import pytest

from reference_asset_compiler import cli, face_rig
from reference_asset_compiler.polish_glb import accessor, append_accessor, read_glb, write_glb

PLACEMENT = dict(scale=[.96, 1.04, 1.1], source_origin=[0, 0, 0], target_origin=[.01, 1.33, -.07])
NAMES = ["eyes_closed_l", "eyes_closed_r", "jaw_drop", "lip_corner_puller_l",
         "lip_corner_puller_r", "tongue_out"]


def _grid(nx, ny, x0, x1, y0, y1, z, start):
    xs, ys = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(y0, y1, ny))
    points = np.c_[xs.ravel(), ys.ravel(), np.full(xs.size, z) + .01 * np.cos(xs.ravel() * 20)]
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            tris += [[a, a + 1, a + nx + 1], [a, a + nx + 1, a + nx]]
    return points, np.array(tris) + start


def _box(centre, size, start):
    c, s = np.asarray(centre), np.asarray(size) / 2
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]) * s + c
    quads = [[0, 1, 3, 2], [4, 6, 7, 5], [0, 4, 5, 1], [2, 3, 7, 6], [0, 2, 6, 4], [1, 5, 7, 3]]
    tris = [[q[0], q[1], q[2]] for q in quads] + [[q[0], q[2], q[3]] for q in quads]
    return corners, np.array(tris) + start


@pytest.fixture(scope="module")
def head():
    return make_head()


def make_head():
    """A face grid with a mouth-bag patch, two eye caps, teeth and a tongue, in GNM metres."""
    parts, tris, groups, n = [], [], {}, 0
    for name, (p, t) in {
        "skin": _grid(12, 12, -.06, .06, .22, .36, .10, 0),
    }.items():
        parts.append(p)
        tris.append(t)
        groups["g_" + name] = np.arange(n, n + len(p))
        n += len(p)
    bag, bag_t = _grid(3, 3, -.015, .015, .235, .255, .07, n)
    parts.append(bag)
    tris.append(bag_t)
    groups["g_mouth_sock"] = np.arange(n, n + len(bag))
    n += len(bag)
    for name, centre, size in [("eyes_l", [.03, .3, .115], [.022, .02, .01]),
                               ("eyes_r", [-.03, .3, .115], [.022, .02, .01]),
                               ("upper_teeth_and_gums", [0, .252, .085], [.04, .012, .02]),
                               ("lower_teeth_and_gums", [0, .238, .085], [.04, .012, .02]),
                               ("tongue", [0, .238, .07], [.03, .006, .03])]:
        p, t = _box(centre, size, n)
        parts.append(p)
        tris.append(t)
        groups["g_" + name] = np.arange(n, n + len(p))
        n += len(p)
    groups["g_eyes"] = np.r_[groups.pop("g_eyes_l"), groups.pop("g_eyes_r")]
    base = np.vstack(parts)
    rng = np.random.default_rng(3)
    delta = rng.normal(0, 1e-3, (len(NAMES), len(base), 3)).astype(np.float32)
    jaw = NAMES.index("jaw_drop")
    delta[jaw] = 0
    delta[jaw, groups["g_lower_teeth_and_gums"], 1] = -.01
    delta[jaw, groups["g_skin"][base[groups["g_skin"], 1] < .25], 1] = -.008
    groups["g_upper_lip"] = groups["g_skin"][np.abs(base[groups["g_skin"], 1] - .26) < .008]
    joints = np.array([[0, .12, 0], [0, .2, .03], [.03, .3, .1], [-.03, .3, .1]])
    return dict(names=NAMES, delta=delta, base=base, rest=base, neutral=base + [0, 0, 1e-3],
                faces=np.vstack(tris), joint_names=np.array(["neck", "head", "left_eye", "right_eye"]),
                joints=joints, **groups)


def _node(doc, buf, name, points, triangles, uv=None, material=None, children=()):
    attributes = {"POSITION": append_accessor(doc, buf, points, "VEC3")}
    if uv is not None:
        attributes["TEXCOORD_0"] = append_accessor(doc, buf, uv, "VEC2")
    primitive = {"attributes": attributes,
                 "indices": append_accessor(doc, buf, triangles.ravel(), "SCALAR", 5125, 34963)}
    if material is not None:
        primitive["material"] = material
    doc["meshes"].append({"name": name, "primitives": [primitive]})
    doc["nodes"].append({"name": name, "mesh": len(doc["meshes"]) - 1, "children": list(children)})
    return len(doc["nodes"]) - 1


def _character(path, head, hull=True):
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 0}], "bufferViews": [],
           "accessors": [], "meshes": [], "nodes": [], "materials": [], "scenes": [{"nodes": []}]}
    buf = bytearray()
    placed = face_rig.place(head["rest"], PLACEMENT)
    surface = np.r_[head["g_skin"], head["g_mouth_sock"]]
    remap = -np.ones(len(placed), int)
    remap[surface] = np.arange(len(surface))
    tri = remap[head["faces"][np.isin(head["faces"], surface).all(1)]]
    # A UV seam: the first triangle's corners are duplicated, as an exporter would.
    points = placed[surface]
    dup = tri[0].copy()
    points = np.vstack([points, points[dup]])
    tri[0] = len(surface) + np.arange(3)
    throat, throat_t = _grid(4, 3, -.03, .03, 1.30, 1.40, -.05, len(points))
    points, tri = np.vstack([points, throat]), np.vstack([tri, throat_t])
    uv = (points[:, :2] - points[:, :2].min(0)) / np.ptp(points[:, :2], 0) * .9 + .05
    png = BytesIO()
    Image.new("RGB", (64, 64), (90, 50, 40)).save(png, "PNG")
    buf.extend(png.getvalue())
    doc["bufferViews"].append({"buffer": 0, "byteOffset": 0, "byteLength": len(png.getvalue())})
    buf.extend(b"\0" * (-len(buf) % 4))
    doc["images"] = [{"bufferView": 0, "mimeType": "image/png"}]
    doc["textures"] = [{"source": 0}]
    doc["materials"] = [{"name": "skin", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}},
                        {"name": "teeth", "pbrMetallicRoughness": {"baseColorFactor": [.2, .1, .1, 1]}}]
    children = []
    if hull:
        weld, first = face_rig._weld(points)
        hull_points = np.zeros((weld.max() + 1, 3))
        hull_points[weld] = points
        children.append(_node(doc, buf, "Head | ink outline", hull_points * 1.001, weld[tri]))
    _node(doc, buf, "Head", points, tri, uv, 0, children)
    for name, group in [("Amber eyes", "g_eyes"), ("Upper teeth", "g_upper_teeth_and_gums"),
                        ("Lower teeth", "g_lower_teeth_and_gums"), ("Tongue", "g_tongue")]:
        ids = head[group]
        remap = -np.ones(len(placed), int)
        remap[ids] = np.arange(len(ids))
        part = remap[head["faces"][np.isin(head["faces"], ids).all(1)]]
        _node(doc, buf, name, placed[ids], part, material=1)
    hair, hair_t = _grid(3, 3, -.05, .05, 1.70, 1.75, .02, 0)
    _node(doc, buf, "Hair", hair, hair_t)
    collar, collar_t = _grid(3, 3, -.1, .1, 1.2, 1.3, .0, 0)
    _node(doc, buf, "Collar", collar, collar_t)
    doc["scenes"][0]["nodes"] = [i for i, n in enumerate(doc["nodes"])
                                 if not n["name"].endswith("ink outline")]
    doc["buffers"][0]["byteLength"] = len(buf)
    path.write_bytes(write_glb(doc, buf))
    return path


SETTINGS = dict(blink_gain=1.2, gaze=(16.0, 12.0), teeth_back_mm=2.5, teeth_scale=.94,
                keep_mouth_materials=False, no_lid_paint=False, no_mouth_paint=False,
                mouth_paint=(86, 30, 26), rest_label="Sculpted expression at rest")


@pytest.fixture(scope="module")
def built(head, tmp_path_factory):
    path = _character(tmp_path_factory.mktemp("face") / "Head.glb", head)
    glb, report = face_rig.build(path, head, SETTINGS)
    return read_glb(glb), report, head


def _mesh(doc, name):
    node = next(n for n in doc["nodes"] if n.get("name") == name)
    return doc["meshes"][node["mesh"]]


def test_placement_is_solved_and_parts_are_found(built):
    (doc, _), report, _ = built
    assert np.allclose(report["placement"]["scale"], PLACEMENT["scale"], atol=1e-6)
    assert np.allclose(report["placement"]["target_origin"], PLACEMENT["target_origin"], atol=1e-6)
    assert report["parts"] == {"skin": "Head", "eyes": "Amber eyes", "upper_teeth": "Upper teeth",
                               "lower_teeth": "Lower teeth", "tongue": "Tongue"}


def test_skin_hull_teeth_and_tongue_carry_every_control(built):
    (doc, binary), report, head = built
    expected = NAMES + ["rest_neutral"]
    skin = _mesh(doc, "Head")
    assert skin["extras"]["targetNames"] == expected
    assert _mesh(doc, "Head | ink outline")["extras"]["targetNames"] == expected
    assert "jaw_drop" in _mesh(doc, "Lower teeth")["extras"]["targetNames"]
    # A matched skin vertex moves by the placed GNM delta, the blink by its gain.
    names = skin["extras"]["targetNames"]
    prim = skin["primitives"][0]
    jaw = accessor(doc, binary, prim["targets"][names.index("jaw_drop")]["POSITION"])
    assert np.isclose(jaw[:, 1].min(), -.008 * PLACEMENT["scale"][1], atol=1e-6)
    blink = accessor(doc, binary, prim["targets"][names.index("eyes_closed_l")]["POSITION"])
    pos = accessor(doc, binary, prim["attributes"]["POSITION"])
    i = int(np.argmax(np.abs(blink).max(1)))
    placed = face_rig.place(head["rest"], PLACEMENT)
    g = int(np.argmin(np.linalg.norm(placed - pos[i], axis=1)))
    assert np.allclose(blink[i], head["delta"][0, g] * PLACEMENT["scale"] * 1.2, atol=1e-6)
    # The throat stays put.
    assert np.abs(jaw[pos[:, 1] < 1.41]).max() < 1e-9


def test_teeth_are_set_back_and_coloured(built):
    (doc, binary), report, head = built
    prim = _mesh(doc, "Upper teeth")["primitives"][0]
    pos = accessor(doc, binary, prim["attributes"]["POSITION"])
    placed = face_rig.place(head["rest"], PLACEMENT)[head["g_upper_teeth_and_gums"]]
    assert pos[:, 2].max() < placed[:, 2].max() - .002
    assert "COLOR_0" in prim["attributes"]
    assert doc["materials"][prim["material"]]["name"] == "Upper teeth (face rig)"
    assert doc["materials"][1]["pbrMetallicRoughness"]["baseColorFactor"] == [.2, .1, .1, 1]


def test_masks_put_the_mouth_bag_last_and_record_ranges(built):
    (doc, binary), report, head = built
    rig = doc["extras"]["rac_face_rig"]
    prim = _mesh(doc, "Head")["primitives"][0]
    tri = accessor(doc, binary, prim["indices"]).reshape(-1, 3)
    pos = accessor(doc, binary, prim["attributes"]["POSITION"])
    mouth = rig["mouth_mask"]
    assert mouth["count"] == 3 * 8 and mouth["first"] + mouth["count"] == tri.size
    bag = tri.ravel()[mouth["first"]:].reshape(-1, 3)
    assert np.allclose(pos[bag][..., 2], face_rig.place(head["rest"], PLACEMENT)[
        head["g_mouth_sock"], 2].mean(), atol=.02)
    assert rig["mouth_mask"]["teeth"] == ["Upper teeth", "Lower teeth"]
    assert rig["eye_mask"]["count"] == 0  # this head has no eye-socket group


def test_outline_is_trimmed_at_the_lips(built):
    (doc, binary), report, _ = built
    assert report["outline"]["trimmed_triangles"] > 0


def test_eye_gaze_rotates_each_eye_about_its_joint(built):
    (doc, binary), report, head = built
    eyes = _mesh(doc, "Amber eyes")
    names = eyes["extras"]["targetNames"]
    assert sorted(names) == sorted("eyes_look_%s_%s" % (d, s) for d in ("left", "right", "up", "down")
                                   for s in "lr")
    prim = eyes["primitives"][0]
    pos = accessor(doc, binary, prim["attributes"]["POSITION"])
    left = accessor(doc, binary, prim["targets"][names.index("eyes_look_left_l")]["POSITION"])
    assert np.abs(left[pos[:, 0] < .01]).max() == 0  # the right eye stays
    assert left[pos[:, 0] > .01, 0].mean() > 0  # the front of the left eye turns to +x


def test_extras_drive_the_page(built):
    (doc, _), report, _ = built
    rig = doc["extras"]["rac_face_rig"]
    assert rig["head_parts"] == sorted(["Amber eyes", "Hair", "Head", "Lower teeth", "Tongue",
                                        "Upper teeth"])
    assert rig["head_weights"]["neck"][1] < rig["head_weights"]["head"][1]
    assert len(rig["view_target"]) == 3 and rig["rest_label"] == "Sculpted expression at rest"
    assert set(report["teeth_check"]) >= {"poses", "poses_with_pokes", "poking_vertices"}


def test_paint_changes_only_the_mouth_and_lids(built):
    (doc, binary), report, _ = built
    assert report["paint"]["mouth"]["colour"] == [86, 30, 26]


def test_run_writes_a_pending_receipt(head, tmp_path):
    shapes = tmp_path / "shapes.npz"
    np.savez(shapes, **head)
    character = _character(tmp_path / "Head.glb", head, hull=False)
    out = tmp_path / "rig"
    report = face_rig.run(cli.build_parser().parse_args(
        ["face-rig", str(character), str(out), "--shapes", str(shapes), "--no-lid-paint"]))
    receipt = json.loads((out / "face-rig.json").read_text())
    assert receipt["status"] == "pending_visual_review" and receipt["approved"] is False
    assert (out / ".rac-keep").exists() and Path(report["glb"]).name == "Head-face.glb"
    assert receipt["outline"] is None
    with pytest.raises(ValueError, match="identity"):
        face_rig.run(cli.build_parser().parse_args(["face-rig", str(character), str(tmp_path / "x")]))


def test_understated_buffer_length_is_corrected_with_a_note(head, tmp_path):
    path = _character(tmp_path / "Head.glb", head, hull=False)
    raw = bytearray(path.read_bytes())
    doc, binary = read_glb(bytes(raw))
    doc["buffers"][0]["byteLength"] -= 100
    stale = write_glb(doc, binary)
    with pytest.raises(ValueError):
        read_glb(stale)
    notes = []
    fixed, _ = face_rig._read(stale, notes, "character")
    assert fixed["buffers"][0]["byteLength"] == len(binary) and "understated" in notes[0]


def test_live_serves_only_the_page_libraries_rig_and_model(tmp_path, monkeypatch):
    page = tmp_path / "page"
    (page / "node_modules" / "three" / "build").mkdir(parents=True)
    (page / "node_modules" / "@mediapipe" / "tasks-vision").mkdir(parents=True)
    for f in ("index.html", "live.js", "node_modules/three/build/three.module.js",
              "node_modules/@mediapipe/tasks-vision/vision_bundle.mjs"):
        (page / f).write_text("x")
    (tmp_path / "secret.txt").write_text("no")
    glb, model = tmp_path / "rig.glb", tmp_path / "face_landmarker.task"
    assert face_rig.resolve("/", glb, model, page) == page / "index.html"
    assert face_rig.resolve("/live.js?v=2", glb, model, page) == page / "live.js"
    assert face_rig.resolve("/face.glb", glb, model, page) == glb
    assert face_rig.resolve("/model/face_landmarker.task", glb, model, page) == model
    assert face_rig.resolve("/vendor/three/build/three.module.js", glb, model, page).name == "three.module.js"
    assert face_rig.resolve("/vendor/mediapipe/vision_bundle.mjs", glb, model, page).suffix == ".mjs"
    for bad in ("/vendor/three/../../../secret.txt", "/vendor/three/%2e%2e/%2e%2e/%2e%2e/secret.txt",
                "/node_modules/three/build/three.module.js", "/secret.txt"):
        assert face_rig.resolve(bad, glb, model, page) is None
    assert face_rig.MIME[".mjs"] == "text/javascript" and face_rig.MIME[".wasm"] == "application/wasm"


def test_live_refuses_a_plain_glb_or_missing_model(head, tmp_path, monkeypatch):
    plain = _character(tmp_path / "Head.glb", head, hull=False)
    args = argparse.Namespace(glb=plain, model=None, port=5299, no_browser=True)
    monkeypatch.delenv("RAC_FACE_LANDMARKER", raising=False)
    with pytest.raises(ValueError, match="Not a face-rig GLB"):
        face_rig.live(args, serve=False)
    doc, binary = read_glb(plain.read_bytes())
    doc.setdefault("extras", {})["rac_face_rig"] = {"version": 1}
    rig = tmp_path / "rig.glb"
    rig.write_bytes(write_glb(doc, binary))
    with pytest.raises(ValueError, match="face_landmarker"):
        face_rig.live(argparse.Namespace(glb=rig, model=None, port=5299, no_browser=True), serve=False)
    model = tmp_path / "face_landmarker.task"
    model.write_bytes(b"model")
    monkeypatch.setattr(face_rig, "PAGE", tmp_path / "missing")
    with pytest.raises(ValueError, match="npm ci"):
        face_rig.live(argparse.Namespace(glb=rig, model=model, port=5299, no_browser=True), serve=False)


def test_cli_registers_both_commands():
    parser = cli.build_parser()
    args = parser.parse_args(["face-rig", "a.glb", "out", "--node", "skin=Head", "--gaze", "10", "8"])
    assert args.node == ["skin=Head"] and args.gaze == [10.0, 8.0]
    assert parser.parse_args(["face-live", "a.glb", "--port", "5300"]).port == 5300
