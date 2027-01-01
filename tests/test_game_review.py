"""The game review road's recipe, defaults and weight rules (reference_asset_compiler.game_review).

The defaults are the fixes Remora needed on 2026-11-07 (docs/GAME_REVIEW.md); these tests pin them so a later
character inherits them rather than rediscovering the glow, the gaunt orange skin and the stepping chin.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from reference_asset_compiler import game_review as gr

ROOT = Path(__file__).resolve().parents[1]


def recipe(tmp_path, **fields):
    source = tmp_path / "Hero.glb"
    source.write_bytes(b"glTF-not-really")
    body = {"schema": gr.RECIPE_SCHEMA, "name": "Hero", "version": "V1", "source": "Hero.glb",
            "skin_materials": ["skin"], **fields}
    path = tmp_path / "recipe.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def test_defaults_are_the_remora_fixes(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "attempt", ROOT)
    assert job["schema"] == gr.JOB_SCHEMA
    assert job["tag"] == "HeroV1"
    assert job["skin_look"] == {"subsurface": True, "saturation": 0.82, "albedo": 0.92, "specular": 0.35,
                                "scatter": 1.0, "scatter_mask": True}
    assert job["hair_look"] == {"shading": "hair", "roughness": 0.55, "specular": 0.3, "scatter": 0.5}
    assert job["scatter_mask_m"] == [0.02, 0.05]
    assert job["bind"] == {"method": "voxel_heat", "voxel_m": 0.006, "hole_cap_ratio": 0.5,   # not the rig's envelope
                           "hip_release_cm": 20.0, "hip_release_take": 0.75,       # fallback; holes capped; the
                           "layer_follow_mm": 20.0, "armhole_hold_cm": 4.0,        # buttock, layer, armhole and
                           "limb_enclosure_cm": 15.0, "waist_hold_cm": 6.0}        # hand-on-coat fixes, the belt
    assert job["arm_joints"] == "measured_shoulder"                 # elbow, wrist and shoulder found on the mesh
    assert job["hair_motion"]["enabled"] and job["hair_motion"]["sway_m"] == 0.035
    assert "Eye_Lashes" in job["rigid_head_materials"] and "teeth" in job["rigid_head_materials"]
    assert job["unreal"]["dest"] == "/Game/RAC/GameReview/Hero/V1"
    assert job["unreal"]["mesh"] == "/Game/RAC/GameReview/Hero/V1/SK_Hero_V1"
    assert [v[0] for v in job["face_views"]] == ["front", "three_quarter", "front_low"]
    assert [v[0] for v in job["body_views"]] == ["front", "three_quarter", "side", "back"]
    assert job["source_sha256"] == gr.sha256(tmp_path / "Hero.glb")
    assert Path(job["paths"]["finish"]).parent.name == "04-finish"


def test_remora_neck_heights_from_her_chin():
    chain = gr.head_chain(1.500, 1.70)
    assert chain == pytest.approx({"head": 1.495, "neck_02": 1.465, "neck_01": 1.430, "keep_below": 1.410})
    taller = gr.head_chain(1.700, 1.94)
    assert taller["head"] - taller["neck_01"] == pytest.approx(0.065 * 1.94 / 1.7)


def test_chain_weights_sum_to_one_and_blend_above_the_collar():
    chain = gr.head_chain(1.5, 1.7)
    for z in (1.40, 1.42, 1.44, 1.47, 1.49, 1.51):
        assert sum(gr.chain_weights(z, chain).values()) == pytest.approx(1.0)
    assert gr.chain_weights(1.52, chain) == {"head": 1.0}
    assert gr.blend_weights(1.40, {"spine_05": 1.0}, chain) is None          # below the blend: untouched
    mid = gr.blend_weights(1.42, {"spine_05": 1.0}, chain)
    assert 0 < mid["spine_05"] < 1 and sum(mid.values()) == pytest.approx(1.0)
    assert gr.blend_weights(1.50, {"spine_05": 0.3, "neck_01": 0.7}, chain) == {"head": 1.0}


def test_a_collar_moves_with_the_neck_where_it_is_sewn_to_it():
    shirt, neck = {"spine_05": 1.0}, {"neck_02": 0.6, "head": 0.4}
    assert gr.follow_neck(shirt, neck, 0.0) == pytest.approx(neck)
    assert gr.follow_neck(shirt, neck, 0.05) == pytest.approx(shirt)
    between = gr.follow_neck(shirt, neck, 0.017)
    assert sum(between.values()) == pytest.approx(1) and 0 < between["spine_05"] < 1


def test_material_kinds(tmp_path):
    job = gr.resolve(recipe(tmp_path, skin_materials=["skin", "Neck"]), tmp_path / "a", ROOT)
    assert gr.material_kind("Neck", job) == "skin"
    assert gr.material_kind("RAC_Eye_Lashes", job) == "rigid"
    assert gr.material_kind("Hero_BraidedKnot_hair_56", job) == "rigid"
    assert gr.material_kind("Outfit", job) is None
    assert gr.is_hair("Hero_BraidedKnot_scalp-cap_56", job)
    named = gr.resolve(recipe(tmp_path, hair_materials=["Fringe"]), tmp_path / "b", ROOT)
    assert gr.is_hair("Fringe", named) and not gr.is_hair("hair", named)


@pytest.mark.parametrize("fields, message", [
    ({"schema": "nope"}, "schema"),
    ({"name": "hero"}, "CamelCase"),
    ({"version": "2"}, "V1"),
    ({"skin_materials": []}, "skin_materials"),
    ({"surprise": 1}, "unknown recipe fields"),
    ({"head_weights": {"neck_01_below_chin_m": 0.001}}, "step down"),
    ({"scatter_mask_m": [0.05, 0.02]}, "near < far"),
    ({"looks": {"Shiny": {"hair": {"roughness": 0.4}}}}, "lower_snake_case"),
    ({"looks": {"shiny": {"hair": {"gloss": 0.4}}}}, "unknown setting"),
    ({"looks": {"shiny": {"hair": {"roughness": 9}}}}, "roughness"),
    ({"unreal": {"game": "other"}}, "the_aether_wars"),
    ({"bind": {"method": "envelope"}}, "voxel_heat or rig"),
    ({"hair_motion": {"free_from_m": 0.1, "free_at_m": 0.05}}, "free_from_m"),
    ({"hair_motion": {"springiness": 2}}, "unknown setting"),
    ({"bind": {"voxel_m": 0.5}}, "bind.voxel_m"),
    ({"looks": {"soft": {"hair": {"shading": "cloth"}}}}, "default or hair"),
    ({"source_sha256": "0" * 64}, "differs"),
    ({"face": {"expression_gain": {}}}, "unknown setting"),
    ({"closed_lids": {"clear": "yes"}}, "true, false or auto"),
    ({"closed_lids": {"stretch": [2.5, 1.3]}}, "low < high"),
    ({"closed_lids": {"blur": 3}}, "unknown setting"),
    ({"teeth_look": {"albedo": 5}}, "albedo"),
    ({"mouth": {"fit": 1}}, "true, false or auto"),
    ({"mouth": {"show_m": 0.05}}, "mouth.show_m"),
    ({"mouth": {"jaw": "x"}}, "unknown setting"),
    ({"unreal": {"animation_source": "mixamo"}}, "manny or player"),
    ({"bind": {"shoulder_release_cm": 30}}, "bind.shoulder_release_cm"),
    ({"bind": {"hip_release_cm": 50}}, "bind.hip_release_cm"),
    ({"bind": {"waist_hold_cm": 40}}, "bind.waist_hold_cm"),
    ({"bind": {"hip_release_take": 2}}, "bind.hip_release_take"),
    ({"bind": {"layer_follow_mm": 80}}, "bind.layer_follow_mm"),
    ({"bind": {"leg_split_cm": 40}}, "bind.leg_split_cm"),
    ({"bind": {"method": "rig", "hip_release_cm": 20}}, "use method voxel_heat"),
    ({"bind": {"method": "rig", "shoulder_release_cm": 4}}, "use method voxel_heat"),
    ({"bind": {"armhole_hold_cm": 20}}, "bind.armhole_hold_cm"),
    ({"bind": {"method": "rig", "armhole_hold_cm": 4}}, "use method voxel_heat"),
    ({"bind": {"limb_enclosure_cm": 40}}, "bind.limb_enclosure_cm"),
    ({"bind": {"method": "rig", "limb_enclosure_cm": 15}}, "use method voxel_heat"),
    ({"bind": {"upperarm_reach_cm": 40}}, "bind.upperarm_reach_cm"),
    ({"bind": {"method": "rig", "upperarm_reach_cm": 9}}, "use method voxel_heat"),
    ({"bind": {"sleeve_hold_cm": 30}}, "bind.sleeve_hold_cm"),
    ({"bind": {"method": "rig", "sleeve_hold_cm": 9}}, "use method voxel_heat"),
    ({"bind": {"hole_cap_ratio": 2}}, "bind.hole_cap_ratio"),
    ({"bind": {"method": "rig", "hole_cap_ratio": 0.5}}, "use method voxel_heat"),
    ({"arm_joints": "guessed"}, "arm_joints must be one of"),
    ({"body_fit": "yes"}, "body_fit must be true, false or auto"),
    ({"unreal": {"glider_grip": "yes"}}, "glider_grip must be true or false"),
    ({"unreal": {"glider_reference": {"hands": "/Game/X"}}}, "glider_reference takes"),
    ({"unreal": {"glider_reference": {"flight_offset": [1, 2, 3]}}}, "flight_offset must be"),
    ({"unreal": {"glider_reference": {"flight_offset": [111, -9, 0, 0, 0, 0, 0.5]}}}, "unit quaternion"),
    ({"unreal": {"climb_reach": {}}}, "at least one of"),
    ({"unreal": {"climb_reach": {"arm_length": 60}}}, "unknown setting"),
    ({"unreal": {"climb_reach": {"wall_distance": 30}}}, "climb_reach.wall_distance"),      # inside the capsule
    ({"unreal": {"climb_reach": {"hang_feet_below_lip": 1.935}}}, "climb_reach.hang_feet_below_lip"),   # metres
    ({"unreal": {"retarget_pose": {"clavicles": "shrug"}}}, "manny or own_rest"),
    ({"unreal": {"retarget_pose": {"clavicle_drop": 8}}}, "needs clavicles own_rest"),
    ({"unreal": {"retarget_pose": {"pitch": {"thigh_l": 3}}}}, "not one of"),
    ({"unreal": {"retarget_pose": {"pitch": {"spine_01": 40}}}}, "pitch.spine_01"),
    ({"unreal": {"retarget_pose": {"twist": 1}}}, "unknown setting"),
    ({"unreal": {"gait_style": {"MM_Idle": {"hip_roll": 9}}}}, "MM_Idle.hip_roll"),
    ({"unreal": {"gait_style": {"MM_Idle": {"strut": 1}}}}, "unknown setting"),
    ({"unreal": {"gait_style": {"MM_Idle": {"toe_in_r": 50}}}}, "MM_Idle.toe_in_r"),
    ({"unreal": {"gait_style": {"MM_Idle": {"toe_in_l": -40}}}}, "MM_Idle.toe_in_l"),
    ({"unreal": {"gait_style": {}}}, "clip name patterns"),
    ({"unreal": {"animation_source": "player", "gait_style": {"MM_Idle": {"arm_in": 4}}}}, "use animation_source manny"),
    ({"face": {"mouth_morph_gain": {"mouth-open": 9}}}, "mouth_morph_gain.mouth-open"),
    ({"face": {"mouth_morph_gain": ["mouth-open"]}}, "map morph names"),
    ({"unreal": {"walk_speed": 10}}, "unreal.walk_speed"),
    ({"unreal": {"walk_speed": "fast"}}, "unreal.walk_speed"),
    ({"looks": {"dark": {"hair": {"base_color": [0.02, 0.02]}}}}, "base_color must be three numbers"),
    ({"looks": {"dark": {"hair": {"base_color": [1.5, 0.0, 0.0]}}}}, "base_color must be three numbers"),
    ({"hair_look": {"base_color": [True, 0.0, 0.0]}}, "base_color must be three numbers"),
    ({"reshape": {"hips": {}}}, "unknown part 'hips'"),
    ({"reshape": {"shoulders": {"drop_m": 0.05}}}, "reshape.shoulders needs"),
    ({"reshape": {"shoulders": {"drop_m": 0.05, "narrow_m": 0, "slope_x_m": [0.05, 0.24], "narrow_x_m": [0.17, 0.28],
                                "z_m": [1.2, 1.4], "top_z_m": 1.53}}, "bind": {"method": "rig"}}, "voxel_heat bind"),
])
def test_refusals(tmp_path, fields, message):
    with pytest.raises(gr.GameReviewError, match=message):
        gr.resolve(recipe(tmp_path, **fields), tmp_path / "a", ROOT)


def test_retarget_pose_and_gait_style(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)
    assert job["unreal"]["retarget_pose"] is None and job["unreal"]["gait_style"] is None   # the installer's copy
    unreal = {"retarget_pose": {"clavicles": "own_rest", "pitch": {"spine_01": -3, "neck_01": -2}},
              "gait_style": {"MF_Unarmed_Walk_Left": {"hip_roll": 1.8}, "MF_Unarmed_Walk_*": {"narrow_cm": 3}}}
    job = gr.resolve(recipe(tmp_path, unreal=unreal), tmp_path / "styled", ROOT)
    assert job["unreal"]["retarget_pose"] == {"clavicles": "own_rest", "clavicle_drop": 0.0,
                                              "pitch": {"spine_01": -3.0, "neck_01": -2.0}}
    assert list(job["unreal"]["gait_style"]) == ["MF_Unarmed_Walk_Left", "MF_Unarmed_Walk_*"]    # order kept
    turned = gr.resolve(recipe(tmp_path, unreal={"gait_style": {"MM_Idle": {"toe_in_r": 35, "toe_in_l": -5}}}),
                        tmp_path / "turned", ROOT)
    assert turned["unreal"]["gait_style"] == {"MM_Idle": {"toe_in_r": 35.0, "toe_in_l": -5.0}}   # in, and out
    assert gr.same_rig_inputs(job, gr.resolve(recipe(tmp_path), tmp_path / "again", ROOT)) == []  # Blender reuse


def test_walk_speed_comes_from_the_walk_clip_unless_the_recipe_sets_one(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)
    assert job["unreal"]["walk_speed"] is None      # the import reads the blend space's forward walk sample
    set_ = gr.resolve(recipe(tmp_path, unreal={"walk_speed": 150}), tmp_path / "set", ROOT)
    assert set_["unreal"]["walk_speed"] == 150.0


def test_hair_can_be_one_colour(tmp_path):
    job = gr.resolve(recipe(tmp_path, hair_look={"base_color": [0.012, 0.011, 0.011], "scatter": 0.2}),
                     tmp_path / "black", ROOT)
    assert job["hair_look"] == {**gr.HAIR_LOOK, "base_color": [0.012, 0.011, 0.011], "scatter": 0.2}
    looked = gr.resolve(recipe(tmp_path, looks={"black": {"hair": {"base_color": [0, 0, 0]}}}), tmp_path / "l", ROOT)
    assert looked["looks"]["black"]["hair"]["base_color"] == [0.0, 0.0, 0.0]
    assert gr.same_rig_inputs(job, gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)) == []   # a look change


def test_a_reshape_rebuilds_the_rig_half(tmp_path):
    shoulders = {"drop_m": 0.05, "narrow_m": 0.025, "slope_x_m": [0.05, 0.24], "narrow_x_m": [0.17, 0.28],
                 "z_m": [1.2, 1.4], "top_z_m": 1.53}
    job = gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)
    assert job["reshape"] is None
    reshaped = gr.resolve(recipe(tmp_path, reshape={"shoulders": shoulders}), tmp_path / "r", ROOT)
    assert reshaped["reshape"] == {"shoulders": shoulders}
    assert gr.same_rig_inputs(reshaped, job) == ["reshape"]         # the mesh moves before its weights: 01-04 rerun
    before_the_setting = {k: v for k, v in job.items() if k != "reshape"}
    assert gr.same_rig_inputs(job, before_the_setting) == []        # an older job had no reshape


def test_looks_and_reuse(tmp_path):
    looks = {"hair_matte": {"hair": {"roughness": 0.72, "specular": 0.1}},
             "hair_strands": {"hair": {"specular": 0.3, "specular_from_base": True}}}
    job = gr.resolve(recipe(tmp_path, looks=looks), tmp_path / "a", ROOT)
    assert job["looks"]["hair_strands"]["hair"]["specular_from_base"] is True
    again = gr.resolve(recipe(tmp_path, looks={}), tmp_path / "b", ROOT)
    assert gr.same_rig_inputs(again, job) == []                     # a look-only change reuses the game blend
    other = gr.resolve(recipe(tmp_path, scatter_mask_m=[0.01, 0.03]), tmp_path / "c", ROOT)
    assert gr.same_rig_inputs(other, job) == ["scatter_mask_m"]
    rebound = gr.resolve(recipe(tmp_path, bind={"method": "rig"}), tmp_path / "d", ROOT)
    assert gr.same_rig_inputs(rebound, job) == ["bind"]
    released = gr.resolve(recipe(tmp_path, bind={"shoulder_release_cm": 4}), tmp_path / "e", ROOT)
    assert released["bind"] == {**gr.BIND, "shoulder_release_cm": 4.0}
    assert rebound["bind"] == {"method": "rig", "voxel_m": 0.006}     # the weight fixes are voxel_heat's
    plain = gr.resolve(recipe(tmp_path, bind={"hip_release_cm": 0, "layer_follow_mm": 0}), tmp_path / "f", ROOT)
    assert plain["bind"]["hip_release_cm"] == 0 and plain["bind"]["layer_follow_mm"] == 0     # and can be turned off
    assert gr.same_rig_inputs(released, job) == ["bind"]                # new weights: the Blender half reruns


def test_cli_writes_the_job(tmp_path, capsys):
    path = recipe(tmp_path)
    assert gr.main(["resolve", str(path), str(tmp_path / "attempt"), "--repo-root", str(ROOT)]) == 0
    assert json.loads((tmp_path / "attempt" / "job.json").read_text())["name"] == "Hero"
    bad = recipe(tmp_path, name="x")
    assert gr.main(["resolve", str(bad), str(tmp_path / "other"), "--repo-root", str(ROOT)]) == 2
    assert "RAC_ERROR" in capsys.readouterr().err


def test_face_gains_are_runtime_only(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["face"] == {"mouth_morph_gain": {}}       # the game's viseme table as tuned
    assert job["face_states"][0] == "rest" and job["face_states"][-1] == "blink"
    assert job["visemes"] == ["X", "A", "B", "C", "D", "E", "F", "G", "H"]
    gains = {"mouth-open": 1.5, "mouth-parling": 0.3}
    tuned = gr.resolve(recipe(tmp_path, face={"mouth_morph_gain": gains}), tmp_path / "b", ROOT)
    assert tuned["face"]["mouth_morph_gain"] == gains
    assert gr.same_rig_inputs(tuned, job) == []                     # set on the face component in game, no rebuild


def test_climb_reach_is_runtime_only(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["unreal"]["climb_reach"] == "auto"                   # worked out from the character's poses at import
    kept = gr.resolve(recipe(tmp_path, unreal={"climb_reach": None}), tmp_path / "n", ROOT)
    assert kept["unreal"]["climb_reach"] is None                    # the game's own numbers
    remora = {"hang_feet_below_lip": 193.5, "hang_distance": 74.5, "wall_distance": 57}
    fitted = gr.resolve(recipe(tmp_path, unreal={"climb_reach": remora}), tmp_path / "b", ROOT)
    assert fitted["unreal"]["climb_reach"] == remora
    one = gr.resolve(recipe(tmp_path, unreal={"climb_reach": {"hang_distance": 78}}), tmp_path / "c", ROOT)
    assert one["unreal"]["climb_reach"] == {"hang_distance": 78.0}  # the settings left out keep the hero's
    assert gr.same_rig_inputs(fitted, job) == []                    # set on the component in game, no rebuild


def gnm(monkeypatch, tmp_path):
    root = tmp_path / "GNM"
    (root / "gnm/shape").mkdir(parents=True)
    (root / "gnm/shape/README_BODY.md").write_text("body", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.write_text("", encoding="utf-8")
    monkeypatch.setenv("RAC_GNM_PYTHON", str(python))
    monkeypatch.setenv("RAC_GNM_ROOT", str(root))


def test_the_body_fit_runs_by_default_where_gnm_is_set_up(tmp_path, monkeypatch):
    monkeypatch.delenv("RAC_GNM_PYTHON", raising=False)
    monkeypatch.delenv("RAC_GNM_ROOT", raising=False)
    without = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert without["body_fit"] is False and "RAC_GNM_PYTHON" in without["body_fit_skipped"]      # and it says so
    with pytest.raises(gr.GameReviewError, match="body_fit is true, but RAC_GNM_PYTHON"):
        gr.resolve(recipe(tmp_path, body_fit=True), tmp_path / "b", ROOT)
    gnm(monkeypatch, tmp_path)
    fitted = gr.resolve(recipe(tmp_path), tmp_path / "c", ROOT)
    assert fitted["body_fit"] is True and fitted["body_fit_required"] is False
    assert gr.resolve(recipe(tmp_path, body_fit=True), tmp_path / "d", ROOT)["body_fit_required"] is True
    turned_off = gr.resolve(recipe(tmp_path, body_fit=False), tmp_path / "e", ROOT)
    assert turned_off["body_fit"] is False and turned_off["body_fit_skipped"] is None
    assert gr.same_rig_inputs(fitted, turned_off) == ["body_fit"]                                # the joints move
    before_the_setting = {key: value for key, value in turned_off.items() if not key.startswith("body_fit")}
    assert gr.same_rig_inputs(turned_off, before_the_setting) == []


def test_measured_arm_joints_need_a_fresh_rig(tmp_path):
    job = gr.resolve(recipe(tmp_path, arm_joints="template"), tmp_path / "a", ROOT)
    assert job["arm_joints"] == "template"                          # earlier builds repeat when the recipe says so
    measured = gr.resolve(recipe(tmp_path, arm_joints="measured"), tmp_path / "b", ROOT)
    assert measured["arm_joints"] == "measured"
    assert gr.same_rig_inputs(measured, job) == ["arm_joints"]      # the joints move: steps 01-04 rerun
    before_the_setting = {key: value for key, value in job.items() if key != "arm_joints"}
    assert gr.same_rig_inputs(job, before_the_setting) == []        # an older job was a template rig
    assert gr.same_rig_inputs(measured, before_the_setting) == ["arm_joints"]
    shoulder = gr.resolve(recipe(tmp_path), tmp_path / "c", ROOT)
    assert shoulder["arm_joints"] == gr.ARM_JOINTS_DEFAULT == "measured_shoulder"     # the default since Remora V25
    assert gr.same_rig_inputs(shoulder, measured) == ["arm_joints"]
    assert gr.same_rig_inputs(shoulder, before_the_setting) == ["arm_joints"]         # never reused from a template rig


def test_armhole_hold_is_a_default_of_voxel_heat_and_can_be_turned_off(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["bind"]["armhole_hold_cm"] == 4.0                    # a default since Mark passed Remora V25
    off = gr.resolve(recipe(tmp_path, bind={"armhole_hold_cm": 0}), tmp_path / "b", ROOT)
    assert off["bind"] == {**gr.BIND, "armhole_hold_cm": 0.0}
    assert gr.same_rig_inputs(off, job) == ["bind"]                 # the weights change: steps 01-04 rerun
    before_the_setting = dict(job, bind={k: v for k, v in job["bind"].items() if k != "armhole_hold_cm"})
    assert gr.same_rig_inputs(job, before_the_setting) == ["bind"]  # an older job's weights were not held


def test_sleeve_hold_is_opt_in_and_changes_the_rig(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert "sleeve_hold_cm" not in job["bind"]                      # until it is passed in the game
    held = gr.resolve(recipe(tmp_path, bind={"sleeve_hold_cm": 9}), tmp_path / "b", ROOT)
    assert held["bind"] == {**gr.BIND, "sleeve_hold_cm": 9.0}
    assert gr.same_rig_inputs(held, job) == ["bind"]                # steps 01-04 rerun


def test_limb_enclosure_is_a_default_of_voxel_heat_and_can_be_turned_off(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["bind"]["limb_enclosure_cm"] == 15.0                 # hands resting on a coat do not carry it
    off = gr.resolve(recipe(tmp_path, bind={"limb_enclosure_cm": 0}), tmp_path / "b", ROOT)
    assert off["bind"] == {**gr.BIND, "limb_enclosure_cm": 0.0}
    before_the_setting = dict(job, bind={k: v for k, v in job["bind"].items() if k != "limb_enclosure_cm"})
    assert gr.same_rig_inputs(job, before_the_setting) == ["bind"]  # an older rig is not reused for it
    rig = gr.resolve(recipe(tmp_path, bind={"method": "rig"}), tmp_path / "c", ROOT)
    assert "limb_enclosure_cm" not in rig["bind"]                    # the rig's own weights are left as they are


def test_no_morph_starts_with_the_name_unreal_strips():
    """Unreal's FBX import strips the blend shape's (the mesh data's) name from the front of a morph that starts with
    it, ignoring case: Ennix's mesh "Ennix" turned "Ennix signature smirk" into "signature smirk"."""
    keys = ["Blink", "Speak", "Ennix signature smirk", "jaw_drop"]
    owner = gr.shape_owner_name("Ennix", keys)
    assert owner != "Ennix" and not any(k.lower().startswith(owner.lower()) for k in keys)
    assert gr.shape_owner_name("ennix", keys) != "ennix"                       # Unreal ignores case
    assert gr.shape_owner_name("Ennix", ["Ennix_shapes smile", "Ennix x"]) == "Ennix_shapes2"
    assert gr.shape_owner_name("Remora", ["Blink", "Speak"]) == "Remora"       # nothing to change
    assert gr.shape_owner_name("Ennix", []) == "Ennix"


def test_teeth_and_closed_lids(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["teeth_look"] == {"albedo": 1.6, "roughness": 0.35, "specular": 0.45}     # the game's own Remora teeth
    assert job["closed_lids"] == {"clear": "auto"}                   # on since Mark passed Remora's face
    lids = gr.resolve(recipe(tmp_path, closed_lids={"clear": True, "lash_band_m": [0.0004, 0.001]}), tmp_path / "b", ROOT)
    assert lids["closed_lids"] == {"clear": True, "lash_band_m": [0.0004, 0.001]}
    assert gr.same_rig_inputs(lids, job) == ["closed_lids"]        # the skin texture is repainted in step 01


def test_mouth_fit_is_a_rig_input(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["mouth"] == {"fit": "auto"}
    fitted = gr.resolve(recipe(tmp_path, mouth={"fit": True, "show_m": 0.0015}), tmp_path / "b", ROOT)
    assert fitted["mouth"] == {"fit": True, "show_m": 0.0015}
    assert gr.same_rig_inputs(fitted, job) == ["mouth"]           # teeth and tongue move in step 01


def _face_rig_source(tmp_path):
    """A GLB header and JSON chunk carrying a rac face-rig's extras (all resolve reads)."""
    import struct

    controls = sorted({c for combo in gr.FACE_RIG_ALIASES.values() for c in combo} | {"rest_neutral", "tongue_out"})
    doc = {"asset": {"version": "2.0"},
           "materials": [{"name": "skin"}, {"name": "Amber eyes"}, {"name": "Upper teeth (face rig)"},
                         {"name": "Tongue (face rig)"}, {"name": "Copper | locks"}],
           "meshes": [{"name": "head", "primitives": [{"material": 0}], "extras": {"targetNames": controls}},
                      {"name": "eyes", "primitives": [{"material": 1}]},
                      {"name": "teeth", "primitives": [{"material": 2}]},
                      {"name": "tongue", "primitives": [{"material": 3}]},
                      {"name": "locks", "primitives": [{"material": 4}]}],
           "nodes": [{"name": "Head", "mesh": 0}, {"name": "Eyes", "mesh": 1}, {"name": "Upper teeth", "mesh": 2},
                     {"name": "Tongue", "mesh": 3}, {"name": "Locks", "mesh": 4}],
           "extras": {"rac_face_rig": {"version": 1, "head_parts": ["Head", "Eyes", "Upper teeth", "Tongue", "Locks"],
                                       "mouth_mask": {"node": "Head", "teeth": ["Upper teeth"]},
                                       "eye_mask": {"node": "Head", "eyes": ["Eyes"]}}}}
    body = json.dumps(doc).encode()
    body += b" " * (-len(body) % 4)
    glb = struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(body)) + struct.pack("<II", len(body), 0x4E4F534A) + body
    (tmp_path / "Hero.glb").write_bytes(glb)


def rig_recipe(tmp_path, **fields):
    path = recipe(tmp_path, **fields)
    _face_rig_source(tmp_path)      # recipe() writes a stand-in source; this one carries a face rig
    return path


def test_a_face_rig_gets_the_game_names_and_keeps_its_own_fits(tmp_path, monkeypatch):
    plain = gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)
    assert plain["face_rig"] is None and plain["face_aliases"] == {}
    assert plain["closed_lids"] == {"clear": "auto"} and plain["mouth"] == {"fit": "auto"}

    job = gr.resolve(rig_recipe(tmp_path), tmp_path / "rig", ROOT)
    rig = job["face_rig"]
    assert rig["teeth_materials"] == ["Upper teeth (face rig)"] and rig["tongue_materials"] == ["Tongue (face rig)"]
    assert rig["eye_materials"] == ["Amber eyes"] and rig["depth_offset_cm"] == gr.FACE_RIG_DEPTH_OFFSET_CM
    # the game's blink, expressions and lip-sync names, both sides mirrored from the left
    assert job["face_aliases"]["eye-left-closure"] == {"eyes_closed_l": 1.0}
    assert job["face_aliases"]["eye-right-closure"] == {"eyes_closed_r": 1.0}
    assert job["face_aliases"]["eyebrows-right-down"] == {"brow_lowerer_r": 0.9}
    assert {"mouth-open", "mouth-pursing", "mouth-parling"} <= set(job["face_aliases"])
    assert set(rig["aliases_missing"]) == {"nose-left-dilatation", "nose-right-dilatation"}
    # the smirk is the rig's rest: the game's control is made as minus rest_neutral, then the neutral rest is baked
    assert job["face_aliases"]["Ennix signature smirk"] == {"rest_neutral": -1.0}
    assert rig["export_rest"] == {"rest_neutral": 1.0}
    fixed = gr.resolve(rig_recipe(tmp_path, bake_morphs={"rest_neutral": 0.75}), tmp_path / "s", ROOT)
    assert "Ennix signature smirk" not in fixed["face_aliases"] and fixed["face_rig"]["export_rest"] == {}
    assert "bake_morphs" in fixed["face_rig"]["aliases_missing"]["Ennix signature smirk"]
    # the installed hero head's names, which the player's face component drives now
    assert job["face_aliases"]["Blink"] == {"eyes_closed_l": 1.0, "eyes_closed_r": 1.0}
    assert job["face_aliases"]["Speak"] == {"jaw_drop": 1.0}
    # the rig fitted its own lids and teeth; what turns with its head rides the head bone
    assert job["closed_lids"]["clear"] is False and job["mouth"]["fit"] is False
    assert {"Amber eyes", "Copper | locks", "Tongue (face rig)"} <= set(job["rigid_head_materials"])
    assert "skin" not in job["rigid_head_materials"]
    # an alias change is made at export: the rig steps are reused
    tuned = gr.resolve(rig_recipe(tmp_path, face={"aliases": {"mouth-open": {"jaw_drop": 0.8}}}), tmp_path / "t", ROOT)
    assert tuned["face_aliases"]["mouth-open"] == {"jaw_drop": 0.8}
    assert gr.same_rig_inputs(tuned, job) == []
    assert gr.resolve(rig_recipe(tmp_path, face={"aliases": False}), tmp_path / "f", ROOT)["face_aliases"] == {}
    deep = gr.resolve(rig_recipe(tmp_path, face={"depth_offset_cm": {"eyes": 0.2}}), tmp_path / "d", ROOT)
    assert deep["face_rig"]["depth_offset_cm"] == {"teeth": gr.FACE_RIG_DEPTH_OFFSET_CM["teeth"], "eyes": 0.2}
    # matte teeth asked for reach the rig's own teeth and tongue; its enamel colour stays
    matte = gr.resolve(rig_recipe(tmp_path, teeth_look={"roughness": 0.7, "albedo": 1.5}), tmp_path / "m", ROOT)["material_look"]
    assert matte == {"Upper teeth (face rig)": {"roughness": 0.7, "albedo": 1.5}, "Tongue (face rig)": {"roughness": 0.7}}
    # GNM's teeth still where GNM has them sit behind its lips already: they are not pushed back
    assert rig["own_teeth"] is False
    monkeypatch.setattr(gr, "face_rig_info", lambda source, real=gr.face_rig_info: {**real(source), "own_teeth": True})
    sewn = gr.resolve(rig_recipe(tmp_path), tmp_path / "own", ROOT)["face_rig"]
    assert sewn["depth_offset_cm"] == {"teeth": 0.0, "eyes": 0.0}
    with pytest.raises(gr.GameReviewError, match="controls the face rig does not have"):
        gr.resolve(rig_recipe(tmp_path, face={"aliases": {"mouth-open": {"jaw_open": 1}}}), tmp_path / "x", ROOT)
    with pytest.raises(gr.GameReviewError, match="depth_offset_cm"):
        gr.resolve(rig_recipe(tmp_path, face={"depth_offset_cm": {"lips": 1}}), tmp_path / "y", ROOT)
    kept = gr.resolve(rig_recipe(tmp_path, mouth={"fit": True}), tmp_path / "k", ROOT)
    assert kept["mouth"]["fit"] is True        # an explicit setting still wins


def test_every_alias_side_is_mirrored_by_suffix():
    assert gr._mirror("brow_lowerer_l") == "brow_lowerer_r"
    assert gr._mirror("lip_funneler_lb") == "lip_funneler_rb" and gr._mirror("lip_suck_lt") == "lip_suck_rt"
    assert gr._mirror("eye-left-slit") == "eye-right-slit" and gr._mirror("jaw_drop") == "jaw_drop"
    for alias, combo in gr.FACE_RIG_ALIASES.items():
        if "right" in alias:
            assert all(not c.endswith(("_l", "_lb", "_lt")) for c in combo), alias


def test_pressed_lips_press_rather_than_pout():
    # The game closes the lips for M B P (Rhubarb A: mouth-compression 0.75) and presses them in combat. A chin raiser
    # pouts the lower lip forward, which from the front parts the lips: Ennix K bared his teeth on every M B P.
    pressed = gr.FACE_RIG_ALIASES["mouth-compression"]
    assert not {"chin_raiser_t", "chin_raiser_b"} & set(pressed)
    assert pressed["lip_pressor_l"] == pressed["lip_pressor_r"] == 1.0
    # The F V shape is the one that tucks the lower lip up under the teeth, and keeps the chin raiser for it.
    assert "chin_raiser_t" in gr.FACE_RIG_ALIASES["mouth-elevation"]


def test_a_declared_tier_reaches_the_rig_gate_and_an_unknown_one_is_refused(tmp_path):
    assert gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)["character_tier"] is None      # the flat budget holds
    assert gr.resolve(recipe(tmp_path, character_tier="Hero"), tmp_path / "b", ROOT)["character_tier"] == "hero"
    with pytest.raises(gr.GameReviewError, match="Unknown character tier 'champion'"):
        gr.resolve(recipe(tmp_path, character_tier="champion"), tmp_path / "c", ROOT)
    script = (ROOT / "scripts" / "run_game_review.ps1").read_text(encoding="utf-8-sig")
    assert "@rigLandmarks @rigTier" in script and "'-Tier'" in script
    gate = (ROOT / "scripts" / "run_rig_candidate.ps1").read_text(encoding="utf-8-sig")
    assert "'--tier', $Tier" in gate and "+ $tierArgs)" in gate


