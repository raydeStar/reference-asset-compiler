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


def test_tongue_keeps_its_colour_where_it_comes_out(built):
    """Painted for being out, not only for the inside of the mouth: full colour over its front 14 mm."""
    (doc, binary), report, head = built
    prim = _mesh(doc, "Tongue")["primitives"][0]
    pos, colour = (accessor(doc, binary, prim["attributes"][k]) for k in ("POSITION", "COLOR_0"))
    back = pos[:, 2].max() - pos[:, 2]
    tip = colour[back < .005]
    assert len(tip) and np.allclose(tip, face_rig.MOUTH_COLOURS["tongue"], atol=1e-4)
    if (back > face_rig.TONGUE_SHADE_M[1]).any():
        assert np.allclose(colour[back > face_rig.TONGUE_SHADE_M[1]], np.multiply(face_rig.MOUTH_COLOURS["tongue"], .3))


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


def test_an_eye_narrowed_at_the_side_keeps_that_side_with_the_head():
    d = np.random.default_rng(1).normal(size=(4000, 3))
    ball = d / np.linalg.norm(d, axis=1, keepdims=True)
    a = np.radians(16)
    turn = np.array([[np.cos(a), 0, np.sin(a)], [0, 1, 0], [-np.sin(a), 0, np.cos(a)]])
    assert np.allclose(face_rig.turned(ball, turn), ball @ turn.T)                        # a whole ball just turns
    side = np.clip((ball[:, 0] - .75) / .15, 0, 1)
    narrow = ball * (1 - .15 * side)[:, None]
    out = face_rig.turned(narrow, turn)
    there = out[:, 0] / np.linalg.norm(out, axis=1) > .93
    assert there.sum() > 50 and np.linalg.norm(out[there], axis=1).max() < .88
    front = (ball[:, 2] > .5) & ((ball @ turn.T)[:, 0] < .6) & (ball[:, 0] < .6)              # what shows between the lids
    assert np.allclose(out[front], (narrow @ turn.T)[front], atol=.012)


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


