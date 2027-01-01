"""The drawn-character steps: what can be checked without a card, Blender or a model."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
STEPS = ROOT / "scripts" / "drawn_character"
sys.path[:0] = [str(ROOT / "src"), str(STEPS)]

import build  # noqa: E402
import make_views  # noqa: E402
import scan  # noqa: E402

from reference_asset_compiler import view_projection as vp  # noqa: E402

SPEC = {"id": "CH-01.2", "name": "Porter", "person": "man", "height_m": 1.8,
        "describe": {"head": "h", "head_back": "hb", "left": "a bow", "back": "no bow"}}


@pytest.fixture(autouse=True)
def own_modules():
    """scripts/blender has a measure.py as well: whichever test ran before, these get the ones beside build.py."""
    mine = {p.stem for p in STEPS.glob("*.py")}
    for name in mine & set(sys.modules):
        if Path(getattr(sys.modules[name], "__file__", None) or STEPS).parent != STEPS:
            del sys.modules[name]
    sys.path.insert(0, str(STEPS))
    yield
    sys.path.remove(str(STEPS))


def test_every_step_has_a_script():
    for name in ("measure", "scan", "label", "ears", "codes", "fuse", "materials", "pieces", "make_views", "fit_scans", "reduce", "paint", "export_glb", "sheet", "render_views",
                 "face", "face_marks", "faces", "render_faces", "sewing", "export_scan", "sharpen", "sense", "sense_drawings", "carry", "add_face"):
        assert (STEPS / f"{name}.py").is_file(), name
    assert build.STEPS[0] == "measure" and build.STEPS[-1] == "sheet"


def test_right_side_is_drawn_only_when_described():
    assert "right" not in make_views.prompts(SPEC)
    both = {**SPEC, "describe": {**SPEC["describe"], "right": "a plain band"}}
    p = make_views.prompts(both)
    assert "a plain band" in p["right"][2] and "right edge" in p["right"][2]
    assert "a bow" in p["left"][2] and "left edge" in p["left"][2]


def character(root):
    work = root / "work" / "porter"
    (work / "ref").mkdir(parents=True)
    for n in {v for d in scan.PICTURES.values() for v in d.values()}:
        (work / "ref" / f"{n}.png").write_bytes(n.encode())
    return work


def test_a_launcher_that_freezes_before_its_scan_is_started_again(tmp_path):
    held, out, log = f"import pathlib, sys, time; print({scan.RESERVED!r}, flush=True); ", tmp_path / "attempt", tmp_path / "run.log"
    froze_once = held + f"p = pathlib.Path({str(tmp_path / 'once')!r}); first = not p.exists(); p.touch(); time.sleep(60 if first else 0)"
    assert scan.launch([sys.executable, "-c", froze_once], log, out, patience=1) == 0
    assert (tmp_path / "run-frozen1.log").exists() and not (tmp_path / "run-frozen2.log").exists()
    with pytest.raises(SystemExit, match="froze 2 times"):
        scan.launch([sys.executable, "-c", held + "time.sleep(60)"], log, out, patience=1, tries=2)
    begun = held + f"pathlib.Path({str(out)!r}).mkdir(); time.sleep(5); sys.exit(3)"             # slow and failing, but it did begin
    assert scan.launch([sys.executable, "-c", begun], log, out, patience=1) == 3


def test_scan_request_binds_its_pictures_and_never_reuses_an_attempt(tmp_path):
    work = character(tmp_path)
    folder, out = scan.request(SPEC, work, "head")
    r = json.loads((folder / "request.json").read_text())
    assert [v["view"] for v in r["inputs"]] == ["front", "left", "back"]
    assert all(scan.sha(v["path"]) == v["sha256"] for v in r["inputs"])
    assert r["source_authority"]["sha256"] == scan.sha(work / "ref/front.png")
    scan.intake(SPEC, work)
    assert json.loads((work / "intake.json").read_text())["asset_id"] == r["asset_id"] == "ch-01-2-porter"
    out.mkdir(parents=True)
    assert scan.request(SPEC, work, "head")[1].name == "head-attempt002"


def test_scan_wants_a_folder_the_launcher_accepts(tmp_path):
    with pytest.raises(SystemExit, match="work"):
        scan.checkout(tmp_path / "elsewhere" / "porter")
    assert scan.checkout(ROOT / "work" / "porter") == ROOT


def face(z, nose=.02):
    """A profile with a nose, lips and a chin: how far forward (metres) at each height."""
    t = (z - 1.42) / .10
    return nose * np.exp(-((t - .55) / .12) ** 2) + .008 * np.exp(-((t - .28) / .05) ** 2) + .010 * np.exp(-((t - .06) / .08) ** 2) + .03 * t


@pytest.mark.parametrize("scale, high", [(2713.0, 670.0), (2900.0, 600.0)])
def test_profile_match_stays_on_the_face(scale, high):
    """It once slid the head out of the picture, where the few rows left matched anything."""
    z = np.linspace(1.30, 1.66, 361)
    n = len(z)
    i = np.arange(n - 1)
    tris = np.concatenate([np.c_[i, i + 1, i + n], np.c_[i + 1, i + n + 1, i + n]])

    def head(nose):
        f = -face(np.clip(z, 1.42, 1.52), nose)
        return np.concatenate([np.c_[np.zeros_like(z), f, z], np.c_[np.zeros_like(z), np.full_like(z, .15), z]])
    verts, drawn = head(.02), head(.032)                 # the drawn nose is not the scanned one: no fit is perfect
    ax, ay, _ = vp.VIEW_AXES["left"]
    ty = high + scale * 1.47
    plane = np.stack([drawn @ ax, drawn @ ay], 1) * scale + [500.0, ty]
    mask = vp.rasterize_mask(plane, tris, (1024, 1024)) > 0
    start = vp.View("left", np.zeros((1024, 1024, 3)), scale * 1.02, np.eye(2), np.array([500.0, ty - .02 * scale * -1.47 + 6]), mask=mask)
    got, err = vp.register_profile(start, verts, tris, 1.52, 1.42)
    mid = np.array([-.015, -1.47])
    assert err < 15
    assert abs((got.scale * mid + got.translation)[1] - (scale * mid + [500.0, ty])[1]) < 25
    assert abs(got.scale / scale - 1) < .1


def test_a_profile_that_does_not_match_cannot_shrink_the_picture():
    """In picture pixels a smaller face always fits better: a drawn fringe and collar took one to 0.6 of its size."""
    z = np.linspace(1.30, 1.66, 361)
    n, i = len(z), np.arange(len(z) - 1)
    tris = np.concatenate([np.c_[i, i + 1, i + n], np.c_[i + 1, i + n + 1, i + n]])
    front = -face(np.clip(z, 1.42, 1.52), .03)
    verts = np.concatenate([np.c_[np.zeros_like(z), front, z], np.c_[np.zeros_like(z), np.full_like(z, .15), z]])
    drawn = verts.copy()
    drawn[:n, 1] = front - np.clip(14 * (z - 1.475) ** 2, 0, .06)          # a fringe above and a collar below stand before the face
    ax, ay, _ = vp.VIEW_AXES["left"]
    scale, move = 2800., np.array([500., 640. + 2800. * 1.47])
    mask = vp.rasterize_mask(np.stack([drawn @ ax, drawn @ ay], 1) * scale + move, tris, (1024, 1024)) > 0
    start = vp.View("left", np.zeros((1024, 1024, 3)), scale, np.eye(2), move, mask=mask)
    got, err = vp.register_profile(start, verts, tris, 1.52, 1.42)
    assert .87 * scale < got.scale < 1.14 * scale
    assert err > 5


def test_the_close_up_gives_the_neck_and_the_body_scan_its_collar():
    """Two copies of a standing collar, 2 cm apart, came out as black slots across the chest."""
    pytest.importorskip('numba')
    import pieces
    from common import CLOTH, SKIN, head_rules, on_the_neck

    def ring(r, lo, hi):
        a, z = np.meshgrid(np.linspace(0, 2 * np.pi, 90), np.linspace(lo, hi, 60))
        return np.c_[r * np.cos(a.ravel()), r * np.sin(a.ravel()), z.ravel()]
    neck, near, far = ring(.06, 1.4, 1.65), ring(.10, 1.4, 1.55), ring(.12, 1.4, 1.55)
    P, lab = np.concatenate([neck, near]), np.repeat([SKIN, CLOTH], [len(neck), len(near)])
    B, lb = np.concatenate([neck, far]), np.repeat([1, 0], [len(neck), len(far)])
    z = {'join': (1.45, .2, .012), **pieces.apart(P, lab, B, lb, 1.45)}
    high = lambda q: q[(q[:, 2] > 1.47) & (q[:, 2] < 1.54)]  # noqa: E731
    assert (head_rules(z, high(neck)) > 0).all()
    assert (head_rules(z, high(near)) < 0).all() and (head_rules(z, high(far)) < 0).all()
    assert (head_rules(z, neck[neck[:, 2] < 1.44]) < 0).all()                       # below the join the body's own neck
    out = np.c_[neck[:, :2] / .06, np.zeros(len(neck))]                             # the neck's skin faces out, a collar's inside faces it
    assert (on_the_neck(neck, out, neck, 1.6, 1.) > .9).all() and (on_the_neck(near, -near * [10, 10, 0], neck, 1.6, 1.) < .1).all()


def test_garment_edges_line_up_and_plain_cloth_is_stretched_evenly():
    """Row by row matching repeated rows inside one plain garment and smeared the porter's trousers."""
    pytest.importorskip('numba')                          # the drawn-character steps need it; CI has no use for it
    import label
    shirt, apron, legs = [2., 0, 0], [0, 2., 0], [0, 0, 2.]

    def rows(waist, hem):
        return np.array([shirt] * waist + [apron] * (hem - waist) + [legs] * (200 - hem))
    guess = np.interp(np.arange(200), [0, 80, 130, 200], [0, 83, 141, 200])       # near, not exact
    at, to = label.landmarks(rows(80, 130), rows(85, 139), guess, 20, 190)
    assert np.abs(at - [20, 80, 130, 190]).max() <= 1 and np.abs(to - at - [0, 5, 9, 0]).max() <= 1
    at, to = label.landmarks(rows(80, 130), np.tile(shirt, (200, 1)), guess, 20, 190)
    assert at.tolist() == [20, 190]                      # an edge the other picture lacks is not guessed at


def sheet_of_triangles(n):
    """A flat square of n x n vertices."""
    y, x = np.mgrid[:n, :n]
    P = np.stack([x.ravel(), np.zeros(n * n), y.ravel()], 1).astype(float) / (n - 1)
    i = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    return P, np.concatenate([np.stack([i, i + 1, i + n], 1), np.stack([i + 1, i + n + 1, i + n], 1)]).astype(np.int32)


def test_pieces_are_cut_along_a_smooth_line_not_along_triangles():
    pytest.importorskip('numba')
    import pieces
    P, T = sheet_of_triangles(30)
    d = .31 - np.hypot(P[:, 0] - .5, P[:, 2] - .5)                       # a round neckline
    Q, t, kind = pieces.split(P, T, np.stack([d, -d], 1))
    area = lambda V, f: np.linalg.norm(np.cross(V[f[:, 1]] - V[f[:, 0]], V[f[:, 2]] - V[f[:, 0]]), axis=1).sum() / 2  # noqa: E731
    assert area(Q, t) == pytest.approx(area(P, T))                       # nothing lost, nothing doubled
    assert area(Q, t[kind == 0]) == pytest.approx(np.pi * .31 ** 2, rel=.01)
    shared = np.intersect1d(np.unique(t[kind == 0]), np.unique(t[kind == 1]))
    off = np.abs(np.hypot(Q[shared, 0] - .5, Q[shared, 2] - .5) - .31)
    assert len(shared) > 40 and off.max() < .006                         # every border vertex sits on the line (a triangle is .034)


def test_three_classes_meet_without_gaps():
    pytest.importorskip('numba')
    import pieces
    P, T = sheet_of_triangles(24)
    F = np.stack([P[:, 0] - .5, .5 - P[:, 0] + (P[:, 2] - .47), .5 - P[:, 0] - (P[:, 2] - .47)], 1)
    Q, t, kind = pieces.split(P, T, F)
    area = np.linalg.norm(np.cross(Q[t[:, 1]] - Q[t[:, 0]], Q[t[:, 2]] - Q[t[:, 0]]), axis=1) / 2
    assert area.sum() == pytest.approx(1) and set(kind) == {0, 1, 2}


@pytest.mark.parametrize('kind', ['plain', 'twill', 'knit', 'grain', 'pores', 'fuzz'])
def test_surface_tiles_repeat_without_a_seam(kind):
    pytest.importorskip('numba')
    import materials
    z = materials.tile(kind)
    assert z.min() >= 0 and z.max() <= 1 and z.std() > .08
    for ax in (0, 1):
        step = np.abs(np.diff(z, axis=ax)).mean(1 - ax).max()            # the steepest line inside, a groove between two ribs
        assert np.abs(np.take(z, 0, ax) - np.take(z, -1, ax)).mean() < 1.15 * step


