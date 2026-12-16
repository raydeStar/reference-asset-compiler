"""Check the pilot boundaries without model weights, OpenGL or CUDA."""

from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import visual_material_masks as pilot
from studies.raider import MASKS, SOURCE, assignments, validate_layout


def test_visual_proposals_require_a_supported_layout():
    mat = {
        "name": "Material.001",
        "pbrMetallicRoughness": {"baseColorTexture": {}, "metallicRoughnessTexture": {}},
    }
    node = {"mesh": 0, "rotation": [2**-0.5, 0, 0, 2**-0.5]}
    doc = {"materials": [mat], "nodes": [node], "meshes": [{}]}
    pilot.validate(doc)
    for changes in [
        dict(nodes=[{"mesh": 0}]),
        dict(materials=[mat, mat]),
        dict(skins=[{}]),
        dict(materials=[dict(mat, alphaMode="BLEND")]),
    ]:
        with pytest.raises(ValueError):
            pilot.validate(dict(doc, **changes))


def test_barrel_fusion_uses_response_and_protects_rope():
    rec = dict(
        prompts=["barrel", "crate", "rope", "metal band"],
        family="cargo",
        distribution={"cargo": 0.9, "other": 0.1},
        winners=[0, 0, 0, 1],
        views=[[1], [], [1], [1]],
    )
    fields = {name: np.zeros(3, dtype="u1") for name in rec["prompts"]}
    fields["rgb"] = np.tile([130, 70, 25], (3, 1))
    fields["mr"] = np.array([[255, 220, 0], [255, 96, 130], [255, 100, 140]])
    fields["metal band"][:] = 255
    fields["rope"][2] = 255
    result = pilot.classify(rec, fields)
    assert [pilot.names[i - 1] for i in result] == ["wood_grain", "tarnished_metal", "rope"]
    assert pilot.classify(dict(rec, winners=[0, 0, 1, 1]), fields) is None
    assert pilot.classify(dict(rec, views=[[], [], [], []]), fields) is None
    assert pilot.classify(dict(rec, prompts=["crate"]), fields) is None


def test_pilot_palette_and_profiles():
    from studies.automask import LABELS

    for i, name in LABELS.items():
        assert pilot.names[i - 1] == name
    for name in pilot.names:
        pilot.sw.validate_class(pilot.profile["classes"][name])


def test_coverage_keeps_the_same_raider_inputs(tmp_path):
    rows = assignments("raider-v3")
    assert rows == assignments("raider-v2")
    for name, digest in MASKS.items():
        if digest:
            rows[name].update(mask=name + ".png", mask_sha256=digest)
    cfg = dict(study_layout="raider-v3", source_sha256=SOURCE, materials=rows)
    validate_layout(cfg, "p", "p")
    with pytest.raises(ValueError, match="requires Candidate06"):
        validate_layout(dict(cfg, source_sha256="0" * 64), "p", "p")
    from test_material_sweep import swatch

    source, _ = swatch(tmp_path)
    with pytest.raises(ValueError, match="requires --raider-masks"):
        pilot.sw.starter(source, tmp_path / "out.json", continuous_raider=True)
