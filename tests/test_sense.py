"""The sensible pass: what in the drawings or in the finished paint cannot be right."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts" / "drawn_character")]

for needed in ("cv2", "numba", "scipy"):
    pytest.importorskip(needed)

import build  # noqa: E402
import cv2  # noqa: E402
import sense  # noqa: E402
import sense_drawings  # noqa: E402


def cloth():
    """A dark coat in Lab with a seam both the paint and the drawing have; all of it one garment, on one island with a rim."""
    ok = np.zeros((200, 300), bool)
    ok[10:190, 10:290] = True
    drawn = np.full((200, 300, 3), (20, 4, -5), np.float32)
    drawn[:, 60:63] = (55, 30, 40)
    return ok, drawn


def test_a_line_that_no_drawing_shows_is_found_and_a_drawn_seam_is_not():
    ok, drawn = cloth()
    now, seen = drawn.copy(), np.ones(ok.shape, np.float32)
    now[90:110, 200:240] = (5, 0, 0)                        # a dark hand on the coat
    odd, _ = sense.made_up(ok, now, drawn, seen, np.zeros(ok.shape))
    assert odd[85:115, 195:245].sum() > 60
    assert not odd[:, 40:80].any() and not odd[:20].any()
    seen[:, 40:80] = 0                                      # were the seam where no drawing looks, it would be made up too
    assert sense.made_up(ok, now, drawn, seen, np.zeros(ok.shape))[0][:, 50:73].any()


def test_where_one_garment_meets_another_a_line_is_no_news():
    ok, drawn = cloth()
    now, kind = drawn.copy(), np.zeros(ok.shape)
    now[:, 150:], kind[:, 150:] = (80, 6, 9), 1
    odd, _ = sense.made_up(ok, now, drawn, np.zeros(ok.shape, np.float32), kind)
    assert not odd[:, 140:160].any()


def test_points_close_together_are_one_spot_and_the_strongest_comes_first():
    a = np.c_[np.linspace(0, .05, 20), np.zeros((20, 2))]
    which = sense.groups(np.vstack([a, a + [0, 0, 1]]), np.r_[np.ones(20), np.full(20, 5.)])
    assert set(which[:20]) == {1} and set(which[20:]) == {0}


def test_what_stands_behind_a_wall_all_round_is_hidden():
    V, T = [], []
    for z, r in ((0, 1.), (1, 1.)):                         # a pipe open at both ends, and a point deep in it
        V += [(r * np.cos(a), r * np.sin(a), z * 6 - 3) for a in np.linspace(0, 2 * np.pi, 24, endpoint=False)]
    for i in range(24):
        T += [(i, (i + 1) % 24, i + 24), ((i + 1) % 24, (i + 1) % 24 + 24, i + 24)]
    P, N = np.array([[.2, 0, 0], [1.001, 0, 0]]), np.array([[1., 0, 0], [1., 0, 0]])
    assert sense.in_sight(np.array(V), np.array(T, np.int32), P, N, scale=60).tolist() == [False, True]


def test_the_drawings_are_compared_with_the_artists_front():
    navy, white = np.array([20., 4, -5]), np.array([80., 6, 9])
    front = {1: (.2, .60, navy, .3), 2: (.1, .3, white, .1), 3: (.5, .52, navy, .01)}
    seen = {'front': front, 'left': {1: (.2, .67, navy, .3), 2: (.1, .3, np.array([60., 40, 30]), .1), 3: (.9, .95, navy, .01)}, 'back': {1: (.21, .59, navy, .4)}}
    got = sense_drawings.differences(seen, ['coat', 'shirt', 'buckles'], [True, True, False])
    say = [(q['picture'], q['garment'], q['what']) for q in got]
    assert len(say) == 3
    assert ('left', 'coat', 'lower end 7% of the body height lower than on the front picture') in say
    assert ('left', 'shirt', 'has another colour than on the front picture') in say
    assert any(v == 'back' and g == 'shirt' and 'forgotten' in w for v, g, w in say)


def test_an_end_is_measured_on_the_figure_and_not_on_the_paper():
    im = np.full((400, 200, 3), 230, np.uint8)
    im[50:350, 60:140] = (40, 40, 80)
    k = np.zeros((400, 200), np.uint8)
    k[50:200, 60:140] = 1
    got = sense_drawings.garments(*sense_drawings.level(im, k), 1)
    assert got[1][0] == pytest.approx(0, abs=.03) and got[1][1] == pytest.approx(.5, abs=.03) and got[1][3] == pytest.approx(.5, abs=.03)


def test_the_build_looks_before_the_scan_before_the_paint_and_at_the_end(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "find_blender", lambda: "blender")
    f = tmp_path / "character.json"
    f.write_text(json.dumps({"materials": {"the coat": "canvas"}}))
    ran = {s: [" ".join(c) for c in build.commands(s, f, None)] for s in ("views", "reduce", "sense")}
    assert "make_views.py" in ran["views"][0] and "sense_drawings.py" in ran["views"][1]
    assert "sense.py" in ran["reduce"][-1] and ran["reduce"][-1].endswith("--lines")
    assert len(ran["sense"]) == 1 and "--lines" not in ran["sense"][0]
    assert build.STEPS.index("mend") < build.STEPS.index("sense") < build.STEPS.index("sheet")
    f.write_text("{}")
    assert build.commands("sense", f, None) == []


def test_a_picture_is_read_out_of_a_finished_model(tmp_path):
    import struct
    im = np.zeros((8, 8, 3), np.uint8) + np.uint8(120)
    data = cv2.imencode('.png', im)[1].tobytes()
    head = json.dumps({"images": [{"name": "Outfit_C", "bufferView": 0}], "bufferViews": [{"byteLength": len(data)}]}).encode()
    head += b' ' * (-len(head) % 4)
    f = tmp_path / "m.glb"
    f.write_bytes(struct.pack('<4sII', b'glTF', 2, 28 + len(head) + len(data)) + struct.pack('<I4s', len(head), b'JSON') + head + struct.pack('<I4s', len(data), b'BIN\0') + data)
    assert (sense.inside(f, "Outfit_C") == 120).all()


def test_a_spot_inside_one_leg_gets_an_entry_that_leaves_the_other_leg_alone(tmp_path):
    import materials
    from reference_asset_compiler import view_projection as vp

    class View:
        def __init__(self, name):
            self.x, _, self.to = (np.array(q, float) for q in vp.VIEW_AXES[name])
            self.k = 2 if name == 'front' else 1            # the front is sharpened, the others are as drawn
            self.image = np.zeros((400 * self.k, 200 * self.k, 3))

        def pixels(self, P):
            return self.k * np.stack([100 + 200 * (P @ self.x), 390 - 200 * P[:, 2]], 1)

        def depth(self, P):
            return P @ self.to

    (tmp_path / 'body').mkdir()
    for n in ('front', 'right'):
        cv2.imwrite(str(tmp_path / f'body/map-{n}.png'), np.zeros((400, 200), np.uint8))
    class Painter:
        body = {n: View(n) for n in ('front', 'right')}

        class c:
            f = staticmethod(lambda q: str(tmp_path / q))
    a = np.linspace(0, 2 * np.pi, 60, endpoint=False)
    round_ = np.c_[np.cos(a), np.sin(a)]
    P, N = [], []
    for middle in (-.12, .12):                              # two legs
        for z in np.linspace(0, .8, 81):
            P.append(np.c_[middle + .06 * round_[:, 0], .06 * round_[:, 1], np.full(60, z)])
            N.append(np.c_[round_, np.zeros(60)])
    P, N = np.vstack(P), np.vstack(N)
    facing = N @ -np.array(vp.VIEW_AXES['right'][2], float)
    far = P[:, 0] * -np.array(vp.VIEW_AXES['right'][2], float)[0] < 0                      # the leg behind the other on that picture
    spot = far & (facing > .8) & (P[:, 2] > .3) & (P[:, 2] < .5)
    g = sense.entry(Painter.body, P[spot], N[spot].mean(0), 'boots', 200)
    assert g['in'] == 'right' and g['what'] == 'boots' and g['behind'] and g['inside']['in'] == 'front'
    got = materials.outline(Painter, g, P, N, np.zeros(len(P), bool))[0]
    assert set(np.flatnonzero(spot)) <= set(got) and far[got].all()
    assert (np.abs(P[got, 2] - .4) < .14).all()