def test_every_surface_has_a_tile_and_a_believable_sheen():
    pytest.importorskip('numba')
    import materials
    for name, (pattern, pitch, relief, rough, metal) in materials.SURFACES.items():
        assert pattern in ('plain', 'twill', 'knit', 'grain', 'fuzz'), name
        assert .5 < pitch < 5 and relief < pitch / 4 and .2 < rough <= 1 and metal in (0, 1)


def test_material_codes_are_read_past_drawn_outlines():
    pytest.importorskip('numba')
    import codes
    im = np.zeros((200, 120, 3), np.uint8)
    im[20:60, 30:90] = 255                                               # skin
    im[60:120, 30:90] = (220, 50, 55)
    im[120:180, 30:90] = (60, 165, 90)
    im[118:122, 30:90] = 20                                              # an outline it was asked not to draw
    k, figure, ink = codes.read(im, 2)
    assert (k[70:115, 35:85] == 1).all() and (k[125:175, 35:85] == 2).all() and not k[25:55, 35:85].any()
    assert (k[118:122, 40:80] > 0).all() and ink[119:121, 40:80].all() and not k[:15].any()


def test_material_maps_are_drawn_only_for_what_is_listed(tmp_path):
    spec = {'person': 'man', 'describe': {'back': '', 'left': '', 'head': '', 'head_back': ''}}
    assert make_views.material_maps(spec, tmp_path) == {}
    got = make_views.material_maps({**spec, 'materials': {'the shirt': 'linen', 'the boots': 'leather'}}, tmp_path)
    assert set(got) == {'map-front', 'map-left', 'map-back'} and 'the boots completely flat pure green' in got['map-front'][2]


def person(tmp_path, **more):
    """A character with the few measurements the neckline needs: 500 px to the metre, feet at row 900."""
    from types import SimpleNamespace
    for d in ('body', 'scratch'):
        (tmp_path / d).mkdir()
    return SimpleNamespace(S=500., cx=300., floor=900., r=1., hz=lambda z: z, work=tmp_path, f=lambda n: str(tmp_path / n), **more)


@pytest.mark.parametrize('coded', [True, False])
def test_an_open_collar_is_followed_to_the_point_of_the_v(tmp_path, coded):
    pytest.importorskip('numba')
    import cv2
    import label
    from common import at_neckline
    c = person(tmp_path)
    im = np.full((1000, 600, 3), (200, 90, 70), np.uint8)
    im[:150], im[:, :60], im[:, -60:] = 190, 190, 190
    v = np.array([[270, 100], [330, 100], [330, 190], [300, 250], [270, 190]])       # the point is at z = 1.30
    cv2.fillPoly(im, [v], (150, 100, 70))
    im = np.clip(im + np.random.default_rng(0).normal(0, 3, im.shape), 0, 255).astype(np.uint8)
    code = np.ones(im.shape[:2], np.uint8)
    cv2.fillPoly(code, [v - [0, 14]], 0)                                              # the coded picture stops short
    code[200:280, 340:350] = 0                                                        # and leaves out a strand of hair that hangs before the shirt
    exact = code.copy()
    c.opt = lambda name, default: default
    assert label.neckline(c, im, code if coded else None) is not None
    P = np.array([[0, 0, 1.33], [0, 0, 1.28], [.05, 0, 1.33], [0, 0, 1.6]])
    far, trust = at_neckline(c, P)
    assert far[0] > 0 > far[1] and far[2] < 0 and trust[:3].min() > .9 and trust[3] == 0
    if coded:
        assert code[240, 300] == 0 and code[300, 300] == 1 and code[240, 345] == 1
        c.opt = lambda name, default: 'exact' if name == 'maps' else default
        label.neckline(c, im, exact)
        assert exact[240, 300] == 0 and exact[240, 345] == 0                          # a map made on the picture itself is taken at its word


def test_a_garment_takes_colours_only_from_itself():
    pytest.importorskip('numba')
    import paint
    rng = np.random.default_rng(0)
    P = np.c_[rng.random((20000, 2)) * .4, np.zeros(20000)]
    kind = (P[:, 0] > .2).astype(int)                                                 # a pale shirt beside a dark apron
    true = np.where(kind[:, None] == 0, [.8, .7, .55], [.2, .3, .15]).astype(np.float32)
    base, bw = true, np.where(np.abs(P[:, 0] - .2) < .05, 1., 0)                      # the first picture sees only where they meet
    seen = np.clip(true * [.9, .9, .95], 0, 1).astype(np.float32)
    got = paint.Painter.agree(SimpleNamespace(calm=False), P, base, bw, seen, np.ones(len(P)), kind=kind)
    assert np.abs(got - true).max() < .03


def test_commands_side_by_side_keep_their_logs_apart_and_report_failure(tmp_path):
    import os
    import sys as system
    log = tmp_path / 'x.log'
    say = lambda t, code=0: [system.executable, '-c', f'import sys; print("{t}"); sys.exit({code})']  # noqa: E731
    assert not build.run([say('one'), say('two')], dict(os.environ), log)
    assert log.read_text().split() == ['one', 'two'] and len(list(tmp_path.iterdir())) == 1
    assert build.run([say('fine'), say('broken', 3)], dict(os.environ), log)



def test_a_helper_that_outlives_its_command_does_not_stop_the_build(tmp_path):
    import os
    import sys as system
    log = tmp_path / 'x.log'                                   # the helper keeps the log it inherited open for a second
    one = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(1)'], stdout=sys.stdout); print('done')"
    assert not build.run([[system.executable, '-c', one]], dict(os.environ), log)
    assert log.read_text().split() == ['done'] and len(list(tmp_path.iterdir())) == 1


def test_asking_for_the_commands_of_a_step_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(build, 'find_blender', lambda: 'blender')
    f = tmp_path / 'character.json'
    f.write_text(json.dumps({**SPEC, 'face': 'talking'}))
    (tmp_path / 'face/rig').mkdir(parents=True)
    build.commands('paint', f, None)
    assert (tmp_path / 'face/rig').exists()

def test_an_unknown_surface_is_named_at_once(tmp_path):
    pytest.importorskip('numba')
    from common import Character
    (tmp_path / 'points.json').write_text('{}')
    (tmp_path / 'character.json').write_text('{"materials": {"the shirt": "velvet"}}')
    with pytest.raises(SystemExit, match='velvet.*linen'):
        Character(tmp_path / 'character.json')


def two_garments(back=False):
    """An olive apron over blue-grey trousers under a pale shirt; from behind the apron is only its edges."""
    im = np.full((600, 400, 3), 190, np.uint8)
    im[100:250, 100:300], im[250:400, 100:300], im[400:560, 100:300] = (220, 210, 190), (70, 80, 40), (80, 90, 105)
    if back:
        im[255:400, 130:270] = (100, 110, 125)
    im = np.clip(im + np.random.default_rng(0).normal(0, 4, im.shape), 0, 255).astype(np.uint8)
    k = np.zeros(im.shape[:2], np.uint8)
    k[100:250, 100:300], k[250:430, 100:300], k[430:560, 100:300] = 1, 2, 3           # coded: the apron too long, and all round
    return im, k


def test_colour_overrules_a_coded_picture_that_redrew_the_clothes():
    pytest.importorskip('numba')
    import codes
    bare = np.zeros((600, 400), bool)
    im, k = two_garments()
    front, known = codes.settle(im, k, [True] * 3, bare, None, 300.)
    assert front[415, 200] == 3 and front[380, 200] == 2 and front[150, 200] == 1     # the drawn hem, not the coded one
    im, k = two_garments(back=True)
    back, _ = codes.settle(im, k, [True] * 3, bare, known, 300.)
    assert back[330, 200] == 3 and back[330, 112] == 2 and back[415, 200] == 3 and back[200, 200] == 1


def test_hand_nobody_taught_a_detector_is_read_from_its_outline():
    pytest.importorskip('numba')
    import cv2
    import measure
    m = np.zeros((400, 400), np.uint8)
    cv2.line(m, (200, 0), (200, 130), 1, 50)                      # forearm down to the wrist
    cv2.ellipse(m, (200, 190), (50, 62), 0, 0, 360, 1, -1)
    ends = [(105, 205), (150, 325), (185, 345), (218, 342), (250, 322)]
    for (x, y), root in zip(ends, [(170, 180), (165, 220), (188, 225), (211, 225), (233, 220)]):
        cv2.line(m, root, (x, y), 1, 21)
    h = measure.spread(m > 0, np.array([200., 125.]), np.array([200., 5.]))
    tips = h[[4, 8, 12, 16, 20]]
    assert np.linalg.norm(tips - ends, axis=1).max() < 14         # thumb first, then in order
    assert measure.spread(np.zeros((400, 400), bool), np.array([200., 125.]), np.array([200., 5.])) is None


def test_stated_face_points_move_the_whole_face():
    pytest.importorskip('numba')
    import measure
    f = np.zeros((68, 2))
    f[:, 0], f[:, 1] = np.linspace(80, 120, 68), 100
    f[36:42], f[42:48], f[48:60], f[8] = (90, 100), (110, 100), (100, 120), (100, 130)
    g = measure.stated(f, {'r_eye': [400, 300], 'l_eye': [600, 300], 'mouth': [500, 420], 'chin': [500, 500]})
    assert np.allclose(g[36:42].mean(0), (400, 300)) and np.allclose(g[42:48].mean(0), (600, 300))
    assert np.allclose(g[48:60].mean(0), (500, 420)) and np.allclose(g[8], (500, 500))


def test_heads_the_artist_drew_are_cut_out_not_redrawn(tmp_path):
    cv2 = pytest.importorskip('cv2')
    (tmp_path / 'ref').mkdir()
    im = np.full((300, 200, 3), 240, np.uint8)
    im[20:90, 110:150] = (40, 120, 40)                            # the head stands right of the middle
    for v in ('front', 'left'):
        cv2.imwrite(str(tmp_path / f'ref/{v}.png'), im)
    (tmp_path / 'points.json').write_text(json.dumps({'head_box': [50, 5, 100]}))
    make_views.cut_heads({'drawn': ['front', 'left']}, tmp_path)
    left = cv2.imread(str(tmp_path / 'ref/head-left.png'))
    cols = np.flatnonzero((left[400] < 150).any(1))
    assert left.shape[:2] == (1024, 1024) and abs(cols.mean() - 512) < 15
    assert (tmp_path / 'ref/head-front.png').exists()
    assert set(make_views.head_maps({'face_points': {}})) == set() and len(make_views.head_maps({'face_points': {'chin': [0, 0]}})) == 3


def test_a_scan_is_bent_onto_the_drawn_outline_everywhere():
    """A round scan against an egg-shaped drawing: the outline lands on the drawing's and points inside follow along."""
    pytest.importorskip('numba')
    cv2 = pytest.importorskip('cv2')
    from scripts.drawn_character.fit_scans import onto_outline
    g = np.stack(np.meshgrid(np.linspace(-.3, .3, 61), np.linspace(-.3, .3, 61), indexing='ij'), -1).reshape(-1, 2)
    i = np.arange(61 * 60).reshape(60, 61)[:, :60].ravel()
    T = np.r_[np.c_[i, i + 61, i + 1], np.c_[i + 1, i + 61, i + 62]]
    T = T[(np.linalg.norm(g[T], axis=2) < .3).all(1)]
    keep, T = np.unique(T, return_inverse=True)
    Q, T = g[keep], T.reshape(-1, 3)
    art = cv2.ellipse(np.zeros((800, 800), np.uint8), (400, 400), (320, 280), 0, 0, 360, 1, -1)
    overlap, bent, _ = onto_outline(Q, T, art, lambda p: p[:, 0] > -1, lambda q: 400 + q * [1000, -1000], lambda p: (p - 400) / [1000, -1000], 1.)
    assert overlap > .985
    rim = np.linalg.norm(Q, axis=1) > .293
    off = np.linalg.norm(bent[rim] / [.32, .28], axis=1) * .3 - np.linalg.norm(Q[rim], axis=1)
    assert np.abs(off).max() < .01                        # the disc's own rim is a staircase of 1 cm steps
    assert np.linalg.norm(bent[np.linalg.norm(Q, axis=1).argmin()]) < .006


def grid(n, step, lift=0., keep=lambda r: True):
    """A flat square sheet facing -y; only faces whose middle passes `keep` (its distance from the centre)."""
    x, z = np.meshgrid(np.linspace(-1, 1, n) * step, np.linspace(-1, 1, n) * step)
    V = np.stack([x.ravel(), np.full(n * n, lift), z.ravel()], 1)
    i = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    T = np.concatenate([np.stack([i, i + 1, i + n + 1], 1), np.stack([i, i + n + 1, i + n], 1)])
    return V, T[[keep(np.hypot(*V[t].mean(0)[[0, 2]])) for t in T]]


