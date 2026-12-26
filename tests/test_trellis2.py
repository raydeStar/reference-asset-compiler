"""TRELLIS.2 as a choice of generator: the shell-to-solid step, the drafts and what is refused before anything heavy starts."""
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
WHERE = ROOT / 'workflows/geometry/trellis2'
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'scripts'), str(ROOT / 'scripts/drawn_character')]
from reference_asset_compiler import trellis2


def load(path):
    spec = importlib.util.spec_from_file_location('t2_' + path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---- the solid

@pytest.fixture(scope='module')
def solid():
    pytest.importorskip('torch')
    return load(WHERE / 'solid.py')


def ball(hole):
    """The distance to a hollow ball of radius .4 with a round hole of that angle in its top."""
    import torch
    s, c = .4 * np.sin(hole), .4 * np.cos(hole)

    def f(p):
        r, flat = p.norm(dim=1), p[:, :2].norm(dim=1)
        rim = torch.hypot(flat - s, p[:, 2] - c)
        return torch.where(torch.atan2(flat, p[:, 2]) < hole, rim, (r - .4).abs())
    return f


def open_edges(T):
    import torch
    e = torch.cat([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]).sort(1)[0]
    return int((torch.unique(e, dim=0, return_counts=True)[1] % 2).sum())


@pytest.mark.parametrize('hole', [0, .16])
def test_a_shell_becomes_a_solid_and_a_small_hole_is_closed(solid, hole):
    P, T, done = solid.solid(ball(hole), [-.4] * 3, [.4] * 3, 72, 'cpu')
    assert open_edges(T) == 0
    whole = 4 / 3 * np.pi * (.4 + (solid.EPS - solid.BACK) * done['cell']) ** 3
    assert done['volume_cells'] * done['cell'] ** 3 == pytest.approx(whole, rel=.02)     # facing out, and full
    assert (done['patched_vertices'] > 0) == bool(hole)
    if not hole:
        assert float((P.norm(dim=1) - .4).std()) < .03 * done['cell']                    # even: no ripples
    if hole:                                            # the cap over the hole lies flat across it: no dent, no bump
        top = P[(P[:, :2].norm(dim=1) < .02) & (P[:, 2] > 0), 2]
        assert len(top) and .36 < float(top.min()) and float(top.max()) < .42


def test_a_gap_between_two_solids_stays_open(solid):
    """Legs: a slot narrower than the holes that get closed is still a slot, for nothing is hidden behind it."""
    import torch

    def two(p):
        q = p.clone()
        q[:, 0] = q[:, 0].abs() - .1
        box = q.abs() - torch.tensor([.08, .1, .4])
        return (box.clamp_min(0).norm(dim=1) + box.max(1)[0].clamp_max(0)).abs()
    P, T, done = solid.solid(two, [-.18, -.1, -.4], [.18, .1, .4], 100, 'cpu')
    assert not ((P[:, 0].abs() < .004) & (P[:, 2].abs() < .35)).any()


def test_two_torn_legs_are_filled_but_not_the_gap_between_them(solid):
    """What went wrong on the first goblin: the filling came out through a hole and webbed his legs together."""
    import torch
    R, L, at = .12, .36, .15

    def legs(p):
        q = p.clone()
        q[:, 0] = q[:, 0].abs() - at                    # two hollow posts side by side, each torn on the side facing the other
        flat = q[:, :2].norm(dim=1)
        side = torch.hypot(flat - R, (q[:, 2].abs() - L).clamp_min(0))
        lid = torch.hypot((flat - R).clamp_min(0), q[:, 2].abs() - L)
        hole = torch.hypot(q[:, 1], q[:, 2])
        near = (q[:, 0] < 0) & (hole < .022)
        rim = torch.hypot(hole - .022, q[:, 0] + R)
        return torch.minimum(torch.where(near, rim, side), lid)
    P, T, done = solid.solid(legs, [-at - R, -R, -L], [at + R, R, L], 96, 'cpu')
    assert done['closed_off_cells'] > 0 and open_edges(T) == 0
    more = (solid.EPS - solid.BACK) * done['cell']
    full = 2 * np.pi * (R + more) ** 2 * 2 * (L + more)
    assert done['volume_cells'] * done['cell'] ** 3 == pytest.approx(full, rel=.04)
    assert not (P[:, 0].abs() < .01).any()


def test_a_shell_torn_wide_open_is_reported_as_thin(solid):
    done = solid.solid(ball(.9), [-.4] * 3, [.4] * 3, 56, 'cpu')[2]
    assert done['thickness_cells'] < 4


# ---- the runner

def test_the_parts_for_research_only_cannot_be_loaded(monkeypatch):
    run = load(WHERE / 'run_trellis2.py')
    monkeypatch.setattr(sys, 'meta_path', list(sys.meta_path))
    for n in ('cumesh.bvh', 'o_voxel.postprocess'):
        monkeypatch.setitem(sys.modules, n, None)
    run.block()
    for n in ('nvdiffrast', 'nvdiffrast.torch', 'cubvh', 'cumesh._cubvh'):
        with pytest.raises(ImportError, match='research'):
            sys.meta_path[0].find_spec(n)
    assert sys.meta_path[0].find_spec('cumesh') is None
    with pytest.raises(RuntimeError, match='research'):
        sys.modules['o_voxel.postprocess'].to_glb()


def test_a_bad_request_is_refused_in_words(tmp_path):
    check = load(WHERE / 'run_trellis2.py').check
    pic = tmp_path / 'a.png'
    pic.write_bytes(b'x')
    good = {'picture': str(pic), 'seed': 1, 'kind': 'draft', 'output': str(tmp_path / 'new')}
    assert check({'jobs': [good]}) == [good]
    for bad, why in (({}, 'no jobs'), ({'jobs': [{**good, 'kind': 'fast'}]}, 'draft, shape or painted'),
                     ({'jobs': [{**good, 'picture': str(tmp_path / 'b.png')}]}, 'no such picture'),
                     ({'jobs': [{**good, 'output': str(tmp_path)}]}, 'never overwritten')):
        with pytest.raises(SystemExit, match=why):
            check(bad)


def test_the_catalog_pins_the_runner_and_the_solid():
    import hashlib
    entry = next(w for w in json.loads((ROOT / 'workflows/catalog.json').read_text(encoding='utf-8'))['workflows'] if w['id'] == 'trellis2_geometry_runner')
    for key, name in (('sha256', 'run_trellis2.py'), ('solid_sha256', 'solid.py')):
        assert entry[key] == hashlib.sha256((WHERE / name).read_bytes().replace(b'\r\n', b'\n')).hexdigest().upper()


# ---- starting it

def test_the_command_goes_into_linux_and_names_no_one(monkeypatch):
    for k in ('ROOT', 'PYTHON', 'EXPORTER'):
        monkeypatch.delenv('RAC_TRELLIS2_' + k, raising=False)
    c = trellis2.command(Path("C:/a b/it's.json"), on_windows=True)
    assert c[0] == 'wsl.exe' and '"$HOME/ai/TRELLIS.2"' in c[-1] and "'/mnt/c/a b/it'\\''s.json'" in c[-1] and '/home/' not in c[-1]
    monkeypatch.setenv('RAC_TRELLIS2_ROOT', '/opt/t2')
    c = trellis2.command(Path('/x/r.json'), on_windows=False)
    assert c[0] == 'bash' and "cd '/opt/t2'" in c[-1]


def test_a_failed_job_says_why(tmp_path, monkeypatch):
    out = tmp_path / 'one'

    def fake(command, **k):
        out.mkdir()
        (out / 'generation.json').write_text(json.dumps({'ok': False, 'error': 'torn'}))
        return 1
    monkeypatch.setattr(trellis2.subprocess, 'call', fake)
    with pytest.raises(SystemExit, match='shape 6: torn'):
        trellis2.run([{'picture': 'p.png', 'seed': 6, 'kind': 'shape', 'output': str(out)}], tmp_path / 'run')


# ---- the drafts and the build

cv2 = pytest.importorskip('cv2')
pytest.importorskip('numba')
import build  # noqa: E402
import drafts  # noqa: E402
import scan  # noqa: E402


def test_the_build_drafts_only_for_trellis(tmp_path):
    p = tmp_path / 'character.json'
    p.write_text('{}')
    assert build.commands('drafts', p, None) == []
    p.write_text('{"generator": "trellis2"}')
    assert build.commands('drafts', p, None)[0][-2].endswith('drafts.py')
    p.write_text('{"generator": "trelis"}')
    with pytest.raises(SystemExit, match='not trellis2 or hunyuan'):
        build.trellis(p)


def test_numbers_to_draft():
    assert drafts.seeds({}, 'body') == list(range(1, 11))
    assert drafts.seeds({'drafts': 3, 'pick': {'head': 8}}, 'head') == [1, 2, 3, 8]
    for bad in ({'drafts': 0}, {'drafts': '10'}, {'pick': {'body': 'three'}}):
        with pytest.raises(SystemExit):
            drafts.seeds(bad, 'body')


def test_the_cutout_keeps_the_figure_and_drops_the_backdrop(tmp_path):
    from PIL import Image
    a = np.full((200, 160, 3), 236, np.uint8)
    a[40:180, 50:110] = (90, 140, 60)
    Image.fromarray(a).save(tmp_path / 'a.png')
    drafts.cutout(tmp_path / 'a.png', tmp_path / 'b.png')
    b = np.asarray(Image.open(tmp_path / 'b.png'))
    assert b[100, 80, 3] == 255 and b[10, 10, 3] == 0
    assert (b[..., :3][b[..., 3] > 0] == (90, 140, 60)).all()           # no light rim


def box(lo, hi):
    x = np.array([[i, j, k] for i in (0, 1) for j in (0, 1) for k in (0, 1)], float) * (np.array(hi) - lo) + lo
    t = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    return x, np.array(t, np.int32)


def test_the_draft_like_the_pictures_ranks_first(tmp_path):
    from PIL import Image
    pics = {}
    for v, wide in (('front', 60), ('left', 30), ('back', 60)):
        a = np.full((240, 200, 3), 240, np.uint8)
        a[20:220, 100 - wide:100 + wide] = 90
        pics[v] = str(tmp_path / f'{v}.png')
        Image.fromarray(a).save(pics[v])
    for s, (w, d) in enumerate(((.6, .3), (.6, .6)), 1):                # the pictures' own shape, and one twice as deep
        (tmp_path / str(s)).mkdir()
        V, T = box((-w, -d, 0), (w, d, 2))
        np.savez(tmp_path / str(s) / 'draft.npz', V=V, T=T)
    (a, look, whole), (b, _, _) = (drafts.judge(tmp_path, pics, s) for s in (1, 2))
    assert whole == 2 and min(a) > .95 and b[1] < .6 and look.shape == (420, 1260, 3)
    drafts.sheet('body', pics, {1: (a, look, 2), 2: (b, look, 1)}, 1, tmp_path / 'sheet.jpg')
    assert cv2.imread(str(tmp_path / 'sheet.jpg')).shape[1] > 2500


def test_a_torn_draft_gives_way_to_the_next(tmp_path, monkeypatch):
    for part in ('body', 'head'):
        (tmp_path / f'scan/{part}/drafts').mkdir(parents=True)
        (tmp_path / f'scan/{part}/drafts/ranking.json').write_text('{"order": [4, 2, 7, 1]}')
    tried = []

    def fake(jobs, folder):
        for j in jobs:
            out = Path(j['output'])
            out.mkdir(parents=True)
            tried.append((out.name.split('-')[0], j['seed']))
            if tried[-1] != ('head', 4):
                np.savez(out / 'shape.npz', V=np.full((1, 3), j['seed']), T=np.zeros((1, 3), int))
        if ('head', 4) == tried[-1]:
            raise SystemExit('shape 4: torn')
    monkeypatch.setattr(trellis2, 'run', fake)
    monkeypatch.setattr(drafts, 'cutout', lambda a, b: None)
    scan.trellis({}, tmp_path, ['body', 'head'])
    assert tried == [('body', 4), ('head', 4), ('head', 2)]
    assert np.load(tmp_path / 'head/raw.npz')['V'][0, 0] == 2
    monkeypatch.setattr(trellis2, 'run', lambda jobs, folder: (_ for _ in ()).throw(SystemExit('not set up')))
    with pytest.raises(SystemExit, match='no scan of the body'):        # never got as far as trying: no second go
        scan.trellis({'pick': {'body': 9}}, tmp_path, ['body'])


def hand(missing=False):
    """A palm on a forearm with four fingers and a thumb, as a mask, with its wrist, its elbow and its thumb's tip."""
    m = np.zeros((420, 400), np.uint8)
    wrist, elbow = np.array([200., 170.]), np.array([200., 40.])
    cv2.line(m, (200, 0), (200, 180), 1, 44)
    cv2.circle(m, (200, 220), 48, 1, -1)
    for i, (x, y) in enumerate(((168, 340), (192, 356), (218, 352), (243, 330))):
        if not (missing and i == 1):
            cv2.line(m, (176 + 16 * i, 250), (x, y), 1, 13)
    cv2.line(m, (225, 215), (290, 250), 1, 18)
    return m.astype(bool), wrist, elbow, np.array([295., 253.])


def test_a_hand_with_a_finger_missing_is_not_read_as_whole():
    import measure
    m, wrist, elbow, thumb = hand()
    points = {'body': {'l_wrist': wrist, 'l_elbow': elbow, 'r_wrist': wrist, 'r_elbow': elbow}, 'hands': {}}
    both = measure.scan_hands(m, points)
    assert both['l'] is not None and np.linalg.norm(both['l'][4] - thumb) < 12
    assert measure.scan_hands(hand(missing=True)[0], points)['l'] is None


def test_the_drawing_says_which_end_is_the_thumb():
    import measure
    m, wrist, elbow, thumb = hand()
    known = measure.spread(m, wrist, elbow, thumb)
    turned = measure.spread(m, wrist, elbow, np.array([166., 346.]))     # told the other end: it believes the drawing
    assert np.linalg.norm(known[4] - thumb) < 12 and np.linalg.norm(turned[4] - [168, 344]) < 14


def test_joints_found_wrong_on_the_scan_do_not_pose_it():
    import fit_scans
    g = np.stack(np.meshgrid(np.linspace(-.3, .3, 13), np.linspace(0, 1, 21), indexing='ij'), -1).reshape(-1, 2)
    t = [q for i in range(12) for j in range(20) for a in [i * 21 + j] for q in ([a, a + 21, a + 22], [a, a + 22, a + 1])]
    to_px = lambda q: np.c_[200 + q[:, 0] * 300, 350 - q[:, 1] * 300]  # noqa: E731
    art = fit_scans.fill(to_px(g), np.array(t), (400, 400))
    dst = np.array([[-.2, .1], [.2, .1], [-.2, .5], [.2, .5], [-.2, .9], [.2, .9]])
    close = dst + .01
    assert np.allclose(fit_scans.trusted(g + .01, np.array(t), close, dst, art, to_px, .06), close)
    lost = dst.copy()
    lost[3] += [-.5, .3]                                 # an arm seen where there is none
    used = fit_scans.trusted(g, np.array(t), lost, dst, art, to_px, .06)
    assert np.allclose(used[3], dst[3])


def test_ridges_are_noticed_and_an_even_bend_is_not():
    import fit_scans
    g = np.stack(np.meshgrid(np.linspace(0, 1, 41), np.linspace(0, 1, 41), indexing='ij'), -1).reshape(-1, 2)
    T = np.array([q for i in range(40) for j in range(40) for a in [i * 41 + j] for q in ([a, a + 41, a + 42], [a, a + 42, a + 1])])
    even = g + np.c_[.2 * g[:, 1], np.zeros(len(g))]
    ridge = g + np.c_[.3 * np.exp(-((g[:, 1] - .5) / .04) ** 2) * g[:, 0], np.zeros(len(g))]
    assert fit_scans.stretched(g, even, T) == 0 and fit_scans.stretched(g, ridge, T) > .02


def test_the_shared_out_outline_is_the_same_picture(monkeypatch):
    import fit_scans
    from joblib.externals.loky import get_reusable_executor
    get_reusable_executor().shutdown(wait=True)          # fresh helpers, that look for modules like this:
    monkeypatch.syspath_prepend(str(ROOT / 'scripts/blender'))      # it has a measure.py too, which only Blender can load
    r = np.random.default_rng(1)
    p = (r.random((21000, 1, 2)) * 300 + r.normal(size=(21000, 3, 2)) * 2).reshape(-1, 2)
    T = np.arange(63000).reshape(-1, 3)
    assert (fit_scans.fill(p, T, (300, 300)) == fit_scans.some(np.round(p * 16).astype(np.int32)[T], (300, 300))).all()


def test_the_build_says_at_once_when_trellis_is_missing(tmp_path, monkeypatch, capsys):
    p = tmp_path / 'character.json'
    p.write_text('{"generator": "trellis2"}')
    monkeypatch.setattr(trellis2, 'ready', lambda: False)
    monkeypatch.setattr(sys, 'argv', ['build.py', str(p)])
    with pytest.raises(SystemExit, match='is not set up here'):
        build.main()
    assert not (tmp_path / 'scratch').exists()


def test_painted_features_go_where_they_are_drawn(tmp_path):
    """A plate with a painted face that sits too low: the face moves up, the plate's outline stays."""
    import cv2
    import fit_scans
    from reference_asset_compiler import view_projection as vp

    def picture(low):
        img = np.full((1024, 1024, 3), 245, np.uint8)
        cv2.circle(img, (512, 512), 380, (120, 170, 60), -1)
        for x in (400, 620):
            cv2.circle(img, (x, 430 + low), 55, (250, 250, 250), -1)
            cv2.circle(img, (x + 8, 430 + low), 24, (90, 50, 10), -1)
        cv2.ellipse(img, (512, 620 + low), (130, 60), 0, 0, 180, (60, 40, 20), 10)
        return cv2.GaussianBlur(img, (0, 0), 1.5)

    class C:
        r = .12

        def head_view(self, img):
            return vp.View('front', img, 2000., np.eye(2), np.array([512., 512.]))

        def head_metres(self, px):
            px = np.asarray(px, float)
            return np.c_[(px[:, 0] - 512) / 2000, (512 - px[:, 1]) / 2000]

        def f(self, name):
            (tmp_path / name).parent.mkdir(exist_ok=True)
            return str(tmp_path / name)
    n = 401
    x, z = np.meshgrid(np.linspace(-.19, .19, n), np.linspace(-.19, .19, n), indexing='ij')
    P = np.c_[x.ravel(), np.zeros(n * n), z.ravel()]
    q = np.arange(n * n).reshape(n, n)
    T = np.concatenate([np.c_[q[:-1, :-1].ravel(), q[1:, :-1].ravel(), q[1:, 1:].ravel()], np.c_[q[:-1, :-1].ravel(), q[1:, 1:].ravel(), q[:-1, 1:].ravel()]])
    T = T[(np.hypot(P[T, 0], P[T, 2]) < .19).all(1)]
    px = C().head_view(None).pixels(P)
    low = picture(18)
    colour = low[np.clip(px[:, 1].round().astype(int), 0, 1023), np.clip(px[:, 0].round().astype(int), 0, 1023)]
    Q = fit_scans.by_colour(C(), P, T, colour, picture(0))
    up = 2000 * (Q - P)[:, 2]
    eye = np.hypot(px[:, 0] - 400, px[:, 1] - 448) < 20
    rim = np.abs(np.hypot(px[:, 0] - 512, px[:, 1] - 512) - 378) < 3
    assert abs(up[eye].mean() - 18) < 2 and np.abs(up[rim]).max() < 4


def test_a_face_patch_that_meets_itself_at_the_nape_is_cut_open():
    import face
    n, m = 48, 10                                        # a bare neck as a tube, a face in front of it above
    a = np.linspace(0, 2 * np.pi, n, endpoint=False)
    P = np.array([[.05 * np.sin(t), -.05 * np.cos(t), .01 * k] for k in range(m) for t in a])
    q = lambda k, i: k * n + i % n  # noqa: E731
    T = np.array([t for k in range(m - 1) for i in range(n) for t in ([q(k, i), q(k, i + 1), q(k + 1, i + 1)], [q(k, i), q(k + 1, i + 1), q(k + 1, i)])])
    f = face.Fit.__new__(face.Fit)
    f.P, f.F, f.eyes = P, T, {'r': (np.array([-.03, -.04, .08]), .01), 'l': (np.array([.03, -.04, .08]), .01)}
    f.inset = lambda *names: np.ones(len(P), bool)
    front = P[T][:, :, 1].mean(1) < .01
    ring = front | (P[T][:, :, 2].mean(1) < .04)         # above only the front, below all the way round
    keep = f.closed(ring, .045)
    assert keep[front & (P[T][:, :, 1].mean(1) < -.02)].all() and keep.sum() < ring.sum() and len(f.border)
    whole = f.closed(front, .045)
    assert (whole == front).all()                        # one that closes by itself is not touched
