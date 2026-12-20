"""Synthetic rig checks for upper-body-only corrections."""

from copy import deepcopy

import numpy as np
import pytest
from reference_asset_compiler import upper_body as upper
from reference_asset_compiler.animation_motion import world_matrices, transforms


def native():
    names = []
    parents = []
    tracks = {}

    def add(n, parent, x, y, z):
        names.append(n)
        parents.append(names.index(parent) if parent else -1)
        tracks[n] = [[x, y, z, 0, 0, 0, 1] for _ in range(33)]

    add("pelvis", None, 0, 0, 90)
    add("spine_05", "pelvis", 0, 0, 47)
    add("neck_01", "spine_05", 0, 0, 4)
    add("neck_02", "neck_01", 0, 0, 5)
    add("head", "neck_02", 0, 1, 6)
    add("eye_l", "head", 3, 4, 2)
    for side, x in [("l", 1), ("r", -1)]:

        def bone(name, parent, *point):
            add(name + "_" + side, parent + "_" + side, *point)

        add("thigh_" + side, "pelvis", 9 * x, 0, 0)
        bone("calf", "thigh", 0, 0, -40)
        add("clavicle_" + side, "spine_05", 2 * x, 0, 0)
        bone("upperarm", "clavicle", 17 * x, 1, -2)
        bone("lowerarm", "upperarm", 6 * x, -2, -28)
        bone("hand", "lowerarm", 4 * x, 6, -21)
        for index, f in enumerate(("index", "middle", "ring", "pinky")):
            bone(f + "_metacarpal", "hand", 0, 3 - index * 2, -1)
            bone(f + "_01", f + "_metacarpal", x, 0, -5)
            bone(f + "_02", f + "_01", -x, 0, -3)
            bone(f + "_03", f + "_02", -x, 0, -1.6)
        bone("thumb_01", "hand", 0, 3, -1)
        bone("thumb_02", "thumb_01", -x, 2, -1)
        bone("thumb_03", "thumb_02", -x, 1, -1)
    idle = dict(tracks=tracks, fps=60, frames=33)
    clip = deepcopy(idle)
    for i, phi in enumerate(np.linspace(0, np.pi * 2, 33)):
        for s, x in (("l", 1), ("r", -1)):
            clip["tracks"]["calf_" + s][i][1] = x * 20 * np.sin(phi)
            phase = -0.24 * x * np.sin(phi)
            clip["tracks"]["upperarm_" + s][i][3:] = [np.sin(phase), 0, 0, np.cos(phase)]
    return dict(bones=names, parents=parents), idle, clip


@pytest.mark.parametrize("gait,lateral", [("walk", True), ("jog", False), ("sprint", False)])
def test_only_upper_rotations_change(gait, lateral):
    rig, idle, clip = native()
    original = deepcopy(clip)
    keys = upper.repose(clip, idle, rig, gait, lateral=lateral)
    assert clip == original
    assert keys == upper.repose(clip, idle, rig, gait, lateral=lateral)
    assert not {"calf_l", "thigh_r", "eye_l", "spine_05", "pelvis"} & keys.keys()
    for n, t in keys.items():
        a = np.asarray(t)
        np.testing.assert_array_equal(a[:, :3], np.array(clip["tracks"][n])[:, :3])
        np.testing.assert_allclose(np.linalg.norm(a[:, 3:], axis=1), 1)
        assert abs(a[0, 3:] @ a[-1, 3:]) > 0.99999
    for n in ("head", "clavicle_l", "upperarm_r", "hand_l", "index_02_l", "pinky_02_r"):
        assert np.ptp(np.asarray(keys[n])[:, 3:], axis=0).max() > 0.001
    posed = dict(clip, tracks=clip["tracks"] | keys)
    rows = [
        dict(pose=dict(zip(rig["bones"], x.tolist(), strict=True)))
        for x in transforms(world_matrices(posed, rig))
    ]
    result = upper.measure_upper(rows, check=True)
    assert result["l"]["wrist_max_deg"] < 25
    rows[6]["pose"]["middle_01_l"][:3] = np.array(rows[6]["pose"]["hand_l"][:3]) + [2, 0, 0]
    with pytest.raises(ValueError, match="Wrist"):
        upper.measure_upper(rows, check=True)


@pytest.mark.parametrize("value", [[0, 0, 0], [np.inf, 0, 1], [1, 2, np.nan]])
def test_invalid_axes(value):
    with pytest.raises(ValueError, match="Degenerate"):
        upper.unit(value)


def test_weapon_actions_are_out_of_scope():
    rig, idle, clip = native()
    with pytest.raises(ValueError, match="sampled"):
        upper.repose(clip, idle, rig, "sword")