def test_a_face_is_sewn_into_its_hole_without_a_gap():
    from sewing import loops, strip
    V, T = grid(41, 1., keep=lambda r: r > .5)
    B, BT = grid(15, .42, lift=-.02, keep=lambda r: r < .4)
    hole = min(loops(T), key=lambda q: np.linalg.norm(V[q], axis=1).max())
    ring = max(loops(BT), key=len)
    P = np.concatenate([V, B])
    S = strip(P, hole[::-1], ring + len(V))
    left = loops(np.concatenate([T, BT + len(V), S]))
    assert len(S) == len(hole) + len(ring)
    assert [len(q) for q in left] == [160]                          # nothing open but the sheet's own outer edge
    f = np.cross(P[S[:, 1]] - P[S[:, 0]], P[S[:, 2]] - P[S[:, 0]])
    side = np.cross(V[T[0, 1]] - V[T[0, 0]], V[T[0, 2]] - V[T[0, 0]])
    assert (f @ side > 0).mean() > .9                               # and it faces the way the sheet does, but for a few at the steps of so coarse a rim


def test_no_stitch_is_folded_over_round_a_ragged_hole():
    from sewing import loops, strip
    V, T = grid(41, 1., keep=lambda r: .5 + .06 * np.sin(17 * r) < r)
    B, BT = grid(21, .44, lift=-.02, keep=lambda r: r < .4)
    hole, ring = min(loops(T), key=lambda q: np.linalg.norm(V[q], axis=1).max()), max(loops(BT), key=len)
    P = np.concatenate([V, B])
    side = np.cross(V[T[0, 1]] - V[T[0, 0]], V[T[0, 2]] - V[T[0, 0]])
    S = strip(P, hole[::-1], ring + len(V), np.tile(side, (len(P), 1)))
    left = loops(np.concatenate([T, BT + len(V), S]))
    assert len(S) == len(hole) + len(ring) and [len(q) for q in left] == [160]
    f = np.cross(P[S[:, 1]] - P[S[:, 0]], P[S[:, 2]] - P[S[:, 0]])
    turn = f @ side / (np.linalg.norm(f, axis=1) * np.linalg.norm(side) + 1e-15)
    assert (turn > -.05).all()


def a_persons_eye():
    """A narrow eye under a black lash line and a brow, as they are drawn: whites, an iris the lid cuts off, tan skin."""
    cv2 = pytest.importorskip("cv2")
    im = np.full((1024, 1024, 3), (90, 140, 200), np.uint8)
    t = np.linspace(-1, 1, 80)
    up, down = np.c_[500 + 60 * t, 500 - 22 * (1 - t ** 2)], np.c_[500 + 60 * t, 500 + 16 * (1 - t ** 2)]
    m = np.zeros((1024, 1024), np.uint8)
    cv2.fillPoly(m, [np.r_[up, down[::-1]].round().astype(np.int32)], 1)
    iris = np.zeros_like(m)
    cv2.circle(iris, (505, 496), 22, 1, -1)
    im[m > 0] = (215, 225, 235)
    im[(m & iris) > 0] = (110, 80, 50)
    cv2.polylines(im, [(up - [0, 4]).round().astype(np.int32)], False, (25, 25, 30), 7)
    cv2.line(im, (430, 440), (570, 430), (25, 25, 30), 16)
    return cv2.GaussianBlur(im, (0, 0), .8), m, (505, 496, 22)


def test_a_persons_narrow_eye_is_found_by_its_whites():
    im, m, (x, y, r) = a_persons_eye()
    from face_marks import iris, narrow_opening
    outline, mask, whites = narrow_opening(im, np.array([512., 508.]), 120)
    assert (mask & m).sum() / (mask | m).sum() > .85                # the opening, and neither lash line nor brow
    assert outline.shape == (40, 2)
    assert np.allclose(iris(mask, whites), (x, y, r), atol=4)    # a whole circle, though the lid covers its top
    plain = np.full((1024, 1024, 3), (90, 140, 200), np.uint8)
    assert narrow_opening(plain, np.array([512., 508.]), 120) is None


def finished(at, **more):
    for d in ("ref", "head", "body", "tex/final", "scratch"):
        (at / d).mkdir(parents=True)
    for f in ("points.json", "body/build.blend", "body/pieces.npz", "scratch/front4.png", "tex/final/Skin_C.jpg"):
        (at / f).write_bytes(f.encode())
    (at / "character.json").write_text(json.dumps({**SPEC, **more}), encoding="utf-8")
    return at


def test_a_talking_face_is_added_beside_the_finished_character(tmp_path, monkeypatch):
    import add_face
    monkeypatch.setattr(build, "find_blender", lambda: "blender")
    old, new = finished(tmp_path / "old"), tmp_path / "new"
    path = add_face.copy(old, new)
    assert json.loads(path.read_text(encoding="utf-8"))["face"] == "talking"
    assert "face" not in json.loads((old / "character.json").read_text(encoding="utf-8"))
    assert (new / "tex/final/Skin_C.jpg").read_bytes() == b"tex/final/Skin_C.jpg"
    steps = dict(add_face.steps(path, old))
    assert steps["reduce"][0][-2:] == ["--keep", str(old)]
    assert steps["paint"][0][-4:] == ["--only", "Skin", "--carry", str(old)]
    assert any("face-rig" in c for c in steps["paint"])


@pytest.mark.parametrize("what", ["half", "talking", "inside"])
def test_a_talking_face_needs_a_finished_character_and_a_folder_of_its_own(tmp_path, what):
    import add_face
    old = finished(tmp_path / "old", **({"face": "talking"} if what == "talking" else {}))
    if what == "half":
        (old / "body/build.blend").unlink()
    with pytest.raises(SystemExit):
        add_face.copy(old, old / "new" if what == "inside" else tmp_path / "new")
    assert not (tmp_path / "new").exists()


def test_above_the_chin_the_close_up_scan_rules_even_far_out():
    pytest.importorskip('numba')
    from common import head_rules
    P = np.array([[.3, 0, 1.2], [.3, 0, .9], [0, 0, .9], [0, 0, .7]])      # an ear, a shoulder, the neck, the chest
    z = {'join': (.8, .15, 0)}
    assert (head_rules(z, P) > 0).tolist() == [False, False, True, False]
    assert (head_rules({**z, 'chin': 1.}, P) > 0).tolist() == [True, False, True, False]


def test_an_eyebrow_a_lock_of_hair_touches_is_still_an_eyebrow():
    pytest.importorskip('numba')
    import cv2
    from label import HAIR, SIZE, SKIN, other_brow
    im = np.full((SIZE, SIZE, 3), (120, 190, 150), np.uint8)
    face = np.zeros((68, 2))
    c = SIZE // 2
    face[36:42], face[42:48] = (c - 150, c), (c + 150, c)
    im[:c - 140], brow = (40, 60, 120), np.zeros((SIZE, SIZE), bool)
    for x in (c - 150, c + 150):
        cv2.rectangle(im, (x - 60, c - 110), (x + 60, c - 85), (20, 20, 25), -1)
    im[c - 145:c - 100, c - 230:c - 150] = (40, 60, 120)                   # the lock, over one of them
    seg = np.full((SIZE, SIZE), SKIN, np.uint8)
    seg[:c - 140] = seg[c - 145:c - 85, c - 230:c - 90] = HAIR
    brow[c - 110:c - 84, c + 90:c + 211] = True
    out = other_brow(im, seg, brow, face)
    assert (out[c - 95:c - 87, c - 140:c - 95] == SKIN).all()
    assert (out[c - 135:c - 115, c - 220:c - 160] == HAIR).mean() > .9 and (out[:c - 150] == HAIR).all()


def test_a_talking_face_is_rigged_after_the_paint(tmp_path, monkeypatch):
    monkeypatch.setattr(build, 'find_blender', lambda: 'blender')
    f = tmp_path / 'character.json'
    f.write_text(json.dumps(SPEC))
    assert len(build.commands('paint', f, None)) == 2
    f.write_text(json.dumps({**SPEC, 'face': 'talking'}))
    last = build.commands('paint', f, None)[-1]
    assert 'face-rig' in last and str(tmp_path / 'face/fitted.npz') in last
    assert any('faces.py' in ' '.join(x) for x in build.commands('sheet', f, None)[0])
    assert build.recipe(f)['teeth_look'] == {'roughness': .7, 'specular': .15, 'albedo': 1.5}


def test_a_lock_is_hair_only_where_there_is_a_forehead_behind_it():
    pytest.importorskip('numba')
    from label import HAIR, SIZE, SKIN, locks
    face = np.zeros((68, 2))
    c = SIZE // 2
    face[27], face[36:42], face[42:48] = (c, c), (c - 150, c), (c + 150, c)
    seg = np.full((SIZE, SIZE), SKIN, np.uint8)
    seg[:c - 140] = HAIR
    x, z = (q.ravel() for q in np.meshgrid(np.arange(c - 80, c + 80, 2.), np.arange(c - 136, c - 60, 2.)))
    brow = np.c_[x, -.01 * np.exp(-((x - c - 40) / 15) ** 2), z]           # it bulges, and is still skin
    lock = brow[(x < c - 40) & (z < c - 115)] - [0, .03, 0]
    P = np.r_[brow, lock]
    view = SimpleNamespace(scale=1000., pixels=lambda q: q[:, [0, 2]])
    out = locks(SimpleNamespace(face=face), {'front': seg}, P, np.tile([0, -1., 0], (len(P), 1)), view)
    assert not out[:len(brow)].any() and out[len(brow):].all()


def test_an_eyeball_narrows_only_where_no_look_can_uncover_it():
    pytest.importorskip('numba')
    from face import Fit
    a = np.linspace(0, 2 * np.pi, 24, endpoint=False)
    rim = np.c_[np.sin(.7) * np.cos(a), -np.cos(.7) * np.ones(24), np.sin(.7) * np.sin(a)]
    fit = SimpleNamespace(eyes={'l': (np.zeros(3), 1.)}, P=rim, rims={'l': np.arange(24)})
    X = np.array([[0, -1., 0], [np.sin(.5), -np.cos(.5), 0], [1., 0, 0], [.8, .6, 0]])
    Y = Fit.tuck(fit, 'l', X)
    assert np.allclose(Y[:2], X[:2]) and np.hypot(Y[2, 0], Y[2, 2]) < .9 and np.hypot(Y[3, 0], Y[3, 2]) < .7


def test_a_button_is_found_where_the_picture_has_it_not_where_the_map_does():
    pytest.importorskip('numba')
    import cv2
    from codes import buttons
    lab = np.zeros((200, 200, 3), np.float32) + (40, 20, 10)
    cv2.circle(lab, (106, 98), 6, (70, 5, 45), -1)
    k = np.ones((200, 200), np.uint8)
    cv2.circle(k, (100, 100), 6, 2, -1)
    out = buttons(np.ones((200, 200), np.uint8), k, lab, np.ones((200, 200), bool), [True, False], .01)
    y, x = np.nonzero(out == 2)
    assert abs(x.mean() - 106) < 2 and abs(y.mean() - 98) < 2


