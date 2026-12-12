"""End-to-end GLB tests for the optional, CPU-only rest-space material pass."""

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from test_material_sweep import swatch

pytest.importorskip("cv2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from compress_textures import read_glb, write_glb  # noqa: E402
from hybrid_bakery import bread_returns, clean_staves, end_joinery, repair_panels  # noqa: E402
from hybrid_finish import PROFILES, encoded_channel, finish, halo, part_faces  # noqa: E402
from hybrid_surfaces import Fields  # noqa: E402
from label_parts import mesh_from_glb, mesh_sha256  # noqa: E402
from surface_atlas import accessor, read_image  # noqa: E402


WOOD = dict(
    half_span_m=[0.325, 0.2],
    end_thickness_m=0.027,
    rail_thickness_m=0.028,
    bed_m=0.018,
    grip_half_m=0.07,
    grip_z_m=0.056,
    end_height_m=0.099,
    rail_height_m=0.067,
    stain_rgb=[106, 62, 34],
    knots_m=[[0.0, 0.02, 0.01]],
)
CLOTH = dict(
    ridge_m=3.25, eave_m=2.2, pitch_m=0.0031, stripe_m=1.27, half_width_m=1, ink_rgb=[15, 45, 55]
)
IRON = dict(
    cap_z_m=0.19,
    cap_radius_m=0.19,
    contact_z_m=0.12,
    foot_z_m=-0.22,
    band_z_m=0.05,
    enamel_rgb=[21, 61, 72],
    mark_rgb=[201, 144, 62],
)


def painted(tmp_path):
    source, _ = swatch(tmp_path)
    doc, binary = read_glb(source.read_bytes())
    blob = bytearray(binary)
    doc.update(images=[], textures=[])
    mat = doc["materials"][0]
    maps = []
    for name, value in [
        ("oak", [134, 80, 47]),
        ("normal", [128, 128, 255]),
        ("shared", [142, 132, 111]),
    ]:
        pixels = np.full((64, 64, 3), value, dtype="u1")
        maps.append(encoded_channel(doc, blob, None, name, pixels))
    mat["pbrMetallicRoughness"] = dict(baseColorTexture=maps[0], metallicRoughnessTexture=maps[2])
    mat.update(normalTexture=maps[1], occlusionTexture=maps[2])
    # A second slot still uses the original base color. Repacking must keep it.
    doc["materials"][1]["pbrMetallicRoughness"] = dict(baseColorTexture=maps[0])
    prims = doc["meshes"][0]["primitives"]
    prims.append(dict(prims[0], material=1))
    doc["buffers"][0]["byteLength"] = len(blob)
    raw = write_glb(doc, bytes(blob))
    source.write_bytes(raw)
    cfg = dict(
        schema="rac.hybrid-recipe.v1",
        source_sha256=hashlib.sha256(raw).hexdigest(),
        seed=7,
        profile="handled-wood",
        settings=WOOD,
        axes=[1, 2, -3],
        origin_m=[0, 0, 0],
        materials={"0": "Hand-painted"},
    )
    return source, cfg


COUNTER = {
    "slope": 0.235,
    "deck_m": 0.846,
    "half_width_m": 0.892,
    "back_m": 0.32,
    "bottom_rail_m": 0.204,
    "lintel_m": 0.634,
    "lip_m": 0.784,
    "back_height_m": 1.082,
    "mark_m": 0.501,
    "strap_m": [0.341, 0.352, 0.369],
}
JOINERY = {
    "inner_m": 0.926,
    "outer_m": 0.951,
    "toe_m": 0.277,
    "front_m": 0.388,
    "bend_m": -0.064,
    "heel_m": 0.923,
    "pitch": 0.36,
    "round_m": 0.026,
    "post_m": 0.857,
    "cap_m": 1.026,
    "rail_rgb": [151, 89, 34],
}
BREAD = {
    "slope": 0.235,
    "deck_m": 0.846,
    "dividers_m": [-0.459, 0.017, 0.489],
    "boule_m": [-0.677, 0.095],
    "seeded_m": [0.27, 0.106],
    "display_bounds_m": [0.89, -0.17, 0.333, 0.018],
}


def test_display_bounds_preserve_upturned_shelf_and_rails():
    # Two equal heights, one crust underside and one upturned shelf.
    p = np.array(
        [
            [0.52, 0, 0.858],
            [0.52, 0, 0.858],
            [0.52, 0.2, 0.83],
            [0.92, 0, 0.95],
            [0.12, -0.22, 1],
            [0, 0.38, 0.79],
            [0.54, 0, 0.849],
        ],
        "f",
    )
    n = np.zeros_like(p)
    n[:, 2] = [-1, 1, 1, -1, 1, 1, -1]
    np.testing.assert_array_equal(
        bread_returns(p, n, BREAD), [True, False, True, False, False, False, False]
    )
    with pytest.raises(ValueError, match="positive shelf clearance"):
        bread_returns(p, n, dict(BREAD, display_bounds_m=[0.89, -0.17, 0.333, -0.001]))


def test_warm_strap_and_cool_shelf_have_the_right_metal_response():
    # Same brown across the proud front and rear straps and a recessed stave.
    # The cool glint under a loaf should remain wood.
    p = np.array(
        [[0.21, 0.362, 0.341], [0.21, -0.379, 0.342], [0.21, 0.348, 0.341], [0.21, 0.10, 0.824]],
        "f",
    ).T
    n = np.array([[0, 1, 0], [0, -1, 0], [0, 1, 0], [0, 0, 1]], "f").T
    source = np.asarray([[111, 64, 21]] * 3 + [[85, 71, 63]], "f")
    _, _, metal, _ = PROFILES["ironbound-counter"](Fields(52), p, n, source, COUNTER)
    assert (metal[:2] > 0.7).all()
    np.testing.assert_array_equal(metal[2:], 0)


@pytest.mark.parametrize("sign", [-1, 1])
def test_grain_obeys_inset_and_rail_instead_of_crossing_the_shelf_plane(sign):
    # Points on a stave straddle the old shelf cutoff. Then travel down
    # the sloping moulding at a fixed distance above its lower edge.
    p = np.array(
        [
            [sign * 0.94, 0.08, 0.798],
            [sign * 0.94, 0.08, 0.860],
            [sign * 0.963, 0.08, 0.912],
            [sign * 0.963, 0.18, 0.876],
            [sign * 0.97, 0.34, 0.725],
            [sign * 0.97, 0.34, 0.78],
            [sign * 0.94, 0.395, 0.775],
        ],
        "f",
    ).T
    rgb = np.full((7, 3), [122, 71, 22], "f")
    u, v, _ = end_joinery(
        p, rgb, np.zeros(7), np.zeros(7), np.zeros(7), dict(COUNTER, end_joinery=JOINERY)
    )
    np.testing.assert_array_equal(u[:2], p[2, :2])
    assert v[0] == v[1]
    np.testing.assert_array_equal(u[2:4], p[1, 2:4])
    assert abs(v[2] - v[3]) < 0.0002
    assert u[4] == u[5] and v[4] < v[5]
    assert u[6] == p[0, 6] and v[6] == pytest.approx(0.775 + 0.27 * 0.395)


def test_joinery_preserves_iron_front_and_lower_wood_and_leaves_source_intact():
    p = np.array(
        [[0.96, 0.09, 0.904], [0.17, 0.347, 0.5], [-0.94, 0.1, 0.52], [-0.965, 0.1, 0.89]], "f"
    ).T
    n = np.array([[1, 0, 0], [0, 1, 0], [-1, 0, 0], [-1, 0, 0]], "f").T
    src = np.asarray([[70, 63, 58]] + [[135, 75, 24]] * 3, "f")
    unmodified = src.copy()
    profile = PROFILES["ironbound-counter"]
    before = profile(Fields(52), p, n, src, COUNTER)
    after = profile(Fields(52), p, n, src, dict(COUNTER, end_joinery=JOINERY))
    np.testing.assert_array_equal(src, unmodified)
    for a, b in zip(before, after):
        np.testing.assert_array_equal(a[:3], b[:3])
    np.testing.assert_array_equal(before[2], after[2])
    for channel in (0, 1, 3):
        assert not np.allclose(before[channel][-1], after[channel][-1])


def test_rear_post_does_not_change_grain_at_nominal_counter_width():
    p = np.array([[0.88, -0.385, 0.86], [0.92, -0.385, 0.96], [0.92, -0.385, 1.06]], "f").T
    rgb = np.full((3, 3), [122, 71, 22], "f")
    u, v, _ = end_joinery(
        p, rgb, np.zeros(3), np.zeros(3), np.zeros(3), dict(COUNTER, end_joinery=JOINERY)
    )
    np.testing.assert_array_equal(u[:2], p[2, :2])
    np.testing.assert_allclose(v[:2], p[0, :2] + 0.27 * p[1, :2])
    assert u[2] == v[2] == 0


def test_dense_transverse_lines_do_not_starve_the_repair_of_donors():
    z, y = np.indices((128, 128))
    grain = np.where(y < 33, 84, 141)
    striped = grain + np.where(z % 4 < 2, 25, -25)
    rgb = np.repeat(striped.reshape(-1, 1), 3, axis=1).astype("f")
    fixed = clean_staves(rgb, (y.ravel() + 0.5) / 2000, (z.ravel() + 0.5) / 2000, 0.064, 0.064)
    np.testing.assert_allclose(fixed[:, 0].reshape(z.shape)[36:-36], grain[36:-36], atol=0.5)


def test_streak_filter_preserves_vertical_joints_across_uv_cuts():
    # Scramble the sampling order. The only shared frame is stock space.
    z, y = np.indices((100, 160))
    source = np.array([154, 90, 32], "f") + (np.sin(y * 2.7) * 8)[:, :, None]
    source[:, 60:63] *= 0.5
    striped = source.copy()
    striped[45:48, :119] *= 0.61
    striped[48, :119] *= 1.22
    order = np.random.default_rng(371).permutation(y.size)

    def cleaned(paint):
        return clean_staves(
            paint.reshape(-1, 3)[order],
            (y.ravel()[order] + 0.5) / 2000,
            (z.ravel()[order] + 0.5) / 2000,
            0.08,
            0.05,
        )

    target = source.reshape(-1, 3)[order]
    np.testing.assert_allclose(cleaned(source), target)
    repaired = cleaned(striped)
    middle = (y.ravel()[order] < 105) & (abs(z.ravel()[order] - 46) < 3)
    np.testing.assert_allclose(repaired[middle], target[middle], atol=0.5)
    np.testing.assert_array_equal(repaired[z.ravel()[order] < 15], target[z.ravel()[order] < 15])


def test_stave_bounds_protect_iron_labeled_surfaces_and_unoccupied_texels():
    z, y = np.indices((110, 110))
    # Each sample owns one triangle, with constant depth on the visible side.
    centers = np.stack([np.full_like(z, 0.94, dtype="f"), y / 2000, z / 2000], axis=-1)
    pos = np.repeat(centers.reshape(-1, 1, 3), 3, axis=1)
    hit = np.arange(z.size).reshape(z.shape)
    selected = (y < 8).ravel()
    hit[:, 8:13] = -1
    rgb = np.full((*z.shape, 3), [147, 80, 27], "u1")
    rgb[50:53] //= 2
    rgb[:, 15:21] = [60, 64, 71]
    rgb[50:53, 15:21] = [34, 38, 40]
    old = rgb.copy()
    changes = repair_panels(
        rgb, hit, np.zeros((*z.shape, 2), "f"), pos, selected, [["x", 0.94, 0, 0.048, 0, 0.054]]
    )
    assert changes[0] > 120
    protected = (y < 13) | ((y >= 15) & (y < 21)) | (y >= 96)
    np.testing.assert_array_equal(rgb[protected], old[protected])
    with pytest.raises(ValueError, match="No upright wood"):
        repair_panels(
            rgb,
            hit,
            np.zeros((*z.shape, 2), "f"),
            pos,
            selected,
            [["x", -0.94, 0, 0.048, 0, 0.054]],
        )


def labelled(tmp_path):
    source, cfg = painted(tmp_path)
    doc, binary = read_glb(source.read_bytes())
    doc["materials"] = doc["materials"][:1]
    prims = doc["meshes"][0]["primitives"]
    prims.pop()
    raw = write_glb(doc, binary)
    source.write_bytes(raw)
    label_file = tmp_path / "part.npz"
    np.savez(
        label_file,
        faces=np.array([0, 1], dtype="u1"),
        names=np.array(["trim", "display bread"]),
        reference_sha256="a" * 64,
        mesh_sha256=mesh_sha256(*mesh_from_glb(doc, binary)),
    )
    cfg.update(
        source_sha256=hashlib.sha256(raw).hexdigest(), profile="ironbound-counter", settings=COUNTER
    )
    cfg["part"] = dict(
        name="display bread",
        profile="baked-goods",
        settings=BREAD,
        labels=label_file.name,
        labels_sha256=hashlib.sha256(label_file.read_bytes()).hexdigest(),
        source=source.name,
        source_sha256=cfg["source_sha256"],
        reference_sha256="a" * 64,
    )
    return source, cfg


def test_one_paint_slot_two_finishes_and_no_seeded_crown_in_strip(tmp_path):
    source, cfg = labelled(tmp_path)
    recipe = tmp_path / "recipe.json"
    recipe.write_text(json.dumps(cfg))
    output = tmp_path / "mix.glb"
    proof = finish(source, output, tmp_path / "mix.json", recipe)
    assert proof["part"]["faces"] == 1 and proof["part"]["max_position_error_m"] == 0
    assert proof["part"]["ordered_uv_exact"]
    assert proof["materials"][0]["extra_part_faces"] == 0

    def roughness(path):
        doc, binary = read_glb(path.read_bytes())
        slot = doc["materials"][0]["pbrMetallicRoughness"]["metallicRoughnessTexture"]
        return np.asarray(read_image(doc, binary, slot))[:, :, 1].astype("f")

    del cfg["part"]
    recipe.write_text(json.dumps(cfg))
    control = tmp_path / "wood.glb"
    finish(source, control, tmp_path / "wood.json", recipe)
    delta = roughness(output) - roughness(control)
    # UVs run from bottom left to top right. Stay clear of JPEG blocks on that diagonal.
    assert np.max(abs(delta[-16:, -16:])) == 0
    assert np.mean(delta[:16, :16]) > 10


@pytest.mark.parametrize(
    "field,expected",
    [
        ("reference_sha256", "another reference"),
        ("labels_sha256", "have changed"),
        ("POSITION", "one micrometre"),
        ("TEXCOORD_0", "UV corners"),
    ],
)
def test_refuse_unrelated_label_map(tmp_path, field, expected):
    source, cfg = labelled(tmp_path)
    doc, binary = read_glb(source.read_bytes())
    binary = bytearray(binary)
    attrs = doc["meshes"][0]["primitives"][0]["attributes"]
    if field in attrs:
        accessor(doc, binary, attrs[field])[1, 0] += 0.0001
    else:
        cfg["part"][field] = "b" * 64
    with pytest.raises(ValueError, match=expected):
        part_faces(doc, binary, cfg, tmp_path)


def test_replay_and_shared_resources(tmp_path):
    source, cfg = painted(tmp_path)
    recipe = tmp_path / "finish.json"
    recipe.write_text(json.dumps(cfg))
    first = tmp_path / "a.glb"
    second = tmp_path / "b.glb"
    a = finish(source, first, tmp_path / "a.json", recipe)
    b = finish(source, second, tmp_path / "b.json", recipe)
    assert a["output_sha256"] == b["output_sha256"] != a["source_sha256"]
    assert a["materials"][0]["covered_texels"] == 4096
    assert a["visual_acceptance"] == "pending" and not a["production_ready"]
    before, old = read_glb(source.read_bytes())
    after, new = read_glb(first.read_bytes())
    assert before["meshes"] == after["meshes"] and before["nodes"] == after["nodes"]
    for entry in before["accessors"]:
        view = before["bufferViews"][entry["bufferView"]]
        start = view["byteOffset"]
        assert old[start : start + view["byteLength"]] == new[start : start + view["byteLength"]]
    for slot in ("occlusionTexture", "baseColorTexture"):

        def retained(doc, blob):
            key = (
                doc["materials"][0]
                if slot == "occlusionTexture"
                else doc["materials"][1]["pbrMetallicRoughness"]
            )
            image = doc["images"][doc["textures"][key[slot]["index"]]["source"]]
            bv = doc["bufferViews"][image["bufferView"]]
            offset = bv["byteOffset"]
            return blob[offset : offset + bv["byteLength"]]

        assert retained(before, old) == retained(after, new)
    mat = after["materials"][0]
    assert (
        mat["occlusionTexture"]["index"]
        != mat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]
    )
    for slot in (
        mat["normalTexture"],
        mat["pbrMetallicRoughness"]["baseColorTexture"],
        mat["pbrMetallicRoughness"]["metallicRoughnessTexture"],
    ):
        assert np.std(np.asarray(read_image(after, new, slot))[:, :, 1]) > 1
    with pytest.raises(ValueError, match="distinct"):
        finish(source, first, tmp_path / "fresh.json", recipe)