def test_a_coat_block_reaches_the_job_and_a_bad_one_stops_it(tmp_path):
    job = gr.resolve(recipe(tmp_path), tmp_path / "a", ROOT)
    assert job["coat"] is None                                      # no block: no coat step, no coat physics
    block = {"chains": {"front_l": 25, "front_r": -25, "back_l": 150, "back_r": -150}, "open_front": True,
             "hem_z_m": 0.34}
    coated = gr.resolve(recipe(tmp_path, coat=block), tmp_path / "b", ROOT)
    assert coated["coat"] == block                                  # as written: add_coat_chains resolves it again
    assert coated["paths"]["coated"].endswith("Hero_coated.blend")
    assert gr.same_rig_inputs(coated, job) == []                    # the coat step runs after the finish
    with pytest.raises(gr.GameReviewError, match="coat: .*hem_z_m or hem_above_knee_m"):
        gr.resolve(recipe(tmp_path, coat={"hem_z_m": 0.3, "hem_above_knee_m": 0.0}), tmp_path / "c", ROOT)
    with pytest.raises(gr.GameReviewError, match="coat: Unknown coat keys: sleeves"):
        gr.resolve(recipe(tmp_path, coat={"sleeves": 2}), tmp_path / "d", ROOT)


def test_coat_physics_tuning_needs_a_coat_and_stays_in_range(tmp_path):
    block = {"chains": {"front_l": 25, "front_r": -25}}
    assert gr.resolve(recipe(tmp_path, coat=block), tmp_path / "a", ROOT)["unreal"]["coat_physics"] is None
    tuned = gr.resolve(recipe(tmp_path, coat=block, unreal={"coat_physics": {"cone_deg": 12, "drag": 0.2}}),
                       tmp_path / "b", ROOT)
    assert tuned["unreal"]["coat_physics"] == {"cone_deg": 12.0, "drag": 0.2}      # the rest keep the game's
    with pytest.raises(gr.GameReviewError, match="add a coat block"):
        gr.resolve(recipe(tmp_path, unreal={"coat_physics": {"cone_deg": 12}}), tmp_path / "c", ROOT)
    for bad, says in (({"cone_deg": 90}, "unreal.coat_physics.cone_deg"), ({"stiffness": 1}, "unknown setting"),
                      ({}, "at least one of")):
        with pytest.raises(gr.GameReviewError, match=says):
            gr.resolve(recipe(tmp_path, coat=block, unreal={"coat_physics": bad}), tmp_path / "d", ROOT)