def test_a_strip_too_thin_for_the_coarse_shadow_sheet_is_not_black():
    pytest.importorskip('numba')
    import materials
    def sheet(n, strip):
        ok = np.zeros((n, n), bool)
        ok[: n // 2] = True
        if strip:
            ok[int(n * .8)] = True          # its own island, one fine texel high
        y, x = np.nonzero(ok)
        P = np.stack([x / n, np.zeros(len(x)), np.where(y / n < .5, y / n, .25)], 1)
        return SimpleNamespace(n=n, ok=ok, P=P, N=np.tile([0., -1, 0], (len(x), 1)))
    small, big = sheet(64, False), sheet(512, True)
    shade = materials.enlarged(np.where(small.ok, .9, 0).astype(np.float32), small, big)
    assert shade.min() > .85


def test_a_line_is_never_pulled_across_from_another_garment(tmp_path):
    pytest.importorskip('numba')
    import cv2
    import paint
    (tmp_path / 'body').mkdir()
    code = np.ones((100, 100), np.uint8)
    code[50:] = 2                                                          # a shirt above an apron
    cv2.imwrite(str(tmp_path / 'body/map-left.png'), code)
    v = SimpleNamespace(name='left', image=np.zeros((200, 200, 3), np.float32))
    me = SimpleNamespace(c=SimpleNamespace(work=tmp_path), kind=np.array([1, 1, 0]), body={'left': v})
    me.garment = lambda *a: paint.Painter.garment(me, *a)
    px, d = np.array([[80., 110], [80, 160], [80, 40]]), np.array([[0., -20], [0, -20], [0, 10]])
    assert paint.Painter.leaves(me, v, np.arange(3), px, d).tolist() == [True, False, False]


def test_hair_the_coded_picture_missed_is_found_by_its_colour():
    pytest.importorskip('numba')
    import label
    im = np.full((1024, 1024, 3), (80, 200, 140), np.uint8)                # a green head
    im[:300] = (40, 70, 150)                                               # its hair, and a lock hanging down
    im[300:420, 400:470] = (40, 70, 150)
    im[480:520, 300:460] = (30, 35, 55)                                    # an eyebrow
    seg = np.full((1024, 1024), label.SKIN, np.uint8)
    seg[:260] = label.HAIR                                                 # drawn too high, without the lock
    brow = np.zeros((1024, 1024), bool)
    brow[480:520, 300:460] = True
    out = label.hair_by_colour(im, seg, brow)
    assert (out[262:295, 50:950] == label.HAIR).all()
    assert (out[320:410, 410:460] == label.HAIR).all()
    assert (out[485:515, 310:450] == label.SKIN).all() and (out[600:] == label.SKIN).all()


def test_a_wide_face_does_not_cut_through_an_eyeball():
    src = (ROOT / 'scripts/drawn_character/reduce.py').read_text(encoding='utf-8') if 'ROOT' in globals() else ''
    if not src:
        pytest.skip('no source')
    space = {'np': np, 'print': lambda *a: None}
    exec(src[src.index('def clear_of_balls'):src.index('def lowered')], space)
    rng = np.random.default_rng(0)
    ball = rng.normal(size=(4000, 3))
    ball *= .05 / np.linalg.norm(ball, axis=1, keepdims=True)
    P = np.array([[-.05, -.052, -.05], [.05, -.052, -.05], [0, -.052, .06]])
    P *= (.053 / np.linalg.norm(P, axis=1)).max()                          # corners outside the ball, the middle through it
    Q = space['clear_of_balls'](P, np.array([[0, 1, 2]]), np.array([[0, 0, 0, .05]]), ball)
    k = rng.dirichlet(np.ones(3), 500)
    assert np.linalg.norm(k @ P, axis=1).min() < .05 < np.linalg.norm(k @ Q, axis=1).min()


def braces(belt=(110, 65, 45), strap=(30, 85, 95), shirt=(205, 105, 45)):
    """A shirt, a belt, and a strap whose blurred edge the coded picture took for belt."""
    im = np.full((600, 400, 3), 245, np.uint8)
    im[50:350, 50:350], im[350:420, 50:350], im[420:560, 50:350], im[50:350, 180:220] = shirt, belt, strap, strap
    k = np.zeros((600, 400), np.uint8)
    k[50:350, 50:350], k[350:420, 50:350], k[420:560, 50:350] = 1, 3, 2
    k[50:350, 180:220], k[50:350, 190:210] = 3, 2
    return im, k


def test_a_strap_has_no_rim_of_belt():
    pytest.importorskip('numba')
    import codes
    im, k = braces()
    out = codes.own_colours(im, k, [True, True, True])
    assert (out[60:340, 183:217] == 2).mean() > .98
    assert (out[355:415, 60:340] == 3).mean() > .97 and (out[60:340, 60:170] == 1).all()


def test_garments_of_nearly_one_colour_stay_as_the_coded_picture_has_them():
    pytest.importorskip('numba')
    import codes
    im, k = braces(belt=(72, 58, 48), strap=(66, 56, 50), shirt=(76, 60, 46))
    im = (im.astype(int) + np.random.default_rng(0).integers(-9, 10, im.shape)).clip(0, 255).astype(np.uint8)
    assert (codes.own_colours(im, k, [True, True, True]) == k).all()


def test_the_middle_of_a_big_triangle_counts_as_lid_too():
    pytest.importorskip('numba')
    import paint
    V, w = paint.all_over(np.array([[0, 0, 0], [.03, 0, 0], [0, 0, .03]]), np.array([[0, 1, 2]]), np.array([1., 1., .5]))
    d = np.linalg.norm(V - [.01, 0, .01], axis=1)
    assert d.min() < .002 and abs(w[d.argmin()] - 5 / 6) < .06


def test_an_eye_drawn_from_the_side_leaves_no_mark_but_an_ear_does():
    pytest.importorskip('numba')
    import paint
    im = np.full((1024, 1024, 3), (.65, .75, .3), np.float32)
    im[400:470, 300:340] = .1                                                # the eye
    im[400:430, 700:760] = .1                                                # the fold of the ear
    seg = np.full((1024, 1024), paint.SKIN, np.uint8)
    out = paint.stray(im, seg, paint.HAIR, before=600)
    assert out[405:465, 305:335].all() and not out[:, 600:].any()


def test_a_collars_rim_is_not_neck():
    pytest.importorskip('numba')
    import label
    a, z = (q.ravel() for q in np.meshgrid(np.linspace(-np.pi, np.pi, 200), np.linspace(.7, .9, 120)))
    ring = lambda r, z: np.c_[r * np.sin(a), r * np.cos(a), z]  # noqa: E731
    neck, collar = ring(.04, z), ring(.06, .7 + (z - .7) * .5)
    P = np.concatenate([neck, collar])
    lab = np.r_[np.full(len(neck), label.SKIN), np.where(collar[:, 2] < .79, label.CLOTH, label.SKIN)]
    out = label.off_the_neck(P, lab, .9)
    rim = (np.arange(len(P)) >= len(neck)) & (lab == label.SKIN) & (P[:, 1] > .01)
    assert rim.sum() > 100 and out[rim].all() and not out[:len(neck)].any()


def test_gaps_take_the_nearest_island_texel():
    pytest.importorskip('numba')
    import materials
    ok = np.zeros((60, 60), bool)
    ok[20:30, 20:30] = True
    gap, at = materials.beyond(ok, 5)
    assert ok.ravel()[at].all() and not ok.ravel()[gap].any()
    assert dict(zip(gap.tolist(), at.tolist()))[25 * 60 + 33] == 25 * 60 + 29


def test_a_strap_the_front_shows_elsewhere_is_not_painted_twice():
    pytest.importorskip('numba')
    import materials
    P = np.c_[np.linspace(0, .1, 1000), np.zeros((1000, 2))]
    votes = np.zeros((1000, 2), np.float32)
    votes[:400, 0] = 1                                                       # the front sees shirt here, and nothing further on
    at = materials.beside(P, votes, reach=.02)
    assert (at[:400] == 0).all() and at[500] == 0 and at[900] == -1


def test_an_unseen_crease_in_the_hair_is_no_highlight():
    pytest.importorskip('numba')
    import paint
    col = np.full((2000, 3), .15, np.float32)
    col[:300], col[1900:] = .6, .6                                           # highlights: some seen, some copied into a crease
    keep = np.r_[np.ones(1500), np.zeros(500)]
    P = np.random.default_rng(1).uniform(0, .05, (2000, 3))
    out = paint.no_glint(P, col, keep)
    assert np.allclose(out[:300], .6) and out[1900:].max() < .17


def test_the_build_writes_a_recipe_the_game_review_accepts(tmp_path):
    from reference_asset_compiler import game_review
    folder = tmp_path / 'the-goblin'
    (folder / 'face/rig').mkdir(parents=True)
    (folder / 'face/rig/character-face.glb').write_bytes(b'glTF')
    (folder / 'character.glb').write_bytes(b'glTF')
    (folder / 'points.json').write_text(json.dumps({'schema': game_review.DRAWN_POINTS_SCHEMA}))
    spec = folder / 'character.json'
    spec.write_text(json.dumps({'height_m': 1.2, 'face_points': {}}))
    person = build.recipe(spec)
    assert person['height_cm'] == [108, 132] and person['name'] == 'TheGoblin' and 'drawn_points' not in person
    spec.write_text(json.dumps({'height_m': 1.2, 'apron': True, 'face_points': {'chin': [1, 2]}}))
    creature = build.recipe(spec)
    assert creature['drawn_points'] == 'points.json' and creature['body_fit'] is False and creature['bind']['leg_split_cm'] == 5
    (folder / 'game-review.json').write_text(json.dumps(creature))
    job = game_review.resolve(folder / 'game-review.json', tmp_path / 'out', ROOT)
    assert job['drawn_points'].endswith('points.json') and not job['body_fit']
    assert 'drawn_points' in game_review.same_rig_inputs(job, {**job, 'drawn_points_sha256': None})


def test_the_lip_a_floor_shadow_leaves_round_a_sole_is_taken_in():
    pytest.importorskip('numba')
    import pieces
    a = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    rings = [(.06, 0.), (.06, .004), (.04, .006), (.04, .02), (.04, .05), (.03, 1.2)]                # 2 cm of lip under a round foot
    P = np.concatenate([np.c_[r * np.cos(a), r * np.sin(a), np.full(60, z)] for r, z in rings])
    T = np.array([t for k in range(5) for i in range(60) for t in
                  ((k * 60 + i, k * 60 + (i + 1) % 60, k * 60 + 60 + i), (k * 60 + (i + 1) % 60, k * 60 + 60 + (i + 1) % 60, k * 60 + 60 + i))])
    out = pieces.no_lip(P, T, 1.2)
    assert np.linalg.norm(out[:, :2], axis=1).max() < .0435 and np.array_equal(out[120:], P[120:])
    assert np.array_equal(pieces.no_lip(out, T, 1.2), out) or np.abs(pieces.no_lip(out, T, 1.2) - out).max() < .001


def test_paper_and_shadowed_floor_are_not_part_of_the_character():
    pytest.importorskip('numba')
    import paint
    im, mask = np.full((1000, 600, 3), .95), np.zeros((1000, 600), bool)
    mask[100:950, 100:500] = True
    im[100:950, 105:500] = [.4, .2, .1]                                          # a sliver of paper down one side
    im[925:950, 250:350] = .75                                                   # the shadowed floor between two boots
    im[300:400, 200:300] = .95                                                   # a white patch in the clothes
    out = paint.no_backdrop(im, mask)
    assert not out[200:900, 100:105].any() and not out[930:948, 255:345].any()
    assert out[300:400, 200:300].all() and out[200:900, 110:490].all()
    im[910:950, 105:500] = .9                                                    # white shoes stay
    assert paint.no_backdrop(im, mask)[915:935, 120:480].mean() > .9


def test_what_nobody_drew_is_said_and_written_down(tmp_path):
    import build
    assert build.not_drawn({}) == "side and back" and build.not_drawn({"drawn": ["front", "left"]}) == "back"
    assert build.not_drawn({"drawn": ["front", "right", "back"]}) == ""
    path = tmp_path / "character.json"
    path.write_text('{"height_m": 1.2, "name": "Goblin", "drawn": ["front", "left"]}', encoding="utf-8")
    assert "back" in build.recipe(path)["notes"]


def test_a_character_stays_inside_the_triangles_of_its_tier():
    import triangles
    most = triangles.ceiling()
    assert most == 80000
    ask = {"face": 14000, "arms": 1800, "hair": 17000, "outfit": 26000}
    assert triangles.shared(ask, 6700, most) == ask                       # room enough: nothing changes
    given = triangles.shared(ask, 25000, most)
    assert sum(given.values()) + 25000 <= most and given["hair"] / given["outfit"] == pytest.approx(17 / 26, abs=.01)
    with pytest.raises(SystemExit):
        triangles.shared(ask, 70000, most)
    with pytest.raises(SystemExit):
        triangles.ceiling("huge")


def arm_with_a_bracer():
    """A straight right arm as a tube, 6 cm across, from the shoulder (z 1.4) to the hand (z .8): a bracer from z 1.1 to .9."""
    around, down = 48, 241
    t, z = np.meshgrid(np.linspace(0, 2 * np.pi, around, endpoint=False), np.linspace(1.4, .8, down))
    P = np.c_[-.3 + .03 * np.cos(t).ravel(), .03 * np.sin(t).ravel(), z.ravel()]
    i = np.arange(around * (down - 1))
    j = i // around * around + (i + 1) % around
    T = np.r_[np.c_[i, i + around, j], np.c_[j, i + around, j + around]].astype(np.int32)
    n = np.c_[np.cos(t).ravel(), np.sin(t).ravel(), np.zeros(t.size)]
    if np.einsum("ij,ij->i", np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]]), n[T[:, 0]]).mean() < 0:
        T = T[:, ::-1]
    return P, n, T


