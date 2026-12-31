"""Painting what no picture saw: what can be checked without a card, Blender or a model."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts" / "drawn_character")]

for needed in ("cv2", "numba", "scipy"):
    pytest.importorskip(needed)

import build  # noqa: E402
import cv2  # noqa: E402
import fill_gaps  # noqa: E402

SPEC = {"id": "CH-01.2", "name": "Porter", "person": "man", "height_m": 1.8,
        "materials": {"the shirt": "linen", "the boots with their soles": "leather", "the buttons": "metal"}}


def test_gaps_are_filled_only_for_a_production_character(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "find_blender", lambda: "blender")
    monkeypatch.setenv("RAC_COMFY_ROOT", str(tmp_path))
    f = tmp_path / "character.json"
    f.write_text(json.dumps(SPEC))
    assert build.commands("gaps", f, None) == []
    f.write_text(json.dumps({**SPEC, "finish": "production"}))
    names = [" ".join(c) for c in build.commands("gaps", f, None)]
    order = [next(i for i, c in enumerate(names) if n in c) for n in ("fill_gaps.py", "--surfaces-only", "export_glb.py")]
    assert order == sorted(order)
    f.write_text(json.dumps({**SPEC, "finish": "perfect"}))
    with pytest.raises(SystemExit, match="perfect"):
        build.commands("gaps", f, None)


def test_redrawing_takes_the_place_of_the_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "find_blender", lambda: "blender")
    monkeypatch.setenv("RAC_COMFY_ROOT", str(tmp_path))
    f = tmp_path / "character.json"
    f.write_text(json.dumps({**SPEC, "finish": "production", "settings": {"redraw": "on"}}))
    names = " ".join(" ".join(c) for step in ("gaps", "mend") for c in build.commands(step, f, None))
    assert "redraw.py" in names and "fill_gaps.py" not in names and names.index("redraw.py") < names.index("--surfaces-only")
    f.write_text(json.dumps({**SPEC, "settings": {"redraw": "yes"}}))
    with pytest.raises(SystemExit, match="yes"):
        build.commands("gaps", f, None)


def test_the_painter_is_told_about_the_clothes_but_not_the_buttons():
    assert "shirt" not in fill_gaps.words(SPEC, "fl")
    text = fill_gaps.words({**SPEC, "settings": {"gaps": ["the shirt", "the boots with their soles"]}}, "left")
    assert "full profile" in text
    assert "The boots with their soles: matte" in text and "The shirt: the same worn" in text
    assert "buttons" not in text
    assert "the clothes" in fill_gaps.words({"person": "woman"}, "fl")


def test_a_stray_label_takes_the_garment_nearest_on_the_body():
    ok = np.ones((20, 40), bool)
    kind = np.zeros((20, 40), int)          # on the sheet a speck lies in the apron (0)
    kind[:, 20:] = 1
    kind[8:10, 5:7] = 2
    P = np.zeros((20, 40, 3))
    P[..., 2] = np.where(kind == 0, 1., 0.)  # on the body it is down by the trousers (1)
    got = fill_gaps.settled(kind[ok], P[ok], ok, 30, set()).reshape(20, 40)
    assert (got[8:10, 5:7] == 1).all() and (got[0, :20] == 0).all()


def figure():
    im = np.full((768, 512, 3), 214, np.uint8)
    cv2.rectangle(im, (150, 100), (360, 700), (60, 90, 130), -1)
    rng = np.random.default_rng(0)
    for x, y in rng.integers((170, 120), (340, 680), (60, 2)):
        cv2.circle(im, (int(x), int(y)), 7, tuple(int(v) for v in rng.integers(30, 160, 3)), -1)
    return im, cv2.inRange(im, (214,) * 3, (214,) * 3) == 0


def test_a_nudged_picture_is_put_back_and_another_picture_is_refused():
    old, on = figure()
    nudged = cv2.warpAffine(old, np.float32([[1, 0, 4], [0, 1, -5]]), (512, 768), borderMode=cv2.BORDER_REPLICATE)
    got, _ = fill_gaps.same_picture(old, nudged, on)
    assert got is not None
    assert np.abs(got.astype(int) - old)[20:-20, 20:-20].mean() < np.abs(nudged.astype(int) - old).mean() / 3
    blue = old.copy()
    blue[on] = blue[on][:, ::-1] + np.uint8(60)
    assert fill_gaps.same_picture(old, blue, on)[0] is None
    assert fill_gaps.same_picture(old, old[::-1].copy(), on)[0] is None


def test_shine_is_measured_against_the_paint_that_was_there():
    old = np.random.default_rng(0).normal(50, 5, 5000)
    assert fill_gaps.shine(old, old) == pytest.approx(1)
    assert fill_gaps.shine(old, 50 + (old - 50) * 2) == pytest.approx(2, abs=.05)


def test_a_second_run_starts_from_the_paint_not_from_its_own_result(tmp_path):
    (tmp_path / "tex").mkdir()
    c, now = SimpleNamespace(work=tmp_path), tmp_path / "tex/Outfit_C.png"
    now.write_bytes(b"painted")
    kept, _, mark, sha = fill_gaps.beginning(c)
    now.write_bytes(b"filled")
    mark.write_text(sha(now))
    assert fill_gaps.beginning(c)[0].read_bytes() == b"painted"
    now.write_bytes(b"painted anew")        # paint.py ran again
    assert fill_gaps.beginning(c)[0].read_bytes() == b"painted anew"


def test_when_every_picture_is_refused_the_build_goes_on_with_the_paint(tmp_path, monkeypatch):
    for d in ("tex", "gaps"):
        (tmp_path / d).mkdir()
    now, sheet = tmp_path / "tex/Outfit_C.png", np.full((8, 8, 3), 90, np.uint8)
    fill_gaps.cv2.imwrite(str(now), sheet)
    c = SimpleNamespace(work=tmp_path, spec={"materials": {"the boots": "leather"}})
    fill_gaps.beginning(c)
    fill_gaps.cv2.imwrite(str(now), sheet + 9)                  # an earlier run's result
    (tmp_path / "gaps/result.sha256").write_text(fill_gaps.hashlib.sha256(now.read_bytes()).hexdigest())
    np.savez(tmp_path / "gaps/survey.npz", names=["the boots"], kind=np.zeros((8, 8)), seen=np.ones((8, 8)))
    monkeypatch.setattr(fill_gaps, "Character", lambda path: c)
    monkeypatch.setattr(fill_gaps, "Model", lambda c: None)
    monkeypatch.setattr(fill_gaps, "Filler", lambda *a: SimpleNamespace(kind=None, s=SimpleNamespace(ok=np.ones((8, 8), bool))))
    monkeypatch.setattr(fill_gaps, "pictures", lambda *a: {})
    monkeypatch.setattr(fill_gaps.sys, "argv", ["fill_gaps.py", "x", "--holding-gpu"])
    fill_gaps.main()                                             # returns: no failure for the build to stop at
    assert (fill_gaps.cv2.imread(str(now)) == 90).all() and not (tmp_path / "gaps/result.sha256").exists()


def test_only_materials_that_gain_are_painted_unless_garments_are_named():
    names = list(SPEC["materials"])
    assert fill_gaps.chosen(SPEC) == ["the boots with their soles"]
    assert fill_gaps.leave_alone(SimpleNamespace(spec=SPEC), names) == {0, 2}
    assert fill_gaps.chosen({**SPEC, "settings": {"gaps": ["the shirt"]}}) == ["the shirt"]
    with pytest.raises(SystemExit, match="the hat"):
        fill_gaps.chosen({**SPEC, "settings": {"gaps": ["the hat"]}})


def test_a_side_view_is_shown_its_own_side(tmp_path):
    (tmp_path / "ref").mkdir()
    c = SimpleNamespace(work=tmp_path)
    assert fill_gaps.reference(c, "right", tmp_path).name == "front.png"
    im = np.zeros((4, 6, 3), np.uint8)
    im[:, 0] = 255
    cv2.imwrite(str(tmp_path / "ref/left.png"), im)
    assert fill_gaps.reference(c, "left", tmp_path).name == "left.png"
    assert (cv2.imread(str(fill_gaps.reference(c, "right", tmp_path)))[:, -1] == 255).all()


def test_a_garment_gets_its_colour_back_and_a_strange_object_is_not_trusted():
    old, on = figure()
    codes = on.astype(np.uint8)
    new = old.copy()
    new[on] = np.clip(new[on].astype(int) + 14, 0, 255)
    new[300:340, 200:240] = 240                 # background where the garment should be
    got, trust = fill_gaps.evened(old, new, codes, np.ones(codes.shape, np.float32))
    far = on.copy()
    far[270:370, 170:270] = False
    assert np.abs(got[far].astype(int) - old[far]).mean() < 5
    assert trust[320, 220] == 0 and trust[600, 250] > .99


def test_an_apron_drawn_longer_than_it_is_is_not_trusted_even_where_nothing_was_known():
    old, on = figure()
    codes = on.astype(np.uint8)
    rng = np.random.default_rng(2)
    weave = lambda: cv2.GaussianBlur(rng.normal(0, 1, on.shape).astype(np.float32), (0, 0), 3) * 120  # noqa: E731
    old = np.where(on[..., None], np.clip(old + weave()[..., None], 0, 255), old).astype(np.uint8)
    ys, xs = np.nonzero(on)
    top, x = int(ys.min()), int(np.median(xs))
    mid = (top + int(ys.max())) // 2
    new = old.copy()
    longer = on & (np.arange(len(on))[:, None] > mid)
    other = np.clip(np.median(old[on], 0) + weave()[..., None], 0, 255).astype(np.uint8)
    new[longer] = other[longer]                  # the same colours, another cloth
    seen = np.ones(codes.shape, np.float32)
    seen[mid + 60:mid + 80] = 0                  # a strip no drawing shows, in the middle of it
    trust = fill_gaps.evened(old, new, codes, seen)[1]
    assert trust[mid + 70, x] < .1 and trust[top + (mid - top) // 2, x] > .9
