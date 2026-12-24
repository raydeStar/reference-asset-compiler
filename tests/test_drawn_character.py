"""The drawn-character steps: what can be checked without a card, Blender or a model."""
import json
import sys
from pathlib import Path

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


def test_every_step_has_a_script():
    for name in ("measure", "scan", "label", "pieces", "make_views", "fit_scans", "reduce", "paint", "export_glb", "sheet", "render_views",
                 "export_scan", "sharpen"):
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