def test_a_bare_arm_keeps_what_is_worn_on_it():
    import label
    P, N, T = arm_with_a_bracer()
    S, floor, cx = 500., 750., 400.
    c = SimpleNamespace(points={"body": {"r_shoulder": [cx - .3 * S, floor - 1.4 * S], "r_elbow": [cx - .3 * S, floor - 1.12 * S],
                                         "r_wrist": [cx - .3 * S, floor - .88 * S]}},
                        joint=lambda n: {"r_shoulder": np.array([-.3, 1.4]), "r_elbow": np.array([-.3, 1.12]), "r_wrist": np.array([-.3, .88]),
                                         "l_hip": np.array([.1, .85])}[n])
    pic = np.zeros((800, 800), np.uint8)
    pic[int(floor - 1.4 * S):int(floor - .8 * S) + 1, int(cx - .335 * S):int(cx - .265 * S)] = 2
    pic[int(floor - 1.1 * S):int(floor - .9 * S), int(cx - .335 * S):int(cx - .265 * S)] = 1
    back = pic[:, ::-1]
    assert label.bare_arm(c, pic, "r")
    sleeve = np.where((pic == 2) & (np.arange(800)[:, None] < floor - 1.2 * S), 1, pic)
    assert not label.bare_arm(c, sleeve, "r")
    cams = [label.vp.View(n, np.zeros((800, 800, 3)), S, np.eye(2), np.array([cx, floor])) for n in ("front", "back")]
    q, skin, sure = label.by_picture(c, "r", P, N, T, label.graph(T, len(P)), cams, [pic, back])
    z = P[q, 2]
    assert q.mean() > .95
    assert not skin[(z < 1.09) & (z > .91)].any()                     # leather all the way round, its unseen sides too
    assert skin[(z > 1.11) | (z < .89)].all()
    assert sure[np.abs(z - 1.1) < .0015].max() < .2 < .9 < sure[(z > 1.2) & (z < 1.35)].max()


def test_an_arm_the_shirt_parts_from_the_neck_is_one_patch():
    import pieces
    T = np.array([[0, 1, 2], [1, 2, 3], [4, 5, 6], [5, 6, 7]])
    a = pieces.loose(T, 8)
    assert a[0] == a[1] != a[2] == a[3]


def tube(radius, top, bottom, x=0., around=16, step=.001):
    """An upright tube, its points, the way they face and its triangles; `radius` may be a function of the height."""
    t, z = np.meshgrid(np.linspace(0, 2 * np.pi, around, endpoint=False), np.arange(top, bottom, -step))
    r = radius(z) if callable(radius) else np.full(z.shape, radius)
    P = np.c_[(x + r * np.cos(t)).ravel(), (r * np.sin(t)).ravel(), z.ravel()]
    i = np.arange(around * (z.shape[0] - 1))
    j = i // around * around + (i + 1) % around
    return P, np.c_[np.cos(t).ravel(), np.sin(t).ravel(), 0 * t.ravel()], np.r_[np.c_[i, i + around, j], np.c_[j, i + around, j + around]].astype(np.int32)


def test_a_loose_strand_is_hair_to_its_tip_and_a_neck_is_no_strand():
    import label
    P1, N1, T1 = tube(.0025, 1.5, 1.3)
    P2, N2, T2 = tube(.05, 1.5, 1.3, x=.3, around=300, step=.002)
    P, N, T = np.r_[P1, P2], np.r_[N1, N2], np.r_[T1, T2 + len(P1)]
    lab = np.where(np.arange(len(P)) < len(P1), 3, label.SKIN)
    lab[:len(P1)][P1[:, 2] < 1.36] = label.CLOTH                       # its end hangs in front of the shirt
    c = SimpleNamespace(face=np.zeros((68, 2)), metres=lambda q: np.zeros((len(q), 2)) + [0, 1.6], chin_z=1.5)
    out, sure = label.whole_parts(c, P, N, label.graph(T, len(P)), lab)
    assert (out[:len(P1)] == 3).mean() > .97
    assert (out[len(P1):] == label.SKIN).all() and not sure[len(P1):].any()


def test_a_beaded_strand_comes_out_smooth_and_no_thinner():
    import pieces
    beads = lambda z: .0025 + .0004 * np.sin(z * 2 * np.pi / .004)  # noqa: E731
    P, N, T = tube(beads, 1.5, 1.4)
    if (pieces.normals(P, T) * N).sum(1).mean() < 0:
        T = T[:, ::-1]
    Q = pieces.strands(P, T, np.ones(len(P)))
    mid = np.abs(P[:, 2] - 1.45) < .03
    r = lambda X: np.hypot(X[mid, 0], X[mid, 1])  # noqa: E731
    assert r(Q).std() < .35 * r(P).std()
    assert abs(r(Q).mean() - r(P).mean()) < .0004
    assert np.allclose(pieces.strands(P, T, np.zeros(len(P))), P)       # skin and cloth stay as they are


def test_the_edge_of_a_bracer_moves_to_the_crease_that_runs_round():
    import label
    rim = lambda a: .9 + .01 * np.cos(a)                                # it runs slanting round the arm  # noqa: E731
    P, N, T = tube(.03, 1.0, .8, around=96, step=.002)
    a = np.arctan2(P[:, 1], P[:, 0])
    on = np.clip((P[:, 2] - rim(a)) / .002, 0, 1)                       # leather stands 3 mm proud above it
    P[:, :2] *= (1 + .1 * on)[:, None]
    n = label.normals(P, T)
    N = n if (n * N).sum(1).mean() > 0 else -n
    seen = P[:, 2] < .9 + .018 * np.sin(a)                              # and the pictures put it up to 2 cm off
    skin = label.round_the_crease(P, N, label.graph(T, len(P)), seen)
    true = P[:, 2] < rim(a) + .001
    assert (skin != true).mean() < .02 < .05 < (seen != true).mean()


def test_a_shadow_that_lands_on_the_jaw_has_no_say_there():
    import paint
    n = 2000
    P = np.c_[np.full(n, .05), np.full(n, -.05), np.linspace(1.42, 1.49, n)]
    N = np.tile([.6, -.8, 0.], (n, 1))
    col = np.full((n, 3), [.8, .6, .45], np.float32)
    col[:300] *= .45
    me = SimpleNamespace(c=SimpleNamespace(r=.2, hz=lambda z: z))
    (_, w), = paint.Painter.clean_jaw(me, P, N, [(col, np.ones(n))])
    assert w[:300].max() == 0 and w[300:].min() == 1
    under = np.tile([0., -.3, -.95], (n, 1))                            # beneath the chin a shadow belongs
    (_, w), = paint.Painter.clean_jaw(me, P, under, [(col, np.ones(n))])
    assert w.min() == 1


def test_what_is_worn_only_on_an_arm_is_found_on_the_front_map(tmp_path):
    import cv2
    import materials
    (tmp_path / "body").mkdir()
    S, floor, cx = 500., 750., 400.
    at = {"elbow": (-.3, 1.12), "wrist": (-.3, .88)}
    c = SimpleNamespace(f=lambda n: str(tmp_path / n), joint=lambda n: np.array([at[n[2:]][0] * (1 if n[0] == "r" else -1), at[n[2:]][1]]),
                        metres=lambda q: np.c_[(q[:, 0] - cx) / S, (floor - q[:, 1]) / S])
    k = np.zeros((800, 800), np.uint8)
    k[100:400, 340:460] = 1                                             # a shirt
    k[int(floor - 1.1 * S):int(floor - .9 * S), int(cx - .33 * S):int(cx - .27 * S)] = 2
    cv2.imwrite(str(tmp_path / "body/map-front.png"), k)
    assert materials.arm_wear(c, ["shirt", "bracer", "never drawn"]).tolist() == [False, True, False]


def test_a_pinned_detail_moves_and_the_rest_of_the_picture_stays():
    from common import move
    im = np.zeros((200, 200, 3), np.float32)
    im[95:106, 60:71] = 1                                               # an ear, drawn a centimetre off
    pts = np.array([[60, 95, 80, 90], [70, 95, 90, 90], [60, 105, 80, 100], [70, 105, 90, 100]], float)
    out = move(im, pts, 40, 1)
    y, x = np.nonzero(out[..., 0] > .5)
    assert abs(x.mean() - 85) < 1 and abs(y.mean() - 95) < 1 and 80 < len(x) < 160
    code = np.arange(200 * 200, dtype=np.int32).reshape(200, 200).astype(np.float32)
    far = np.ones((200, 200), bool)
    far[45:146, 35:136] = False
    assert (move(code, pts, 40, 1, True)[far] == code.clip(0, 1)[far]).all()
    with pytest.raises(SystemExit, match="fold"):
        move(im, pts, 5, 1)                                             # 20 pixels cannot fade out over 5


def test_light_drawn_on_hair_in_another_colour_is_taken_back():
    import cv2
    import paint
    im = np.full((120, 120, 3), [.08, .08, .10], np.float32)
    im[:, 40:44] = [.16, .16, .19]                                      # its own sheen
    im[:, 60:70] = [.55, .38, .28]                                      # a brown glint
    im[:, 100:] = [.85, .6, .45]                                        # skin
    hair = np.zeros((120, 120), bool)
    hair[:, :100] = True
    out = paint.plain_shine(im, hair)
    L = cv2.cvtColor(out, cv2.COLOR_RGB2LAB)
    assert np.abs(L[60, 65] - L[60, 20]).max() < 12 and np.abs(out[60, 42] - im[60, 42]).max() < .02
    assert np.abs(out[:, 100:] - im[:, 100:]).max() < .01


def test_a_cord_nobody_drew_is_levelled_and_a_ring_stands_up(tmp_path):
    import pieces
    S, n = 1000., 161
    x, z = np.meshgrid(np.linspace(-.08, .08, n), np.linspace(.92, 1.08, n))
    y = -.1 - .2 * x - .012 * (np.abs(x + .02) < .004)                  # a slanted front with a cord on it
    P = np.c_[x.ravel(), y.ravel(), z.ravel()]
    i = np.arange(n * n).reshape(n, n)
    T = np.concatenate([np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:]], -1).reshape(-1, 3), np.stack([i[:-1, :-1], i[1:, 1:], i[1:, :-1]], -1).reshape(-1, 3)])
    box = [[455, 480], [545, 480], [545, 520], [455, 520]]
    regions = [{"points": box, "raised": [{"ring": [520, 500, 10], "half": 2, "mm": 3}]}]
    c = SimpleNamespace(S=S, cx=500., floor=1500., opt=lambda k, d: regions)
    pieces.head_rules, was = lambda z, X: np.full(len(X), -1.), pieces.head_rules
    try:
        got = pieces.levels(c, {"body_V": P, "body_T": T, "head_V": P[:3], "head_T": T[:0]})
    finally:
        pieces.head_rules = was
    H, (x0, z0, cell) = got["level0_H"], got["level0_at"]
    at = lambda px, py: H[int((z0 - (1500 - py) / S) / cell), int(((px - 500) / S - x0) / cell)]  # noqa: E731
    assert abs(at(500, 500) + .1) < .0025                               # between the cord and the ring: the plain front
    assert at(530, 500) < -.1 - .2 * .03 - .0015                        # the ring


def test_a_garment_is_where_the_setting_says_it_is(tmp_path):
    import cv2
    import materials
    (tmp_path / "body").mkdir()
    cv2.imwrite(str(tmp_path / "body/map-front.png"), np.zeros((200, 200), np.uint8))
    P = np.array([[0, -.14, 1.], [0, -.13, 1.], [0, -.08, 1.], [0, .15, 1.], [.09, -.14, 1.]])      # a flap's front and back, the leg, the seat, beside it
    N = np.array([[0, -1., 0], [0, 1., 0], [0, -1., 0], [0, 1., 0], [0, -1., 0]])
    view = SimpleNamespace(image=np.zeros((200, 200, 3)), Z=np.full((200, 200), -.14), pixels=lambda q: np.c_[100 + q[:, 0] * 1000, 1100 - q[:, 2] * 1000], depth=lambda q: q[:, 1])
    opts = {}
    c = SimpleNamespace(opt=lambda k, d: opts.get(k, d), f=lambda n: str(tmp_path / n),
                        joint=lambda n: np.array([.5 if n[0] == "l" else -.5, 1.1 if "elbow" in n else .9]))
    me, box = SimpleNamespace(c=c, body={"front": view}), [[50, 50], [150, 50], [150, 150], [50, 150]]
    names, was = ["the tunic", "the trousers"], np.array([1, 1, 0, 1, 1])
    opts["worn"] = [{"in": "front", "what": "tunic", "points": box, "away": True}, {"in": "front", "what": "trousers", "points": box, "behind": True}]
    kind, plain = materials.said(me, P, N, was, names)
    assert kind.tolist() == [1, 0, 1, 1, 1] and plain.tolist() == [False, True, False, False, False]
    opts["worn"] = [{"in": "front", "what": "tunic", "points": box, "out": .1}]
    assert materials.said(me, P, N, was, names)[0].tolist() == [0, 1, 0, 1, 1]
    opts["worn"] = [{"in": "front", "what": "the", "points": box}]
    with pytest.raises(SystemExit, match="WORN"):
        materials.said(me, P, N, was, names)


def test_a_ring_from_the_settings_has_a_middle():
    from common import drawn_shape
    m = drawn_shape({"ring": [20, 20, 10], "half": 2}, (160, 160), lambda q: q * 4, 4)
    assert m[80, 80] == 0 and m[80, 120] == 1 and m[80, 158] == 0 and abs(m.sum() / (2 * np.pi * 40 * 16) - 1) < .15   # its length by its width