def test_relay_passes_only_this_pages_json_to_the_game(tmp_path):
    """rac face-live --unreal: GET /relay names the port; POST /live goes on over UDP, and nothing else does."""
    import socket
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    game = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    game.bind(("127.0.0.1", 0))
    game.settimeout(5)
    port = game.getsockname()[1]
    servers = {}
    for label, relay in (("on", port), ("off", None)):
        server = ThreadingHTTPServer(("127.0.0.1", 0), face_rig._handler(tmp_path / "rig.glb", tmp_path / "m.task",
                                                                         tmp_path, relay))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers[label] = server

    def call(label, path, body=None, headers=None):
        url = "http://127.0.0.1:%d%s" % (servers[label].server_address[1], path)
        request = urllib.request.Request(url, data=body, headers=headers or {}, method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""

    try:
        assert call("on", "/relay") == (200, json.dumps({"port": port}).encode())
        assert call("off", "/relay")[0] == 404
        payload = json.dumps({"w": {"jaw_drop": 0.4, "tongue_out": 1.3}}).encode()
        own = {"Content-Type": "application/json"}
        assert call("on", "/live", payload, own)[0] == 204
        assert json.loads(game.recvfrom(65536)[0]) == {"w": {"jaw_drop": 0.4, "tongue_out": 1.3}}
        for headers in ({"Content-Type": "text/plain"},                                  # a cross-site form
                        {**own, "Origin": "http://evil.example"}):                        # another site's script
            assert call("on", "/live", payload, headers)[0] == 403
        assert call("on", "/live", b"not json", own)[0] == 400
        assert call("on", "/live", b"x" * (face_rig.RELAY_MAX_BYTES + 1), own)[0] == 403
        assert call("off", "/live", payload, own)[0] == 403
        game.settimeout(0.3)
        with pytest.raises(socket.timeout):      # none of the refused posts reached the game
            game.recvfrom(65536)
    finally:
        for server in servers.values():
            server.shutdown()
            server.server_close()
        game.close()


def test_a_refused_post_is_read_to_its_end_before_the_refusal(tmp_path):
    """Closing a socket with unread bytes resets the connection on Windows, and the browser then loses the refusal.
    Every refused /live and /tongue post must be read to its end first."""
    class Kept(BytesIO):
        def close(self):            # the handler closes its files when it finishes; keep them readable here
            pass

    class Connection:
        def __init__(self, raw):
            self.incoming, self.outgoing = Kept(raw), Kept()

        def makefile(self, mode, *args, **kwargs):
            return self.incoming if "r" in mode else self.outgoing

        def sendall(self, data):
            self.outgoing.write(data)

    class Server:
        server_address = ("127.0.0.1", 5288)

    body = json.dumps({"w": {"jaw_drop": 0.4}}).encode()
    oversize = b"x" * (face_rig.RELAY_MAX_BYTES + 1)
    cases = [("/live", "text/plain", "", body, 9),
             ("/live", "application/json", "Origin: http://evil.example\r\n", body, 9),
             ("/live", "application/json", "", oversize, 9),
             ("/live", "application/json", "", body, None),
             ("/tongue", "application/octet-stream", "", b"\0" * 48, 9)]
    for path, kind, extra, payload, relay in cases:
        raw = ("POST %s HTTP/1.1\r\nHost: 127.0.0.1:5288\r\nContent-Type: %s\r\n%sContent-Length: %d\r\n\r\n"
               % (path, kind, extra, len(payload))).encode() + payload
        connection = Connection(raw)
        face_rig._handler(tmp_path / "rig.glb", tmp_path / "m.task", tmp_path, relay)(connection, ("127.0.0.1", 1), Server())
        assert connection.outgoing.getvalue().startswith(b"HTTP/1.0 403"), (path, kind, extra)
        assert connection.incoming.tell() == len(raw), (path, kind, extra, "left %d bytes unread" % (len(raw) - connection.incoming.tell()))


FAKE_TONGUE_WORKER = """
import json, sys
mode = sys.argv[1]
if mode == "fail":
    sys.stdout.write(json.dumps({"error": "ModuleNotFoundError: No module named 'gnm'"}) + "\\n")
    sys.exit(1)
sys.stdout.write(json.dumps({"ready": True, "preset": "fake", "threads": 1}) + "\\n")
sys.stdout.flush()
while True:
    line = sys.stdin.buffer.readline()
    if not line:
        break
    head = json.loads(line)
    data = sys.stdin.buffer.read(head["n"])
    sys.stdout.write(json.dumps({"level": 0.5, "weights": {"tongue_right": 0.4}, "bytes": len(data),
                                 "size": head["size"], "mirror": head["mirror"]}) + "\\n")
    sys.stdout.flush()
"""


def _tongue_worker(tmp_path, mode):
    import sys
    import time

    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_TONGUE_WORKER)
    worker = face_rig.TongueWorker([sys.executable, str(script), mode], None)
    for _ in range(200):
        if worker.state != "starting":
            break
        time.sleep(.05)
    return worker


