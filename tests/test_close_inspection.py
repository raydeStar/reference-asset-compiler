"""Inspection compares matching, visible samples and never promotes a review."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from close_inspection import SCHEMA, metrics, repeated_detail, review, sample_maps
from reference_asset_compiler.io import sha256_file
from reference_asset_compiler.polish_glb import read_glb, write_glb
from reference_asset_compiler.stages import run_stage
from test_reference_patch import repair_fixture, project_patch


def make_pair(tmp_path):
    source, patch = repair_fixture(tmp_path)
    model = tmp_path / 'finish.glb'
    project_patch(source, model, tmp_path / 'patch-report.json', patch)
    doc, binary = read_glb(model.read_bytes())
    # Make the test coupon big enough to fill the distance views.
    pos = doc["accessors"][0]
    offset = doc["bufferViews"][pos['bufferView']].get("byteOffset", 0)
    buf = bytearray(binary)
    np.frombuffer(buf, "<f4", count=pos['count']*3, offset=offset)[:] *= 300
    model.write_bytes(write_glb(doc, bytes(buf)))
    recipe = tmp_path / 'settings.json'
    # The far view sees both a patched and an untouched finish. Test the
    # actual class, or the second material will hide the first one's flatness.
    mask = tmp_path / "material.png"
    pixels = np.full((64, 64), 2, dtype="B")
    pixels[4:-4, 4:29] = 1
    Image.fromarray(pixels).save(mask)
    recipe.write_text(json.dumps(dict(
        schema=SCHEMA, source_sha256=sha256_file(model), resolution=256,
        before=model.name, before_sha256=sha256_file(model),
        mask=mask.name, mask_sha256=sha256_file(mask),
        acquisition_provenance="Registered test swatch",
        anchors=[dict(name="oak", id=1, center=[1, 1, 0], axis=[0, 0, 1], grain_reason="Long fibres",
                      protected=True, compare_lines=True)])))
    return model, recipe


def test_close_stage_replays_unchanged_surface_at_each_distance(tmp_path):
    model, recipe = make_pair(tmp_path)
    out = tmp_path / 'audit.json'
    run = run_stage("inspect-surface", model, out, tmp_path / 'receipt.json',
                    repo_root=Path(__file__).resolve().parents[1], textures=recipe)
    assert run['ok'], run
    recorded = json.loads(out.read_text())
    result = recorded['close_inspection']
    assert not recorded['production_ready'] and result['visual_acceptance'] == 'pending'
    assert sha256_file(Path(result['review']['file'])) == result['review']['sha256']
    assert [r['distance_m'] for r in result['views']] == [.15, .35, 1., 3.]
    for row in result['views']:
        assert row["changed_protected_pixels"] == 0 and row["new_line_fraction"] == 0
        assert {"flat_normal", "uniform_roughness"} <= set(row['flags'])
        for item in row["images"].values():
            assert sha256_file(tmp_path / 'audit.views' / item['file']) == item['sha256']


def test_gltf_channels_and_intensity_are_measured_separately():
    packed = np.full((1, 1, 4), [121, 94, 62, 178], 'B')
    maps = dict(packed=packed, rough=.5, metal=1, spec=packed, strength=.75,
                base=packed[..., :3], factor=np.ones(3), normals=None, scale=1)
    color, response, n = sample_maps(maps, np.array([[.5, .5]]))
    assert color.tolist() == [[121, 94, 62]]
    np.testing.assert_allclose(response[0] * 255, [47, 62, 133.5])
    assert n.tolist() == [[0, 0, 1]]


@pytest.mark.parametrize("fault", ["source", "before", "different_mesh", "invalid_name", "mask", "no_before"])
def test_stale_inputs_or_misaligned_views_cannot_support_a_comparison(tmp_path, fault):
    model, recipe = make_pair(tmp_path)
    data = json.loads(recipe.read_text())
    if fault in ("source", "before"):
        data[fault + "_sha256"] = "f" * 64
    elif fault == "different_mesh":
        doc, blob = read_glb(model.read_bytes())
        buf = bytearray(blob)
        buf[0:4] = np.float32(1.).tobytes()
        other = tmp_path / 'other.glb'
        other.write_bytes(write_glb(doc, bytes(buf)))
        data.update(before=other.name, before_sha256=sha256_file(other))
    elif fault == "mask":
        data.update(mask_sha256='wrong')
    elif fault == "no_before":
        del data['before']
    else:
        data['anchors'][0]['name'] = '../escape'
    recipe.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        review(model, recipe, tmp_path / 'views')
    assert not (tmp_path / 'views').exists()


def test_an_unobserved_patch_is_never_a_clean_bill_of_health():
    image = np.zeros((32, 32, 3), 'B')
    area = np.zeros((32, 32), bool)
    assert metrics(image, image, image, area)['flags'] == ["insufficient_area"]


def test_matching_wear_needs_shared_detail_and_coverage():
    rng = np.random.default_rng(75)
    detail = rng.normal(0, 4, (64, 64))
    region = np.ones_like(detail, bool)
    first = (detail, region)
    assert repeated_detail(first, first)['mode'] == 'same'
    reflected = repeated_detail(first, (detail[:, ::-1], region))
    assert reflected['mode'] == 'mirrored' and reflected['correlation'] == 1
    assert repeated_detail(first, (detail, ~region)) is None
    assert repeated_detail(first, (detail*0, region)) is None
    assert repeated_detail(first, (rng.normal(0, 4, (64, 64)), region))['correlation'] < .97