def test_a_side_pictures_button_loses_the_leather_round_it():
    import materials
    im, own = np.full((60, 60, 3), [.25, .18, .14], np.float32), np.zeros((60, 60), np.uint8)
    im[25:35, 25:35] = [.8, .6, .2]
    own[15:35, 25:35] = 6                                               # found half as high again
    m = materials.like_itself(im, own)
    assert m[27:33, 27:33].all() and not m[15:23].any()
    assert (materials.like_itself(im * 0 + .3, own) == (own > 0)).all()  # as dark as the leather: all that was found


def test_the_shirts_side_under_a_hanging_arm_is_no_arm():
    import label
    sh, el = np.array([.15, 1.35]), np.array([.25, 1.12])
    along = (el - sh) / np.linalg.norm(el - sh)
    across = np.array([-along[1], along[0]])
    a = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    mid = sh + .5 * (el - sh)
    ring = np.c_[mid[0] + .045 * np.cos(a) * across[0], -.045 * np.sin(a), mid[1] + .045 * np.cos(a) * across[1]]         # round the upper arm
    ring_n = np.c_[np.cos(a) * across[0], -np.sin(a), np.cos(a) * across[1]]
    side = np.c_[np.full(20, .125), np.linspace(-.03, .03, 20), np.full(20, 1.22)]                                        # the trunk beside it
    for sd in (1, -1):
        flip = np.array([sd, 1, 1])
        got = label.beside_the_arm(np.r_[ring, side] * flip, np.r_[ring_n, np.tile([1., 0, 0], (20, 1))] * flip, sd, sh * [sd, 1], el * [sd, 1])
        assert not got[:60].any() and got[60:].all()
        finger = np.array([[.30, 0, .80]]) * flip                       # hanging straight down from a bent elbow
        assert not label.beside_the_arm(finger, np.array([[1., 0, 0]]) * flip, sd, sh * [sd, 1], el * [sd, 1]).any()


def test_a_redrawn_picture_must_be_the_same_picture():
    import cv2
    import redraw
    rng = np.random.default_rng(0)
    old = np.full((600, 400, 3), 217, np.uint8)
    old[60:540, 100:300] = (150, 185, 210)
    for x, y in rng.integers([110, 70], [280, 520], (60, 2)):
        cv2.circle(old, (int(x), int(y)), int(rng.integers(3, 9)), (int(rng.integers(60, 120)),) * 3, -1)
    on, known = np.zeros((600, 400), bool), np.ones((600, 400))
    on[60:540, 100:300] = True
    new, say = redraw.judged(old, cv2.GaussianBlur(old, (3, 3), 0), on, known)
    assert new is not None and say['lines'] > .9, say
    gone = old.copy()
    gone[60:140, 100:300] = 217                                                 # a part left blank is no reason to throw the rest away
    assert redraw.judged(old, gone, on, known)[0] is not None
    wide = old.copy()
    wide[60:540, 300:340] = (150, 185, 210)
    assert redraw.judged(old, wide, on, known)[1].get('refused')
    red = old.copy()
    red[on] = red[on] * .5 + np.array([20, 20, 200]) * .5
    assert 'colour' in redraw.judged(old, red, on, known)[1]['refused']


def test_an_invented_pouch_is_found_and_a_seam_is_not():
    import cv2
    import redraw
    old = np.full((1200, 800, 3), 217, np.uint8)
    old[100:1100, 200:600] = (150, 185, 210)
    codes, known = np.zeros((1200, 800), np.uint8), np.zeros((1200, 800))
    codes[100:1100, 200:600] = 1
    new = old.copy()
    cv2.line(new, (400, 100), (400, 1100), (30, 30, 30), 5)
    assert redraw.invented(old, new, codes, known)[1] == 0
    new[500:640, 300:400] = (30, 35, 40)
    where, share = redraw.invented(old, new, codes, known)
    assert share > .03 and where[495:645, 295:405].all() and not where[:400].any()


@pytest.mark.parametrize('spacing', [.001, .0005])
def test_a_clasp_a_side_picture_has_elsewhere_is_painted_over(spacing):
    import paint
    line = np.arange(0, .1201, spacing)
    P = np.stack(np.meshgrid(line, [0.], line), -1).reshape(-1, 3)
    x, z = P[:, 0], P[:, 2]
    cloth, gold = np.array([.8, .7, .6], np.float32), np.array([.8, .55, .1], np.float32)
    front, side = np.tile(cloth, (len(P), 1)), np.tile(cloth, (len(P), 1))
    w0, w1 = np.where(x < .06, .02, 0), np.full(len(P), .6)                     # the drawing sees the near half, at a slant
    front[x > .057] = .1                                                         # and its rim is an outline
    clasp, hidden = (np.linalg.norm(P - [a, 0, .06], axis=1) < .013 for a in (.03, .09))
    seam, trim = (np.abs(x - .03) < .001) & (z > .09), np.abs(z - .01) < .003   # the trim runs on out of sight
    side[clasp | hidden | trim] = gold
    side[seam] = cloth * .4
    side[x > .1] *= .8                                                           # a shaded side is no mark
    new, w = paint.elsewhere(P, [(front, w0), (side, w1)], 1.)[1]
    assert np.allclose(new[clasp | seam], cloth, atol=.02) and (w == w1).all()
    rest = ~(clasp | seam) & (np.linalg.norm(P - [.03, 0, .06], axis=1) > .017) & ~((np.abs(x - .03) < .005) & (z > .085))
    assert np.allclose(new[rest], side[rest])


def test_an_armhole_is_closed_and_a_ring_stays_open():
    import redraw
    on = np.zeros((400, 300), bool)
    on[50:, 50:250] = True
    on[100:160, 120:180] = on[300:304, 100:104] = on[350:, 140:160] = False      # an armhole, a ring, the gap between the legs
    hole = redraw.through(on)
    assert hole[100:160, 120:180].all() and hole.sum() == 3600


def test_a_cut_through_big_triangles_is_clean():
    import redraw
    V = np.array([[0., 0, 0], [1, 0, 0], [1, 0, 1], [0, 0, 1]])
    T = np.array([[0, 1, 2], [0, 2, 3]])
    model = SimpleNamespace(V=V, N=np.tile([0., -1, 0], (4, 1)), T=T, m=np.array([2, 0]), uv=V[T][:, :, [0, 2]])
    got = redraw.finer(model, lambda P: P[:, 0] > .4)
    a = got.V[got.T]
    area = np.linalg.norm(np.cross(a[:, 1] - a[:, 0], a[:, 2] - a[:, 0]), axis=1) / 2
    assert area.sum() == pytest.approx(1) and area[got.m == 2].sum() == pytest.approx(.5)
    assert np.allclose(got.uv, a[:, :, [0, 2]])                                  # the picture on it stays where it was
    left = a[a[:, :, 0].mean(1) < .4]
    assert abs(left[:, :, 0].max() - .4) < .07


def test_a_side_pictures_brow_leaves_the_temple():
    import paint
    P = np.stack(np.meshgrid(np.linspace(0, .06, 121), [0.], np.linspace(0, .03, 61)), -1).reshape(-1, 3)
    skin, dark = np.array([.8, .6, .45], np.float32), np.array([.15, .1, .1], np.float32)
    front, side = np.tile(skin, (len(P), 1)), np.tile(skin, (len(P), 1))
    front[np.abs(P[:, 0] - .01) < .002] = dark                                      # the drawn brow's end
    mark = (np.abs(P[:, 0] - .04) < .003) & (P[:, 2] > .01)
    side[mark] = dark                                                               # the side picture has it 3 cm further back
    w0 = np.where(P[:, 0] < .041, .05, 0)                                           # and the drawing sees only half of that
    got = paint.contradicted(P, [(front, w0), (side, np.full(len(P), .5))], .006)[1][1]
    assert not got[mark].any() and got[np.abs(P[:, 0] - .01) < .002].all() and got[P[:, 0] > .055].all()


def test_only_what_gains_by_it_is_drawn_again():
    import redraw
    names = ['shirt', 'apron', 'bracer']
    kind = np.array([0, 0, 1, 1, 2, 0])
    own, seen = np.zeros(6), np.array([.6, 0, .6, 0, .6, 0])
    arm = np.array([0, 0, 0, 0, 1, 1], bool)
    known = redraw.spared(own, seen, kind, names, ['apron', 'bracer'], np.array([False, False, True]), arm)
    # a shirt a picture saw stays, one none saw is drawn; canvas is drawn either way; so is a bracer; a sleeve never
    assert list(known > .5) == [True, False, False, False, False, True]


def test_each_garment_comes_from_the_try_that_did_it_best():
    import redraw
    codes = np.zeros((300, 200), np.uint8)
    codes[20:140, 40:160], codes[140:280, 40:160] = 1, 2                         # a skirt, and boots under it
    left = codes > 0
    old = np.full((300, 200, 3), 217, np.uint8)
    old[codes == 1], old[codes == 2] = (140, 170, 200), (40, 50, 60)
    strap, shiny, blank = old.copy(), old.copy(), old.copy()
    strap[30:120, 90:104] = (30, 35, 40)
    shiny[150:270, 60:75] = 235
    blank[150:270, 60:140] = 217
    out, took, no = redraw.best(old, {42: strap, 43: shiny}, codes, left)
    assert (took[1][0], took[2][0]) == (43, 42) and np.array_equal(out, old) and not no.any()
    out, _, no = redraw.best(old, {42: blank}, codes, left)                         # nobody drew the boots: they stay as they were
    assert np.array_equal(out, old) and np.array_equal(no, codes == 2)


def test_a_side_is_copied_from_its_own_half_of_the_front():
    import redraw
    front = np.full((100, 80, 3), 217, np.uint8)
    front[50:, 10:35], front[50:, 45:70] = (0, 0, 200), (200, 0, 0)                 # the character's right, the character's left
    right, left = redraw.near_half(front, 'br'), redraw.near_half(front, 'fl')
    assert (right[60, 20] == (0, 0, 200)).all() and (right[60, 50] == 217).all()
    assert (left[60, 50] == (200, 0, 0)).all() and (left[60, 20] == 217).all()


def test_one_skin_is_matched_evenly_past_a_sideburn():
    """A side picture's cheek, duller all over than the front's: a sideburn where the front's face ends may not dent the match."""
    import cv2
    from types import SimpleNamespace
    paint = pytest.importorskip("paint")
    rng = np.random.default_rng(0)
    P = np.c_[rng.uniform(0, .10, 12000), rng.uniform(0, .10, 12000), np.zeros(12000)]
    rgb = lambda L: cv2.cvtColor(np.float32([L]), cv2.COLOR_LAB2RGB)[0]  # noqa: E731
    base = np.repeat(rgb([[62, 18, 34]]), len(P), 0)
    side = np.repeat(rgb([[57, 17, 25]]), len(P), 0)
    burn = (P[:, 0] > .05) & (P[:, 1] > .06)
    base[burn] = rgb([[40, 8, 14]])
    seen = np.where(P[:, 0] < .06, 1., 0.)                       # the front reaches this far round, the sideburn at its edge
    self = SimpleNamespace(calm=False)
    dent = {}
    for even in (False, True):
        L = paint.lab(paint.Painter.agree(self, P, base, seen, side, np.ones(len(P)), even=even)[None])[0]
        dent[even] = np.linalg.norm(L - [62, 18, 34], axis=1).max()
    assert dent[True] < 2 < 10 < dent[False], dent


def test_a_place_drawn_again_is_drawn_where_it_shows_best():
    import redraw
    shown = {"left": {1: 5000, 2: 300}, "fl": {1: 2000, 2: 900}, "front": {3: 80}}
    assert redraw.where_best(shown) == ["left", "fl"]                 # the third shows nowhere well enough to draw


def test_an_outline_takes_the_cloth_behind_an_arm_but_not_the_arm(tmp_path):
    import cv2
    from types import SimpleNamespace
    import materials
    (tmp_path / "body").mkdir()
    cv2.imwrite(str(tmp_path / "body/map-front.png"), np.zeros((100, 100), np.uint8))
    at = np.array([[.5, -.1, .5], [.5, -.1, .5], [.5, -.1, .5], [.9, -.1, .5]])
    ways = np.array([[0, -1., 0], [0, -1., 0], [0, 1., 0], [0, -1., 0]])
    look = SimpleNamespace(image=np.zeros((200, 200, 3)), pixels=lambda P: P[:, [0, 2]] * 200, depth=lambda P: P[:, 1])
    painter = SimpleNamespace(body={"front": look}, c=SimpleNamespace(f=lambda n: str(tmp_path / n)))
    spot = {"in": "front", "points": [[40, 40], [60, 40], [60, 60], [40, 60]]}
    got = materials.outlined(painter, spot, at, ways, np.array([False, True, False, False]))
    assert got.tolist() == [0]                                        # not the arm, not the far side, not what lies outside
    squarely = np.array([[0, -1., 0], [1, 0, 0], [0, -1, 0], [0, -1, 0]])
    free = np.zeros(4, bool)
    assert materials.outline(painter, {**spot, "face": .5}, at, squarely, free)[0].tolist() == [0, 2]
    painter.body["left"] = SimpleNamespace(image=look.image, pixels=lambda P: np.tile([10., 10], (len(P), 1)), depth=look.depth)
    cv2.imwrite(str(tmp_path / "body/map-left.png"), np.zeros((100, 100), np.uint8))
    assert materials.outline(painter, {**spot, "inside": {**spot, "in": "front"}}, at, squarely, free)[0].tolist() == [0, 1, 2]
    assert not len(materials.outline(painter, {**spot, "inside": {**spot, "in": "left"}}, at, squarely, free)[0])      # the other picture shows it elsewhere


