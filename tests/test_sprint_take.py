"""The model may suggest timing and stance. Only the compiler can issue receipts."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

from reference_asset_compiler import sprint_fit as fit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/anim"))
import direct_sprint  # noqa: E402
import score_sprint  # noqa: E402
import sprint_take  # noqa: E402

sys.path.pop(0)

VALID = dict(action="sprint", cycle_frames=32, width_cm=22)


@pytest.mark.parametrize(
    "patch",
    [
        dict(action="walk"),
        dict(cycle_frames=True),
        dict(width_cm=12),
        dict(command="approve"),
        dict(speed_cm_s=500),
        dict(width_cm=21.5),
        dict(cycle_frames=31),
        dict(human_approved=True),
        dict(output="../game"),
    ],
)
def test_reject_model_overreach_before_opening_profile(patch, tmp_path):
    result = sprint_take.run(tmp_path / "absent", json.dumps(VALID | patch).encode())
    assert result["status"] == "blocked" and not result["human_approved"]
    assert "absent" not in str(result["reasons"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "raw",
    [
        b'{"action":"jump","action":"sprint","cycle_frames":32,"width_cm":22}',
        b"[]",
        b" " * 1025,
        b"code",
        b"null",
    ],
)
def test_strict_json(raw):
    with pytest.raises(ValueError):
        sprint_take.parse_request(raw)


def test_binding_drift_cannot_launch_export(tmp_path):
    path = tmp_path / "rig.json"
    (tmp_path / "a").write_bytes(b"wrong")
    sprint_take.write(
        path,
        dict(
            schema="rac.sprint.v1",
            files={k: dict(path="a", sha256="0" * 64) for k in sprint_take.BINDINGS},
        ),
    )
    report = sprint_take.run(path, json.dumps(VALID).encode())
    assert report["status"] == "blocked" and "changed" in report["reasons"][0]
    assert "directory" not in report


def test_interpolation_and_seam():
    values = np.zeros((33, 3))
    values[0, 0] = values[-1, 0] = 10
    values[6, 2] = 5
    smooth = fit._smooth(values, [6])
    np.testing.assert_allclose(smooth[0], smooth[-1])
    np.testing.assert_allclose(smooth[6], values[6], atol=1e-12)
    assert 0 < smooth[-2, 0] < 10


def test_soles_blend_weights_and_support_multiple_meshes():
    mesh = dict(indices=[[0, 1]], weights=[[0.75, 0.25]], sides=dict(l=[0]), points_cm=[[0, 0, 0]])
    rest = np.tile(np.eye(4), (2, 1, 1))
    verts = fit._soles(dict(bones=["a", "b"], meshes=[mesh, mesh]), ["a", "b"], rest, "l")
    world = rest[None].copy()
    world[0, 1, 2, 3] = 8
    np.testing.assert_allclose(verts(world)[0, :, 2], [2, 2])
    mesh["weights"] = [[0.75, 0.5]]
    with pytest.raises(ValueError, match="weights"):
        fit._soles(dict(bones=["a", "b"], meshes=[mesh]), ["a", "b"], rest, "l")


def test_reject_one_bad_knee_and_hidden_dip():
    ok = dict(
        minimum_cm=0,
        slip_cm=0.2,
        support_error_cm=0,
        calf_second_difference_cm=4,
        foot_second_difference_cm=4,
        ball_second_difference_cm=4,
    )
    assert fit.sprint_failures(dict(l=ok, r=ok)) == []
    assert (
        len(
            fit.sprint_failures(
                dict(l=ok | dict(minimum_cm=-0.6), r=ok | dict(calf_second_difference_cm=9))
            )
        )
        == 2
    )


def test_retry_limited_to_one_numeric_rejection(monkeypatch, tmp_path):
    def rejected(path, raw):
        return dict(
            status="rejected", spec=fit.sprint_spec(VALID | dict(cycle_frames=30)), reasons=["knee"]
        )

    monkeypatch.setattr(sprint_take, "run", rejected)
    assert len(direct_sprint.direct(tmp_path, "go", lambda _: b"{}")["attempts"]) == 2


def test_malformed_model_text_never_retried(tmp_path):
    result = direct_sprint.direct(tmp_path, "go", lambda _: b'{"run":"yes"}')
    assert len(result["attempts"]) == 1 and result["status"] == "blocked"


def test_game_score_requires_actual_movement_and_stop():
    rows = []
    for f in range(271):
        t = f / 60
        rows.append(
            dict(
                t=t,
                mode="MOVE_WALKING",
                v=[0, 840 if t < 3.45 else 0, 0],
                ball_l=[0, 0, 0 if f % 32 < 5 else 12],
                ball_r=[0, 0, 0 if (f + 16) % 32 < 5 else 12],
            )
        )
    assert score_sprint.score(rows, 60, 32)[1] == []
    for i, r in enumerate(rows):
        r["ball_r"][0] = i * 10
    assert score_sprint.score(rows, 60, 32)[1] == ["r excessive near-ground motion"]
    rows[-1]["v"][1] = 500
    with pytest.raises(ValueError, match="rest"):
        score_sprint.score(rows, 60, 32)


def test_fit_preserves_segment_lengths_and_the_upper_body():
    # A tiny native rig keeps the test free of private assets and editor installations.
    bones = ["pelvis", "head"]
    parents = [-1, 0]
    offsets = [[0, 0, 90], [0, 0, 56]]
    for sign, side in [(1, "l"), (-1, "r")]:
        start = len(bones)
        bones.extend([part + "_" + side for part in ("thigh", "calf", "foot", "ball")])
        parents.extend([0, start, start + 1, start + 2])
        offsets.extend([[sign * 10, 0, 0], [0, 10, -42], [0, -10, -42], [0, 14, -5]])
    rest = {b: xyz + [0, 0, 0, 1] for b, xyz in zip(bones, offsets)}
    clip = dict(
        fps=60,
        length=40 / 60,
        frames=41,
        loop=True,
        root_motion=False,
        speed_cm_s=900,
        tracks={b: [rest[b]] * 41 for b in bones},
    )
    skel = dict(
        bones=bones,
        parents=parents,
        units="cm",
        up_axis="Z",
        rotation="xyzw",
        rest_local=rest,
        armature_transform=[0, 0, 0, 0, 0, 0, 1],
        source_sha256="test",
    )
    packet = dict(
        bones=bones, clips={fit.SPRINT: clip}, provenance=dict(character_blend_sha256="test")
    )
    boots = dict(
        bones=bones,
        meshes=[
            dict(
                indices=[[4], [8]],
                weights=[[1.0], [1.0]],
                points_cm=[[10, 16, 0], [-10, 16, 0]],
                sides=dict(l=[0], r=[1]),
            )
        ],
    )
    spec = fit.sprint_spec(VALID)
    fitted, _ = fit.fit_sprint(packet, skel, boots, spec)
    new = fitted["clips"][fit.SPRINT]
    assert clip["frames"] == 41 and new["frames"] == 33
    assert new["tracks"]["head"] == [rest["head"]] * 33
    for bone in bones:
        track = new["tracks"][bone]
        assert track[-1] == track[0]
        np.testing.assert_allclose(
            np.linalg.norm(np.asarray(track)[:, :3], axis=1), np.linalg.norm(rest[bone][:3])
        )
    assert fit.measure_sprint(fitted, skel, boots, spec)["l"]["vertices"] == 1
    new["tracks"]["foot_r"][-1][0] += 1
    with pytest.raises(ValueError, match="closure"):
        fit.measure_sprint(fitted, skel, boots, spec)