def test_tongue_crops_reach_only_the_worker_from_this_page(tmp_path):
    """rac face-live --python: GET /tongue reports the worker; POST /tongue passes this page's raw crop to it."""
    import threading
    import urllib.error
    import urllib.request
    from http.server import ThreadingHTTPServer

    worker = _tongue_worker(tmp_path, "ok")
    assert worker.state == "ready"
    servers = {}
    for label, tongue in (("on", worker), ("off", None)):
        server = ThreadingHTTPServer(("127.0.0.1", 0), face_rig._handler(tmp_path / "rig.glb", tmp_path / "m.task",
                                                                         tmp_path, None, tongue))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers[label] = server

    def call(label, body=None, headers=None):
        url = "http://127.0.0.1:%d/tongue" % servers[label].server_address[1]
        request = urllib.request.Request(url, data=body, headers=headers or {}, method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, None

    head = {"size": 32, "crop": [10, 20, 1.5], "box": [4, 4, 28, 30], "t": 5, "mirror": True, "sensitivity": 1}
    own = {"Content-Type": "application/octet-stream", "X-Face-Crop": json.dumps(head)}
    crop = bytes(32 * 32 * 3)
    try:
        assert call("on")[1]["state"] == "ready"
        off = call("off")[1]
        assert off["state"] == "off" and "--python" in off["reason"]
        code, reply = call("on", crop, own)
        assert code == 200 and reply["bytes"] == len(crop) and reply["size"] == 32 and reply["mirror"] is True
        for headers, body in (({**own, "Content-Type": "image/jpeg"}, crop),                    # not a raw crop
                              ({**own, "Origin": "http://evil.example"}, crop),                 # another site
                              ({**own, "X-Face-Crop": json.dumps({**head, "size": 4096})}, crop),
                              ({**own, "X-Face-Crop": json.dumps({**head, "box": [5, 5, 1, 1]})}, crop),
                              ({**own, "X-Face-Crop": "not json"}, crop),
                              ({"Content-Type": "application/octet-stream"}, crop),             # no header
                              (own, crop[:-3])):                                                # short body
            assert call("on", body, headers)[0] == 403
        assert call("off", crop, own)[0] == 403
        assert call("on", crop, own)[0] == 200      # still answering after the refusals
    finally:
        for server in servers.values():
            server.shutdown()
            server.server_close()
        worker.close()


def test_tongue_worker_that_cannot_start_says_why(tmp_path):
    worker = _tongue_worker(tmp_path, "fail")
    try:
        assert worker.state == "failed" and "No module named 'gnm'" in worker.status()["reason"]
        assert worker.ask({"size": 32}, bytes(3)) is None
    finally:
        worker.close()


def test_live_reports_the_tongue_tracker(head, tmp_path, monkeypatch):
    import sys

    plain = _character(tmp_path / "Head.glb", head, hull=False)
    doc, binary = read_glb(plain.read_bytes())
    doc.setdefault("extras", {})["rac_face_rig"] = {"version": 1}
    rig, model = tmp_path / "rig.glb", tmp_path / "face_landmarker.task"
    rig.write_bytes(write_glb(doc, binary))
    model.write_bytes(b"model")
    page = tmp_path / "page"
    for d in ("three", "@mediapipe/tasks-vision"):
        (page / "node_modules" / d).mkdir(parents=True)
    monkeypatch.setattr(face_rig, "PAGE", page)
    parser = cli.build_parser()
    args = parser.parse_args(["face-live", str(rig), "--model", str(model), "--python", sys.executable,
                              "--tongue-threads", "6"])
    report = face_rig.live(args, serve=False)
    assert report["tongue"]["threads"] == 6 and Path(report["tongue"]["python"]) == Path(sys.executable).resolve()
    assert len(report["tongue"]["worker_sha256"]) == 64
    assert "held T" in face_rig.live(parser.parse_args(["face-live", str(rig), "--model", str(model)]),
                                     serve=False)["tongue"]
    with pytest.raises(ValueError, match="no interpreter"):
        face_rig.live(parser.parse_args(["face-live", str(rig), "--model", str(model), "--python",
                                         str(tmp_path / "missing" / "python.exe")]), serve=False)
    with pytest.raises(ValueError, match="tongue-threads"):
        face_rig.live(parser.parse_args(["face-live", str(rig), "--model", str(model), "--python", sys.executable,
                                         "--tongue-threads", "0"]), serve=False)


def test_cli_relay_port():
    parser = cli.build_parser()
    assert parser.parse_args(["face-live", "a.glb"]).unreal is None
    assert parser.parse_args(["face-live", "a.glb", "--unreal"]).unreal == face_rig.RELAY_PORT
    assert parser.parse_args(["face-live", "a.glb", "--unreal", "6000"]).unreal == 6000


def test_game_review_reads_a_face_rig(built, tmp_path):
    """The game review road finds a face rig's controls, head parts, mouth and eyes from the GLB's extras."""
    from reference_asset_compiler import game_review

    (doc, binary), _, _ = built
    glb = tmp_path / "rig.glb"
    glb.write_bytes(write_glb(doc, binary))
    info = game_review.face_rig_info(glb)
    assert {"jaw_drop", "eyes_closed_l", "tongue_out", "rest_neutral"} <= set(info["controls"])
    rig = doc["extras"]["rac_face_rig"]
    skin = rig["mouth_mask"]["node"]
    assert info["teeth_materials"] and all("face rig" in m and "Tongue" not in m for m in info["teeth_materials"])
    assert len(info["tongue_materials"]) == 1
    assert not set(info["head_part_materials"]) & {m["name"] for m in doc["materials"]
                                                   if m["name"].startswith(skin)}
    assert game_review.face_rig_info(tmp_path / "missing.glb") is None


def test_first_hits_finds_what_asking_every_triangle_finds():
    rng = np.random.default_rng(0)
    centres = rng.uniform(-.03, .03, (400, 1, 3))
    tri = centres + rng.normal(0, .004, (400, 3, 3))
    origins = rng.uniform(-.03, .03, (150, 3))
    for direction in (np.array([0, 0, -1.]), np.array([.57, 0, -.82]), np.array([0, 1., 0])):
        got = face_rig._first_hits(origins, direction, tri)
        for o, g in zip(origins, got):                       # one ray and one triangle at a time
            hits = {}
            for k, (a, b, c) in enumerate(tri):
                t, u, v = np.linalg.solve(np.stack([-direction, b - a, c - a], 1), o - a)
                if u >= 0 and v >= 0 and u + v <= 1 and 1e-7 < t < .03:
                    hits[k] = t
            assert g == (min(hits, key=hits.get) if hits else -1)


def two_sheets(gap=.0005, rows=5):
    """A strip 60 mm long whose far half is not joined to the near one: two sides of a slit, `gap` apart."""
    n, step = 31, .002
    x, z = np.meshgrid(np.arange(n) * step, np.arange(rows) * step, indexing="ij")
    points = np.stack([x.ravel(), z.ravel(), 0 * x.ravel()], 1)
    far = points[:, 0] > .0295
    points[far, 0] += gap - step
    i = (np.arange(n - 1)[:, None] * rows + np.arange(rows - 1)).ravel()
    faces = np.concatenate([np.c_[i, i + rows, i + 1], np.c_[i + 1, i + rows, i + rows + 1]])
    across = far[faces].any(1) & ~far[faces].all(1)
    return points, faces[~across], far


def test_a_slit_beside_a_sewn_face_does_not_open():
    points, faces, far = two_sheets()
    gw = np.where(points[:, 0] < .0205, np.arange(len(points)), -1)
    deltas = {"jaw_drop": np.tile([0, -.01, 0.], (len(points), 1))}
    out, _ = face_rig.fill(gw, np.arange(len(points)), points, faces, deltas, -1, sewn=True)
    moved = out["jaw_drop"][:, 1]
    edge = points[~far, 0].max()
    near, beyond = np.isclose(points[:, 0], edge), np.isclose(points[:, 0], points[far, 0].min())
    assert moved[near].mean() < -.003                                # the near side is drawn along, and the far side with it
    assert np.abs(moved[near] - moved[beyond]).max() < .0006


def test_the_sides_of_a_jaw_go_where_gnms_own_go():
    points, faces, _ = two_sheets(gap=.002, rows=31)          # one sheet, wide enough to have a middle
    gw = np.where(points[:, 0] < .0105, np.arange(len(points)), -1)
    deltas = {"jaw_drop": np.tile([0, -.01, 0.], (len(points), 1)), "lip_pucker_l": np.tile([0, -.01, 0.], (len(points), 1))}
    args = np.arange(len(points)), points, faces, deltas, -1
    alone, _ = face_rig.fill(gw, *args, sewn=True)
    whole, _ = face_rig.fill(gw, *args, sewn=True, head=(points, np.arange(len(points))))
    end = (np.abs(points[:, 0] - .05) < .003) & (np.abs(points[:, 1] - .03) < .003)
    assert whole["jaw_drop"][end, 1].max() < -.0075 < alone["jaw_drop"][end, 1].min()
    assert np.abs(whole["lip_pucker_l"][end]).max() < .003     # an expression stays within the face


def test_skin_that_ends_against_hair_keeps_still():
    points, faces, far = two_sheets(gap=.004)
    gw = np.where(points[:, 0] < .0205, np.arange(len(points)), -1)
    deltas = {"jaw_drop": np.tile([0, -.01, 0.], (len(points), 1))}
    out, _ = face_rig.fill(gw, np.arange(len(points)), points, faces, deltas, -1, sewn=True, head=(points, np.arange(len(points))))
    end = np.isclose(points[:, 0], points[~far, 0].max())
    assert np.allclose(out["jaw_drop"][end], 0)
    assert np.allclose(out["jaw_drop"][gw >= 0], [0, -.01, 0])


def test_a_point_beside_a_sewn_face_is_not_taken_for_one_of_gnms():
    points, faces, _ = two_sheets(gap=.002, rows=11)
    placed = points.copy()
    mine = points[:, 0] < .0205
    points[~mine] += [.0004, .0003, 0]                        # the scan's points lie near GNM's, and are not GNM's
    groups = {"g_skin": np.arange(len(points)), "faces": faces}
    gw, weld, _, _ = face_rig.match_skin(points, points, faces, placed, groups, 0)
    assert (gw[weld[~mine]] == -1).all() and (gw[weld[mine]] >= 0).all()
    grown, weld, _, _ = face_rig.match_skin(points, points, faces, placed, groups, .003)
    assert (grown[weld[~mine]] >= 0).any()