def test_a_trim_is_carried_on_in_its_own_colour_and_nowhere_else():
    import trims
    x, y = np.meshgrid(np.arange(0, 100, .5), np.arange(0, 60, .5))
    px = np.c_[x.ravel(), y.ravel()]
    cloth, gold = np.array([170., 200, 220]), np.array([40., 130, 180])
    colours = np.where(((np.abs(px[:, 1] - 30) < 4) & (px[:, 0] < 30))[:, None], gold, cloth)
    kind, near = np.where(px[:, 1] > 50, 1, 0), px[:, 0] < 95                    # trousers below; past 95 the picture sees nothing
    g = {"in": "left", "what": "tunic", "wide": 4, "like": [20, 30], "points": [[20, 30], [50, 30], [80, 50]]}
    out, count = trims.lay(colours, px, near, kind, g, ["the tunic", "the trousers"])
    at = lambda a, b: out[np.argmin(np.linalg.norm(px - [a, b], axis=1))]  # noqa: E731
    assert np.allclose(at(50, 30), gold) and np.allclose(at(50, 20), cloth) and np.allclose(at(70, 53), cloth)
    assert np.allclose(at(20, 26.2), colours[np.argmin(np.linalg.norm(px - [20, 26.2], axis=1))])   # it begins gently on the painted one
    again, _ = trims.lay(out, px, near, kind, g, ["the tunic", "the trousers"])
    same = (out == colours).all(1)
    assert np.allclose(again[same], out[same]) and np.allclose(again[(out == gold).all(1)], gold) and count > 500   # twice reaches nothing new
    brass = np.where((colours == gold).all(1), 2, kind)
    thin, _ = trims.lay(colours, px, near, brass, {**g, "wide": 1.4}, ["the tunic", "the trousers", "the brass"])
    assert np.allclose(thin[np.argmin(np.linalg.norm(px - [50, 30], axis=1))], gold)                  # a trim counted as brass, and a thin one
    cut, _ = trims.lay(colours, px, near, kind, {**g, "seam": [[50, 0], [50, 60]]}, ["the tunic", "the trousers"])
    where = np.argmin(np.linalg.norm(px - [55, 32], axis=1))
    assert np.allclose(cut[where], cloth) and not np.allclose(out[where], cloth)                      # it ends on the seam
    with pytest.raises(SystemExit, match="fits 0"):
        trims.lay(colours, px, near, kind, {**g, "what": "boots"}, ["the tunic", "the trousers"])


def test_a_trim_takes_a_given_colour_and_is_stitched():
    import trims
    x, y = np.meshgrid(np.arange(0, 100, .5), np.arange(0, 60, .5))
    px = np.c_[x.ravel(), y.ravel()]
    cloth = np.tile([60., 50, 50], (len(px), 1))
    g = {"in": "left", "what": "coat", "wide": 2, "colour": [30, 90, 96], "dash": [10, 4], "rim": False, "points": [[10, 30], [90, 30]]}
    out, _ = trims.lay(cloth, px, np.ones(len(px), bool), np.zeros(len(px), int), g, ["the coat"])
    row = out[(px[:, 1] == 30) & (px[:, 0] > 24) & (px[:, 0] < 80)]
    teal = np.allclose
    on = np.array([teal(q, [96, 90, 30]) for q in row])               # stored blue first
    assert .5 < on.mean() < .75 and (np.diff(on.astype(int)) == 1).sum() >= 3


def test_a_button_is_one_round_piece_and_the_smear_round_it_is_gone():
    import buttons
    x, y = np.meshgrid(np.arange(-.05, .05, .0005), np.arange(-.05, .05, .0005))
    P, N = np.c_[x.ravel(), y.ravel(), 0 * x.ravel()], np.tile([0., 0, 1], (x.size, 1))
    behind = P - [0, 0, .03]                                           # a layer of cloth under it, which must stay as it is
    P, N = np.r_[P, behind], np.r_[N, N]
    rho = np.linalg.norm(P[:, :2], axis=1) / .0125
    navy, copper = np.array([.16, .16, .21], np.float32), np.array([.6, .35, .15], np.float32)
    smear = (np.abs(P[:, 1]) < .004) & (P[:, 0] > 0) & (P[:, 0] < .02)
    colour = np.where(smear[:, None], copper, navy).astype(np.float32)
    px, d, cos = P[:, :2] * 1000, -P[:, 2], np.full(len(P), .9)
    got = buttons.place(P, N, np.arange(len(P)), px, d, cos, (0, 0), .0125)
    assert np.allclose(got[0], 0, atol=.001) and np.allclose(got[1], [0, 0, 1])
    out, on, tall, flat = buttons.press(P, N, colour, [got], .0125, (.78, .51, .18))
    top = P[:, 2] > -.01
    assert on[top & (rho < .9)].min() > .99 and on[rho > 1.1].max() == 0 and np.allclose(on[~top], 0)
    assert np.allclose(out[top & (rho > 1.2) & (rho < 1.55)], navy, atol=.05)            # the smear beside it is cloth again
    assert np.allclose(out[~top], colour[~top]) and np.allclose(out[top & (rho > 2.2)], colour[top & (rho > 2.2)])
    assert .001 < tall.max() < .0023 and tall[rho > 1.05].max() == 0 and flat[top & (rho < 1.3)].min() > .99
    assert buttons.place(P, N, np.arange(len(P)), px, d, cos, (500, 500), .0125) is None


def test_a_brass_colour_comes_from_the_paint_without_its_glints():
    import buttons
    paint = np.r_[np.tile([.7, .45, .15], (700, 1)), np.tile([1., 1, .9], (60, 1)), np.tile([.1, .05, .02], (200, 1))].astype(np.float32)
    assert np.allclose(buttons.drawn_brass(paint, np.ones(len(paint))), [.7, .45, .15], atol=.03)
    assert buttons.drawn_brass(paint, np.zeros(len(paint))).tolist() == [.72, .46, .16]


def test_combed_hair_runs_along_the_locks_in_one_colour():
    import strands
    u, z = np.meshgrid(np.linspace(0, 2 * np.pi, 60, endpoint=False), np.linspace(0, .1, 60))
    V = np.c_[.006 * np.cos(u.ravel()), .006 * np.sin(u.ravel()), z.ravel()]            # a lock: a rod standing up
    a = np.arange(3600).reshape(60, 60)
    q = np.stack([a[:-1], np.roll(a, -1, 1)[:-1], np.roll(a, -1, 1)[1:], a[1:]], -1).reshape(-1, 4)
    T, N = np.r_[q[:, [0, 1, 2]], q[:, [0, 2, 3]]], np.c_[np.cos(u.ravel()), np.sin(u.ravel()), 0 * u.ravel()]
    way = strands.directions(V, T, N)
    middle = (V[:, 2] > .02) & (V[:, 2] < .08)
    assert np.abs(way[middle, 2]).min() > .95                         # along the rod, not round it
    L = np.full(len(V), 12.)
    L[::97] = 90                                                       # specks of the backdrop
    got, height, shine = strands.comb(V, N, V, T, N, L, np.linspace(0, 1, len(V)))
    again = strands.comb(V, N, V, T, N, L, np.linspace(0, 1, len(V)))[0]
    assert got.max() < 40 and got.min() >= 3 and np.array_equal(got, again)
    assert 0 <= height.min() and height.max() <= 1 and np.abs(shine).max() <= 1


def test_a_lock_grown_to_an_ear_is_hair_and_the_ear_stays_skin():
    import label
    from common import HAIR, SKIN
    s = .0006                                                          # an ear: flat; hair lies over its top, and a lock hangs down on it and ends in a tip
    y, z = np.meshgrid(np.arange(-.03, .03, s), np.arange(-.045, .05, s))
    on = np.clip(1 - (y / .004) ** 2, 0, 1) * np.clip((z + .004) / .004, 0, 1)
    P = np.c_[(.085 + .005 * np.maximum(np.sqrt(on), z > .03)).ravel(), y.ravel(), (1.6 + z).ravel()]
    n, m = z.shape
    a = np.arange(n * m).reshape(n, m)
    q = np.stack([a[:-1, :-1], a[:-1, 1:], a[1:, 1:], a[1:, :-1]], -1).reshape(-1, 4)
    T = np.r_[q[:, [0, 1, 2]], q[:, [0, 2, 3]]]
    lab = np.where(z.ravel() > .03, HAIR, SKIN)
    c = SimpleNamespace(r=1., hz=lambda f: 1.6 + (f - 1.505) * 1.)
    out = label.off_the_ears(c, P, T, lab)
    ridge, ear = (on > .3).ravel() & (z.ravel() > .003), (np.abs(y.ravel()) > .009) & (z.ravel() < .022)
    assert (out[ridge] == HAIR).mean() > .9 and (out[ear] == SKIN).mean() > .97


def test_the_build_mends_spots_and_trims_after_the_redraw(tmp_path, monkeypatch):
    import build
    monkeypatch.setenv("RAC_COMFY_ROOT", str(tmp_path))
    monkeypatch.setattr(build, "find_blender", lambda: "blender")
    path = tmp_path / "character.json"
    path.write_text(json.dumps({"settings": {"redraw": "on", "again": [{}], "trims": [{}], "plain": [{}], "hairline": [{}]}}))
    ran = [" ".join([Path(c[3]).name, *c[5:6]]) for c in build.commands("mend", path, None) if len(c) > 3 and str(c[3]).endswith(".py")]
    assert ran[:6] == ["redraw.py --drawn", "plain.py", "redraw.py --again", "trims.py", "redraw.py --mended", "paint.py --only"]
    assert len(build.commands("gaps", path, None)) == 1               # the long part alone, so that mending needs no new pictures
    ran = [Path(c[3]).name for c in build.commands("paint", path, None)[1:] if len(c) > 3 and str(c[3]).endswith(".py")]
    assert ran[:4] == ["hairline.py", "plain.py", "trims.py", "paint.py"]


def test_what_no_picture_reached_takes_the_cloth_beside_it():
    import cv2
    import redraw
    n = 64
    ok = np.ones((n, n), bool)

    def soft(v, px):
        return cv2.GaussianBlur(v.reshape(n, n).astype(np.float32), (0, 0), px / 4).ravel()
    row, column = np.mgrid[:n, :n].reshape(2, -1)
    kind = (row >= 40).astype(int)
    colours = np.where(kind[:, None] == 1, 20., 200.) * np.ones((n * n, 3))
    hole = (abs(row - 36) < 3) & (abs(column - 30) < 3)
    dirty = colours.copy()
    dirty[hole] = 90
    got = redraw.closed(SimpleNamespace(soft=soft, ok=ok), dirty, kind, hole)
    assert np.allclose(got[hole], 200, atol=.5) and np.array_equal(got[~hole], dirty[~hole])          # not the trousers' colour


def test_a_badge_on_a_sleeve_is_levelled_from_the_side(tmp_path):
    import pieces
    (tmp_path / "body").mkdir()
    (tmp_path / "body/views.json").write_text(json.dumps({"left": [1000., 500., 1500., .9]}))
    n = 161
    y, z = np.meshgrid(np.linspace(-.08, .08, n), np.linspace(.92, 1.08, n))
    x = .3 + .1 * y + .012 * (np.hypot(y, z - 1) < .01)                 # the left sleeve, with a lump on it
    P, i = np.c_[x.ravel(), y.ravel(), z.ravel()], np.arange(n * n).reshape(n, n)
    T = np.concatenate([np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:]], -1).reshape(-1, 3), np.stack([i[:-1, :-1], i[1:, 1:], i[1:, :-1]], -1).reshape(-1, 3)])
    box = [[455, 470], [545, 470], [545, 530], [455, 530]]
    c = SimpleNamespace(S=800., cx=400., floor=1400., f=lambda k: str(tmp_path / k), opt=lambda k, d: [{"in": "left", "points": box, "raised": [{"ring": [525, 500, 8], "half": 2, "mm": 3}]}])
    pieces.head_rules, was = lambda z, X: np.full(len(X), -1.), pieces.head_rules
    try:
        got = pieces.levels(c, {"body_V": P, "body_T": T, "head_V": P[:3], "head_T": T[:0]})
    finally:
        pieces.head_rules = was
    H, (x0, z0, cell) = got["level0_H"], got["level0_at"]
    at = lambda px, py: H[int((z0 - (1500 - py) / 1000) / cell), int(((px - 500) / 1000 - x0) / cell)]  # noqa: E731
    assert got["level0_side"].tolist() == [1, 1, 0, -1]                 # across is y, away from the picture is -x
    assert abs(at(500, 500) + .3) < .0025 and at(533, 500) < -.3 - .1 * .033 - .0015