def test_a_chain_group_takes_its_own_coat_physics_over_the_shared_settings(tmp_path):
    block = {"chains": {"front_l": 45, "front_r": -45, "back_l": 150, "back_r": -150}}
    tuning = {"drag": 0.1, "cone_deg": 15, "groups": {"front": {"cone_deg": 8, "damping": 1}}}
    job = gr.resolve(recipe(tmp_path, coat=block, unreal={"coat_physics": tuning}), tmp_path / "a", ROOT)
    assert job["unreal"]["coat_physics"] == {"drag": 0.1, "cone_deg": 15.0,
                                             "groups": {"front": {"cone_deg": 8.0, "damping": 1.0}}}
    only_front = {"groups": {"front": {"cone_deg": 8}}}                    # the rest keep the game's
    assert gr.resolve(recipe(tmp_path, coat=block, unreal={"coat_physics": only_front}), tmp_path / "b",
                      ROOT)["unreal"]["coat_physics"] == {"groups": {"front": {"cone_deg": 8.0}}}

    build = _coat_physics_build()
    per_chain = build.chain_tuning(["front_l", "front_r", "back_l", "back_r"], job["unreal"]["coat_physics"])
    assert per_chain["front_l"] == per_chain["front_r"] == {"drag": 0.1, "cone_deg": 8.0, "damping": 1.0}
    assert per_chain["back_l"] == per_chain["back_r"] == {"drag": 0.1, "cone_deg": 15.0}
    assert build.chain_tuning(["front_l"], None) == {"front_l": {}}

    for bad, says in (({"groups": {"side": {"cone_deg": 8}}}, "not one of the coat's chain groups \\(back, front\\)"),
                      ({"groups": {"front": {"cone_deg": 90}}}, "unreal.coat_physics.groups.front.cone_deg"),
                      ({"groups": {"front": {"stiffness": 1}}}, "unknown setting"),
                      ({"groups": {"front": {}}}, "groups.front must set at least one of"),
                      ({"groups": {}}, "must map chain groups"),
                      ({"groups": ["front"]}, "must map chain groups")):
        with pytest.raises(gr.GameReviewError, match=says):
            gr.resolve(recipe(tmp_path, coat=block, unreal={"coat_physics": bad}), tmp_path / "c", ROOT)