@pytest.mark.parametrize(
    "change",
    [
        dict(axes=[1, 1, 3]),
        dict(materials={"1": "Hand-painted"}),
        dict(source_sha256="0" * 64),
        dict(origin_m=[0, 0]),
        dict(jpeg_quality=56),
    ],
)
def test_fail_closed(tmp_path, change):
    source, cfg = painted(tmp_path)
    recipe = tmp_path / "finish.json"
    recipe.write_text(json.dumps({**cfg, **change}))
    with pytest.raises(ValueError):
        finish(source, tmp_path / "derivative.glb", tmp_path / "attempt.json", recipe)
    assert not (tmp_path / "derivative.glb").exists()


@pytest.mark.parametrize(
    "name,values",
    [
        ("handled-wood", WOOD),
        ("cap-enamel", IRON),
        ("dyed-canvas", CLOTH),
        ("ironbound-counter", COUNTER),
        ("baked-goods", BREAD),
    ],
)
def test_sampling_is_chunk_independent(name, values):
    p = np.random.default_rng(2).uniform(-0.15, 0.15, (3, 1021)).astype("f")
    p[2] += {
        "handled-wood": 0.018,
        "cap-enamel": 0.24,
        "dyed-canvas": 2.45,
        "ironbound-counter": 0.50,
        "baked-goods": 0.96,
    }[name]
    if name == "baked-goods":
        p[0] = np.linspace(-0.8, 0.8, len(p[0]))
    normal = np.zeros_like(p)
    normal[2] = 1

    def sample(a, b):
        color = np.full((b - a, 3), [145, 90, 26], dtype="f")
        return PROFILES[name](Fields(10), p[:, a:b], normal[:, a:b], color, values)

    for full, left, right in zip(sample(0, 1021), sample(0, 311), sample(311, 1021)):
        assert np.isfinite(full).all()
        np.testing.assert_allclose(full, np.concatenate([left, right]), atol=0.0001)


def test_volume_offsets_keep_the_same_detail_across_distant_tile_wraps():
    noise = Fields(47)
    x = np.arange(1024, dtype="f") / 8 + 0.5
    y = x[::-1] * 0.25
    expected = noise(x, y)
    actual = noise(x + 8192, y - 16384)
    assert np.std(actual) > 0.25
    np.testing.assert_allclose(expected, actual, atol=0.0001)


def test_gutter_matching_across_strips():
    hit = np.full((520, 20), -1, dtype=np.int32)
    hit[[254, 261, 510], [10, 4, 12]] = 0
    donors = {int(dst): int(src) for outer, inner in halo(hit) for dst, src in zip(outer, inner)}
    assert donors[257 * 20 + 10] == 254 * 20 + 10
    assert donors[512 * 20 + 12] == 510 * 20 + 12
    assert 10 not in donors