def test_a_smudge_goes_and_the_folds_stay():
    import plain
    own = np.array([80., 3, 6])
    L = np.array([[80., 3, 6], [76, 3.5, 6.5], [84, 3, 6], [50, 14, 24]])      # cloth, a fold, a light, a brown smudge
    out = plain.cleaned(L, own)
    assert np.abs(out[:3] - L[:3]).max() < .6
    assert out[3, 0] >= 73 and np.abs(out[3, 1:] - own[1:]).max() <= 1.5


def test_a_hand_keeps_its_knuckles_even_and_its_thumb_whole():
    pytest.importorskip('cv2')
    import measure
    kn = np.array([[840., 759], [820, 771], [813, 774], [788, 776]])
    got = measure.in_a_row(kn)
    assert np.array_equal(got[[0, 1, 3]], kn[[0, 1, 3]]) and abs(got[2, 0] - 803.6) < .1
    mask = np.zeros((100, 200), bool)
    mask[40:60, 10:150] = True
    h = np.zeros((21, 2))
    h[2:5] = [[60, 50], [70, 50], [130, 50]]
    out = measure.whole_thumb(h, mask)
    assert 144 <= out[4, 0] <= 149 and 98 < out[3, 0] < 108                 # out to its end, and bent in the middle
    h[2:5] = [[60, 50], [105, 50], [146, 50]]
    assert np.abs(measure.whole_thumb(h.copy(), mask) - h).max() < 1.5       # a thumb found whole stays


def test_fingers_grow_round_and_not_long():
    pytest.importorskip('numba')
    import pieces
    J = np.zeros((21, 3))
    for f in range(5):
        J[1 + 4 * f:5 + 4 * f] = np.c_[np.full(4, f * .02), np.zeros(4), -np.arange(4) * .02]
    ix = {f'{f}_0{q}_l': 3 * i + q - 1 for i, f in enumerate(pieces.FINGERS) for q in (1, 2, 3)}
    V = np.array([[.028, 0, -.03], [.02, .008, -.03], [.028, 0, -.03]])
    w = np.zeros((3, 15))
    w[:2, ix['index_02_l']] = 1                                               # the third belongs to the palm
    got = pieces.thicker(V, w, ix, 'l', J, 1.5)
    assert np.allclose(got, [[.032, 0, -.03], [.02, .012, -.03], [.028, 0, -.03]])


def test_the_skin_between_two_fingers_moves_evenly():
    pytest.importorskip('numba')
    import pieces
    n = 41
    V = np.c_[np.repeat(np.arange(n), 2) * .002, np.zeros(2 * n), np.tile([0, .002], n)]
    a = np.arange(0, 2 * n - 2, 2)
    T = np.r_[np.c_[a, a + 2, a + 1], np.c_[a + 1, a + 2, a + 3]]
    w = np.zeros((len(V), 15))
    w[:, 1] = np.clip((np.repeat(np.arange(n), 2) - 17) / 6, 0, 1)
    grown = V + np.c_[np.zeros(len(V)), .004 * (w[:, 1] > .5), np.zeros(len(V))]
    got = pieces.web(V, grown, T, w)
    step = lambda Q: np.abs(np.diff(Q[::2, 1])).max()  # noqa: E731
    assert step(got) < .4 * step(grown)
    assert np.allclose(got[[0, -1]], grown[[0, -1]])


def test_shaded_fingertips_belong_to_the_drawn_hand():
    pytest.importorskip('numba')
    import paint
    arm, bare = np.zeros((120, 60), np.uint8), np.zeros((120, 60), np.uint8)
    arm[10:50, 20:30] = 1
    bare[10:70, 20:30] = 1                                                     # its tip, in shadow
    bare[60:70, 45:55] = 1                                                     # something else bare
    got = paint.whole_hand(arm, bare, 30)
    assert got[10:70, 20:30].all() and got.sum() == 600
    assert paint.whole_hand(arm, bare, 10)[61:].sum() == 0


def test_a_button_is_known_by_the_nearest_drawn_one():
    pytest.importorskip('numba')
    import paint
    row = [np.array([0, 0, z]) for z in (1.22, 1.16, 1.11)]
    assert [paint.which(np.array([.01, 0, z]), row, .08) for z in (1.21, 1.165, 1.10)] == [0, 1, 2]
    assert paint.which(np.array([.3, 0, 1.2]), row, .08) is None and paint.which(row[0], [], .08) is None


def test_smoothing_eases_lumps_inside_its_outline_only():
    pytest.importorskip('numba')
    pytest.importorskip('cv2')
    import types

    import pieces
    n = 60
    x, z = np.meshgrid(np.arange(n), np.arange(n), indexing='ij')
    P = np.c_[x.ravel() / 100, .004 * (np.indices((n, n)).sum(0).ravel() % 4 < 2), z.ravel() / 100]
    a = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    T = np.r_[np.c_[a, a + n, a + 1], np.c_[a + 1, a + n, a + n + 1]]
    area = [{'points': [[0, 0], [300, 0], [300, 590], [0, 590]], 'rounds': 40}]
    c = types.SimpleNamespace(S=1000., cx=0., floor=590., opt=lambda name, other: area)
    Q = pieces.smoothed(c, P, T)
    left, right = (P[:, 0] > .05) & (P[:, 0] < .25) & (P[:, 2] > .05) & (P[:, 2] < .5), P[:, 0] > .31
    assert np.ptp(Q[left, 1]) < .3 * np.ptp(P[left, 1]) and np.array_equal(Q[right], P[right])
    area[0]['points'] = [[2000, 0], [2100, 0], [2100, 90]]
    with pytest.raises(SystemExit, match='SMOOTH'):
        pieces.smoothed(c, P, T)


def test_a_long_coat_is_not_torn_at_the_hips():
    pytest.importorskip('numba')
    from common import trunk_ends
    out = trunk_ends(np.linspace(.3, .6, 301), .19, .27)
    assert out[0] == .27 and out[-1] == .19 and np.abs(np.diff(out)).max() < .001
    assert (trunk_ends(np.array([.3, .6]), .19, .1) == .19).all()


def test_a_dark_coat_below_dark_hair_is_not_hair():
    pytest.importorskip('numba')
    import paint
    k, worn = np.array([1, 2, 2, 1, 0], np.uint8), np.array([1, 1, 0, 0, 1], np.uint8)
    assert paint.not_worn(k, worn, True).tolist() == [0, 0, 2, 1, 0]
    assert paint.not_worn(k, worn, False).tolist() == [0, 2, 2, 1, 0]


def test_a_picture_has_no_say_where_skip_outlines_it():
    pytest.importorskip('numba')
    import paint
    c = SimpleNamespace(opt=lambda name, default: [{'in': 'front', 'points': [[10, 10], [20, 10], [20, 20], [10, 20]]}])
    front, left = np.ones((80, 80), np.uint8), np.ones((80, 80), np.uint8)
    paint.no_say(c, 'front', front, 2)
    paint.no_say(c, 'left', left, 2)
    assert not front[22:39, 22:39].any() and front[:18].all() and front[44:].all()
    assert left.all()


def test_a_hairline_ends_in_tips_and_is_solid_at_its_roots():
    import hairline
    root = np.zeros((400, 600), bool)
    root[60:220, 60:540] = True
    own = np.full((400, 600, 3), .1, np.float32)
    colour, cover = hairline.strands(root, [0, 1], 20, own)
    assert cover[110:160, 100:500].min() > .9                           # no skin shows between the roots
    full = [(cover[y, 60:540] > .5).mean() for y in (225, 265, 305, 380)]
    assert full[0] > full[1] > full[2] > full[3] == 0                   # below the outline ever fewer tips, and not far
    im = np.zeros((90, 90, 3), np.float32) + np.linspace(.4, .6, 90, dtype=np.float32)[None, :, None]
    known = np.ones((90, 90), bool)
    known[30:60, 30:60] = False
    assert np.abs(hairline.filled(np.where(known[..., None], im, 0), known) - im).max() < .05


def test_a_sliver_sewn_upside_down_is_turned_over():
    from sewing import loops, turned
    x, y = np.meshgrid(np.arange(6.), np.arange(6.), indexing='ij')
    V = np.c_[x.ravel(), y.ravel(), 0 * x.ravel()]
    i = (np.arange(5)[:, None] * 6 + np.arange(5)).ravel()
    T = np.concatenate([np.c_[i, i + 6, i + 1], np.c_[i + 1, i + 6, i + 7]])
    a, b = 14, 21                                                # a corner pushed a hair over the long edge across from it
    V[a] = (V[20] + V[15]) / 2 + [.02, .02, 0]
    up = lambda T: np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])[:, 2]  # noqa: E731
    assert (up(T) < 0).sum() == 1
    U, n = turned(V, T, np.arange(len(T)))
    assert n == 1 and (up(U) > 0).all() and len(U) == len(T) and b in U
    assert sorted(map(len, loops(U))) == sorted(map(len, loops(T)))


def test_a_point_that_folds_the_skin_goes_back_among_its_neighbours():
    from sewing import ironed
    x, y = np.meshgrid(np.arange(7.), np.arange(7.), indexing='ij')
    V = np.c_[x.ravel(), y.ravel(), 0 * x.ravel()]
    i = (np.arange(6)[:, None] * 7 + np.arange(6)).ravel()
    T = np.concatenate([np.c_[i, i + 7, i + 1], np.c_[i + 1, i + 7, i + 8]])
    flat = V.copy()
    V[24] += [1.6, 0, .05]                                       # one point pulled over the next ones
    up = lambda P: np.cross(P[T[:, 1]] - P[T[:, 0]], P[T[:, 2]] - P[T[:, 0]])[:, 2]  # noqa: E731
    assert (up(V) < 0).any()
    P, n = ironed(V, T, np.arange(len(T)))
    assert n and (up(P) > 0).all()
    rim = (flat[:, :2] % 6 == 0).any(1)
    assert np.allclose(P[rim], flat[rim])
    P, n = ironed(V, T, np.flatnonzero(~(T == 24).any(1)))      # a fold in the talking face itself is not this step's to change
    assert n == 0 and np.allclose(P, V)


def test_carried_paint_is_looked_up_straight_from_the_front():
    import carry
    x, z = (g.ravel() for g in np.meshgrid(np.linspace(0, .04, 41), np.linspace(0, .04, 41)))
    k = np.arange(1640)
    k = k[k % 41 < 40]
    old = carry.Old.__new__(carry.Old)
    old.V = np.c_[x, .002 * np.sin(x * 900), z]                            # ridged skin
    old.T = np.r_[np.c_[k, k + 1, k + 42], np.c_[k, k + 42, k + 41]]
    view = SimpleNamespace(image=np.zeros((400, 400, 3)), pixels=lambda P: np.c_[P[:, 0], .04 - P[:, 2]] * 10000. + .5)
    new = np.array([[.0102, .0, .02], [.0251, .001, .02], [.03, -.02, .02], [.02, .0, .03]])
    face = np.array([[0, -1., 0], [0, -1, 0], [0, -1, 0], [1, 0, 0]])
    out = old.ahead(new, face, view)
    assert np.abs(out[:, [0, 2]] - new[:, [0, 2]]).max() == 0              # a drawn line stays where it is seen
    assert np.abs(out[:2, 1] - .002 * np.sin(new[:2, 0] * 900)).max() < 2e-4
    assert np.abs(out[2:] - new[2:]).max() == 0                            # far off, or turned away: nothing moves


def test_a_piece_of_skin_of_its_own_outlives_the_cut_for_the_face():
    import face

    def sheet(w, h, first):
        i = (np.arange(h - 1)[:, None] * w + np.arange(w - 1)).ravel() + first
        return np.r_[np.c_[i, i + 1, i + w + 1], np.c_[i, i + w + 1, i + w]]
    T = np.r_[sheet(60, 40, 0), sheet(10, 10, 2400)]                       # the head, and a strip under the collar
    over = np.zeros(2500, bool)
    over[50:2400:60] = True                                # the cut leaves a crumb nine points wide
    kept = np.unique(face.crumbs_out(T, over, 2500))
    assert (kept >= 2400).sum() == 100
    assert (kept[kept < 2400] % 60).max() == 49