def _coat_physics_build():
    """scripts/ue5/coat_physics_build.py: its chain_tuning() is plain Python; build() runs inside Unreal."""
    spec = importlib.util.spec_from_file_location("rac_coat_physics_build", ROOT / "scripts" / "ue5" / "coat_physics_build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("value", [True, "yes", 1])
def test_face_bones_need_a_face_rig_and_an_explicit_boolean(tmp_path, value):
    with pytest.raises(gr.GameReviewError, match="face_bones"):
        gr.resolve(recipe(tmp_path, face_bones=value), tmp_path / "attempt", ROOT)


def test_face_controls_and_paint_are_post_finish_options(tmp_path):
    old = gr.resolve(rig_recipe(tmp_path), tmp_path / "old", ROOT)
    job = gr.resolve(rig_recipe(tmp_path, face_bones=True, vertex_skin_materials=["skin"]), tmp_path / "new", ROOT)
    assert job["face_bones"] and job["vertex_skin_materials"] == ["skin"]
    assert job["paths"]["facial"] != job["paths"]["finish"]
    assert gr.same_rig_inputs(job, old) == []
    with pytest.raises(gr.GameReviewError, match="vertex_skin_materials"):
        gr.resolve(rig_recipe(tmp_path, vertex_skin_materials=["teeth"]), tmp_path / "bad", ROOT)


def test_portrait_fit_reuses_only_the_unmodified_finish(tmp_path):
    old = gr.resolve(rig_recipe(tmp_path), tmp_path / "old", ROOT)
    fit = dict(shorten_neck_m=.022, eye_rim_m=.003, blink_m=.002, canine_inset_m=.005)
    spec = rig_recipe(tmp_path, face_bones=True, portrait_fit=fit, clear_face_ink=True)
    job = gr.resolve(spec, tmp_path / "new", ROOT)
    assert job["portrait_fit"] == fit and job["clear_face_ink"]
    assert gr.same_rig_inputs(job, old) == []
    assert old["portrait_fit"] == {} and not old["clear_face_ink"]


def test_a_recipe_recolours_cloth_and_draws_a_slot_from_both_sides(tmp_path):
    tint = {"amount": 0.75, "tint": [0.224, 0.7, 2.03]}
    job = gr.resolve(recipe(tmp_path, material_look={"Coat": {"cloth_tint": tint}}, two_sided_materials=["Shirt"]),
                     tmp_path / "blue", ROOT)
    assert job["material_look"] == {"Coat": {"cloth_tint": tint}} and job["two_sided_materials"] == ["Shirt"]
    plain = gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)
    assert plain["material_look"] == {} and plain["two_sided_materials"] == []
    assert gr.same_rig_inputs(job, plain) == []                     # a look change reuses steps 01-04
    for bad in ({"material_look": {"Coat": {"cloth_tint": {"amount": 0.5}}}},
                {"material_look": {"Coat": {"cloth_tint": {"amount": 2, "tint": [1, 1, 1]}}}},
                {"material_look": {"Coat": {"cloth_tint": {"amount": 1, "tint": [1, 1]}}}},
                {"two_sided_materials": "Shirt"}):
        with pytest.raises(gr.GameReviewError, match="cloth_tint|two_sided_materials"):
            gr.resolve(recipe(tmp_path, **bad), tmp_path / "bad", ROOT)


