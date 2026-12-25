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
                 "face", "face_marks", "faces", "render_faces", "sewing", "export_scan", "sharpen"):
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
    im[:150] = 190
    v = np.array([[270, 100], [330, 100], [330, 190], [300, 250], [270, 190]])       # the point is at z = 1.30
    cv2.fillPoly(im, [v], (150, 100, 70))
    im = np.clip(im + np.random.default_rng(0).normal(0, 3, im.shape), 0, 255).astype(np.uint8)
    code = np.ones(im.shape[:2], np.uint8)
    cv2.fillPoly(code, [v - [0, 14]], 0)                                              # the coded picture stops short
    assert label.neckline(c, im, code if coded else None) is not None
    P = np.array([[0, 0, 1.33], [0, 0, 1.28], [.05, 0, 1.33], [0, 0, 1.6]])
    far, trust = at_neckline(c, P)
    assert far[0] > 0 > far[1] and far[2] < 0 and trust[:3].min() > .9 and trust[3] == 0
    if coded:
        assert code[240, 300] == 0 and code[300, 300] == 1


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
    assert build.recipe(f)['teeth_look'] == {'roughness': .7, 'specular': .15}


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