def test_a_talking_face_loses_the_ink_across_its_mouth(tmp_path):
    job = gr.resolve(rig_recipe(tmp_path), tmp_path / "rig", ROOT)
    assert job["clear_mouth_ink"] is True and job["clear_face_ink"] is False
    kept = gr.resolve(rig_recipe(tmp_path, clear_face_ink=False), tmp_path / "kept", ROOT)
    assert kept["clear_mouth_ink"] is False and gr.same_rig_inputs(job, kept) == ["clear_mouth_ink"]
    before_the_setting = {k: v for k, v in job.items() if k != "clear_mouth_ink"}
    assert gr.same_rig_inputs(job, before_the_setting) == ["clear_mouth_ink"]      # that finish still has the ink
    assert gr.same_rig_inputs(kept, before_the_setting) == []
    assert gr.resolve(recipe(tmp_path), tmp_path / "plain", ROOT)["clear_mouth_ink"] is False     # no teeth to measure


@pytest.mark.parametrize("settings", [
    dict(portrait_fit={"shorten_neck_m": .02}),
    dict(face_bones=True, portrait_fit={"shorten_neck_m": 22}),
    dict(face_bones=True, portrait_fit={"blink": .01}),
    dict(face_bones=True, portrait_fit={"eye_rim_m": -.01}),
    dict(clear_face_ink=True),
    dict(face_bones=True, clear_face_ink="no"),
])
def test_reject_invalid_portrait_corrections(tmp_path, settings):
    with pytest.raises(gr.GameReviewError, match="portrait_fit|clear_face_ink"):
        gr.resolve(rig_recipe(tmp_path, **settings), tmp_path / "bad", ROOT)


def test_a_sheet_of_cloth_is_coat_or_trousers_all_over():
    """A bagged-out knee is further from the leg than the coat rule allows, and hung on the coat's bones."""
    def grid(x):
        points = np.array([[x, i * .01, j * .01] for i in range(20) for j in range(20)])
        edges = [(i * 20 + j, i * 20 + j + 1) for i in range(20) for j in range(19)] + [(i * 20 + j, (i + 1) * 20 + j) for i in range(19) for j in range(20)]
        return points, np.array(edges)
    (trousers, e), (coat, _) = grid(0.0), grid(0.2)
    points, edges = np.vstack([trousers, coat]), np.vstack([e, e + 400])
    factor = np.r_[np.zeros(400), np.ones(400)]
    factor[:40], factor[400:420] = 1.0, 0.2           # the knee; a tail where it brushes the leg
    got, coats, legs = gr._coat_profile(ROOT).by_sheet(points, edges, factor, np.ones(800, bool))
    assert (coats, legs) == (1, 1) and not got[:400].any() and (got[400:] == 1).all()
    joined, coats, legs = gr._coat_profile(ROOT).by_sheet(points, np.vstack([edges, [[0, 400]]]), factor, np.ones(800, bool))
    assert (coats, legs) == (0, 0) and (joined == factor).all()
